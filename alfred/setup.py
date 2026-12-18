"""Alfred's setup: which sources it watches and how often the watcher looks at each, the
working days and hours, and each source's lists of what to read in full and what to ignore. It
lives in config.ini and preferences.md in the private config folder; every source Alfred can
look things up in and does not watch is looked up in, with nothing to set.

The session walks the person through it on first use and changes it later when they ask, but
the session never writes either file. `alfred setup` does, one change per command. In the app,
the session can only propose changes, in out/setup.json; the app shows each as the exact
command and runs it in its own process only when the person answers y. In the chat, the session
can run the command only through the agent CLI's permission prompt, which shows the person the
exact command for them to approve: the guard puts every run to that prompt, whatever the CLI's
permission mode. The guard lets the session run nothing else.
"""

from __future__ import annotations

import argparse
import json
import re
import shlex

from alfred import config as config_mod
from alfred import harness as harness_mod
from alfred import sources as sources_mod
from alfred.paths import REPO_DIR
from alfred.state import read_json, write_private

NAME_LIMIT = 60
PROPOSALS_SCHEMA = "alfred.setup.v1"
MAX_PROPOSALS = 20
# What a proposed change's words may hold: the setup command's plain arguments (see guard.py).
PLAIN_WORD = re.compile(r"[\w .,:#@=+/'-]+")
# Each list's heading in preferences.md, after the source's title: "Slack: read in full".
LIST_HEADINGS = {"read": "read in full", "ignore": "ignore"}
HEADING = re.compile(r"^\s*##\s+(.*?)\s*$")
SECTION = re.compile(r"^\s*\[([^\]]+)\]\s*$")


def command_prefix() -> str:
    """How the session starts every setup command, the one command the guard puts to the person."""
    return "%s setup " % shlex.quote(str(REPO_DIR / "bin" / "alfred"))


def connected(cfg, tools, adapter) -> dict:
    """Every source whose tools the agent CLI shows, whatever its mode."""
    found = {}
    for name, source in sources_mod.load_all().items():
        pins = cfg.sources[name].tools if name in cfg.sources else {}
        resolved, _ = sources_mod.resolve(source, tools, adapter, pins)
        if resolved:
            found[name] = resolved
    return found


def _letters(text) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


def status(paths, cfg) -> dict:
    """The setup as it stands, from config.ini and the cached tool list, with what is missing."""
    adapter = harness_mod.get(cfg.harness)
    cache = read_json(paths.tools_cache, None) or {}
    found = connected(cfg, cache.get("tools") or [], adapter)
    known = sources_mod.load_all()
    missing = [] if cfg.setup_done else ["the setup has not been gone through yet"]
    if not cfg.name:
        missing.append("how Alfred should address the person (their name)")
    rows = []
    for name, source in sorted(known.items()):
        if name in found and name not in cfg.listed:
            missing.append("%s is connected but not in the setup" % source.title)
        chosen = cfg.sources.get(name)
        rows.append({"name": name, "title": source.title,
                     "connected": name in found or bool(chosen and chosen.command),
                     "in_setup": name in cfg.listed, "mode": chosen.mode if chosen else config_mod.OFF,
                     "modes": modes(source, chosen), "default_mode": source.default_mode,
                     "through_command": bool(chosen and chosen.command), "can_look_up": source.can_look_up,
                     "lists": lists(paths, source), "older_lists": older_lists(paths, source),
                     "interval_minutes": (chosen.interval_minutes if chosen else None) or source.interval_minutes})
    hints = [_letters(server.get("match")) for source in known.values() for server in source.servers]
    others = sorted(server.get("name") or "" for server in cache.get("servers") or []
                    if server.get("status") == "connected"
                    and not any(hint and hint in _letters(server.get("name")) for hint in hints))
    return {"complete": not missing, "missing": missing, "sources": rows,
            "connected_without_source": others, "days": config_mod.format_days(cfg.days),
            "hours": config_mod.format_hours(cfg.hours), "name": cfg.name,
            "command": command_prefix().strip()}


def modes(source, chosen=None) -> list:
    """The modes this source can be in: not watched while config.ini has it read through a
    command."""
    return [mode for mode in config_mod.MODES
            if mode != config_mod.WATCHED or not (chosen and chosen.command)]


