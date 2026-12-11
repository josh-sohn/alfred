"""Alfred as a session: the person's agent CLI, in a private folder (work/ in the session
directory of the state folder), in one of two modes.

- The app (`alfred start`): the session runs as a child of Alfred's terminal app, in the agent
  CLI's streaming mode. The app writes the person's words and the watcher's news to it and shows
  its replies; the checklist on screen is Alfred's own list. The session reads, researches and
  drafts, and has no tool that writes anywhere but its out/ folder: sending a chat reply,
  creating a mail draft and changing the setup happen in the app's own code, on a keypress.
- The chat (`alfred start --chat`): the agent CLI's interactive screen. The session may create
  a mail draft, run `alfred setup` and `alfred send`, each only after the person's yes in the
  CLI's prompt, and a background hook runs the watcher.

In both, the session reads new activity through the read tools of the watched sources, looks up
what an item names through the lookup tools of the sources in lookup mode, and decides what
needs the person. The guard blocks anything not listed for it: it reads only its own folder and
writes only work/out/.

The model never writes Alfred's files. It writes a result to out/result.json, and at the end of
each turn Alfred's Stop hook validates it and merges it into the list exactly as a check's
result is merged. In the chat, a hook that runs after each mail-draft call records the call and
its answer, so the list shows only a draft the session's own create call made.

A session started again on the same day resumes that day's conversation, in either mode, so a
follow-up has the earlier thread in mind. Every opening message names the mode, and so does
context.json, because a resumed conversation keeps the instructions it started with.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
import uuid

from alfred import check, initcmd, setup
from alfred import config as config_mod
from alfred import harness as harness_mod
from alfred.harness import ToolCall
from alfred.paths import REPO_DIR
from alfred.state import (Busy, DirLock, Store, append_jsonl, iso, now_utc, parse_iso, process_started,
                          read_json, same_process, write_json)

APP, CHAT = "app", "chat"
START_PROMPT = ("Alfred: the session started at %s, in the %s. Do what \"When the session starts\" "
                "in your instructions says.")
RESUME_PROMPT = ("Alfred: the session was opened again at %s, in the %s. Do what \"When the session "
                 "starts\" in your instructions says.")
LOCK_WAIT_SECONDS = 300
STOP_TIMEOUT_SECONDS = LOCK_WAIT_SECONDS + 120
END_LOCK_WAIT_SECONDS = 30
END_TIMEOUT_SECONDS = END_LOCK_WAIT_SECONDS + 90
RESULT_REJECTED = "Alfred could not use the session's result: "
HELD_WAITS = "A check is running; Alfred merges this turn's result as soon as the check finishes."


class Unready(Exception):
    """The session cannot start; the message says what to do."""


class Plan:
    """How to start the session: the command, the folder to start it in, and its opening message
    (for the app, the first message it writes; for the chat, already in the command)."""

    def __init__(self, command, cwd, prompt):
        self.command = command
        self.cwd = cwd
        self.prompt = prompt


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
    """Is a session open now? The app that runs it, or the chat's agent CLI, runs under the pid
    recorded at its start, as the same process that started then."""
    state = load_state(paths)
    return (bool(state.get("pid")) and not state.get("ended_at")
            and same_process(state["pid"], state.get("pid_started")))


def ours(paths, event) -> bool:
    """Is this hook event from the session Alfred started last? An older session's hooks do nothing."""
    session_id = load_state(paths).get("session_id")
    return bool(session_id) and event.get("session_id") == session_id


def send_command() -> str:
    """How the session sends a chat reply the person chose to have sent: `<this> <item id> --text
    '<the exact draft>'`. The guard puts every run to the person in the CLI's prompt."""
    return "%s send" % shlex.quote(str(REPO_DIR / "bin" / "alfred"))


def hook_command(event) -> str:
    """The shell command the harness runs for one of Alfred's hooks."""
    return "%s -I %s hook %s" % (shlex.quote(sys.executable),
                                 shlex.quote(str(REPO_DIR / "bin" / "alfred")), event)


def _cached_tools(paths) -> list:
    return (read_json(paths.tools_cache, None) or {}).get("tools") or []


