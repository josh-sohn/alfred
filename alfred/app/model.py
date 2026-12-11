"""What the app's screens show, from Alfred's own list and settings, never from what the model
writes in a reply. Every piece of text from a message passes through text.clean first."""

from __future__ import annotations

import re
from datetime import timedelta

from alfred import merge, sources
from alfred.paths import REPO_DIR
from alfred.state import parse_iso, read_json
from alfred.text import clean, clean_block
from alfred.watcher import in_hours

WORDING_TEMPLATE = REPO_DIR / "templates" / "checklist.md"
WORDING_KEYS = ("open", "count-one", "count", "none")
LINE = re.compile(r"^\s*([a-z-]+)\s*:\s*(.*?)\s*$")
RECENT_DAYS = 6  # an item older than today but within these days shows its weekday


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

    def count_line(self, count, turn) -> str:
        """The turn'th count line for count open things, going round the list."""
        pool = self.lines["count-one" if count == 1 else "count"]
        return self._fill(pool[turn % len(pool)], count)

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
    """One line of the table of what Alfred watches."""

    def __init__(self, title, every, last, next_look, since):
        self.title, self.every, self.last, self.next, self.since = title, every, last, next_look, since


def _hhmm(moment) -> str:
    return moment.astimezone().strftime("%H:%M") if moment else "-"


def watched(paths, cfg, now) -> list:
    """Each watched source: how often the watcher looks, when it last looked and next will, and
    what the last look found (counts only)."""
    looks = read_json(paths.probes_file, {}).get("sources") or {}
    known = sources.load_all()
    found = []
    for name in cfg.watched_sources():
        if name not in known:
            continue
        entry = looks.get(name) or {}
        interval = cfg.sources[name].interval_minutes or known[name].interval_minutes
        tried, looked = parse_iso(entry.get("tried_at")), parse_iso(entry.get("looked_at"))
        if not in_hours(now.astimezone(), cfg.days, cfg.hours):
            next_look = "off hours"
        elif tried is None or tried + timedelta(minutes=interval) <= now:
            next_look = "now"
        else:
            next_look = _hhmm(tried + timedelta(minutes=interval))
        if int(entry.get("failures") or 0):
            since = "could not look"
        elif looked is None:
            since = "not looked yet"
        else:
            new = int(entry.get("new") or 0)
            since = "%d new" % new if new else "nothing new"
        found.append(SourceRow(known[name].title, "%d min" % interval, _hhmm(looked), next_look, since))
    return found


def lookup_titles(cfg) -> list:
    return [sources.title(name) for name in cfg.lookup_sources()]


def watched_titles(cfg) -> list:
    return [sources.title(name) for name in cfg.watched_sources()]
