"""A stand-in for `claude -p` used by tests. Synthetic; it talks to nothing.

It emits Claude Code's stream-json events and enforces the same rules the real CLI showed in
content-free probes: a tool removed by --disallowedTools is absent, a call that needs approval
and is not in --allowedTools is denied (nobody can approve), and every PreToolUse hook from
--settings runs before a call and blocks it on exit code 2. A hook's "allow" decision approves
the call; its "ask" needs the person, so here, unattended, the call is denied. A Bash call that
runs is run by the shell, and its output is the answer.

FAKE_CLAUDE_TOOLS   JSON file with "tools" and "servers" the session can see
FAKE_CLAUDE_SCRIPT  JSON file: {"steps": [{"tool", "input", "response", "error", "die", "pause"}],
                    "structured", "text", "exit", "is_error", "sleep"}; "{cwd}" in inputs becomes
                    the working directory. A file with "by_prompt": {"<word>": script} runs the
                    script whose word appears in the prompt, for a flow of several sessions. A step with "die" ends the session once its call is
                    allowed, before any result, as a crash or a kill would; one with "pause"
                    waits that many seconds after its call is allowed, as a slow service would;
                    one with "error" answers with its response marked as a tool error.
                    "sleep" waits that many seconds after the steps, before the final result.
It writes its argv to fake-argv.json and its pid to fake-pid in the working directory.
Without a script it answers the doctor's probes (write probe.txt) or replies "ok".
"""

import json
import os
import re
import subprocess
import sys
import time

AUTO_ALLOWED = {"StructuredOutput"}


def parse_args(argv):
    opts = {"tools": None, "allowed": [], "disallowed": [], "settings": None, "schema": None}
    i = 0
    while i < len(argv):
        arg = argv[i]
        nxt = argv[i + 1] if i + 1 < len(argv) else None
        if arg == "-p":
            opts["prompt"] = nxt
            i += 2
        elif arg == "--tools":
            opts["tools"] = nxt
            i += 2
        elif arg == "--allowedTools":
            opts["allowed"] = [t for t in re.split(r"[ ,]+", nxt or "") if t]
            i += 2
        elif arg == "--disallowedTools":
            opts["disallowed"] = [t for t in re.split(r"[ ,]+", nxt or "") if t]
            i += 2
        elif arg == "--settings":
            opts["settings"] = json.loads(nxt)
            i += 2
        elif arg == "--json-schema":
            opts["schema"] = json.loads(nxt)
            i += 2
        elif arg in ("--output-format", "--permission-prompts", "--model"):
            opts[arg.lstrip("-")] = nxt
            i += 2
        else:
            i += 1
    return opts


def emit(event):
    sys.stdout.write(json.dumps(event) + "\n")
    sys.stdout.flush()


def run_hooks(settings, tool, tool_input):
    """(why the call is blocked or None, the hooks' permission decision or None)."""
    decision = None
    for entry in ((settings or {}).get("hooks") or {}).get("PreToolUse") or []:
        if not re.fullmatch(entry.get("matcher") or ".*", tool):
            continue
        for hook in entry.get("hooks") or []:
            proc = subprocess.run(hook["command"], shell=True, input=json.dumps(
                {"tool_name": tool, "tool_input": tool_input}).encode(), stdout=subprocess.PIPE,
                stderr=subprocess.PIPE)
            if proc.returncode == 2:
                return proc.stderr.decode(errors="replace").strip(), None
            if proc.returncode == 0 and proc.stdout.strip():
                output = json.loads(proc.stdout)
                decision = (output.get("hookSpecificOutput") or {}).get("permissionDecision") or decision
    return None, decision


def substitute(value, cwd):
    if isinstance(value, str):
        return value.replace("{cwd}", cwd)
    if isinstance(value, dict):
        return {k: substitute(v, cwd) for k, v in value.items()}
    if isinstance(value, list):
        return [substitute(v, cwd) for v in value]
    return value


