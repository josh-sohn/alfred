"""The watcher: while the session is open, it asks each enabled source "anything new?" at that
source's interval, on the working days and hours in config.ini, and wakes the session only when
something is new, naming which sources.

In the app it runs in a thread of the app (alfred/app/watching.py), which hands the news to the
session when it is idle. In the chat it runs as the session's background hook (`alfred hook
wake`): the agent CLI starts it after each turn and wakes the idle session when it exits 2,
with its message. One watcher runs at a time; one that finds another already watching leaves. Each look is a small unattended session
on a fast model that may call only that source's probe tools and returns a count and the time of
the newest thing, never text. Alfred keeps only those, in probes.json, and deletes the look's
run folder.

Nothing runs while no session is open: the watcher leaves as soon as the session that started it
is gone. After the laptop slept or the session was closed, each source is due once, so catching
up is one look per source, never a burst. The CLI stops a hook that outlives its timeout without
delivering anything, so before that the watcher wakes the session once with nothing new, and the
end of that turn starts the next watcher.
"""

from __future__ import annotations

import shutil
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from alfred import check, notify, orchestrator, session
from alfred import config as config_mod
from alfred.jsonschema import load_schema, validate
from alfred.paths import REPO_DIR
from alfred.state import (Busy, DirLock, Store, iso, now_utc, parse_iso, read_json, same_process,
                          write_json)

HOOK_TIMEOUT_SECONDS = 8 * 3600
HEARTBEAT_AFTER_SECONDS = HOOK_TIMEOUT_SECONDS - 15 * 60
TICK_SECONDS = 30
LOCK_WAIT_SECONDS = TICK_SECONDS + 10  # a watcher of a session just resumed leaves within a tick
PROBE_TIMEOUT_SECONDS = 180
OVERLAP_MINUTES = 5
FAILURES_BEFORE_NOTICE = 3
PROBE_PROMPT = ("Read ./PROBE.md in this folder and follow it exactly. Return only the JSON result "
                "it describes.")
HEARTBEAT = ("Alfred watcher: nothing new. The watcher restarts when this turn ends; reply with "
             "only: ok")


def in_hours(now_local, days, hours) -> bool:
    """Is it a working day and hour? hours is (start, end) in minutes of the day, end excluded."""
    minute = now_local.hour * 60 + now_local.minute
    return now_local.weekday() in days and hours[0] <= minute < hours[1]


