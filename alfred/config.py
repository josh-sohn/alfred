"""Reads ~/.config/alfred/config.ini (INI, so it works on the system Python 3.9 with no installs)."""

from __future__ import annotations

import configparser
import re
import shlex
from pathlib import Path

from alfred.harness import HARNESSES

DAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DEFAULT_SOURCES = ("slack", "gmail")
# What Alfred does with a source: watch it for what needs the person, or not. Every source Alfred
# can look things up in is looked up in when an item needs it, watched or not.
WATCHED, OFF = "watched", "off"
MODES = (WATCHED, OFF)
LOOKUP = "lookup"  # an earlier version's mode for a source only looked up in: read as off
# A subcommand of a source's lookup command: one plain word.
SUBCOMMAND = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
DEFAULT_HOURS = "08:00-18:00"
# The shortest interval between two "anything new?" looks at one source.
MIN_INTERVAL_MINUTES = 5
# Keys an earlier version read, and what replaced each; `alfred doctor` names them.
OBSOLETE = {("schedule", "times"): "the watcher now looks at each source every interval_minutes "
                                   "(under [source.<name>]), within days and hours under [schedule]"}
# How many reads a model may make to research one item before drafting its reply.
LOOKUPS_PER_ITEM = 5
# Reminders, only when Alfred reads the sources: an item still waiting is reminded this many
# days after the person first saw it, then after each next gap, and the last gap repeats.
REMIND_AFTER_DAYS = (1, 2, 4, 7)
# After the person chooses to send a reply themselves, how long before Alfred reminds them that
# their reply has not shown up; after that, the gaps above.
REMIND_OWN_REPLY_HOURS = 4


class ConfigError(Exception):
    pass


def _minute_of_day(text):
    try:
        hour_text, minute_text = text.strip().split(":")
        hour, minute = int(hour_text), int(minute_text)
    except ValueError:
        raise ConfigError("hours %r is not HH:MM-HH:MM" % text.strip())
    if not (0 <= hour <= 24 and 0 <= minute < 60) or (hour == 24 and minute):
        raise ConfigError("hours %r is out of range" % text.strip())
    return hour * 60 + minute


def _parse_hours(text):
    """"08:00-18:00" -> (480, 1080): the working hours as minutes of the day, end excluded."""
    parts = text.split("-")
    if len(parts) != 2:
        raise ConfigError("hours %r is not HH:MM-HH:MM" % text)
    start, end = _minute_of_day(parts[0]), _minute_of_day(parts[1])
    if start >= end:
        raise ConfigError("hours %r must end after they start" % text)
    return start, end


def _parse_gaps(text):
    if text is None or not text.strip():
        return REMIND_AFTER_DAYS
    gaps = []
    for part in text.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if not part.isdigit() or int(part) < 1:
            raise ConfigError("remind_after_days %r is not a whole number of days, 1 or more" % part)
        gaps.append(int(part))
    return tuple(gaps) or REMIND_AFTER_DAYS


def _day(text):
    day = text.strip().lower()[:3]
    if day not in DAY_NAMES:
        raise ConfigError("schedule day %r is not one of %s" % (day, ", ".join(DAY_NAMES)))
    return DAY_NAMES.index(day)


def _parse_days(text):
    """"mon, tue" or "mon-fri" (or both, comma-separated) -> the days as 0 (Monday) to 6."""
    days = set()
    for part in text.replace(";", ",").split(","):
        if not part.strip():
            continue
        first, _, last = part.partition("-")
        start = _day(first)
        end = _day(last) if last.strip() else start
        days.update(range(start, end + 1) if start <= end else list(range(start, 7)) + list(range(end + 1)))
    return days


def _mode(section, body):
    """A source's mode: `mode`, else what an earlier version's `enabled` meant, else watched."""
    mode = (body.get("mode") or "").strip().lower()
    if mode == LOOKUP:
        return OFF
    if mode:
        if mode not in MODES:
            raise ConfigError("[%s] mode %r is not one of %s" % (section, mode, ", ".join(MODES)))
        return mode
    return WATCHED if _bool(body.get("enabled"), True) else OFF


def _subcommands(section, body, command):
    """The subcommands a source's lookup command may run, which it must name when it has one."""
    words = [word.strip() for word in (body.get("subcommands") or "").replace(";", ",").split(",")]
    words = [word for word in words if word]
    if command is None:
        if words:
            raise ConfigError("[%s] subcommands needs a command" % section)
        return ()
    if not words:
        raise ConfigError("[%s] command needs subcommands: the ones Alfred may run, such as "
                          "search, record" % section)
    for word in words:
        if not SUBCOMMAND.fullmatch(word):
            raise ConfigError("[%s] subcommand %r is not one plain word" % (section, word))
    return tuple(words)


class SourceConfig:
    def __init__(self, name, mode, tools, interval_minutes=None, command=None, subcommands=()):
        self.name = name
        self.mode = mode  # one of MODES
        self.tools = tools  # bare tool name -> the harness's name for it, when he pins one
        self.interval_minutes = interval_minutes  # None: the source's own default
        # A local read-only command that reads this source instead of its connector, as its
        # words, and the subcommands Alfred may run with it; only for a source not watched.
        self.command = command
        self.subcommands = subcommands


