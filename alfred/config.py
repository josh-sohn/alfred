"""Reads ~/.config/alfred/config.ini (INI, so it works on the system Python 3.9 with no installs)."""

from __future__ import annotations

import configparser
from pathlib import Path

from alfred.harness import HARNESSES

DAY_NAMES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DEFAULT_SOURCES = ("slack", "gmail")
# Reminders, at check times only: an item still waiting is reminded this many days after the
# person first saw it, then after each next gap, and the last gap repeats.
REMIND_AFTER_DAYS = (1, 2, 4, 7)
# After the person chooses to send a reply themselves, how long before Alfred reminds them that
# their reply has not shown up; after that, the gaps above.
REMIND_OWN_REPLY_HOURS = 4


class ConfigError(Exception):
    pass


def _parse_times(text):
    times = []
    for part in text.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            hour_text, minute_text = part.split(":")
            hour, minute = int(hour_text), int(minute_text)
        except ValueError:
            raise ConfigError("schedule time %r is not HH:MM" % part)
        if not (0 <= hour < 24 and 0 <= minute < 60):
            raise ConfigError("schedule time %r is out of range" % part)
        times.append((hour, minute))
    return sorted(set(times))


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


def _parse_days(text):
    days = set()
    for part in text.replace(";", ",").split(","):
        part = part.strip().lower()[:3]
        if not part:
            continue
        if part not in DAY_NAMES:
            raise ConfigError("schedule day %r is not one of %s" % (part, ", ".join(DAY_NAMES)))
        days.add(DAY_NAMES.index(part))
    return days


class SourceConfig:
    def __init__(self, name, enabled, tools):
        self.name = name
        self.enabled = enabled
        self.tools = tools  # bare tool name -> the harness's name for it, when he pins one


class Config:
    def __init__(self, parser: configparser.ConfigParser):
        main = parser["alfred"] if parser.has_section("alfred") else {}
        schedule = parser["schedule"] if parser.has_section("schedule") else {}
        notify = parser["notify"] if parser.has_section("notify") else {}
        self.harness = (main.get("harness") or "claude").strip()
        if self.harness not in HARNESSES:
            raise ConfigError("harness %r is not supported; this version supports: %s"
                              % (self.harness, ", ".join(HARNESSES)))
        self.model = (main.get("model") or "").strip() or None
        self.timeout_minutes = _int(main, "check_timeout_minutes", 20)
        self.times = _parse_times(schedule.get("times") or "08:30, 11:30, 14:30, 17:30")
        self.days = _parse_days(schedule.get("days") or "mon, tue, wed, thu, fri")
        self.first_lookback_days = _int(schedule, "first_lookback_days", 3)
        self.max_lookback_days = _int(schedule, "max_lookback_days", 7)
        self.remind_after_days = _parse_gaps(schedule.get("remind_after_days"))
        self.remind_own_reply_hours = _int(schedule, "remind_own_reply_hours", REMIND_OWN_REPLY_HOURS)
        if self.remind_own_reply_hours < 1:
            raise ConfigError("remind_own_reply_hours must be 1 or more")
        self.notify_titles = _bool(notify.get("show_titles"), False)
        self.sources = {}
        for section in parser.sections():
            if not section.startswith("source."):
                continue
            name = section[len("source."):].strip()
            body = parser[section]
            tools = {}
            for key, value in body.items():
                if key.startswith("tool."):
                    tools[key[len("tool."):]] = value.strip()
            self.sources[name] = SourceConfig(name, _bool(body.get("enabled"), True), tools)
        if not self.sources:
            for name in DEFAULT_SOURCES:
                self.sources[name] = SourceConfig(name, True, {})

    def enabled_sources(self):
        return [name for name, source in sorted(self.sources.items()) if source.enabled]


def _int(section, key, default):
    value = section.get(key)
    if value is None or value.strip() == "":
        return default
    try:
        return int(value)
    except ValueError:
        raise ConfigError("%s %r is not a whole number" % (key, value))


def _bool(value, default):
    if value is None or str(value).strip() == "":
        return default
    text = str(value).strip().lower()
    if text in ("1", "yes", "true", "on"):
        return True
    if text in ("0", "no", "false", "off"):
        return False
    raise ConfigError("%r is not yes or no" % value)


def load(path) -> Config:
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str  # keep tool names exactly as written
    path = Path(path)
    if path.exists():
        try:
            parser.read(path, encoding="utf-8")
        except configparser.Error as exc:
            raise ConfigError(str(exc))
    return Config(parser)
