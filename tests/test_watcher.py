"""The watcher: quick looks at each source on its own interval, and waking the session only on
news. Synthetic data; looks run on the fake harness or a stand-in, never a real model."""

import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import helpers  # noqa: F401
from helpers import FIXTURES, TempHome

from alfred import config as config_mod
from alfred import session, watcher
from alfred.harness import claude
from alfred.state import DirLock, iso, read_json

T0 = datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc)  # a Monday
ALWAYS = "[schedule]\ndays = mon, tue, wed, thu, fri, sat, sun\nhours = 00:00-24:00\n"


class FakeClock:
    """Time that moves only when the watcher sleeps; after `rounds` sleeps the session closes."""

    def __init__(self, paths, start=T0, rounds=1, elapsed=0.0):
        self.paths = paths
        self.moment = start
        self.passed = elapsed
        self.rounds = rounds
        self.sleeps = 0

    def now(self):
        return self.moment

    def elapsed(self):
        return self.passed

    def sleep(self, seconds):
        self.sleeps += 1
        self.moment += timedelta(seconds=seconds)
        self.passed += seconds
        if self.sleeps >= self.rounds:
            session.update_state(self.paths, lambda state: state.update(ended_at=iso(self.moment)))


class FakeLook:
    """Stands in for a look: answers per source, and remembers what it was asked."""

    def __init__(self, answers=None):
        self.answers = answers or {}
        self.asked = []

    def __call__(self, paths, cfg, adapter, tools, found, since, now, cancel):
        self.asked.append((found.source.name, since, now))
        return self.answers.get(found.source.name, watcher.Look(True, 0, None))


def setup(home, config=ALWAYS, started=T0):
    paths = home.paths()
    paths.ensure()
    paths.config_file.write_text(config + "[source.slack]\nmode = watched\n[source.gmail]\nmode = watched\n"
                                 "interval_minutes = 60\n[source.drive]\nmode = lookup\ninterval_minutes = 5\n")
    paths.preferences_file.write_text("# My preferences\n")
    tools = json.loads((FIXTURES / "claude-tools.json").read_text())["tools"]
    paths.tools_cache.write_text(json.dumps({"harness": "claude", "at": iso(started), "tools": tools}))
    session.update_state(paths, lambda state: state.update(
        session_id="s-0000", pid=os.getpid(), started_at=iso(started), ended_at=None))
    return paths, config_mod.load(paths.config_file)


def watch(paths, cfg, clock, look, notes=None):
    return watcher.watch(paths, cfg, {"session_id": "s-0000"}, clock=clock,
                         notifier=lambda title, body: (notes if notes is not None else []).append(body),
                         look=look)