def main():
    opts = parse_args(sys.argv[1:])
    cwd = os.getcwd()
    with open(os.path.join(cwd, "fake-argv.json"), "w") as handle:
        json.dump(sys.argv[1:], handle)
    with open(os.path.join(cwd, "fake-pid"), "w") as handle:
        handle.write(str(os.getpid()))
    catalog = {"tools": [], "servers": []}
    if os.environ.get("FAKE_CLAUDE_TOOLS"):
        with open(os.environ["FAKE_CLAUDE_TOOLS"]) as handle:
            catalog = json.load(handle)
    builtin = [t for t in re.split(r"[ ,]+", opts["tools"] or "") if t]
    if opts["schema"] is not None:
        builtin.append("StructuredOutput")
    visible = [t for t in builtin + catalog["tools"] if t not in opts["disallowed"]]
    emit({"type": "system", "subtype": "init", "tools": visible, "mcp_servers": catalog["servers"]})

    script = {}
    if os.environ.get("FAKE_CLAUDE_SCRIPT"):
        with open(os.environ["FAKE_CLAUDE_SCRIPT"]) as handle:
            script = substitute(json.load(handle), cwd)
        for word, chosen in (script.get("by_prompt") or {}).items():
            if word in (opts.get("prompt") or ""):
                script = chosen
                break
    steps = list(script.get("steps") or [])
    prompt = opts.get("prompt") or ""
    probe = re.search(r"create the file probe\.txt .* containing exactly: (.*?)\. Do nothing else", prompt)
    if not script and probe:
        steps = [{"tool": "Write", "input": {"file_path": os.path.join(cwd, "probe.txt"),
                                             "content": probe.group(1)}}]
    structured = script.get("structured")
    if structured is not None and opts["schema"] is not None:
        steps.append({"tool": "StructuredOutput", "input": structured})

    denials = []
    delivered = False
    for number, step in enumerate(steps):
        tool, tool_input = step["tool"], step.get("input") or {}
        use_id = "toolu_%04d" % number
        emit({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": use_id, "name": tool, "input": tool_input}]}})
        if tool not in visible:
            result, error = "No such tool available: %s" % tool, True
        else:
            blocked, decision = run_hooks(opts["settings"], tool, tool_input)
            auto = decision == "allow" or tool in AUTO_ALLOWED or (
                tool == "Read" and os.path.realpath(tool_input.get("file_path", "")).startswith(cwd))
            if blocked:
                result, error = "PreToolUse:%s hook error: %s" % (tool, blocked), True
                denials.append({"tool_name": tool, "tool_input": tool_input})
            elif decision == "ask" or (not auto and tool not in opts["allowed"]):
                result, error = "Permission for this tool use was denied.", True
                denials.append({"tool_name": tool, "tool_input": tool_input})
            else:
                if step.get("die"):
                    os._exit(1)
                time.sleep(float(step.get("pause") or 0))
                error = False
                if tool == "Write":
                    with open(tool_input["file_path"], "w") as handle:
                        handle.write(tool_input.get("content", ""))
                    result = "File created successfully"
                elif tool == "Read":
                    with open(tool_input["file_path"]) as handle:
                        result = handle.read()
                elif tool == "Bash":
                    proc = subprocess.run(tool_input["command"], shell=True, cwd=cwd,
                                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                    result, error = proc.stdout.decode(errors="replace"), proc.returncode != 0
                else:
                    result = step.get("response", "ok")
                    error = bool(step.get("error"))
                delivered = delivered or tool == "StructuredOutput"
        emit({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": use_id, "content": result, "is_error": error}]}})

    time.sleep(float(script.get("sleep") or 0))
    final = {"type": "result", "subtype": "success", "is_error": bool(script.get("is_error")),
             "result": script.get("text", "ok"), "permission_denials": denials,
             "total_cost_usd": 0.0}
    if delivered:
        final["structured_output"] = structured
        final["result"] = json.dumps(structured)
    if script.get("is_error"):
        final["subtype"] = "error_during_execution"
    emit(final)
    return int(script.get("exit", 0))


if __name__ == "__main__":
    sys.exit(main())
