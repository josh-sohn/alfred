"""Sources: sources/<name>/source.md (instructions) + source.json (the service's tools by risk),
and lookup.md for a source that can be looked up only.

A source names tools by the bare names the service's own MCP server publishes. The harness
adapter maps each bare name to the name it actually exposes, using the server hint in "match".
Roles: read (a check may call), draft (only the chat session may call, each call with the
person's yes, to leave a draft, never to send), send (only a send session after the person's
yes), send_read (a send session may re-read), redraft_read and redraft_write (only the two
sessions of a fresh draft the person asked for: the first reads, the second makes one write
that Alfred's code chose). The redraft roles are optional: a connection without those tools
still checks and sends, and only a fresh draft is refused. A check never gets a tool from any
role but read. probe names the read tools the watcher's quick "anything new?" look may call;
each must also be a read tool.
"interval_minutes" is how often the watcher looks, unless config.ini says otherwise.
"default_mode" is the mode the setup proposes: watched for communication and work tracking
(chat, mail, issues), off for every other connector, which is there for context.
"always" says what always reaches the person from a watched source, and "ignored_by_default"
what its source.md always skips. "lists" names the lists the person keeps for it in
preferences.md, each with what an entry is: "read" (what to read in full beyond what the
person is in) and "ignore" (what never needs them). "older_lists" names, for each list whose
entries its source.md still honours under a heading an earlier version of Alfred kept them
under, that heading.

A source is watched or off (config.ini's mode). A watched source is read for new activity.
Every source not watched that has lookup.md is looked up in: never read for new activity, a
session or a check may use it only to look up something an item names, as its lookup.md says,
through its lookup tools (read tools named in "lookup"), or through a local read-only command
config.ini names for it instead of its connector.
"""

from __future__ import annotations

import copy
import functools
import json
import shlex
from pathlib import Path

from alfred.paths import REPO_DIR

# How a reply to an item of a source reaches its destination ("drafts_to" in source.json), so a
# new mail or chat service needs only its source files: a draft in the person's mailbox, a
# message sent only after the person's yes, or nothing Alfred writes.
MAILBOX, SENDS, NOWHERE = "mailbox-draft", "ask-then-send", "none"
ROLES = ("read", "draft", "send", "send_read")
LISTS = ("read", "ignore")
OPTIONAL_ROLES = ("redraft_read", "redraft_write")
DEFAULT_INTERVAL_MINUTES = 60


class SourceError(Exception):
    pass


class Source:
    def __init__(self, directory: Path):
        self.dir = directory
        with open(directory / "source.json", encoding="utf-8") as handle:
            spec = json.load(handle)
        self.name = spec["name"]
        self.title = spec.get("title", self.name)
        self.drafts_to = spec.get("drafts_to", NOWHERE)
        self.interval_minutes = int(spec.get("interval_minutes") or DEFAULT_INTERVAL_MINUTES)
        self.default_mode = spec.get("default_mode") or "watched"
        self.servers = spec.get("servers") or []
        self.always = spec.get("always", "")
        self.lists = spec.get("lists") or {}
        self.older_lists = spec.get("older_lists") or {}
        self.ignored_by_default = spec.get("ignored_by_default") or []
        if self.drafts_to not in (MAILBOX, SENDS, NOWHERE):
            raise SourceError("%s: drafts_to must be one of %s" % (directory, ", ".join((MAILBOX, SENDS, NOWHERE))))
        if self.name != directory.name:
            raise SourceError("%s: name %r must match its folder" % (directory, self.name))
        if not self.servers:
            raise SourceError("%s: no servers listed" % directory)
        for server in self.servers:
            for role in ("probe", "lookup"):
                if not set(server.get(role, [])) <= set(server.get("read", [])):
                    raise SourceError("%s: every %s tool must also be a read tool" % (directory, role))
        if any(server.get("lookup") for server in self.servers) and not self.can_look_up:
            raise SourceError("%s: lookup tools are listed but lookup.md is missing" % directory)
        if self.default_mode not in ("watched", "off"):
            raise SourceError("%s: default_mode must be watched or off" % directory)
        if not set(self.lists) <= set(LISTS):
            raise SourceError("%s: lists may only be %s" % (directory, ", ".join(LISTS)))
        if not set(self.older_lists) <= set(self.lists):
            raise SourceError("%s: older_lists may only name its own lists" % directory)

    @property
    def instructions(self) -> Path:
        return self.dir / "source.md"

    @property
    def lookup_instructions(self) -> Path:
        return self.dir / "lookup.md"

    @property
    def can_look_up(self) -> bool:
        """Can Alfred look things up in this source: does it say how?"""
        return self.lookup_instructions.exists()


