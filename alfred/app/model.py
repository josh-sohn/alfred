"""What the app's screens show, from Alfred's own list and settings, never from what the model
writes in a reply. Every piece of text from a message passes through text.clean first."""

from __future__ import annotations

import re
from datetime import timedelta

from alfred import config as config_mod
from alfred import merge, session, setup, sources
from alfred.paths import REPO_DIR
from alfred.state import parse_iso, read_json
from alfred.text import clean, clean_block
from alfred.watcher import in_hours

WORDING_TEMPLATE = REPO_DIR / "templates" / "checklist.md"
WORDING_KEYS = ("open", "count-one", "count", "none")
LINE = re.compile(r"^\s*([a-z-]+)\s*:\s*(.*?)\s*$")
RECENT_DAYS = 6  # an item older than today but within these days shows its weekday
# How often a watched source can be looked at, from the sources tab's - and +, in minutes.
INTERVAL_STEPS = (config_mod.MIN_INTERVAL_MINUTES, 10, 15, 30, 60, 120, 240, 480)
DAY_TITLES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


class Wording:
    """The lines around the checklist, from checklist.md (the person's own, else the template):
    the opening line, a witty count line (several, taken in turn), and the line for when nothing
    is open. {name} is how Alfred addresses them, {count} how many things are open."""

    def __init__(self, lines, name):
        self.lines = lines
        self.name = name

    @classmethod
    def load(cls, paths, name) -> "Wording":
        lines = _parse(WORDING_TEMPLATE.read_text(encoding="utf-8"))
        if paths.checklist_file.exists():
            own = _parse(paths.checklist_file.read_text(encoding="utf-8"))
            lines.update({key: values for key, values in own.items() if values})
        return cls(lines, name)

    def _fill(self, text, count=0) -> str:
        text = text.replace("{count}", str(count))
        text = text.replace("{name}", self.name) if self.name else re.sub(r"\s*\{name\}", "", text)
        return clean(text)

    def opening(self) -> str:
        return self._fill(self.lines["open"][0])

    def count_lines(self, count) -> list:
        return [self._fill(line, count) for line in self.lines["count-one" if count == 1 else "count"]]

    def count_line(self, count, turn, fits=None) -> str:
        """The turn'th count line for count open things, going round the list; with fits, only
        among the lines it accepts (those that leave the signal its largest room), when any does."""
        pool = self.count_lines(count)
        chosen = [line for line in pool if fits(line)] if fits else pool
        pool = chosen or pool
        return pool[turn % len(pool)]

    def empty(self) -> str:
        return self._fill(self.lines["none"][0])


def _parse(text) -> dict:
    lines = {key: [] for key in WORDING_KEYS}
    for row in text.splitlines():
        if row.lstrip().startswith("#"):
            continue
        match = LINE.match(row)
        if match and match.group(1) in lines and match.group(2):
            lines[match.group(1)].append(match.group(2))
    return lines


def when(stamp, now) -> str:
    """When an item was asked, short: the clock time today, the weekday this week, else the date."""
    moment = parse_iso(stamp)
    if moment is None:
        return ""
    local, today = moment.astimezone(), now.astimezone()
    if local.date() == today.date():
        return local.strftime("%H:%M")
    if today.date() - local.date() <= timedelta(days=RECENT_DAYS):
        return local.strftime("%a")
    return "%s %d" % (local.strftime("%b"), local.day)


def state(item) -> str:
    """Where the item stands, in a few words."""
    draft = item.get("draft") or {}
    research = item.get("research") or {}
    if merge.maybe_sent(item):
        return "may have been sent"
    if research.get("warnings"):
        return "check the draft"
    if draft.get("text") and draft.get("needs_input"):
        return "draft needs your input"
    if merge.in_mailbox(draft) and draft.get("gmail_draft_id"):
        return "draft out of date" if draft.get("outdated") else "draft in %s" % sources.title(draft["to"])
    if draft.get("text"):
        return "draft ready"
    if research.get("brief"):
        return "brief ready"
    return "for your information" if item.get("kind") == "fyi" else ""