def list_heading(source, kind) -> str:
    """Where one of a source's lists lives in preferences.md."""
    return "%s: %s" % (source.title, LIST_HEADINGS[kind])


def _preferences(paths) -> str:
    return paths.preferences_file.read_text(encoding="utf-8") if paths.preferences_file.exists() else ""


def lists(paths, source) -> dict:
    """A source's lists as preferences.md holds them: kind -> its entries, in the order written."""
    text = _preferences(paths)
    return {kind: entries(text, list_heading(source, kind)) for kind in source.lists}


def older_lists(paths, source) -> dict:
    """The entries of a source's lists that preferences.md still holds under the heading an
    earlier version of Alfred kept them under, which its source.md still honours: kind -> them."""
    text = _preferences(paths)
    return {kind: entries(text, heading) for kind, heading in source.older_lists.items()}


def entry_name(entry) -> str:
    """What an entry is about, without the note after its colon: "#launch" of "#launch: reviews"."""
    return entry.split(":", 1)[0].strip()


# Editing the two files, keeping everything else in them as the person wrote it.

def set_option(text, section, key, value) -> str:
    """config.ini text with `key = value` in [section]: replaced where the key is, else added
    after the section's last setting, with the section added at the end if it is missing."""
    lines = text.splitlines()
    line = "%s = %s" % (key, value)
    start = next((i for i, row in enumerate(lines)
                  if SECTION.match(row) and SECTION.match(row).group(1).strip() == section), None)
    if start is None:
        return "\n".join(lines + ([""] if lines and lines[-1].strip() else []) + ["[%s]" % section, line]) + "\n"
    end = next((i for i in range(start + 1, len(lines)) if SECTION.match(lines[i])), len(lines))
    option = re.compile(r"^%s\s*[=:]" % re.escape(key))
    last = start
    for i in range(start + 1, end):
        if option.match(lines[i]):
            lines[i] = line
            return "\n".join(lines) + "\n"
        if lines[i].strip() and not lines[i].lstrip().startswith(("#", ";")):
            last = i
    lines.insert(last + 1, line)
    return "\n".join(lines) + "\n"


def remove_option(text, section, key) -> str:
    """config.ini text without `key = ...` in [section]."""
    lines = text.splitlines()
    start = next((i for i, row in enumerate(lines)
                  if SECTION.match(row) and SECTION.match(row).group(1).strip() == section), None)
    if start is None:
        return text
    end = next((i for i in range(start + 1, len(lines)) if SECTION.match(lines[i])), len(lines))
    option = re.compile(r"^%s\s*[=:]" % re.escape(key))
    return "\n".join(row for i, row in enumerate(lines)
                     if not (start < i < end and option.match(row))) + "\n"


def _section_bounds(lines, heading):
    start = next((i for i, row in enumerate(lines)
                  if HEADING.match(row) and HEADING.match(row).group(1).lower() == heading.lower()), None)
    if start is None:
        return None, None
    end = next((i for i in range(start + 1, len(lines)) if HEADING.match(lines[i])), len(lines))
    return start, end


def _names(entry, bullet) -> bool:
    """Is this bullet about this entry? "#launch" names "- #launch: customer reviews"."""
    entry = entry.strip().lower().lstrip("#")
    text = bullet.strip()[1:].strip().lower().lstrip("#")
    return bool(entry) and (text == entry or text.startswith(entry + ":") or text.startswith(entry + " "))


def add_entry(text, heading, entry):
    """preferences.md text with `- entry` under `## heading`; (text, whether it changed)."""
    lines = text.splitlines()
    start, end = _section_bounds(lines, heading)
    if start is None:
        lines += ([""] if lines and lines[-1].strip() else []) + ["## %s" % heading, "", "- %s" % entry]
        return "\n".join(lines) + "\n", True
    bullets = [i for i in range(start + 1, end) if lines[i].lstrip().startswith("-")]
    if any(_names(entry, lines[i]) for i in bullets):
        return text, False
    placeholders = [i for i in bullets if lines[i].strip() == "-"]
    if placeholders:
        lines[placeholders[0]] = "- %s" % entry
    else:
        at = bullets[-1] + 1 if bullets else max(i for i in range(start, end) if lines[i].strip()) + 1
        lines[at:at] = ["- %s" % entry] if bullets else ["", "- %s" % entry]
    return "\n".join(lines) + "\n", True