def load_all(repo_dir=REPO_DIR) -> dict:
    sources = {}
    for spec in sorted(Path(repo_dir, "sources").glob("*/source.json")):
        source = Source(spec.parent)
        sources[source.name] = source
    return sources


@functools.lru_cache(maxsize=1)
def _known(repo_dir=REPO_DIR) -> dict:
    return load_all(repo_dir)


def delivery(name) -> str:
    """How a draft addressed to this source (a draft's `to`) reaches its destination."""
    source = _known().get(name)
    return source.drafts_to if source else NOWHERE


def title(name) -> str:
    """The source's name as the person knows it, such as Gmail."""
    source = _known().get(name)
    return source.title if source else str(name or "")


class Resolved:
    def __init__(self, source, server, names):
        self.source = source
        self.server = server
        self.names = names  # bare -> harness tool name

    def tools(self, role):
        return [self.names[bare] for bare in self.server.get(role, []) if bare in self.names]

    def name(self, bare):
        return self.names.get(bare)

    def guard_rules(self, role):
        """Per-tool argument rules from source.json, keyed by the harness's tool names."""
        rules = {}
        for bare in self.server.get(role, []):
            rule = copy.deepcopy((self.server.get("guard") or {}).get(bare) or {})
            if bare in self.names:
                rules[self.names[bare]] = rule
        return rules

    # A source looked up in, read through its connector.

    def lookup_context(self) -> dict:
        return {"tools": {bare: actual for bare, actual in self.names.items()
                          if bare in self.server.get("lookup", [])}}

    def lookup_rules(self) -> dict:
        return self.guard_rules("lookup")

    def lookup_commands(self) -> dict:
        return {}


class CommandReader:
    """A source looked up in, read through a local read-only command config.ini names, instead
    of its connector. Alfred runs nothing itself and holds no secret for it: the command reads
    its own credentials. A session or a check may run exactly `<command> <subcommand>` with plain
    arguments, none of them an option, for each subcommand config.ini lists, without a prompt,
    since it only reads."""

    def __init__(self, source, words, subcommands):
        self.source = source
        self.command = " ".join(shlex.quote(word) for word in words)
        self.subcommands = list(subcommands)

    def lookup_context(self) -> dict:
        return {"command": self.command, "subcommands": self.subcommands}

    def lookup_rules(self) -> dict:
        return {}

    def lookup_commands(self) -> dict:
        """What the shell tool may run, each with the guard's decision for it."""
        return {"%s %s" % (self.command, sub): "allow" for sub in self.subcommands}


def _find(bare, hint, available, adapter, pins):
    if bare in pins:
        if pins[bare] in available:
            return pins[bare], None
        return None, "%s is pinned to %s, which the harness does not show" % (bare, pins[bare])
    matches = [tool for tool in available if adapter.match_tool(tool, bare, hint)]
    if len(matches) == 1:
        return matches[0], None
    if not matches:
        return None, "%s not found (is the connection set up in your agent CLI?)" % bare
    return None, "%s is ambiguous (%s); pin one with tool.%s = <name>" % (
        bare, ", ".join(sorted(matches)), bare)


def shown(source, available, adapter) -> bool:
    """Whether the harness shows any of the source's tools: its connector is there, whole or not."""
    return any(adapter.match_tool(tool, bare, server.get("match", ""))
               for server in source.servers for role in ROLES for bare in server.get(role, [])
               for tool in available)


def resolve(source, available, adapter, pins=None):
    """Return (Resolved, []) for the first server whose tools all resolve, else (None, problems)."""
    pins = pins or {}
    first_problems = None
    for server in source.servers:
        names, problems = {}, []
        for role in ROLES:
            for bare in server.get(role, []):
                if bare in names:
                    continue
                actual, problem = _find(bare, server.get("match", ""), available, adapter, pins)
                if actual:
                    names[bare] = actual
                else:
                    problems.append(problem)
        if not problems:
            for role in OPTIONAL_ROLES:
                for bare in server.get(role, []):
                    if bare not in names:
                        actual, _ = _find(bare, server.get("match", ""), available, adapter, pins)
                        if actual:
                            names[bare] = actual
            return Resolved(source, server, names), []
        if first_problems is None:
            first_problems = problems
    return None, first_problems or ["no server listed"]