class Row:
    """One line of the checklist."""

    def __init__(self, number, item, now):
        self.number = number
        self.item = item
        self.id = item["id"]
        self.urgency = item.get("urgency") or "later"
        self.time = when(item.get("asked_at") or item.get("first_seen_at"), now)
        self.via = clean(sources.title(item.get("source")), 12)
        self.who = clean(item.get("from"), 40) or "someone"
        self.summary = clean(item.get("title")) or clean(item.get("why"))
        self.where = clean(item.get("where"), 60)
        self.context = "  ·  ".join(part for part in (self.where, state(item)) if part)


def rows(doc, now) -> list:
    """The checklist: what is open, numbered as `alfred list` numbers it."""
    return [Row(number, item, now) for number, item in enumerate(merge.checklist(doc), 1)]


def first_name(item) -> str:
    return (clean(item.get("from")).split() or ["their"])[0]


def destination(item) -> str:
    """Where the draft goes, as the frame over it says."""
    draft = item.get("draft") or {}
    title = sources.title(draft.get("to") or item.get("source"))
    where = clean(item.get("where"), 40)
    if merge.sends(draft):
        thread = (item.get("refs") or {}).get("thread_ts")
        return " · ".join(p for p in (title, where, "in %s's thread" % first_name(item) if thread else "") if p)
    if merge.in_mailbox(draft):
        if draft.get("gmail_draft_id"):
            return "%s · your draft, in %s's thread" % (title, first_name(item))
        return "%s · draft in %s's thread" % (title, first_name(item))
    return "%s · for you to post" % title


def draft_lines(item) -> list:
    """The draft as it will go: for mail, To and Subject over the text."""
    draft = item.get("draft") or {}
    lines = []
    if merge.in_mailbox(draft):
        lines += ["To       %s" % clean(", ".join(draft.get("recipients") or []) or "no recipients yet"),
                  "Subject  %s" % clean(draft.get("subject") or "no subject yet"), ""]
    return lines + clean_block(draft.get("text") or "").split("\n")


CHANGE = ("2", "Change the message", "tell me what to change")


def respond_options(item) -> list:
    """The three ways to respond, (key, title, what it does), for the source the item came from:
    a reply always goes back through that source."""
    draft = item.get("draft") or {}
    title = sources.title(item.get("source"))
    if not draft.get("text"):
        return [("2", "Draft a reply", "tell me what to say"),
                ("3", "Do it myself", "opens it")]
    if merge.sends(draft):
        thread = (item.get("refs") or {}).get("thread_ts")
        to = "%s's thread" % first_name(item) if thread else clean(item.get("where"), 30) or "the conversation"
        return [("1", "Send on behalf of you", "exactly this text, to %s" % to), CHANGE,
                ("3", "Send it myself", "copies it, opens the thread")]
    if merge.in_mailbox(draft):
        if draft.get("gmail_draft_id"):
            return [("1", "Keep the draft in %s" % title, "it's in your mailbox to send"), CHANGE,
                    ("3", "Send it myself", "copies the text, opens the thread")]
        return [("1", "Create the draft for you", "saved in %s, in %s's thread" % (title, first_name(item))),
                CHANGE, ("3", "Create and send myself", "copies the text, opens the thread")]
    return [CHANGE, ("3", "Post it myself", "copies it, opens it")]


class SourceRow:
    """One row of the sources tab: a source Alfred knows, its mode and the modes it can be in,
    how often it is looked at while watched, and what its looks found or what it is for."""

    def __init__(self, name, title, mode, modes, interval, last, next_look, since):
        self.name, self.title, self.mode, self.modes = name, title, mode, modes
        self.interval, self.last, self.next, self.since = interval, last, next_look, since


