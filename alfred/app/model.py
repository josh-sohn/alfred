"""What the app's screens show, from Alfred's own list and settings, never from what the model
writes in a reply. Every piece of text from a message passes through text.clean first."""

from __future__ import annotations

import re
from datetime import timedelta

from alfred import config as config_mod
from alfred import dates, merge, session, setup, sources
from alfred.paths import REPO_DIR
from alfred.render import age
from alfred.state import parse_iso, read_json
from alfred.text import clean, clean_block
from alfred.watcher import in_hours

WORDING_TEMPLATE = REPO_DIR / "templates" / "checklist.md"
WORDING_KEYS = ("open", "count-one", "count", "none")
LINE = re.compile(r"^\s*([a-z-]+)\s*:\s*(.*?)\s*$")
RECENT_DAYS = 6  # an item older than today but within these days shows its weekday
# How often a watched source can be looked at, from the settings tab's - and +, in minutes.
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


def ago(stamp, now) -> str:
    """How long ago a moment was, short: "just now", "5m ago", "3h ago"; empty when unknown."""
    since = age(stamp, now)
    return "" if not since else "just now" if since == "0m" else since + " ago"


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
    if draft.get("outdated"):
        return "draft out of date"
    if merge.in_mailbox(draft) and draft.get("gmail_draft_id"):
        return "draft in %s" % sources.title(draft["to"])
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
        self.time = when(asked_at(item), now)
        self.via = clean(sources.title(item.get("source")), 12)
        self.who = clean(item.get("from"), 40) or "someone"
        self.summary = clean(item.get("title")) or clean(item.get("why"))
        self.where = clean(item.get("where"), 60)
        self.context = "  ·  ".join(part for part in (self.where, state(item)) if part)


def asked_at(item) -> str:
    """When the message that asks was sent, else when Alfred first saw it, as ISO 8601 UTC."""
    return item.get("asked_at") or item.get("first_seen_at") or ""


def rows(doc, now, newest_first=True) -> list:
    """The checklist: what is open, each with the number Alfred's session and `alfred list`
    give it (see merge.checklist), shown in the order the messages were sent, newest or oldest
    first; the order changes no number."""
    numbered = [Row(number, item, now) for number, item in enumerate(merge.checklist(doc), 1)]
    return sorted(numbered, key=lambda row: asked_at(row.item), reverse=newest_first)


class DateRow:
    """One line of the calendar: the day and the time when known, in the person's local time;
    what it is; who or where it is from; its link; and the checklist row of the item it belongs
    to, while that item is open."""

    def __init__(self, entry, item_row, now):
        self.key = entry["key"]
        self.day, self.time = day_and_time(entry, now)
        self.title = clean(entry.get("title")) or "a date"
        self.who = clean(entry.get("from"), 60)
        self.link = clean(entry.get("link"))
        self.row = item_row


def day_and_time(entry, now):
    """When a date is, short and local: ("Today", "14:00"), ("Tomorrow", ""), ("Mon Dec 22", "")."""
    day, moment = dates.local_when(entry)
    today = now.astimezone().date()
    named = {today: "Today", today + timedelta(days=1): "Tomorrow"}.get(day) or \
        "%s %d" % (day.strftime("%a %b"), day.day)
    return named, moment.strftime("%H:%M") if moment else ""


def calendar(doc, found, rows, now) -> list:
    """The calendar: for each watched connection in found that has dates ahead, in the order the
    settings tab lists them, (its title, its DateRows soonest first). rows is the checklist,
    where a date finds the item it belongs to."""
    open_rows = {row.item["key"]: row for row in rows}
    ahead = dates.upcoming(doc, now)
    groups = []
    for connection in found:
        if connection.mode != config_mod.WATCHED:
            continue
        mine = [DateRow(entry, open_rows.get(entry.get("item")), now) for entry in ahead
                if entry.get("source") == connection.name]
        if mine:
            groups.append((connection.title, mine))
    return groups


def kept_cursor(before, after, key):
    """The key a cursor stays on as a page's lines change: the same one, else the one now where
    it was (the last, when the page got shorter); None on an empty page."""
    if key in after:
        return key
    at = before.index(key) if key in before else 0
    return after[min(at, len(after) - 1)] if after else None


def shown_messages(item):
    """The item's conversation as the screen splits it: (the messages shown, the earlier ones
    folded away, newest first). Shown: from the message that asks to the newest, or the newest
    alone when none is marked as asking."""
    messages = item.get("messages") or []
    ask = next((index for index, message in enumerate(messages) if message.get("asks")),
               max(0, len(messages) - 1))
    return messages[ask:], messages[:ask][::-1]


def sent(stamp) -> str:
    """When a message was sent, in full and local: "Dec 18, 09:41"; empty when unknown."""
    moment = parse_iso(stamp)
    if moment is None:
        return ""
    local = moment.astimezone()
    return "%s %d, %s" % (local.strftime("%b"), local.day, local.strftime("%H:%M"))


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


