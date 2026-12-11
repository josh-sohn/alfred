"""Claude Code adapter.

Unattended runs use `claude -p` with:
  --permission-prompts none   any call that would need approval is denied, since nobody is there
  --allowedTools / --disallowedTools
                              the session's tool list; a denied tool is removed from the session
  --settings {hooks...}       a PreToolUse hook on every tool runs alfred/guard.py, which blocks
                              anything not listed for the session and checks arguments
  --json-schema               the final answer arrives as result.structured_output
The session behind Alfred's app (`alfred start`) runs as the app's child, in streaming mode:
  -p --input-format stream-json --output-format stream-json
                              the app writes each message to stdin and reads the replies, the
                              hooks' answers (--include-hook-events) and text as it is written
                              (--include-partial-messages) from stdout; one process per day's
                              conversation, until the app closes stdin
  --permission-prompts none   nothing waits on a prompt nobody can see: the session has no tool
                              that writes outside its folder, and the guard allows only the
                              lookup commands it may run
  --restricted, --tools, --allowedTools, --disallowedTools, --settings,
  --append-system-prompt, --session-id or --resume
                              as for the chat below
The chat session (`alfred start --chat`) is interactive and uses:
  --restricted                user and project settings ignored, file tools confined to the
                              session folder, bypassPermissions refused, and no tool that runs
                              commands except the one --tools names (the guard lets it run only
                              `alfred setup` and `alfred send`, answering "ask" for each run, so
                              the person approves it in the prompt even in auto mode, whose
                              classifier never decides a hook's "ask", and the lookup commands)
  --tools / --allowedTools / --disallowedTools / --settings
                              as above, with Alfred's own hooks added to the guard
  --append-system-prompt      Alfred's session instructions
  --session-id or --resume    the day's conversation, so it can be picked up again that day
Set ALFRED_CLAUDE_BIN to use a different claude command (tests point it at a fake).
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from alfred.harness import Outcome, ToolCall
from alfred.state import Hangup

NAME = "claude"
READ_TOOL = "Read"
WRITE_TOOL = "Write"
STRUCTURED_TOOL = "StructuredOutput"
FAST_MODEL = "haiku"  # the fast tier, for the watcher's quick looks
SHELL_TOOL = "Bash"
GUARD = Path(__file__).resolve().parent.parent / "guard.py"
LIST_PROMPT = "Reply with the single word ok. Do not call any tool."


def _base_command():
    return shlex.split(os.environ.get("ALFRED_CLAUDE_BIN") or "claude")


def available():
    command = _base_command()
    if shutil.which(command[0]) or Path(command[0]).exists():
        return None
    return "the claude command was not found on PATH (install Claude Code and sign in)"


def is_connection_tool(name) -> bool:
    return name.startswith("mcp__")


def match_tool(name, bare, hint) -> bool:
    """mcp__<server>__<tool>: the tool part must equal bare and the server must contain hint."""
    if not name.startswith("mcp__"):
        return False
    rest = name[len("mcp__"):]
    server, sep, tool = rest.partition("__")
    if not sep:
        return False
    return tool == bare and hint.lower() in server.lower()


def _guard_hooks(rules_path) -> dict:
    command = "%s -I %s %s" % (
        shlex.quote(sys.executable), shlex.quote(str(GUARD)), shlex.quote(str(rules_path)))
    return {"PreToolUse": [{"matcher": ".*", "hooks": [{"type": "command", "command": command}]}]}


def guard_settings(rules_path) -> str:
    return json.dumps({"hooks": _guard_hooks(rules_path)})


def session_settings(rules_path, hooks) -> str:
    """The guard before every tool call, plus Alfred's hooks for an interactive session:
      "stop": (command, timeout)   at the end of each turn; exit 2 sends the model back to work
                                   with the message on stderr
      "wake": (command, timeout)   in the background after each turn, also after a turn that
                                   ended in an API error; exit 2 wakes the idle session with
                                   the message on stderr
      "record": (command, tools)   after each call to one of tools, with the call and its answer
      "end": (command, timeout)    when the session closes"""
    settings = _guard_hooks(rules_path)
    if "record" in hooks and hooks["record"][1]:
        command, tools = hooks["record"]
        settings["PostToolUse"] = [{"matcher": "|".join(tools), "hooks": [
            {"type": "command", "command": command, "timeout": 30}]}]
    if "stop" in hooks:
        command, timeout = hooks["stop"]
        settings["Stop"] = [{"hooks": [{"type": "command", "command": command, "timeout": timeout}]}]
    if "wake" in hooks:
        command, timeout = hooks["wake"]
        wake = {"type": "command", "command": command, "asyncRewake": True, "timeout": timeout}
        settings.setdefault("Stop", [{"hooks": []}])[0]["hooks"].append(wake)
        settings["StopFailure"] = [{"hooks": [dict(wake)]}]
    if "end" in hooks:
        command, timeout = hooks["end"]
        settings["SessionEnd"] = [{"hooks": [{"type": "command", "command": command, "timeout": timeout}]}]
    return json.dumps({"hooks": settings})


def session_command(prompt, allow, deny, settings, system_prompt, session_id, resume, model=None,
                    tools=",".join((READ_TOOL, WRITE_TOOL, SHELL_TOOL))):
    """The interactive session the person talks to. The opening prompt comes first, because the
    tool-list options take every word that follows them."""
    command = _base_command() + [
        prompt,
        "--restricted",
        "--tools", tools,
        "--settings", settings,
        "--append-system-prompt", system_prompt,
    ]
    command += ["--resume", session_id] if resume else ["--session-id", session_id]
    if allow:
        command += ["--allowedTools", ",".join(allow)]
    if deny:
        command += ["--disallowedTools", ",".join(deny)]
    if model:
        command += ["--model", model]
    return command


def app_command(allow, deny, settings, system_prompt, session_id, resume, model=None, tools=""):
    """The session behind the app: messages on stdin, events on stdout, no permission prompt."""
    command = _base_command() + [
        "-p",
        "--input-format", "stream-json",
        "--output-format", "stream-json", "--verbose",
        "--include-partial-messages", "--include-hook-events",
        "--permission-prompts", "none",
        "--restricted",
        "--tools", tools,
        "--settings", settings,
        "--append-system-prompt", system_prompt,
    ]
    command += ["--resume", session_id] if resume else ["--session-id", session_id]
    if allow:
        command += ["--allowedTools", ",".join(allow)]
    if deny:
        command += ["--disallowedTools", ",".join(deny)]
    if model:
        command += ["--model", model]
    return command


def user_message(text) -> str:
    """One message to the app's session, as a line of its stream-json input."""
    return json.dumps({"type": "user", "message": {"role": "user", "content": text}}) + "\n"


