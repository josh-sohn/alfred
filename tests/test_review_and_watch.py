"""The interactive parts, driven by a scripted terminal. Synthetic data only."""

import unittest
from unittest import mock

import helpers  # noqa: F401
from helpers import TempHome

from alfred import config as config_mod
from alfred import merge, review, watch
from alfred.state import Store, iso, now_utc


class ScriptedTerminal:
    def __init__(self, keys=(), answers=()):
        self.keys_left = list(keys)
        self.answers = list(answers)
        self.output = []

    def is_tty(self):
        return True

    def width(self):
        return 100

    def keys(self):
        return _null()

    def lines(self):
        return _null()

    def read_key(self, timeout=None):
        return self.keys_left.pop(0) if self.keys_left else None

    def choose(self, prompt, choices):
        self.output.append(prompt)
        key = self.read_key()
        return key if key in choices else "q"

    def ask(self, prompt):
        self.output.append(prompt)
        return self.answers.pop(0) if self.answers else ""

    def draw(self, text):
        self.output.append(text)

    def say(self, text):
        self.output.append(text)


class _null:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeActions:
    copied = []
    opened = []
    edited_to = None

    @classmethod
    def copy(cls, text):
        cls.copied.append(text)
        return True

    @classmethod
    def open(cls, url):
        cls.opened.append(url)
        return True

    @classmethod
    def edit(cls, text, directory):
        return cls.edited_to if cls.edited_to is not None else text


PREFS = "# My preferences\n\n## Ignore\n\n- synthetic\n"


def seed(paths, *keys):
    paths.ensure()
    paths.config_file.write_text("[alfred]\nharness = claude\n")
    paths.preferences_file.write_text(PREFS)
    store = Store(paths)
    ups = [{"key": key, "source": "slack", "kind": "reply", "urgency": "today", "title": "Synthetic ask",
            "why": "Direct question", "last_activity": "1.0", "link": "https://example.com/slack/1",
            "refs": {"channel_id": "C0000000001", "thread_ts": "1.0"},
            "draft": {"text": "Synthetic reply.", "to": "slack", "based_on": "1.0"}} for key in keys]
    result = {"upsert": ups, "close": [], "skip": [], "sources": []}
    store.update_items(lambda doc: merge.apply_result(doc, result, iso(now_utc()), iso(now_utc())))
    return store


class ReviewTest(unittest.TestCase):
    def setUp(self):
        FakeActions.copied, FakeActions.opened, FakeActions.edited_to = [], [], None

    def test_send_myself_copies_opens_and_waits(self):
        with TempHome() as home:
            paths = home.paths()
            store = seed(paths, "slack:C0000000001:1.0")
            term = ScriptedTerminal(keys=["m"])
            handled = review.run_review(paths, config_mod.load(paths.config_file), term, FakeActions)
            self.assertEqual(handled, 1)
            item = store.load_items()["items"][0]
            self.assertEqual(item["status"], "waiting_on_you")
            self.assertEqual(FakeActions.copied, ["Synthetic reply."])
            self.assertEqual(FakeActions.opened, ["https://example.com/slack/1"])

    def test_edit_then_dismiss_and_later(self):
        with TempHome() as home:
            paths = home.paths()
            store = seed(paths, "slack:C0000000001:1.0", "slack:C0000000001:2.0")
            FakeActions.edited_to = "My own\u200b reply.\n"
            term = ScriptedTerminal(keys=["e", "x", "n"], answers=["Release-bot threads never need me"])
            review.run_review(paths, config_mod.load(paths.config_file), term, FakeActions)
            items = {i["key"]: i for i in store.load_items()["items"]}
            first = items["slack:C0000000001:1.0"]
            self.assertEqual(first["status"], "dismissed")
            self.assertEqual(first["draft"]["text"], "My own reply.")
            self.assertTrue(first["draft"]["edited"])
            self.assertEqual(items["slack:C0000000001:2.0"]["status"], "awaiting_choice")
            # Dismissing asks nothing, and Alfred never writes the person's preferences.
            self.assertEqual(term.answers, ["Release-bot threads never need me"])
            self.assertEqual(paths.preferences_file.read_text(), PREFS)

    def test_nothing_waiting(self):
        with TempHome() as home:
            paths = home.paths()
            seed(paths)
            term = ScriptedTerminal()
            self.assertEqual(review.run_review(paths, None, term, FakeActions), 0)
            self.assertIn("No Slack replies", term.output[-1])


class WatchTest(unittest.TestCase):
    def test_the_pane_looks_up_the_session_at_most_every_few_seconds(self):
        with TempHome() as home:
            paths = home.paths()
            seed(paths)
            cfg = config_mod.load(paths.config_file)
            w = watch.Watch(paths, cfg, ScriptedTerminal())
            with mock.patch.object(watch.session, "is_open", return_value=True) as is_open:
                for _ in range(3):
                    self.assertNotIn("not watching", w.screen().splitlines()[0])
                self.assertEqual(is_open.call_count, 1)
                w.watching_at -= watch.WATCHING_EVERY_SECONDS
                w.screen()
                self.assertEqual(is_open.call_count, 2)

    def test_c_starts_a_check_and_the_tick_reports_new_items(self):
        with TempHome() as home:
            paths = home.paths()
            seed(paths)
            cfg = config_mod.load(paths.config_file)
            notes = []

            class Report:
                ok = True
                error = ""
                summary = type("S", (), {"new": [{"source": "slack", "title": "t"}]})()
                reminded = []
                waiting = (1, None)
                actions = []  # as check.CheckReport has

            with mock.patch.object(watch, "run_check", return_value=Report()) as run:
                w = watch.Watch(paths, cfg, ScriptedTerminal(), notifier=lambda t, b: notes.append(b))
                w.tick()  # the pane never starts a check by itself
                self.assertIsNone(w.runner)
                w.act("c")
                self.assertIsNotNone(w.runner)
                w.runner.join(5)
                w.tick()
                self.assertEqual(run.call_count, 1)
                self.assertEqual(notes, ["1 new: 1 Slack. 1 needs you"])
                self.assertIn("1 new", w.message)
                self.assertIsNone(w.runner)
                self.assertIn("not watching: alfred start", w.screen().splitlines()[0])

    def test_item_keys(self):
        with TempHome() as home:
            paths = home.paths()
            store = seed(paths, "slack:C0000000001:1.0")
            item_id = store.load_items()["items"][0]["id"]
            cfg = config_mod.load(paths.config_file)
            term = ScriptedTerminal(answers=[item_id])
            w = watch.Watch(paths, cfg, term, notifier=lambda t, b: None)
            w.act("d")
            self.assertEqual(store.load_items()["items"][0]["status"], "done")
            self.assertFalse(w.act("q"))


if __name__ == "__main__":
    unittest.main()