def entries(text, heading) -> list:
    """The bullets under `## heading` in preferences.md text, without the empty ones."""
    lines = text.splitlines()
    start, end = _section_bounds(lines, heading)
    if start is None:
        return []
    return [lines[i].strip()[1:].strip() for i in range(start + 1, end)
            if lines[i].lstrip().startswith("-") and lines[i].strip()[1:].strip()]


def remove_entry(text, heading, entry):
    """preferences.md text without the bullets under `## heading` about entry."""
    lines = text.splitlines()
    start, end = _section_bounds(lines, heading)
    if start is None:
        return text, False
    drop = {i for i in range(start + 1, end) if lines[i].lstrip().startswith("-") and _names(entry, lines[i])}
    if not drop:
        return text, False
    return "\n".join(row for i, row in enumerate(lines) if i not in drop) + "\n", True


# The command.

def _current(path, template) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else \
        (REPO_DIR / "templates" / template).read_text(encoding="utf-8")


def _write_config(paths, section, values, out, drop=()) -> int:
    text = _current(paths.config_file, "config.ini")
    for key in drop:
        text = remove_option(text, section, key)
    for key, value in values:
        text = set_option(text, section, key, value)
    try:
        config_mod.loads(text)
    except config_mod.ConfigError as exc:
        out("Not changed: %s." % exc)
        return 1
    write_private(paths.config_file, text)
    out("config.ini [%s]: %s" % (section, ", ".join("%s = %s" % pair for pair in values)))
    return 0


def _write_preferences(paths, headings, entry, remove, out) -> int:
    """Add entry under the first of headings, or remove it from under each of them."""
    entry = " ".join(entry.split())
    if not entry:
        out("Not changed: say what to add.")
        return 1
    text = _current(paths.preferences_file, "preferences.md")
    changed = []
    for heading in headings if remove else headings[:1]:
        text, did = (remove_entry if remove else add_entry)(text, heading, entry)
        if did:
            changed.append(heading)
    if not changed:
        out("Not changed: preferences.md already %s %s under %s." % (
            "has no" if remove else "has", entry, " or ".join(headings if remove else headings[:1])))
        return 0
    write_private(paths.preferences_file, text)
    out("preferences.md, %s: %s %s" % (" and ".join(changed), "removed" if remove else "added", entry))
    return 0


def run(paths, args, out=print) -> int:
    """One `alfred setup` command: print the setup, or make one change and say exactly what."""
    from alfred import session

    paths.ensure()
    if args.action == "show":
        out(json.dumps(status(paths, config_mod.load(paths.config_file)), indent=2))
        return 0
    known = sources_mod.load_all()
    if args.action in ("source", "ignore", "read") and args.name not in known:
        out("Not changed: Alfred has no source called %s. It has: %s." % (args.name, ", ".join(sorted(known))))
        return 1
    if args.action == "source":
        values = [(key, value) for key, value in (("mode", args.mode), ("interval_minutes", args.interval))
                  if value is not None]
        if not values:
            out("Not changed: say --mode %s, or --interval MINUTES." % " or ".join(config_mod.MODES))
            return 1
        # mode replaces an earlier version's enabled, which would only confuse a reader
        code = _write_config(paths, "source.%s" % args.name, values, out,
                             drop=("enabled",) if args.mode else ())
    elif args.action == "hours":
        values = [(key, value) for key, value in (("days", args.days), ("hours", args.hours)) if value]
        if not values:
            out("Not changed: say --days or --hours.")
            return 1
        code = _write_config(paths, "schedule", values, out)
    elif args.action == "done":
        code = _write_config(paths, "setup", [("done", "yes")], out)
    elif args.action == "name":
        name = " ".join(args.name.split())
        if not name or len(name) > NAME_LIMIT:
            out("Not changed: say the name, at most %d characters." % NAME_LIMIT)
            return 1
        code = _write_config(paths, "setup", [("name", name)], out)
    else:
        source = known[args.name]
        if args.action not in source.lists:
            out("Not changed: %s keeps no list of what to %s." % (
                source.title, LIST_HEADINGS[args.action]))
            return 1
        headings = [list_heading(source, args.action)] + (
            [source.older_lists[args.action]] if args.action in source.older_lists else [])
        code = _write_preferences(paths, headings, args.entry, args.remove, out)
    if code == 0:
        session.reconfigure(paths)
    return code