def every(minutes) -> str:
    return "%d min" % minutes if minutes <= 60 else "%d h" % (minutes // 60)


def step(minutes, up) -> int:
    """The next interval up or down the steps, or the same at either end."""
    if up:
        return next((m for m in INTERVAL_STEPS if m > minutes), minutes)
    return next((m for m in reversed(INTERVAL_STEPS) if m < minutes), minutes)


def _hhmm(moment) -> str:
    return moment.astimezone().strftime("%H:%M") if moment else ""


def next_look(cfg, entry, interval, now, started=None) -> str:
    """When the watcher next looks at a source: an interval after its last try, or after the
    session started when that is later (the session catches up itself as it starts), as
    watcher.py counts it; "now" when that time has passed, or "off hours"."""
    if not in_hours(now.astimezone(), cfg.days, cfg.hours):
        return "off hours"
    tried = max([moment for moment in (parse_iso(entry.get("tried_at")), started) if moment] or [now])
    due = tried + timedelta(minutes=interval)
    return "now" if due <= now else _hhmm(due)


def looked(entry) -> str:
    """What the latest looks at a source found: counts only, never message text."""
    if int(entry.get("failures") or 0):
        return "could not look"
    if not entry.get("looked_at"):
        return "not looked yet"
    new = int(entry.get("new") or 0)
    return "%d new" % new if new else "nothing new"


def _order(cfg, pair):
    """Watched sources first, then lookups, then the rest; by title within each."""
    name, source = pair
    mode = cfg.sources[name].mode if name in cfg.sources else config_mod.OFF
    return config_mod.MODES.index(mode), source.title


def sources_tab(paths, cfg, now) -> list:
    """Every source Alfred knows, for the sources tab."""
    looks = read_json(paths.probes_file, {}).get("sources") or {}
    started = parse_iso(session.load_state(paths).get("started_at"))
    connected = {row["name"]: row["connected"] for row in setup.status(paths, cfg)["sources"]}
    found = []
    for name, source in sorted(sources.load_all().items(), key=lambda pair: _order(cfg, pair)):
        chosen = cfg.sources.get(name)
        mode = chosen.mode if chosen else config_mod.OFF
        interval = (chosen.interval_minutes if chosen else None) or source.interval_minutes
        entry = looks.get(name) or {}
        last = next_at = ""
        if not connected.get(name):
            since = "not connected"
        elif mode == config_mod.WATCHED:
            last, next_at = _hhmm(parse_iso(entry.get("looked_at"))), next_look(cfg, entry, interval, now, started)
            since = looked(entry)
        elif chosen and chosen.command:
            since = "through %s, set by hand" % clean(chosen.command[0].rsplit("/", 1)[-1], 30)
        elif mode == config_mod.LOOKUP:
            since = "looked up when an item names it"
        else:
            since = "not used"
        found.append(SourceRow(name, source.title, mode, setup.modes(source, chosen), interval, last,
                               next_at, since))
    return found


def hours(cfg) -> str:
    """The watching days and hours, such as "Mon-Fri, 08:00-18:00"."""
    days = sorted(cfg.days)
    if len(days) > 2 and days == list(range(days[0], days[-1] + 1)):
        when = "%s-%s" % (DAY_TITLES[days[0]], DAY_TITLES[days[-1]])
    else:
        when = ", ".join(DAY_TITLES[day] for day in days) or "no day"
    return "%s, %s" % (when, config_mod.format_hours(cfg.hours))


def looked_in(tools) -> str:
    """Where a turn looked, from the names of the tools it called: "Linear and Notion"."""
    found = []
    for source in sorted(sources.load_all().values(), key=lambda s: s.title):
        hints = [server.get("match", "").lower() for server in source.servers]
        if any(hint and hint in tool.lower() for tool in tools for hint in hints):
            found.append(source.title)
    return ", ".join(found[:-1]) + " and " + found[-1] if len(found) > 1 else "".join(found)


def watched_titles(cfg) -> list:
    return [sources.title(name) for name in cfg.watched_sources()]
