"""`alfred start`: Alfred as a session the person starts and talks to.

The session is the person's agent CLI, interactive, in a private folder (work/ in the session
directory of the state folder). It reads new activity through the read tools of the enabled
sources, decides what needs the person, writes mail drafts the way a check does, and keeps
Slack replies in the list. It has no tool that sends, and the guard blocks anything not listed
for it: it reads only its own folder and writes only work/out/.

The model never writes Alfred's files. It writes a result to out/result.json, and at the end of
each turn Alfred's Stop hook validates it and merges it into the list exactly as a check's
result is merged. A hook that runs after each mail-draft call records the call and its answer,
so the list shows only a draft the session's own create call made, as for a check. Sending stays
the separate guarded session that starts only from a keypress in `alfred review`.

A session started again on the same day resumes that day's conversation, so a follow-up has the
earlier thread in mind.
"""

from __future__ import annotations

import json
import os
import shlex
import sys
import uuid

from alfred import check, initcmd, setup
from alfred import config as config_mod
from alfred import harness as harness_mod
from alfred.harness import ToolCall
from alfred.paths import REPO_DIR
from alfred.state import (Busy, DirLock, Store, append_jsonl, iso, now_utc, parse_iso, pid_alive,
                          read_json, write_json)

START_PROMPT = ("Alfred: the session started at %s. Do what \"When the session starts\" in your "
                "instructions says.")
RESUME_PROMPT = ("Alfred: the session was opened again at %s. Do what \"When the session starts\" "
                 "in your instructions says.")
LOCK_WAIT_SECONDS = 300
STOP_TIMEOUT_SECONDS = LOCK_WAIT_SECONDS + 120


class Unready(Exception):
    """The session cannot start; the message says what to do."""


def load_state(paths) -> dict:
    return read_json(paths.session_file, {})


def update_state(paths, change) -> dict:
    """Change session.json under the state lock; the hooks of one session run side by side."""
    with Store(paths).state_lock().acquire(wait=10.0):
        state = load_state(paths)
        change(state)
        write_json(paths.session_file, state)
        return state


def is_open(paths) -> bool:
    """Is a session open now? Its agent CLI runs under the pid `alfred start` handed it."""
    state = load_state(paths)
    return bool(state.get("pid")) and not state.get("ended_at") and pid_alive(state["pid"])


def ours(paths, event) -> bool:
    """Is this hook event from the session Alfred started last? An older session's hooks do nothing."""
    session_id = load_state(paths).get("session_id")
    return bool(session_id) and event.get("session_id") == session_id


def hook_command(event) -> str:
    """The shell command the harness runs for one of Alfred's hooks."""
    return "%s -I %s hook %s" % (shlex.quote(sys.executable),
                                 shlex.quote(str(REPO_DIR / "bin" / "alfred")), event)


def resolve_cached(paths, cfg):
    """The enabled sources as the cached tool list resolves them, for a hook (no listing run)."""
    adapter = harness_mod.get(cfg.harness)
    tools = (read_json(paths.tools_cache, None) or {}).get("tools") or []
    resolved, _ = check.resolve_enabled(cfg, tools, adapter)
    return adapter, tools, resolved


def guard_rules(adapter, paths, resolved) -> dict:
    """The session reads its own folder, writes only out/, calls the read and draft tools of the
    enabled sources with each draft tool's own argument rules, and runs only `alfred setup`."""
    work = paths.session_work
    allow = {adapter.READ_TOOL: {"path_prefix": str(work)},
             adapter.WRITE_TOOL: {"path_prefix": str(work / "out")},
             adapter.SHELL_TOOL: {"command_prefix": setup.command_prefix(),
                                  "allowed_keys": ["command", "description", "timeout"]}}
    for found in resolved.values():
        allow.update(found.guard_rules("read"))
        allow.update(found.guard_rules("draft"))
    return {"allow": allow, "counter_file": str(paths.session_dir / "guard-counts.json"),
            "log_file": str(paths.session_dir / "guard.log")}


def write_guard_rules(paths, cfg, adapter, tools) -> dict:
    """The rules file the guard reads before each call, so a setup change applies at once."""
    resolved, _ = check.resolve_enabled(cfg, tools, adapter)
    rules = guard_rules(adapter, paths, resolved)
    write_json(paths.session_dir / "guard-rules.json", rules)
    return rules


def recorded_tools(resolved) -> list:
    """The tools whose calls and answers the record hook keeps: each source's draft-create tool."""
    names = []
    for found in resolved.values():
        create = found.name((found.server.get("draft_write") or {}).get("create"))
        if create:
            names.append(create)
    return sorted(names)


def refresh(paths, cfg, resolved, store, now) -> None:
    """Rewrite the session folder's copies: the rules, the person's preferences and style, each
    source's instructions and markers, and the open items. Called at start and after each turn."""
    work = paths.session_work
    (work / "out").mkdir(parents=True, exist_ok=True)
    for directory in (work, work / "out"):
        directory.chmod(0o700)
    check.prepare(paths, cfg, resolved, store, now, False, work, extra={
        "orchestrator": bool(cfg.ask_command), "orchestrator_gets_text": cfg.ask_include_text})
    write_json(work / "setup.json", setup.status(paths, cfg))


