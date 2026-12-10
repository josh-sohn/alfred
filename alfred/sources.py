"""Sources: sources/<name>/source.md (instructions) + source.json (the service's tools by risk).

A source names tools by the bare names the service's own MCP server publishes. The harness
adapter maps each bare name to the name it actually exposes, using the server hint in "match".
Roles: read (a check may call), draft (a check may call to leave a draft, never to send),
send (only a send session after the person's yes), send_read (a send session may re-read),
redraft_read and redraft_write (only the two sessions of a fresh draft the person asked for:
the first reads, the second makes one write that Alfred's code chose). The redraft roles are
optional: a connection without those tools still checks and sends, and only a fresh draft is
refused. A check never gets a tool from any role but read and draft. probe names the read tools
the watcher's quick "anything new?" look may call; each must also be a read tool.
"interval_minutes" is how often the watcher looks, unless config.ini says otherwise.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

from alfred.paths import REPO_DIR

ROLES = ("read", "draft", "send", "send_read")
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
        self.drafts_to = spec.get("drafts_to", "none")
        self.interval_minutes = int(spec.get("interval_minutes") or DEFAULT_INTERVAL_MINUTES)
        self.servers = spec.get("servers") or []
        if self.name != directory.name:
            raise SourceError("%s: name %r must match its folder" % (directory, self.name))
        if not self.servers:
            raise SourceError("%s: no servers listed" % directory)
        for server in self.servers:
            if not set(server.get("probe", [])) <= set(server.get("read", [])):
                raise SourceError("%s: every probe tool must also be a read tool" % directory)

    @property
    def instructions(self) -> Path:
        return self.dir / "source.md"


def load_all(repo_dir=REPO_DIR) -> dict:
    sources = {}
    for spec in sorted(Path(repo_dir, "sources").glob("*/source.json")):
        source = Source(spec.parent)
        sources[source.name] = source
    return sources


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