class WatchTest(unittest.TestCase):
    def test_each_source_waits_for_its_own_interval(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            look = FakeLook()
            clock = FakeClock(paths, start=T0 + timedelta(minutes=14), rounds=1)
            self.assertEqual(watch(paths, cfg, clock, look), (0, ""))
            self.assertEqual(look.asked, [])  # nothing due before Slack's 15 minutes

            session.update_state(paths, lambda state: state.update(ended_at=None))
            clock = FakeClock(paths, start=T0 + timedelta(minutes=16), rounds=1)
            watch(paths, cfg, clock, look)
            self.assertEqual([name for name, _, _ in look.asked], ["slack"])
            since = look.asked[0][1]
            self.assertEqual(since, T0 - timedelta(minutes=watcher.OVERLAP_MINUTES))

    def test_news_wakes_the_session_naming_the_sources(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            look = FakeLook({"slack": watcher.Look(True, 3, T0 + timedelta(minutes=70)),
                             "gmail": watcher.Look(True, 1, T0 + timedelta(minutes=65))})
            clock = FakeClock(paths, start=T0 + timedelta(minutes=75))
            code, message = watch(paths, cfg, clock, look)
            self.assertEqual(code, 2)
            self.assertTrue(message.startswith("Alfred watcher: new in Gmail (1) and Slack (3)"), message)
            # Drive is connected but only looked up in: never watched
            self.assertEqual(sorted(name for name, _, _ in look.asked), ["gmail", "slack"])
            probes = read_json(paths.probes_file, {})["sources"]
            self.assertEqual(probes["slack"]["new"], 3)
            self.assertEqual(probes["slack"]["newest"], iso(T0 + timedelta(minutes=70)))
            stored = json.dumps(probes)
            self.assertEqual(set(probes["slack"]), {"tried_at", "looked_at", "failures", "new", "newest"})
            self.assertNotIn("text", stored)

    def test_the_same_news_does_not_wake_twice(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            seen = watcher.Look(True, 1, T0 + timedelta(minutes=10))
            look = FakeLook({"slack": seen})
            self.assertEqual(watch(paths, cfg, FakeClock(paths, start=T0 + timedelta(minutes=16)), look)[0], 2)
            look.answers["slack"] = seen  # found again in the overlap
            clock = FakeClock(paths, start=T0 + timedelta(minutes=32), rounds=1)
            self.assertEqual(watch(paths, cfg, clock, look), (0, ""))
            self.assertEqual(len(look.asked), 2)
            second_since = look.asked[1][1]
            self.assertEqual(second_since, T0 + timedelta(minutes=16 - watcher.OVERLAP_MINUTES))

    def test_nothing_runs_outside_working_hours(self):
        with TempHome() as home:
            sunday = datetime(2026, 1, 4, 12, 0, tzinfo=timezone.utc)
            paths, cfg = setup(home, config="[schedule]\ndays = mon\nhours = 00:00-24:00\n", started=sunday)
            look = FakeLook()
            watch(paths, cfg, FakeClock(paths, start=sunday + timedelta(hours=3), rounds=3), look)
            self.assertEqual(look.asked, [])

    def test_after_a_long_sleep_one_look_per_source(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            look = FakeLook()
            clock = FakeClock(paths, start=T0 + timedelta(hours=14), rounds=1)
            watch(paths, cfg, clock, look)
            self.assertEqual(sorted(name for name, _, _ in look.asked), ["gmail", "slack"])

    def test_a_closed_or_replaced_session_stops_the_watcher(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            look = FakeLook()
            session.update_state(paths, lambda state: state.update(ended_at=iso(T0)))
            self.assertEqual(watch(paths, cfg, FakeClock(paths, rounds=99), look), (0, ""))
            session.update_state(paths, lambda state: state.update(ended_at=None, pid=99999999))
            self.assertEqual(watch(paths, cfg, FakeClock(paths, rounds=99), look), (0, ""))
            self.assertEqual(watcher.watch(paths, cfg, {"session_id": "another"}), (0, ""))
            self.assertEqual(look.asked, [])

    def test_only_one_watcher_at_a_time(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            with DirLock(paths.watcher_lock).acquire(), mock.patch.object(watcher, "LOCK_WAIT_SECONDS", 0):
                self.assertEqual(watch(paths, cfg, FakeClock(paths), FakeLook()), (0, ""))

    def test_before_its_time_is_up_the_watcher_wakes_the_session_to_go_on(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            clock = FakeClock(paths, start=T0 + timedelta(minutes=1), rounds=99,
                              elapsed=watcher.HEARTBEAT_AFTER_SECONDS)
            self.assertEqual(watch(paths, cfg, clock, FakeLook()), (2, watcher.HEARTBEAT))
            self.assertLess(watcher.HEARTBEAT_AFTER_SECONDS, watcher.HOOK_TIMEOUT_SECONDS)

    def test_repeated_failures_are_told_once(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            notes = []
            look = FakeLook({"slack": watcher.Look(False)})
            for minutes in (16, 32, 48, 64, 80):
                session.update_state(paths, lambda state: state.update(ended_at=None))
                watch(paths, cfg, FakeClock(paths, start=T0 + timedelta(minutes=minutes)), look, notes)
            self.assertEqual(len([n for n in notes if "Slack" in n]), 1)
            probes = read_json(paths.probes_file, {})["sources"]
            self.assertEqual(probes["slack"]["failures"], 5)
            self.assertNotIn("looked_at", probes["slack"])


class LookTest(unittest.TestCase):
    def test_a_look_runs_on_the_fast_model_with_only_the_probe_tool(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            script = home.root / "probe.json"
            script.write_text(json.dumps({"synthetic": True, "steps": [
                {"tool": "mcp__claude_ai_Slack__slack_search_public_and_private",
                 "input": {"query": "to:me"}, "response": "synthetic results"},
                {"tool": "mcp__claude_ai_Slack__slack_read_thread", "input": {"channel_id": "C0000000001"}}],
                "structured": {"schema": "alfred.probe.v1", "ok": True, "new": 2,
                               "newest": "1767603600.000100"}}))
            home.set(FAKE_CLAUDE_SCRIPT=str(script))
            adapter, tools, resolved = session.resolve_cached(paths, cfg)
            argv = []
            real_run = claude.run

            def run(run_dir, *args, **kwargs):
                outcome = real_run(run_dir, *args, **kwargs)
                argv.append(json.loads((run_dir / "fake-argv.json").read_text()))
                return outcome
            with mock.patch.object(claude, "run", run):
                found = watcher.probe(paths, cfg, adapter, tools, resolved["slack"], T0, T0, None)
            self.assertTrue(found.ok)
            self.assertEqual(found.new, 2)
            self.assertEqual(found.newest, datetime(2026, 1, 5, 9, 0, 0, 100, tzinfo=timezone.utc))
            command = argv[0]
            self.assertEqual(command[command.index("--model") + 1], claude.FAST_MODEL)
            allowed = command[command.index("--allowedTools") + 1].split(",")
            self.assertEqual(allowed, ["Read", "mcp__claude_ai_Slack__slack_search_public_and_private"])
            denied = command[command.index("--disallowedTools") + 1].split(",")
            self.assertIn("mcp__claude_ai_Slack__slack_read_thread", denied)
            self.assertIn("mcp__claude_ai_Slack__slack_send_message", denied)
            self.assertEqual([d for d in paths.runs_dir.iterdir() if "probe" in d.name], [])

    def test_a_look_that_fails_or_returns_text_counts_as_failed(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            adapter, tools, resolved = session.resolve_cached(paths, cfg)
            for structured in ({"schema": "alfred.probe.v1", "ok": False, "new": 0, "newest": ""},
                               {"schema": "alfred.probe.v1", "ok": True, "new": 1, "newest": "",
                                "note": "a message"}):
                script = home.root / "probe.json"
                script.write_text(json.dumps({"synthetic": True, "steps": [], "structured": structured}))
                home.set(FAKE_CLAUDE_SCRIPT=str(script))
                self.assertFalse(watcher.probe(paths, cfg, adapter, tools, resolved["gmail"], T0, T0).ok)


class TimeTest(unittest.TestCase):
    def test_working_hours(self):
        days, hours = {0, 1, 2, 3, 4}, (8 * 60, 18 * 60)
        self.assertTrue(watcher.in_hours(datetime(2026, 1, 5, 8, 0), days, hours))
        self.assertFalse(watcher.in_hours(datetime(2026, 1, 5, 18, 0), days, hours))
        self.assertFalse(watcher.in_hours(datetime(2026, 1, 3, 12, 0), days, hours))

    def test_moments_as_looks_report_them(self):
        expected = datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc)
        for text in ("2026-01-05T09:00:00Z", "2026-01-05T10:00:00+01:00", "1767603600",
                     "1767603600000", "2026-01-05T09:00:00", "Mon, 05 Jan 2026 09:00:00 +0000",
                     "Mon, 05 Jan 2026 10:00:00 +0100", "5 Jan 2026 09:00:00 GMT"):
            self.assertEqual(watcher.parse_moment(text), expected, text)
        for text in ("", "soon", None, "Mon, 99 Foo 2026"):
            self.assertIsNone(watcher.parse_moment(text))


if __name__ == "__main__":
    unittest.main()