def parse_moment(text):
    """A time as a look reports it: ISO 8601, epoch seconds or milliseconds, or a mail date
    (RFC 2822). None if none of these."""
    text = str(text or "").strip()
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        try:
            moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            try:
                moment = parsedate_to_datetime(text)
            except (TypeError, ValueError, IndexError):
                return None
        return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    try:
        return datetime.fromtimestamp(number / 1000 if number > 1e11 else number, timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def probe_schema():
    schema = load_schema("probe-result.v1.json")
    return {k: v for k, v in schema.items() if not k.startswith("$") and k != "title"}


class Look:
    """What one look found: ok, how many new things, and when the newest arrived (or None)."""

    def __init__(self, ok, new=0, newest=None):
        self.ok = ok
        self.new = new
        self.newest = newest


def probe(paths, cfg, adapter, tools, found, since, now, cancel=None) -> Look:
    """Ask one source whether anything arrived since `since`, in a small unattended session."""
    name = found.source.name
    run_dir = check.new_run_dir(paths, "probe-%s" % name)
    try:
        instructions = REPO_DIR / "instructions" / "probe.md"
        (run_dir / "PROBE.md").write_text(instructions.read_text(encoding="utf-8"), encoding="utf-8")
        (run_dir / ("source-%s.md" % name)).write_text(
            found.source.instructions.read_text(encoding="utf-8"), encoding="utf-8")
        prefs = paths.preferences_file.read_text(encoding="utf-8") if paths.preferences_file.exists() \
            else "The person has not written any preferences yet."
        (run_dir / "PREFERENCES.md").write_text(prefs, encoding="utf-8")
        write_json(run_dir / "context.json", {
            "now": iso(now), "source": name, "since": iso(since), "since_epoch": int(since.timestamp()),
            "tools": {bare: actual for bare, actual in found.names.items()
                      if bare in found.server.get("probe", [])},
            "result_schema": "alfred.probe.v1"})
        allow = {adapter.READ_TOOL: {"path_prefix": str(run_dir)}}
        structured = getattr(adapter, "STRUCTURED_TOOL", None)
        if structured:
            allow[structured] = {}
        allow.update(found.guard_rules("probe"))
        write_json(run_dir / "guard-rules.json", {"allow": allow, "log_file": str(run_dir / "guard.log")})
        outcome = adapter.run(
            run_dir, PROBE_PROMPT, allow=[tool for tool in sorted(allow) if tool != structured],
            deny=sorted(t for t in tools if adapter.is_connection_tool(t) and t not in allow),
            guard_rules=run_dir / "guard-rules.json", schema=probe_schema(),
            model=cfg.watch_model or adapter.FAST_MODEL, timeout=PROBE_TIMEOUT_SECONDS, cancel=cancel)
    finally:
        shutil.rmtree(run_dir, ignore_errors=True)  # the look's log holds message text
    answer = outcome.structured
    if not outcome.ok or answer is None or validate(answer, probe_schema()) or not answer["ok"]:
        return Look(False)
    return Look(True, answer["new"], parse_moment(answer["newest"]))


class Clock:
    """Wall-clock time and the time this watcher has run, which is the larger of the wall
    clock's and the monotonic clock's count, so a laptop's sleep never makes it overrun."""

    def __init__(self):
        self.wall = time.time()
        self.mono = time.monotonic()

    def now(self):
        return now_utc()

    def elapsed(self) -> float:
        return max(time.time() - self.wall, time.monotonic() - self.mono)

    def sleep(self, seconds) -> None:
        time.sleep(seconds)


def watch(paths, cfg, event, clock=None, notifier=notify.notify, look=probe):
    """The wake hook: watch until something is new (exit 2, naming the sources), the session is
    gone (exit 0), or the hook's time is nearly up (exit 2 with nothing new)."""
    if not session.ours(paths, event):
        return 0, ""
    state = session.load_state(paths)
    try:
        lock = DirLock(paths.watcher_lock, stale_after=HOOK_TIMEOUT_SECONDS + 60).acquire(
            wait=LOCK_WAIT_SECONDS)
    except Busy:
        return 0, ""  # another watcher is watching this session
    with lock:
        return Watcher(paths, cfg, state, clock or Clock(), notifier, look).run()


class Watcher:
    """Watches for the session that was open when it started. stop, an optional
    threading.Event, ends it early (the app quitting)."""

    def __init__(self, paths, cfg, state, clock, notifier, look, stop=None):
        self.paths = paths
        self.cfg = cfg
        self.session_id = state.get("session_id")
        self.owner = state.get("pid")
        self.owner_started = state.get("pid_started")
        self.clock = clock
        self.notifier = notifier
        self.look = look
        self.stop = stop

    def alive(self) -> bool:
        """The session that started this watcher is still the open one."""
        state = session.load_state(self.paths)
        return (state.get("session_id") == self.session_id and state.get("pid") == self.owner
                and not state.get("ended_at") and same_process(self.owner, self.owner_started))

    def is_set(self) -> bool:
        """The cancel signal for a look: stop it when the session is gone or the app quits."""
        return (self.stop is not None and self.stop.is_set()) or not self.alive()

    def run(self):
        while self.alive():
            self.merge_held()
            news = self.look_round()
            answered = orchestrator.collect(self.paths, self.cfg, self.clock.now())
            if news or answered:
                return 2, wake_message(news, answered, self.clock.now())
            if self.clock.elapsed() >= HEARTBEAT_AFTER_SECONDS:
                return 2, HEARTBEAT
            self.clock.sleep(TICK_SECONDS)
        return 0, ""

    def merge_held(self):
        """Merge what a turn left held once the check that held it has finished."""
        if session.merge_held(self.paths, self.cfg, 0, self.notifier):
            resolved = session.resolve_cached(self.paths, self.cfg)[2]
            session.refresh(self.paths, self.cfg, resolved, Store(self.paths), self.clock.now())

    def reload(self):
        try:
            self.cfg = config_mod.load(self.paths.config_file)
        except config_mod.ConfigError:
            pass  # keep the last good settings; `alfred doctor` names the error
        return self.cfg

    def look_round(self) -> list:
        """Look at each due source once. Returns [(title, count)] for the sources with news."""
        cfg = self.reload()
        now = self.clock.now()
        if not in_hours(now.astimezone(), cfg.days, cfg.hours):
            return []
        adapter, tools, resolved = session.resolve_cached(self.paths, cfg)
        started = parse_iso(session.load_state(self.paths).get("started_at")) or now
        probes = read_json(self.paths.probes_file, {})
        looks = probes.setdefault("sources", {})
        news = []
        for name, found in sorted(resolved.items()):
            entry = looks.setdefault(name, {})
            interval = cfg.sources[name].interval_minutes or found.source.interval_minutes
            tried = max(parse_iso(entry.get("tried_at")) or started, started)
            if tried + timedelta(minutes=interval) > now or self.is_set():
                continue
            since = max(parse_iso(entry.get("looked_at")) or started, started) - \
                timedelta(minutes=OVERLAP_MINUTES)
            found_now = self.look(self.paths, cfg, adapter, tools, found, since, now, self)
            if self.record(entry, found_now, now, found.source.title):
                news.append((found.source.title, found_now.new))
            write_json(self.paths.probes_file, probes)
        return news

    def record(self, entry, found_now, now, title) -> bool:
        """Keep the look's count and marker; True when it found something not seen before."""
        entry["tried_at"] = iso(now)
        if not found_now.ok:
            entry["failures"] = int(entry.get("failures") or 0) + 1
            if entry["failures"] == FAILURES_BEFORE_NOTICE:
                self.notifier("Alfred", "Alfred could not look at %s %d times in a row. Run "
                                        "`alfred doctor`." % (title, FAILURES_BEFORE_NOTICE))
            return False
        entry.update(looked_at=iso(now), failures=0, new=found_now.new)
        newest = iso(found_now.newest) if found_now.newest else None
        before = entry.get("newest")
        if found_now.new <= 0 or (newest and before and newest <= before):
            return False
        if newest:
            entry["newest"] = newest
        return True


def wake_message(news, answered, now) -> str:
    """What wakes the session: which sources have news, and which orchestrator answers came."""
    said = []
    if news:
        parts = ["%s (%d)" % (title, count) for title, count in news]
        listed = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
        said.append("new in %s as of %s" % (listed, now.astimezone().strftime("%H:%M")))
    if answered:
        said.append("your orchestrator answered: %s" % ", ".join(
            "replies/%s.json" % request_id for request_id in answered))
    return "Alfred watcher: %s. Read them as your instructions say." % "; ".join(said)
