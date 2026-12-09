"""Remembering what Alfred asked, reminders and snooze. Synthetic data, no account, no model."""

import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import helpers  # noqa: F401
from helpers import FIXTURES, TempHome, alfred_signals

from alfred import cli, config as config_mod
from alfred import merge, notify, remind, review, watch
from alfred.check import run_check
from alfred.paths import REPO_DIR
from alfred.render import KEYS, render_list
from alfred.state import Store, iso, now_utc

T0 = datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc)
SLACK = "slack:C0000000001:1.0"
MAIL = "gmail:t0000001"


def cfg_from(text=""):
    import configparser

    parser = configparser.ConfigParser(interpolation=None)
    parser.read_string(text)
    return config_mod.Config(parser)


CFG = cfg_from()


def upsert(key=SLACK, last="1.0", **extra):
    source = key.split(":")[0]
    item = {"key": key, "source": source, "kind": "reply", "urgency": "today",
            "title": "Synthetic ask", "why": "Direct question", "last_activity": last}
    if source == "slack":
        item["draft"] = {"text": "Sure.", "to": "slack", "based_on": last}
    else:
        item["draft"] = {"text": "Sure.", "to": "gmail", "based_on": last, "gmail_draft_id": "r0000001"}
    item.update(extra)
    return item


def merged(*ups, at=T0):
    doc = {"items": []}
    merge.apply_result(doc, {"upsert": list(ups), "close": [], "skip": [], "sources": []}, iso(at), iso(at))
    return doc


def check_times(doc, start, hours, every=6, sources=("slack", "gmail")):
    """Run reminders at a check every `every` hours for `hours` hours; return when each item
    was reminded, in hours after start."""
    seen = []
    for h in range(0, hours + 1, every):
        for item in remind.remind(doc, start + timedelta(hours=h), CFG, set(sources)):
            seen.append((item["key"], h))
    return seen