def resolve_cached(paths, cfg):
    """The watched sources as the cached tool list resolves them, for a hook (no listing run)."""
    adapter = harness_mod.get(cfg.harness)
    tools = _cached_tools(paths)
    resolved, _ = check.resolve_watched(cfg, tools, adapter)
    return adapter, tools, resolved


def mode(paths) -> str:
    """The mode the open (or last) session runs in."""
    return load_state(paths).get("mode") or CHAT


def guard_rules(adapter, paths, resolved, lookups, app=False) -> dict:
    """The session reads its own folder, writes only out/, calls the read tools of the watched
    sources and the lookup tools of the sources in lookup mode, and runs the lookup commands of
    sources read through a command, without a prompt since they only read. In the chat it may
    also call the draft tools of the watched sources, with each one's own argument rules, and
    run `alfred setup` and `alfred send`, each call put to the person in the permission prompt
    whatever the CLI's permission mode. In the app it has none of those: the app's own code
    makes those writes, on the person's keypress."""
    work = paths.session_work
    allow = {adapter.READ_TOOL: {"path_prefix": str(work)},
             adapter.WRITE_TOOL: {"path_prefix": str(work / "out")}}
    commands = check.lookup_commands(lookups)
    if not app:
        commands[setup.command_prefix().strip()] = "ask"
    if commands:
        allow[adapter.SHELL_TOOL] = {"commands": commands, "allowed_keys": check.SHELL_KEYS}
        if not app:
            allow[adapter.SHELL_TOOL]["text_commands"] = {send_command(): "ask"}
    for found in lookups.values():
        allow.update(found.lookup_rules())
    for found in resolved.values():
        allow.update(found.guard_rules("read"))
        if app:
            continue
        for tool, rule in found.guard_rules("draft").items():
            # a draft in the mailbox only once the person chose to respond, with their yes
            allow[tool] = dict(rule, decision="ask")
    return {"allow": allow, "counter_file": str(paths.session_dir / "guard-counts.json"),
            "log_file": str(paths.session_dir / "guard.log")}


def write_guard_rules(paths, cfg, adapter, tools) -> dict:
    """The rules file the guard reads before each call, so a setup change applies at once."""
    resolved, _ = check.resolve_watched(cfg, tools, adapter)
    lookups, _ = check.resolve_lookups(cfg, tools, adapter)
    rules = guard_rules(adapter, paths, resolved, lookups, app=mode(paths) == APP)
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
    lookups, _ = check.resolve_lookups(cfg, _cached_tools(paths), harness_mod.get(cfg.harness))
    extra = {"mode": mode(paths), "orchestrator": bool(cfg.ask_command),
             "orchestrator_gets_text": cfg.ask_include_text}
    if extra["mode"] == CHAT:
        extra["send_command"] = send_command()
    roles = ("read", "draft") if extra["mode"] == CHAT else ("read",)
    check.prepare(paths, cfg, resolved, lookups, store, now, work, roles, extra)
    write_json(work / "setup.json", setup.status(paths, cfg))
    checklist = paths.checklist_file if paths.checklist_file.exists() else REPO_DIR / "templates" / "checklist.md"
    (work / "CHECKLIST.md").write_text(checklist.read_text(encoding="utf-8"), encoding="utf-8")
    (work / "CHECKLIST.md").chmod(0o600)


def reconfigure(paths) -> None:
    """After `alfred setup` changed the setup: apply it to the open session's guard and folder."""
    if not paths.session_file.exists():
        return
    cfg = config_mod.load(paths.config_file)
    adapter, tools, resolved = resolve_cached(paths, cfg)
    write_guard_rules(paths, cfg, adapter, tools)
    refresh(paths, cfg, resolved, Store(paths), now_utc())


def start(paths, execute=None, out=print) -> int:
    """`alfred start --chat`: prepare the session folder and replace this process with the agent
    CLI's interactive session. On first use this makes the private config from the templates;
    the session then walks the person through the setup."""
    try:
        plan = plan_start(paths, CHAT, out)
    except Unready as exc:
        out(str(exc))
        return 1
    (execute or _execute)(plan.command, plan.cwd)
    return 0


def _execute(command, cwd):
    os.chdir(str(cwd))
    os.execvp(command[0], command)