def app_events(line) -> list:
    """What one line of the app session's stdout means: text as it is written, the message an
    Alfred hook printed (`{"systemMessage": ...}` on its stdout), a tool call starting, and the
    turn's end with whether it succeeded and its final text."""
    try:
        event = json.loads(line)
    except ValueError:
        return []
    if not isinstance(event, dict):
        return []
    kind = event.get("type")
    if kind == "stream_event":
        inner = event.get("event") or {}
        delta = inner.get("delta") or {}
        if inner.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
            return [("text", str(delta.get("text") or ""))]
        block = inner.get("content_block") or {}
        if inner.get("type") == "content_block_start" and block.get("type") == "tool_use":
            return [("tool", str(block.get("name") or ""))]
        if inner.get("type") == "message_start":
            return [("text", "\n\n")]  # a new message of the same turn starts a new paragraph
        return []
    if kind == "system" and event.get("subtype") == "hook_response":
        try:
            said = json.loads(event.get("stdout") or "")
        except ValueError:
            return []
        message = said.get("systemMessage") if isinstance(said, dict) else None
        return [("said", str(message))] if message else []
    if kind == "result":
        ok = event.get("subtype") == "success" and not event.get("is_error")
        return [("turn_end", (ok, str(event.get("result") or "")))]
    return []


def build_command(prompt, allow, deny, guard_rules, schema=None, model=None, tools=READ_TOOL):
    command = _base_command() + [
        "-p", prompt,
        "--output-format", "stream-json", "--verbose",
        "--no-session-persistence",
        "--permission-prompts", "none",
        "--tools", tools,
        "--settings", guard_settings(guard_rules),
    ]
    if allow:
        command += ["--allowedTools", ",".join(allow)]
    if deny:
        command += ["--disallowedTools", ",".join(deny)]
    if schema is not None:
        command += ["--json-schema", json.dumps(schema, separators=(",", ":"))]
    if model:
        command += ["--model", model]
    return command