class BackoffTest(unittest.TestCase):
    def test_defaults_sit_with_the_schedule(self):
        self.assertEqual(CFG.remind_after_days, (1, 2, 4, 7))
        self.assertEqual(CFG.remind_own_reply_hours, 4)
        template = config_mod.load(REPO_DIR / "templates" / "config.ini")
        self.assertEqual((template.remind_after_days, template.remind_own_reply_hours), ((1, 2, 4, 7), 4))
        self.assertEqual(cfg_from("[schedule]\nremind_after_days = 2, 5\n").remind_after_days, (2, 5))
        with self.assertRaises(config_mod.ConfigError):
            cfg_from("[schedule]\nremind_after_days = 1, soon\n")

    def test_one_two_four_then_every_seven_days(self):
        doc = merged(upsert(), upsert(MAIL, "m0000001"))
        seen = check_times(doc, T0, 30 * 24)
        days = [h / 24 for key, h in seen if key == SLACK]
        self.assertEqual(days, [1, 3, 7, 14, 21, 28])
        self.assertEqual([h / 24 for key, h in seen if key == MAIL], days)
        item = merge.find(doc, SLACK)
        self.assertEqual((item["asked"]["nudges"], item["asked"]["waiting_on"]), (6, "choice"))
        self.assertEqual(merge.find(doc, MAIL)["asked"]["waiting_on"], "gmail_draft")

    def test_never_twice_in_one_check_and_no_burst_after_a_long_gap(self):
        doc = merged(upsert())
        # Asleep for three weeks: the catch-up check reminds once, at the first step.
        late = T0 + timedelta(days=21)
        self.assertEqual(len(remind.remind(doc, late, CFG, {"slack"})), 1)
        self.assertEqual(remind.remind(doc, late, CFG, {"slack"}), [])
        self.assertEqual(remind.remind(doc, late + timedelta(hours=6), CFG, {"slack"}), [])
        asked = merge.find(doc, SLACK)["asked"]
        self.assertEqual((asked["step"], asked["nudges"]), (1, 1))
        # The next one comes one gap (2 days) after that reminder, not at once.
        self.assertEqual(remind.remind(doc, late + timedelta(days=2) - timedelta(minutes=1), CFG, {"slack"}), [])
        self.assertEqual(len(remind.remind(doc, late + timedelta(days=2), CFG, {"slack"})), 1)

    def test_the_record_survives_a_restart(self):
        with TempHome() as home:
            paths = home.paths()
            paths.ensure()
            store = Store(paths)
            store.update_items(lambda doc: doc.update(merged(upsert())))
            store.update_items(lambda doc: remind.remind(doc, T0 + timedelta(days=1), CFG, {"slack"}))
            # A new process reads the same file.
            again = Store(home.paths()).load_items()
            self.assertEqual(remind.remind(again, T0 + timedelta(days=2), CFG, {"slack"}), [])
            self.assertEqual(len(remind.remind(again, T0 + timedelta(days=3), CFG, {"slack"})), 1)

    def test_ill_send_it_myself_is_reminded_after_four_hours_then_on_the_backoff(self):
        doc = merged(upsert())
        chose = T0 + timedelta(hours=1)
        merge.set_status(doc, SLACK, "waiting_on_you", iso(chose))
        asked = merge.find(doc, SLACK)["asked"]
        self.assertEqual((asked["waiting_on"], asked["waiting_since"], asked["step"]),
                         ("your_reply", iso(chose), 0))
        seen = check_times(doc, chose, 4 * 24, every=1)
        self.assertEqual([h for _, h in seen], [4, 28, 76])

    def test_closed_fyi_and_unread_sources_are_not_reminded(self):
        doc = merged(upsert(), upsert("slack:C0000000001:2.0", "2.0", kind="fyi", draft=None),
                     upsert(MAIL, "m0000001"))
        merge.set_status(doc, SLACK, "done", iso(T0))
        later = T0 + timedelta(days=5)
        # Gmail could not be read at this check, so Alfred cannot say no reply has come.
        self.assertEqual(remind.remind(doc, later, CFG, {"slack"}), [])
        self.assertEqual([i["key"] for i in remind.remind(doc, later, CFG, {"gmail"})], [MAIL])

    def test_the_record_matches_the_items_schema(self):
        from alfred.jsonschema import load_schema, validate

        doc = merged(upsert(), upsert(MAIL, "m0000001"))
        remind.remind(doc, T0 + timedelta(days=1), CFG, {"slack"})
        merge.snooze(doc, MAIL, iso(T0 + timedelta(days=2)), iso(T0))
        schema = {k: v for k, v in load_schema("items.v1.json").items() if not k.startswith("$")}
        self.assertEqual(validate(dict(doc, schema="alfred.items.v1"), schema), [])

    def test_a_new_round_starts_a_new_record(self):
        doc = merged(upsert())
        remind.remind(doc, T0 + timedelta(days=1), CFG, {"slack"})
        merge.set_status(doc, SLACK, "answered", iso(T0 + timedelta(days=1)))
        merge.apply_result(doc, {"upsert": [upsert(last="2.0")], "close": [], "skip": [], "sources": []},
                           iso(T0 + timedelta(days=2)), iso(T0 + timedelta(days=2)))
        asked = merge.find(doc, SLACK)["asked"]
        self.assertEqual((asked["nudges"], asked["first_shown_at"]), (0, iso(T0 + timedelta(days=2))))

    def test_being_shown_the_item_postpones_the_next_reminder(self):
        doc = merged(upsert())
        merge.mark_told(doc, SLACK, iso(T0 + timedelta(hours=20)))
        self.assertEqual(remind.remind(doc, T0 + timedelta(days=1), CFG, {"slack"}), [])
        self.assertEqual(len(remind.remind(doc, T0 + timedelta(hours=44), CFG, {"slack"})), 1)

    def test_reminded_items_lead_their_urgency_group_and_say_so(self):
        doc = merged(upsert(asked_at="2026-01-01T00:00:00Z"),
                     upsert("slack:C0000000001:2.0", "2.0", asked_at="2026-01-04T00:00:00Z"))
        merge.find(doc, "slack:C0000000001:2.0")["asked"].update(waiting_since=iso(T0 - timedelta(days=2)))
        remind.remind(doc, T0 + timedelta(hours=1), CFG, {"slack"})
        self.assertEqual([i["key"] for i in merge.visible(doc, now_iso=iso(T0))],
                         ["slack:C0000000001:2.0", SLACK])
        shown = render_list(doc, {}, T0 + timedelta(hours=2))
        self.assertIn("reminded 1x)", shown.splitlines()[2])