def reconfigure(paths) -> None:
    """After `alfred setup` changed the setup: apply it to the open session's guard and folder."""
    if not paths.session_file.exists():
        return
    cfg = config_mod.load(paths.config_file)
    adapter, tools, resolved = resolve_cached(paths, cfg)
    write_guard_rules(paths, cfg, adapter, tools)
    refresh(paths, cfg, resolved, Store(paths), now_utc())


def start(paths, execute=None, out=print) -> int:
    """Prepare the session folder and replace this process with the agent CLI's session. On
    first use this makes the private config from the templates; the session then walks the
    person through the setup."""
    try:
        command, work = plan_start(paths, out)
    except Unready as exc:
        out(str(exc))
        return 1
    (execute or _execute)(command, work)
    return 0


def _execute(command, cwd):
    os.chdir(str(cwd))
    os.execvp(command[0], command)


def plan_start(paths, out=print):
    """Everything up to starting the agent CLI: (command, folder to start it in). The process
    that starts the CLI keeps its pid, which is how the hooks know the session is still open.

    The session may call the read and draft tools of every connected source, so turning one on
    in the setup works at once; the guard allows only the enabled ones. It may run a command
    only through the permission prompt, because the shell tool is never on its allowed list."""
    initcmd.create_missing(paths)
    if is_open(paths):
        raise Unready("Alfred is already running in another terminal. Talk to it there, or close it "
                      "(/exit) and run alfred start again.")
    cfg = config_mod.load(paths.config_file)
    store = Store(paths)
    adapter = harness_mod.get(cfg.harness)
    problem = adapter.available()
    if problem:
        raise Unready("Cannot start Alfred: %s." % problem)
    run_dir = check.new_run_dir(paths, "start")
    tools, error = check.tool_list(paths, cfg, adapter, run_dir, refresh=True)
    check.prune_runs(paths)
    if error:
        raise Unready("Cannot start Alfred: %s." % error)
    resolved, problems = check.resolve_enabled(cfg, tools, adapter)
    for name, issues in sorted(problems.items()):
        out("%s is not ready: %s" % (name, "; ".join(issues)))
    reachable = setup.connected(cfg, tools, adapter)
    name_left_drafts(paths, store, reachable)  # a session that ended without its end hook
    now = now_utc()
    state = _begin(paths, now)
    refresh(paths, cfg, resolved, store, now)
    rules = write_guard_rules(paths, cfg, adapter, tools)
    from alfred.watcher import HOOK_TIMEOUT_SECONDS

    settings = adapter.session_settings(paths.session_dir / "guard-rules.json", {
        "stop": (hook_command("stop"), STOP_TIMEOUT_SECONDS),
        "wake": (hook_command("wake"), HOOK_TIMEOUT_SECONDS),
        "record": (hook_command("record"), recorded_tools(reachable)),
        "end": hook_command("end"),
    })
    allow = set(rules["allow"]) - {adapter.SHELL_TOOL}
    for found in reachable.values():
        allow.update(found.tools("read") + found.tools("draft"))
    deny = sorted(t for t in tools if adapter.is_connection_tool(t) and t not in allow)
    hhmm = now.astimezone().strftime("%H:%M")
    command = adapter.session_command(
        (RESUME_PROMPT if state["resumed"] else START_PROMPT) % hhmm,
        allow=sorted(allow), deny=deny, settings=settings,
        system_prompt=(REPO_DIR / "instructions" / "session.md").read_text(encoding="utf-8"),
        session_id=state["session_id"], resume=state["resumed"], model=cfg.model)
    store.event("session_start", resumed=state["resumed"], sources=sorted(resolved))
    return command, paths.session_work


def _begin(paths, now) -> dict:
    """Today's session: the same conversation again if one ran today, else a new one."""
    today = now.astimezone().date().isoformat()

    def change(state):
        resumed = bool(state.get("day") == today and state.get("session_id") and state.get("turns"))
        if not resumed:
            state.clear()
            state.update(session_id=str(uuid.uuid4()), day=today, turns=0, calls_seen=0)
            for stale in (paths.session_calls, paths.session_dir / "guard.log"):
                if stale.exists():
                    stale.unlink()
        state.update(resumed=resumed, pid=os.getpid(), started_at=iso(now),
                     turn_started_at=iso(now), ended_at=None)
    return update_state(paths, change)


# The hooks. Each returns (exit code, message): exit 2 sends the message to the model; any other
# message is shown to the person.

def on_record(paths, cfg, event):
    """After a draft-create call: keep the call and its answer, as the tool log of the session."""
    if not ours(paths, event):
        return 0, ""
    append_jsonl(paths.session_calls, {
        "tool": event.get("tool_name") or "", "input": event.get("tool_input") or {},
        "result": _answer_text(event.get("tool_response"))})
    return 0, ""