# Changes the session proposes in the app, which run only on the person's keypress.

class _Refused(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    """Parses a proposed change; refuses instead of printing and exiting."""

    def error(self, message):
        raise _Refused(message)

    def exit(self, status=0, message=None):
        raise _Refused(message or "help or a version is not a change")

    def _print_message(self, message, file=None):
        pass


class Proposal:
    """One setup change the session proposed: its words, the command as the person sees it, and
    the parsed arguments that run it."""

    def __init__(self, words, args):
        self.words = list(words)
        self.args = args
        self.command = "alfred setup " + " ".join(shlex.quote(word) for word in self.words)


def proposal(words) -> Proposal:
    """A proposed change as `alfred setup` would take it, or ValueError saying why not. Only a
    change: never `show`, and only plain words."""
    if not isinstance(words, list) or not words or not all(isinstance(w, str) for w in words):
        raise ValueError("a change is a list of words")
    if not all(PLAIN_WORD.fullmatch(word) for word in words):
        raise ValueError("a word holds a character a setup command does not take")
    parser = _Parser(prog="alfred", add_help=False)
    add_parser(parser.add_subparsers(dest="command"), None)
    try:
        args = parser.parse_args(["setup"] + list(words))
    except _Refused as exc:
        raise ValueError(str(exc))
    if args.action == "show":
        raise ValueError("show changes nothing")
    return Proposal(words, args)


def read_proposals(path):
    """The changes out/setup.json proposes, and what was wrong with the rest; the file is
    removed, so each proposal is shown once."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [], []
    except ValueError:
        path.unlink()
        return [], ["out/setup.json is not JSON"]
    path.unlink()
    if not isinstance(doc, dict) or doc.get("schema") != PROPOSALS_SCHEMA or \
            not isinstance(doc.get("changes"), list):
        return [], ["out/setup.json is not %s" % PROPOSALS_SCHEMA]
    found, problems = [], []
    for words in doc["changes"][:MAX_PROPOSALS]:
        try:
            found.append(proposal(words))
        except ValueError as exc:
            problems.append("%s: %s" % (" ".join(map(str, words)) if isinstance(words, list) else words, exc))
    if len(doc["changes"]) > MAX_PROPOSALS:
        problems.append("only the first %d changes were shown" % MAX_PROPOSALS)
    return found, problems


def add_parser(sub, func) -> None:
    """The `alfred setup` command and its actions."""
    text = ("show or change the setup: which sources are watched, intervals, hours, each source's "
            "lists of what to read in full or ignore, and how Alfred addresses you")
    p = sub.add_parser("setup", help=text, description=text)
    p.set_defaults(func=func)
    actions = p.add_subparsers(dest="action", metavar="action")
    actions.required = True
    actions.add_parser("show", help="print the setup and what is missing, as JSON")
    p = actions.add_parser("source", help="watch a source or turn watching it off, or change how "
                                          "often it is watched")
    p.add_argument("name")
    p.add_argument("--mode", choices=config_mod.MODES,
                   help="watched: read for what needs you; off: not watched (a source Alfred can "
                        "look things up in is still looked up in when an item needs it)")
    p.add_argument("--interval", type=int, metavar="MINUTES")
    p = actions.add_parser("hours", help="the days and hours the watcher looks")
    p.add_argument("--days", help="for example mon,tue,wed,thu,fri")
    p.add_argument("--hours", help="for example 08:00-18:00")
    for action, about in (("ignore", "something in a source that never needs you: a Slack channel "
                                     "('#name'), a sender or kind of mail, a team or project"),
                          ("read", "something in a source to read in full though you are not in it, "
                                   "such as a Slack channel ('#name')")):
        p = actions.add_parser(action, help=about)
        p.add_argument("name", help="the source, such as slack")
        p.add_argument("entry", help="what it is, with a note after a colon if you like")
        p.add_argument("--remove", action="store_true")
    actions.add_parser("done", help="record that the setup was gone through")
    p = actions.add_parser("name", help="how Alfred addresses you, as in its checklist")
    p.add_argument("name")