class NoticeTest(unittest.TestCase):
    def test_reminders_carry_counts_and_sources_and_say_only_what_alfred_knows(self):
        doc = merged(upsert(title="Secret synthetic title"), upsert(MAIL, "m0000001"),
                     upsert("slack:C0000000001:2.0", "2.0"))
        merge.set_status(doc, "slack:C0000000001:2.0", "waiting_on_you", iso(T0))
        now = T0 + timedelta(days=3)
        reminded = remind.remind(doc, now, CFG, {"slack", "gmail"})
        text = notify.summary_text([], False, reminded, remind.waiting(doc, now), now)
        self.assertEqual(text, "Waiting for your choice: 1 Slack. You said you'd send it, no reply "
                               "seen yet: 1 Slack. No reply from you seen yet: 1 Gmail. 3 need you, "
                               "oldest 3d")
        self.assertNotIn("Secret", text)
        self.assertNotIn("not sent", text)
        self.assertIn("Secret synthetic title", notify.summary_text([], True, reminded))

    def test_a_quiet_check_says_what_is_waiting_without_a_notification(self):
        doc = merged(upsert())
        now = T0 + timedelta(hours=5)

        class Report:
            ok = True
            summary = merge.Summary()
            reminded = []
            waiting = remind.waiting(doc, now)

        notes = []
        with mock.patch.object(watch, "now_utc", return_value=now):
            message = watch.check_done(Report, CFG, lambda t, b: notes.append(b))
        self.assertEqual(message, "Check done: nothing new. 1 needs you, oldest 5h.")
        self.assertEqual(notes, [])
        Report.waiting = (0, None)
        self.assertEqual(watch.check_done(Report, CFG, notes.append), "Check done: nothing new. Nothing needs you.")
        Report.reminded = remind.remind(doc, T0 + timedelta(days=1), CFG, {"slack"})
        Report.waiting = (1, iso(T0))
        with mock.patch.object(watch, "now_utc", return_value=T0 + timedelta(days=1)):
            message = watch.check_done(Report, CFG, lambda t, b: notes.append(b))
        self.assertEqual(message, "Check done: nothing new, 1 reminder. Waiting for your choice: "
                                  "1 Slack. 1 needs you, oldest 24h.")
        self.assertEqual(notes, ["Waiting for your choice: 1 Slack. 1 needs you, oldest 24h"])

    def test_the_key_line_fits_80_columns(self):
        self.assertLessEqual(len(KEYS), 79)
        self.assertIn("z:snooze", KEYS)