def run(run_dir, prompt, allow, deny, guard_rules, schema=None, model=None, timeout=1200,
        tools=READ_TOOL, cancel=None) -> Outcome:
    """Run one unattended session. cancel is an optional threading.Event that stops it early."""
    run_dir = Path(run_dir)
    command = build_command(prompt, allow, deny, guard_rules, schema, model, tools)
    stream_path = run_dir / "stream.jsonl"
    with open(stream_path, "w", encoding="utf-8") as out, \
            open(run_dir / "stderr.txt", "w", encoding="utf-8") as err:
        try:
            process = subprocess.Popen(
                command, cwd=str(run_dir), stdout=out, stderr=err, stdin=subprocess.DEVNULL,
                start_new_session=True)
        except OSError as exc:
            return Outcome(ok=False, error="could not start claude: %s" % exc)
        try:
            stopped = _wait(process, timeout, cancel)
        except BaseException:
            caught = _kill_group(process)
            if isinstance(caught, Hangup):
                raise caught
            raise
        if stopped:
            caught = _kill_group(process)
            if caught is not None:
                raise caught
            outcome = parse_stream(stream_path)
            outcome.ok = False
            outcome.error = stopped
            return outcome
    outcome = parse_stream(stream_path)
    if process.returncode != 0 and not outcome.error:
        outcome.ok = False
        tail = (run_dir / "stderr.txt").read_text(encoding="utf-8", errors="replace").strip()
        outcome.error = "claude exited with %d: %s" % (process.returncode, tail[-300:])
    return outcome


def _wait(process, timeout, cancel):
    """Wait for the session; return why it must be stopped, or None when it finished."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            process.wait(timeout=1.0)
            return None
        except subprocess.TimeoutExpired:
            pass
        if cancel is not None and cancel.is_set():
            return "stopped"
        if time.monotonic() >= deadline:
            return "timed out after %d minutes" % max(1, timeout // 60)


def _kill_group(process):
    """Stop and reap the session; return a Hangup or the first interrupt caught meanwhile."""
    caught = None
    sig = signal.SIGTERM
    while True:
        try:
            os.killpg(process.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            process.wait(timeout=10)
            return caught
        except subprocess.TimeoutExpired:
            pass
        except KeyboardInterrupt as exc:
            if caught is None or (isinstance(exc, Hangup) and not isinstance(caught, Hangup)):
                caught = exc
        sig = signal.SIGKILL


def parse_stream(path) -> Outcome:
    outcome = Outcome(ok=False, error="no result from claude")
    calls = {}
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return outcome
    for line in lines:
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        kind = event.get("type")
        if kind == "system" and event.get("subtype") == "init":
            outcome.init_tools = list(event.get("tools") or [])
            outcome.servers = list(event.get("mcp_servers") or [])
        elif kind == "assistant":
            for block in (event.get("message") or {}).get("content") or []:
                if block.get("type") == "tool_use":
                    call = ToolCall(name=block.get("name", ""), input=block.get("input") or {})
                    calls[block.get("id")] = call
                    outcome.tool_calls.append(call)
        elif kind == "user":
            content = (event.get("message") or {}).get("content")
            for block in content if isinstance(content, list) else []:
                if block.get("type") == "tool_result" and block.get("tool_use_id") in calls:
                    call = calls[block["tool_use_id"]]
                    call.ok = not block.get("is_error")
                    raw = block.get("content")
                    call.result = raw if isinstance(raw, str) else json.dumps(raw)
        elif kind == "result":
            outcome.text = event.get("result") or ""
            outcome.structured = event.get("structured_output")
            outcome.denials = [d.get("tool_name") for d in event.get("permission_denials") or []]
            outcome.cost_usd = float(event.get("total_cost_usd") or 0.0)
            if event.get("is_error") or event.get("subtype") != "success":
                outcome.ok = False
                outcome.error = "claude reported %s: %s" % (
                    event.get("subtype"), (outcome.text or "")[:300])
            else:
                outcome.ok = True
                outcome.error = ""
    return outcome


def list_tools(run_dir, timeout=180) -> Outcome:
    """Start a session that calls nothing and read the tools it was given."""
    run_dir = Path(run_dir)
    rules = run_dir / "guard-rules.json"
    rules.write_text(json.dumps({"allow": {}}), encoding="utf-8")
    return run(run_dir, LIST_PROMPT, allow=[], deny=[], guard_rules=rules, timeout=timeout, tools="")