def plan_start(paths, chosen, out=print) -> Plan:
    """Everything up to starting the session in the app or the chat. The process that calls this
    keeps its pid as the session's (the app itself, or the chat's CLI that replaces it), which
    is how the hooks and the watcher know the session is still open.

    The session may call the read tools of every connected source, so turning one on in the
    setup works at once; the guard allows only those of the watched sources and the lookup
    tools of the sources in lookup mode. In the chat it may also call their draft tools and run
    `alfred setup`, only through the permission prompt: the shell tool is never on its allowed
    list, and the guard asks the person for each run, also in a permission mode that would
    not. In the app the draft tools are removed, and the guard allows only lookup commands."""
    initcmd.create_missing(paths)
    if is_open(paths):
        raise Unready("Alfred is already running in another terminal. Use it there, or close it "
                      "and run alfred start again.")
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
    resolved, problems = check.resolve_watched(cfg, tools, adapter)
    problems.update(check.resolve_lookups(cfg, tools, adapter)[1])
    for name, issues in sorted(problems.items()):
        out("%s is not ready: %s" % (name, "; ".join(issues)))
    reachable = setup.connected(cfg, tools, adapter)
    merged = merge_held(paths, cfg, 0)
    for line in merged if merged is not None else [
            "A check is running; Alfred merges what the last session left as soon as it finishes."]:
        if line:
            out(line)
    name_left_drafts(paths, store, reachable)  # a session that ended without its end hook
    now = now_utc()
    state = _begin(paths, now, chosen)
    refresh(paths, cfg, resolved, store, now)
    rules = write_guard_rules(paths, cfg, adapter, tools)
    app = chosen == APP
    hooks = {"stop": (hook_command("stop"), STOP_TIMEOUT_SECONDS),
             "end": (hook_command("end"), END_TIMEOUT_SECONDS)}
    if not app:
        from alfred.watcher import HOOK_TIMEOUT_SECONDS

        hooks.update(wake=(hook_command("wake"), HOOK_TIMEOUT_SECONDS),
                     record=(hook_command("record"), recorded_tools(reachable)))
    settings = adapter.session_settings(paths.session_dir / "guard-rules.json", hooks)
    allow = {tool for tool, rule in rules["allow"].items() if tool != adapter.SHELL_TOOL
             and (rule or {}).get("decision") != "ask"}
    drafts = set()  # in the chat, neither allowed nor removed: each call asks the person
    for name, found in reachable.items():
        if name not in cfg.sources or not cfg.sources[name].command:  # else read through its command
            allow.update(found.tools("read"))
            if not app:
                drafts.update(found.tools("draft"))
    deny = sorted(t for t in tools if adapter.is_connection_tool(t) and t not in allow | drafts)
    prompt = (RESUME_PROMPT if state["resumed"] else START_PROMPT) % (
        now.astimezone().strftime("%H:%M"), chosen)
    instructions = (REPO_DIR / "instructions" / "session.md").read_text(encoding="utf-8")
    if app:
        builtin = [adapter.READ_TOOL, adapter.WRITE_TOOL] + (
            [adapter.SHELL_TOOL] if adapter.SHELL_TOOL in rules["allow"] else [])
        command = adapter.app_command(sorted(allow), deny, settings, instructions,
                                      state["session_id"], state["resumed"], cfg.model,
                                      tools=",".join(builtin))
    else:
        command = adapter.session_command(prompt, allow=sorted(allow), deny=deny, settings=settings,
                                          system_prompt=instructions, session_id=state["session_id"],
                                          resume=state["resumed"], model=cfg.model)
    store.event("session_start", resumed=state["resumed"], sources=sorted(resolved), mode=chosen)
    return Plan(command, paths.session_work, prompt)