class Config:
    def __init__(self, parser: configparser.ConfigParser):
        main = parser["alfred"] if parser.has_section("alfred") else {}
        schedule = parser["schedule"] if parser.has_section("schedule") else {}
        watch = parser["watch"] if parser.has_section("watch") else {}
        notify = parser["notify"] if parser.has_section("notify") else {}
        orchestrator = parser["orchestrator"] if parser.has_section("orchestrator") else {}
        self.harness = (main.get("harness") or "claude").strip()
        if self.harness not in HARNESSES:
            raise ConfigError("harness %r is not supported; this version supports: %s"
                              % (self.harness, ", ".join(HARNESSES)))
        self.model = (main.get("model") or "").strip() or None
        self.timeout_minutes = _int(main, "check_timeout_minutes", 20)
        self.days = _parse_days(schedule.get("days") or "mon, tue, wed, thu, fri")
        self.hours = _parse_hours(schedule.get("hours") or DEFAULT_HOURS)
        self.watch_model = (watch.get("model") or "").strip() or None
        self.first_lookback_days = _int(schedule, "first_lookback_days", 3)
        self.max_lookback_days = _int(schedule, "max_lookback_days", 7)
        self.remind_after_days = _parse_gaps(schedule.get("remind_after_days"))
        self.remind_own_reply_hours = _int(schedule, "remind_own_reply_hours", REMIND_OWN_REPLY_HOURS)
        if self.remind_own_reply_hours < 1:
            raise ConfigError("remind_own_reply_hours must be 1 or more")
        self.notify_titles = _bool(notify.get("show_titles"), False)
        self.ask_command = _command(orchestrator, "ask_command")
        self.reply_command = _command(orchestrator, "reply_command")
        self.ask_include_text = _bool(orchestrator.get("include_text"), False)
        research = parser["research"] if parser.has_section("research") else {}
        self.lookups_per_item = _int(research, "lookups_per_item", LOOKUPS_PER_ITEM)
        if self.lookups_per_item < 0:
            raise ConfigError("lookups_per_item must be 0 or more")
        setup = parser["setup"] if parser.has_section("setup") else {}
        self.setup_done = _bool(setup.get("done"), False)
        self.name = " ".join((setup.get("name") or "").split())  # how Alfred addresses the person
        self.sources = {}
        self.listed = set()  # the sources config.ini has a section for
        self.obsolete = ["[%s] %s: %s; delete that line" % (section, key, why)
                         for (section, key), why in OBSOLETE.items() if parser.has_option(section, key)]
        for section in parser.sections():
            if not section.startswith("source."):
                continue
            name = section[len("source."):].strip()
            body = parser[section]
            tools = {}
            for key, value in body.items():
                if key.startswith("tool."):
                    tools[key[len("tool."):]] = value.strip()
            interval = _int(body, "interval_minutes", None)
            if interval is not None and interval < MIN_INTERVAL_MINUTES:
                raise ConfigError("[%s] interval_minutes must be %d or more"
                                  % (section, MIN_INTERVAL_MINUTES))
            mode = _mode(section, body)
            command = _command(body, "command")
            if command is not None and mode == WATCHED:
                raise ConfigError("[%s] a source read through a command can only be looked up in: "
                                  "set mode = off" % section)
            self.sources[name] = SourceConfig(name, mode, tools, interval, command,
                                              _subcommands(section, body, command))
            self.listed.add(name)
            if (body.get("mode") or "").strip().lower() == LOOKUP:
                self.obsolete.append("[%s] mode = lookup: every source Alfred can look things up in "
                                     "is looked up in now; `alfred setup source %s --mode off` writes "
                                     "off in its place" % (section, name))
            if "enabled" in body:
                self.obsolete.append("[%s] enabled: replaced by mode (%s); `alfred setup source %s "
                                     "--mode %s` writes it in its place" % (
                                         section, ", ".join(MODES), name, self.sources[name].mode))
        if not self.sources:
            for name in DEFAULT_SOURCES:
                self.sources[name] = SourceConfig(name, WATCHED, {})

    def watched_sources(self):
        """The sources read for new activity."""
        return [name for name, source in sorted(self.sources.items()) if source.mode == WATCHED]


def _int(section, key, default):
    value = section.get(key)
    if value is None or value.strip() == "":
        return default
    try:
        return int(value)
    except ValueError:
        raise ConfigError("%s %r is not a whole number" % (key, value))


def _command(section, key):
    """A command line as its words, or None when it is not set."""
    text = (section.get(key) or "").strip()
    if not text:
        return None
    try:
        return shlex.split(text)
    except ValueError as exc:
        raise ConfigError("%s is not a command line: %s" % (key, exc))


def _bool(value, default):
    if value is None or str(value).strip() == "":
        return default
    text = str(value).strip().lower()
    if text in ("1", "yes", "true", "on"):
        return True
    if text in ("0", "no", "false", "off"):
        return False
    raise ConfigError("%r is not yes or no" % value)


def _parser():
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str  # keep tool names exactly as written
    return parser


def load(path) -> Config:
    parser = _parser()
    path = Path(path)
    if path.exists():
        try:
            parser.read(path, encoding="utf-8")
        except configparser.Error as exc:
            raise ConfigError(str(exc))
    return Config(parser)


def loads(text) -> Config:
    """The settings a config.ini with this text would give, or ConfigError."""
    parser = _parser()
    try:
        parser.read_string(text)
    except configparser.Error as exc:
        raise ConfigError(str(exc))
    return Config(parser)


def format_days(days) -> str:
    return ", ".join(DAY_NAMES[day] for day in sorted(days))


def format_hours(hours) -> str:
    return "-".join("%02d:%02d" % divmod(minute, 60) for minute in hours)
