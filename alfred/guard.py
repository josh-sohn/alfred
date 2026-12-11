"""Tool-call guard, run by the agent harness before every tool call.

Usage: python3 -I guard.py RULES.json < hook-event.json

The harness passes the pending call as JSON on stdin ({"tool_name": ..., "tool_input": {...}}).
Exit 0 lets the call proceed; exit 2 blocks it and the message on stderr goes back to the model.
Any tool without a rule is blocked, so a session can only call what Alfred listed for it.

This file is deliberately standalone (standard library only, no package imports) because the
harness runs it with `python3 -I`, which ignores the environment and the current directory.
"""

import json
import os
import re
import sys

BLOCK = 2
# What may follow a command_prefix: words, spaces and a few marks, so the shell sees one command
# with plain arguments (no ; | & $ ` ( ) < > \ " or new line can start another).
PLAIN_ARGUMENTS = re.compile(r"[\w .,:#@=+/'-]*")


def _block(reason):
    sys.stderr.write("alfred guard: " + reason + "\n")
    return BLOCK


def _log(rules, entry):
    path = rules.get("log_file")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, sort_keys=True) + "\n")
    except OSError:
        pass


def _count_and_check(rules, tool, limit):
    path = rules.get("counter_file")
    if not path:
        return _block("max_calls rule needs counter_file")
    counts = {}
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as handle:
                counts = json.load(handle)
        except (OSError, ValueError):
            return _block("cannot read call counter")
    used = int(counts.get(tool, 0))
    if used >= limit:
        return _block("%s may be called at most %d time(s) in this session" % (tool, limit))
    counts[tool] = used + 1
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(counts, handle)
    os.replace(tmp, path)
    return 0


def _same(actual, expected):
    if expected is None:
        return actual in (None, "", [], {})
    return actual == expected


def check(rules, event):
    tool = event.get("tool_name") or ""
    args = event.get("tool_input") or {}
    allowed = rules.get("allow") or {}
    if tool not in allowed:
        return _block("%s is not allowed in this session" % tool)
    rule = allowed[tool] or {}

    prefix = rule.get("path_prefix")
    if prefix is not None:
        raw = args.get("file_path") or args.get("path") or ""
        real = os.path.realpath(raw) if raw else ""
        base = os.path.realpath(prefix)
        if not real or not (real == base or real.startswith(base + os.sep)):
            return _block("%s may only use files inside %s" % (tool, base))

    command_prefix = rule.get("command_prefix")
    if command_prefix is not None:
        command = args.get("command") or ""
        if not command.startswith(command_prefix) or \
                not PLAIN_ARGUMENTS.fullmatch(command[len(command_prefix):]):
            return _block("%s may only run %s with plain arguments" % (tool, command_prefix.strip()))

    only = rule.get("allowed_keys")
    if only is not None:
        for key, value in args.items():
            if key not in only and value not in (None, "", [], {}, False):
                return _block("%s: argument %r is not allowed" % (tool, key))

    for key, expected in (rule.get("equals") or {}).items():
        if not _same(args.get(key), expected):
            return _block("%s: %r differs from what was approved" % (tool, key))

    for key in rule.get("nonempty") or []:
        if not args.get(key):
            return _block("%s: %r is required" % (tool, key))

    limit = rule.get("max_calls")
    if limit is not None:
        return _count_and_check(rules, tool, int(limit))
    return 0


def main(argv):
    """Exit 2 on anything unexpected: the harness lets a call through on any other failure."""
    if len(argv) != 2:
        return _block("usage: guard.py RULES.json")
    try:
        with open(argv[1], encoding="utf-8") as handle:
            rules = json.load(handle)
        event = json.load(sys.stdin)
        code = check(rules, event)
    except Exception as exc:
        return _block("cannot check this call, so it is refused: %s" % exc)
    _log(rules, {"tool": event.get("tool_name"), "allowed": code == 0})
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv))