def _begin(paths, now, chosen) -> dict:
    """Today's session: the same conversation again if one ran today, in either mode, else a
    new one."""
    today = now.astimezone().date().isoformat()

    def change(state):
        resumed = bool(state.get("day") == today and state.get("session_id") and state.get("turns"))
        if not resumed:
            state.clear()
            state.update(session_id=str(uuid.uuid4()), day=today, turns=0, calls_seen=0)
            for stale in (paths.session_calls, paths.session_dir / "guard.log"):
                if stale.exists():
                    stale.unlink()
        state.update(resumed=resumed, mode=chosen, pid=os.getpid(), pid_started=process_started(os.getpid()),
                     started_at=iso(now),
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


def _recorded(paths) -> list:
    """The entries of the session's tool log, one per recorded draft call."""
    entries = []
    if paths.session_calls.exists():
        for line in paths.session_calls.read_text(encoding="utf-8").splitlines():
            try:
                entries.append(json.loads(line))
            except ValueError:
                entries.append({})
    return entries


def _tool_calls(entries) -> list:
    return [ToolCall(name=str(entry.get("tool") or ""), input=entry.get("input") or {}, ok=True,
                     result=str(entry.get("result") or "")) for entry in entries]


def recorded_calls(paths, start):
    """The draft calls recorded since the start'th, and how many there are in all."""
    entries = _recorded(paths)
    return _tool_calls(entries[start:]), len(entries)


def on_stop(paths, cfg, event, notifier=None):
    """At the end of each turn: merge out/result.json if the model wrote one, then ask the
    questions in out/ask.json about items now on the list, then refresh the session folder. A
    result or questions Alfred cannot use send the model back once to fix them.

    While a check holds the list, the turn's result and questions move to held/ with the turn's
    start and its own draft calls, so the model's folder is empty for its next turn. Held turns
    merge, oldest first, as soon as the check lock is free: at a turn end, a watcher tick, the
    session's end or the next `alfred start` (merge_held)."""
    if not ours(paths, event):
        return 0, ""
    counts = paths.session_dir / "guard-counts.json"
    if counts.exists():  # the draft tools' call limits hold per turn
        counts.unlink()
    _, _, resolved = resolve_cached(paths, cfg)
    out = paths.session_work / "out"
    result, code, message = _read_result(paths, out / "result.json", event)
    if code == 2:
        return code, message
    if result is not None and mode(paths) == APP:
        result.pop("actions", None)
    said = [message]
    if result is not None or _held(paths):
        try:
            lock = _check_lock(paths, cfg, LOCK_WAIT_SECONDS)
        except Busy:
            _hold(paths, result)
            if result is not None:
                said.append(HELD_WAITS)
            return _turn_over(paths, cfg, resolved, said)
        with lock:
            said.extend(_merge_all_held(paths, cfg, resolved, notifier))
            if result is not None:
                said.append(_merge(paths, cfg, resolved, result, notifier))
    from alfred import orchestrator

    if (out / "ask.json").exists():
        code, message = orchestrator.send(paths, cfg, out / "ask.json",
                                          retry_allowed=not event.get("stop_hook_active"))
        if code == 2:
            return code, message
        said.append(message)
    return _turn_over(paths, cfg, resolved, said)


def _held(paths) -> list:
    """The complete held entries, oldest first; one still being written has a dot name."""
    if not paths.session_held.exists():
        return []
    return sorted(entry for entry in paths.session_held.iterdir() if not entry.name.startswith("."))


def _check_lock(paths, cfg, wait):
    return DirLock(paths.check_lock, stale_after=cfg.timeout_minutes * 60 + 300).acquire(wait=wait)


def merge_held(paths, cfg, wait, notifier=None):
    """Merge the held turns once the check lock is free, waiting for it at most wait seconds.
    Returns what each merge said, or None while a check still holds the lock."""
    if not _held(paths):
        return []
    try:
        lock = _check_lock(paths, cfg, wait)
    except Busy:
        return None
    with lock:
        return _merge_all_held(paths, cfg, resolve_cached(paths, cfg)[2], notifier)


def _merge_all_held(paths, cfg, resolved, notifier) -> list:
    """Under the check lock: merge each held turn, oldest first, and send its questions."""
    from alfred import orchestrator

    said = []
    for entry in _held(paths):
        said.append(_merge_held(paths, cfg, resolved, entry, notifier))
        if (entry / "ask.json").exists():
            said.append(orchestrator.send(paths, cfg, entry / "ask.json", retry_allowed=False)[1])
        shutil.rmtree(str(entry), ignore_errors=True)
    return said


def _turn_over(paths, cfg, resolved, said):
    now = now_utc()
    refresh(paths, cfg, resolved, Store(paths), now)

    def turn_over(state):
        state["turns"] = int(state.get("turns") or 0) + 1
        state["turn_started_at"] = iso(now)
    update_state(paths, turn_over)
    return 0, " ".join(message for message in said if message)


def _read_result(paths, result_path, event):
    """(result, exit code, message) for out/result.json: the result when it validates; exit 2
    sends the model back once to fix it, and a result that fails again is set aside."""
    if not result_path.exists():
        return None, 0, ""
    try:
        result = json.loads(result_path.read_text(encoding="utf-8"))
    except ValueError:
        result = None
    result, error = check.checked_result(result) if result is not None else \
        (None, "out/result.json is not JSON")
    if not error:
        return result, 0, ""
    if not event.get("stop_hook_active"):
        return None, 2, "Alfred could not use out/result.json: %s. Fix it and write it again." % error
    os.replace(str(result_path), str(paths.session_dir / "rejected-result.json"))
    Store(paths).event("session_result_rejected", error=error[:300])
    return None, 0, RESULT_REJECTED + error


def _hold(paths, result) -> None:
    """Move this turn's result, with its start and draft calls, and its questions to held/. The
    entry is built under a dot name and renamed when complete, so a reader never sees half of it."""
    out = paths.session_work / "out"
    asks = out / "ask.json"
    if result is None and not asks.exists():
        return
    now = now_utc()
    name = "%s-%s" % (now.strftime("%Y%m%dT%H%M%S%f"), uuid.uuid4().hex[:6])
    building = paths.session_held / ("." + name)
    building.mkdir(parents=True, mode=0o700)
    entries = []
    if result is not None:
        state = load_state(paths)
        entries = _recorded(paths)
        write_json(building / "turn.json", {"started": state.get("turn_started_at") or iso(now),
                                            "result": result,
                                            "calls": entries[int(state.get("calls_seen") or 0):]})
    if asks.exists():
        os.replace(str(asks), str(building / "ask.json"))
    os.rename(str(building), str(paths.session_held / name))
    if result is not None:
        update_state(paths, lambda s: s.update(calls_seen=len(entries)))
        (out / "result.json").unlink()


def _apply(paths, cfg, resolved, result, started, calls, notifier) -> str:
    """Merge a validated result, under the check lock, with the draft calls of its own turn."""
    from alfred.notify import check_done

    store = Store(paths)
    writes = check.draft_writes(resolved, calls)
    report = check.CheckReport()
    unshown = writes
    try:
        unshown = check.apply_checked(store, cfg, resolved, result, started, writes, report,
                                      event="session_result")
    finally:
        check.name_unshown(store, unshown)
    return check_done(report, cfg, notifier)


def _merge(paths, cfg, resolved, result, notifier) -> str:
    state = load_state(paths)
    calls, count = recorded_calls(paths, int(state.get("calls_seen") or 0))
    try:
        return _apply(paths, cfg, resolved, result, parse_iso(state.get("turn_started_at")) or now_utc(),
                      calls, notifier)
    finally:
        update_state(paths, lambda s: s.update(calls_seen=count))
        os.replace(str(paths.session_work / "out" / "result.json"),
                   str(paths.session_dir / "last-result.json"))


def _merge_held(paths, cfg, resolved, entry, notifier) -> str:
    turn_file = entry / "turn.json"
    if not turn_file.exists():
        return ""
    turn = read_json(turn_file, {})
    try:
        return "Merged a result held while a check ran. " + _apply(
            paths, cfg, resolved, turn["result"], parse_iso(turn["started"]) or now_utc(),
            _tool_calls(turn["calls"]), notifier)
    finally:
        turn_file.unlink()


def on_end(paths, cfg, event, notifier=None):
    """When the session closes: merge what is held if a check lets it in time (else the next
    `alfred start` does), and name any draft it created that no result put on the list."""
    if not ours(paths, event):
        return 0, ""
    merge_held(paths, cfg, END_LOCK_WAIT_SECONDS, notifier)
    adapter = harness_mod.get(cfg.harness)
    store = Store(paths)
    name_left_drafts(paths, store, setup.connected(cfg, _cached_tools(paths), adapter))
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
