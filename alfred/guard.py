"""Tool-call guard, run by the agent harness before every tool call.

Usage: python3 -I guard.py RULES.json < hook-event.json

The harness passes the pending call as JSON on stdin ({"tool_name": ..., "tool_input": {...}}).
Exit 2 blocks it and the message on stderr goes back to the model. Exit 0 lets it proceed: through
the harness's own permission rules, or, for a command its rule gives a decision, with that
decision printed on stdout ("ask": the person approves this one call in the CLI's permission
prompt, whatever its permission mode; "allow": it runs without a prompt, and none of its
arguments may be an option). A rule gives a decision for its tool with "decision", or for each
command with "commands" (plain arguments) and "text_commands" (plain arguments and one quoted
--text). Any tool without a rule is blocked, so
a session can only call what Alfred listed for it.

This file is deliberately standalone (standard library only, no package imports) because the
harness runs it with `python3 -I`, which ignores the environment and the current directory.
"""

import json
import os
import re
import shlex
import sys

BLOCK = 2
# What a command's rule may decide, and the reason the person sees in the prompt.
DECISIONS = {"ask": "Alfred asks you to approve this command yourself.",
             "allow": "A read-only lookup command Alfred lets run."}
# What may follow one of a rule's commands: words, spaces and a few marks, so the shell sees one
# command with plain arguments (no ; | & $ ` ( ) < > \ " or new line can start another).
PLAIN_ARGUMENTS = re.compile(r"[\w .,:#@=+/'-]*")
# What may follow one of a rule's text commands: plain words, then --text and one single-quoted
# text, any characters but a quote, each quote in it written '\''. Outside the quotes the shell
# sees only plain words and \', so the text is passed exactly as written, as one argument.
TEXT_ARGUMENTS = re.compile(r"(?: [\w.:#@=+/-]+)* --text '(?:[^']|'\\'')*'")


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


def _has_option(arguments):
    """Does any argument, as the shell splits it, start with "-" (or not split at all)? A command
    that runs without a prompt takes none, so nothing the model reads can change what it does."""
    try:
        return any(word.startswith("-") for word in shlex.split(arguments))
    except ValueError:
        return True


def _decision(commands, text_commands, command):
    """The decision for a command that is one of commands with plain arguments, or one of
    text_commands with plain arguments and a quoted text, else None. Where two of them match,
    "ask" wins, so a rule can never turn a prompt into none."""
    found = set()
    for prefixes, grammar in ((commands, PLAIN_ARGUMENTS), (text_commands, TEXT_ARGUMENTS)):
        for prefix, decision in prefixes.items():
            rest = command[len(prefix):]
            if command.startswith(prefix) and (not rest or rest.startswith(" ")) and \
                    grammar.fullmatch(rest) and (decision != "allow" or not _has_option(rest)):
                found.add(decision)
    if not found or not found <= set(DECISIONS):
        return None
    return "ask" if "ask" in found else "allow"


def _decide(decision, reason):
    """Exit 0 with the decision as the PreToolUse output Claude Code reads."""
    sys.stdout.write(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": decision,
        "permissionDecisionReason": reason}}) + "\n")
    return 0


def _same(actual, expected):
    if expected is None:
        return actual in (None, "", [], {})
    return actual == expected


def check(rules, event):
    """(exit code, decision): exit 2 blocks the call; a decision is "ask", "allow" or None, which
    leaves the call to the harness's own permission rules."""
    tool = event.get("tool_name") or ""
    args = event.get("tool_input") or {}
    allowed = rules.get("allow") or {}
    if tool not in allowed:
        return _block("%s is not allowed in this session" % tool), None
    rule = allowed[tool] or {}

    prefix = rule.get("path_prefix")
    if prefix is not None:
        raw = args.get("file_path") or args.get("path") or ""
        real = os.path.realpath(raw) if raw else ""
        base = os.path.realpath(prefix)
        if not real or not (real == base or real.startswith(base + os.sep)):
            return _block("%s may only use files inside %s" % (tool, base)), None

    decision = rule.get("decision")
    if decision is not None and decision not in DECISIONS:
        return _block("%s: its rule has no decision Alfred knows" % tool), None
    commands, text_commands = rule.get("commands"), rule.get("text_commands")
    if commands is not None or text_commands is not None:
        decision = _decision(commands or {}, text_commands or {}, args.get("command") or "")
        if decision is None:
            return _block("%s may only run %s, with plain arguments" % (
                tool, " or ".join(sorted(list(commands or {}) + list(text_commands or {}))))), None

    only = rule.get("allowed_keys")
    if only is not None:
        for key, value in args.items():
            if key not in only and value not in (None, "", [], {}, False):
                return _block("%s: argument %r is not allowed" % (tool, key)), None

    for key, expected in (rule.get("equals") or {}).items():
        if not _same(args.get(key), expected):
            return _block("%s: %r differs from what was approved" % (tool, key)), None

    for key in rule.get("nonempty") or []:
        if not args.get(key):
            return _block("%s: %r is required" % (tool, key)), None

    limit = rule.get("max_calls")
    if limit is not None:
        return _count_and_check(rules, tool, int(limit)), decision
    return 0, decision


def main(argv):
    """Exit 2 on anything unexpected: the harness lets a call through on any other failure."""
    if len(argv) != 2:
        return _block("usage: guard.py RULES.json")
    try:
        with open(argv[1], encoding="utf-8") as handle:
            rules = json.load(handle)
        event = json.load(sys.stdin)
        code, decision = check(rules, event)
    except Exception as exc:
        return _block("cannot check this call, so it is refused: %s" % exc)
    _log(rules, {"tool": event.get("tool_name"), "allowed": code == 0})
    if code == 0 and decision:
        return _decide(decision, DECISIONS[decision])
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv))