class SnoozeTest(unittest.TestCase):
    MONDAY = datetime(2026, 1, 5, 15, 30)  # naive local time

    def test_parse_until(self):
        cases = {"2h": datetime(2026, 1, 5, 17, 30), "30m": datetime(2026, 1, 5, 16, 0),
                 "16:00": datetime(2026, 1, 5, 16, 0), "9:15": datetime(2026, 1, 6, 9, 15),
                 "tomorrow": datetime(2026, 1, 6), "fri": datetime(2026, 1, 9),
                 "Monday": datetime(2026, 1, 12), "3d": datetime(2026, 1, 8, 15, 30)}
        for text, expected in cases.items():
            self.assertEqual(remind.parse_until(text, self.MONDAY), expected, text)
        for bad in ("", "soon", "25:00", "next week", "-2h"):
            with self.assertRaises(ValueError):
                remind.parse_until(bad, self.MONDAY)

    def test_a_snoozed_item_is_hidden_then_reminded_at_the_first_check_after(self):
        doc = merged(upsert(), upsert("slack:C0000000001:2.0", "2.0"))
        until = T0 + timedelta(hours=3)
        merge.snooze(doc, SLACK, iso(until), iso(T0))
        self.assertEqual([i["key"] for i in merge.visible(doc, now_iso=iso(T0))], ["slack:C0000000001:2.0"])
        self.assertEqual(len(review.pending(doc)), 2)  # review runs at real time, long after T0
        self.assertIn("1 needs you (1 snoozed)", render_list(doc, {}, T0 + timedelta(hours=1)))
        self.assertEqual(remind.remind(doc, until - timedelta(minutes=1), CFG, {"slack"}), [])
        self.assertEqual([i["key"] for i in remind.remind(doc, until, CFG, {"slack"})], [SLACK])
        self.assertIsNone(merge.find(doc, SLACK)["asked"]["remind_at"])
        self.assertEqual(len(merge.visible(doc, now_iso=iso(until))), 2)
        merge.set_status(doc, SLACK, "done", iso(until))
        with self.assertRaises(ValueError):
            merge.snooze(doc, SLACK, iso(until), iso(until))

    def test_snooze_from_the_pane_and_the_shell(self):
        from test_review_and_watch import ScriptedTerminal, seed

        with TempHome() as home:
            paths = home.paths()
            store = seed(paths, "slack:C0000000001:1.0", "slack:C0000000001:2.0")
            first, second = [i["id"] for i in store.load_items()["items"]]
            cfg = config_mod.load(paths.config_file)
            term = ScriptedTerminal(answers=[first, "tomorrow"])
            w = watch.Watch(paths, cfg, term, notifier=lambda t, b: None)
            w.act("z")
            self.assertTrue(w.message.startswith("Snoozed %s until " % first), w.message)
            self.assertEqual([i["id"] for i in review.pending(store.load_items())], [second])
            self.assertIn("1 needs you (1 snoozed)", w.screen())
            with mock.patch("sys.stdout"), alfred_signals():
                self.assertEqual(cli.main(["snooze", second, "--until", "2h"]), 0)
                self.assertEqual(cli.main(["snooze", second, "--until", "whenever"]), 1)
            self.assertEqual(review.pending(store.load_items()), [])
            self.assertEqual(json.loads(_list_json(paths))["items"], [])


def _list_json(paths):
    import io
    import sys

    out = io.StringIO()
    with mock.patch.object(sys, "stdout", out), alfred_signals():
        cli.main(["list", "--json"])
    return out.getvalue()


class CheckRemindsTest(unittest.TestCase):
    def test_a_check_reminds_items_due_and_reports_what_waits(self):
        from test_check import setup

        with TempHome() as home:
            paths, cfg = setup(home)
            home.set(FAKE_CLAUDE_SCRIPT=str(FIXTURES / "check-script.json"))
            self.assertTrue(run_check(paths, cfg).ok)
            store = Store(paths)
            for item in store.load_items()["items"]:
                self.assertEqual(item["asked"]["last_told_at"], item["asked"]["first_shown_at"])

            # Two days pass with no reply: the next check reminds each once.
            def age(doc):
                for item in doc["items"]:
                    old = iso(now_utc() - timedelta(days=2))
                    item["asked"].update(first_shown_at=old, waiting_since=old, last_told_at=old)
            store.update_items(age)
            script = json.loads((FIXTURES / "check-script.json").read_text())
            script["steps"], script["structured"]["upsert"] = [], []
            path = home.root / "quiet.json"
            path.write_text(json.dumps(script))
            home.set(FAKE_CLAUDE_SCRIPT=str(path))
            report = run_check(paths, cfg)
            self.assertTrue(report.ok, report.error)
            self.assertEqual(sorted(i["source"] for i in report.reminded), ["gmail", "slack"])
            self.assertEqual(report.waiting[0], 2)
            message = watch.check_done(report, cfg)
            self.assertEqual(message, "Check done: nothing new, 2 reminders. Waiting for your choice: "
                                      "1 Slack. No reply from you seen yet: 1 Gmail. 2 need you, oldest 2d.")
            # Checked again at once: nothing is reminded twice.
            report = run_check(paths, cfg)
            self.assertEqual(report.reminded, [])
            events = [json.loads(line) for line in paths.events_file.read_text().splitlines()]
            self.assertEqual([e["reminded"] for e in events if e["event"] == "check"], [0, 2, 0])


if __name__ == "__main__":
    unittest.main()