def _answer_text(response) -> str:
    """A tool's answer as text that check.json_answers reads: the text itself, or its blocks."""
    if isinstance(response, dict) and isinstance(response.get("content"), list):
        response = response["content"]
    return response if isinstance(response, str) else json.dumps(response)


def recorded_calls(paths, start):
    """The draft calls recorded since the start'th, and how many there are in all."""
    calls = []
    if paths.session_calls.exists():
        for line in paths.session_calls.read_text(encoding="utf-8").splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                entry = {}
            calls.append(ToolCall(name=str(entry.get("tool") or ""), input=entry.get("input") or {},
                                  ok=True, result=str(entry.get("result") or "")))
    return calls[start:], len(calls)


def on_stop(paths, cfg, event, notifier=None):
    """At the end of each turn: merge out/result.json if the model wrote one, then ask the
    questions in out/ask.json about items now on the list, then refresh the session folder. A
    result or questions Alfred cannot use send the model back once to fix them; while a check
    keeps the result from merging, its questions wait with it."""
    if not ours(paths, event):
        return 0, ""
    counts = paths.session_dir / "guard-counts.json"
    if counts.exists():  # the draft tools' call limits hold per turn
        counts.unlink()
    _, _, resolved = resolve_cached(paths, cfg)
    said = []
    for name, handle in (("result.json", _merge), ("ask.json", _ask)):
        path = paths.session_work / "out" / name
        if not path.exists():
            continue
        code, message = handle(paths, cfg, resolved, path, event, notifier)
        if code == 2:
            return code, message
        said.append(message)
        if path.exists():
            break
    now = now_utc()
    refresh(paths, cfg, resolved, Store(paths), now)

    def turn_over(state):
        state["turns"] = int(state.get("turns") or 0) + 1
        state["turn_started_at"] = iso(now)
    update_state(paths, turn_over)
    return 0, " ".join(message for message in said if message)


def _ask(paths, cfg, resolved, ask_path, event, notifier):
    from alfred import orchestrator

    return orchestrator.send(paths, cfg, ask_path, retry_allowed=not event.get("stop_hook_active"))


def _merge(paths, cfg, resolved, result_path, event, notifier):
    from alfred.watch import check_done

    store = Store(paths)
    try:
        result = json.loads(result_path.read_text(encoding="utf-8"))
    except ValueError:
        result = None
    result, error = check.checked_result(result) if result is not None else \
        (None, "out/result.json is not JSON")
    if error:
        if not event.get("stop_hook_active"):
            return 2, "Alfred could not use out/result.json: %s. Fix it and write it again." % error
        os.replace(str(result_path), str(paths.session_dir / "rejected-result.json"))
        store.event("session_result_rejected", error=error[:300])
        return 0, "Alfred could not use the session's result: %s" % error
    try:
        lock = DirLock(paths.check_lock, stale_after=cfg.timeout_minutes * 60 + 300).acquire(
            wait=LOCK_WAIT_SECONDS)
    except Busy:
        return 0, "A check is running; Alfred merges the session's result after the next turn."
    with lock:
        state = load_state(paths)
        calls, count = recorded_calls(paths, int(state.get("calls_seen") or 0))
        writes = check.draft_writes(resolved, calls)
        report = check.CheckReport()
        unshown = writes
        try:
            unshown = check.apply_checked(store, cfg, resolved, result,
                                          parse_iso(state.get("turn_started_at")) or now_utc(),
                                          writes, report, event="session_result")
        finally:
            check.name_unshown(store, unshown)
            update_state(paths, lambda s: s.update(calls_seen=count))
            os.replace(str(result_path), str(paths.session_dir / "last-result.json"))
    return 0, check_done(report, cfg, notifier)


def on_end(paths, cfg, event):
    """When the session closes: name any draft it created that no result put on the list."""
    if not ours(paths, event):
        return 0, ""
    adapter = harness_mod.get(cfg.harness)
    tools = (read_json(paths.tools_cache, None) or {}).get("tools") or []
    store = Store(paths)
    name_left_drafts(paths, store, setup.connected(cfg, tools, adapter))
    update_state(paths, lambda state: state.update(ended_at=iso(now_utc())))
    store.event("session_end", reason=str(event.get("reason") or "")[:40])
    return 0, ""


def name_left_drafts(paths, store, reachable) -> None:
    """Name each mail draft the session created since its last merged result that no item
    shows, in events.jsonl, and count those calls as seen."""
    calls, count = recorded_calls(paths, int(load_state(paths).get("calls_seen") or 0))
    check.name_unshown(store, check.unshown_drafts(store.load_items(), check.draft_writes(reachable, calls)))
    update_state(paths, lambda state: state.update(calls_seen=count))


def on_wake(paths, cfg, event):
    """In the background after each turn: watch the sources and wake the session on news."""
    from alfred.watcher import watch

    return watch(paths, cfg, event)


HOOKS = {"stop": on_stop, "record": on_record, "end": on_end, "wake": on_wake}