class Connection:
    """One connector on the settings page. For a source Alfred knows: its mode and the modes it
    can be in, how often it is looked at while watched, what its looks found, what always
    reaches the person from it, and its lists in preferences.md. A connector Alfred has no
    source for has a title only: Alfred cannot read it."""

    def __init__(self, name, title, source=None, mode=config_mod.OFF, modes=(), interval=None,
                 last="", next_look="", since="", lists=None, older=None):
        self.name, self.title, self.source, self.mode, self.modes = name, title, source, mode, modes
        self.interval, self.last, self.next, self.since = interval, last, next_look, since
        self.lists = lists or {}  # kind -> its entries, for each list the source keeps
        self.older = older or {}  # kind -> its entries still under the heading of an earlier version


class Line:
    """One line of the settings page: a connection; under an open one, what always reaches the
    person, each list's heading, what it ignores by default, its entries (or a line saying it
    has none); or a general setting. key names it, so the cursor stays on it as lines change."""

    def __init__(self, kind, key, text="", connection=None, list_kind=None, entry=None, older=None):
        self.kind, self.key, self.text = kind, key, text
        self.connection, self.list_kind, self.entry = connection, list_kind, entry
        self.older = older  # where an earlier version kept this entry, and who still reads it there

    @property
    def selectable(self) -> bool:
        return self.kind in ("connection", "entry", "empty", "general")


LIST_TITLES = {"read": "READ IN FULL", "ignore": "IGNORED"}
GENERAL = (("hours", "Looking hours"), ("name", "What I call you"))


def every(minutes) -> str:
    return "%d min" % minutes if minutes % 60 else "%d h" % (minutes // 60)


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


def connections(paths, cfg, now) -> list:
    """Every connector the person's agent CLI shows (and every source read through a command):
    watched ones first, then the rest, by title within each; then those Alfred cannot read."""
    looks = read_json(paths.probes_file, {}).get("sources") or {}
    started = parse_iso(session.load_state(paths).get("started_at"))
    status = setup.status(paths, cfg)
    known = sources.load_all()
    found = []
    for row in status["sources"]:
        if not row["connected"]:
            continue
        name, mode, interval = row["name"], row["mode"], row["interval_minutes"]
        chosen = cfg.sources.get(name)
        entry = looks.get(name) or {}
        last = next_at = since = ""
        if mode == config_mod.WATCHED:
            last, next_at = _hhmm(parse_iso(entry.get("looked_at"))), next_look(cfg, entry, interval, now, started)
            since = looked(entry)
        elif chosen and chosen.command:
            since = "through %s, set by hand" % clean(chosen.command[0].rsplit("/", 1)[-1], 30)
        elif row["can_look_up"]:
            since = "looked up when an item needs it"
        found.append(Connection(name, row["title"], known[name], mode, row["modes"], interval, last,
                                next_at, since, row["lists"], row["older_lists"]))
    found.sort(key=lambda c: (c.mode != config_mod.WATCHED, c.title))
    # A connector's name as the agent CLI lists it carries its host's prefix: "claude.ai Notes".
    others = sorted(clean(name).replace("claude.ai ", "", 1) for name in status["connected_without_source"])
    return found + [Connection(None, title) for title in others]


def settings_lines(found, opened, cfg) -> list:
    """The settings page as lines, the connections in opened with their lists under them."""
    lines = []
    for connection in found:
        key = connection.name or connection.title
        lines.append(Line("connection", ("connection", key), connection.title, connection))
        if key not in opened or connection.source is None:
            continue
        source = connection.source
        if source.always:
            lines.append(Line("always", ("always", key), clean(source.always), connection))
        for kind, hint in source.lists.items():
            lines.append(Line("head", ("head", key, kind), LIST_TITLES[kind], connection, kind))
            if kind == "ignore":
                for default in source.ignored_by_default:
                    lines.append(Line("default", ("default", key, default), clean(default), connection, kind))
            entries = connection.lists.get(kind) or []
            for entry in entries:
                lines.append(Line("entry", ("entry", key, kind, entry), clean(entry), connection, kind, entry))
            heading = source.older_lists.get(kind)
            older = connection.older.get(kind) or []
            for entry in older:
                lines.append(Line("entry", ("entry", key, kind, entry, heading), clean(entry), connection, kind,
                                  entry, older_note(heading)))
            if not entries and not older:
                lines.append(Line("empty", ("empty", key, kind), "none yet: a to add %s" % clean(hint),
                                  connection, kind))
    values = {"hours": hours(cfg), "name": cfg.name or "not set yet"}
    for key, title in GENERAL:
        lines.append(Line("general", ("general", key), title, entry=values[key]))
    return lines


def older_note(heading) -> str:
    """Where an entry an earlier version of Alfred kept lives, and every source that still reads
    it there, so the person knows d takes it off for each of them."""
    users = sorted(source.title for source in sources.load_all().values()
                   if heading in source.older_lists.values())
    shared = ", which %s and %s %s use" % (", ".join(users[:-1]), users[-1], "both" if len(users) == 2 else "all") \
        if len(users) > 1 else ""
    return 'from your older list, "%s"%s' % (heading, shared)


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
