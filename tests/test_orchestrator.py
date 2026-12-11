"""Asking an orchestrator: off by default, what a question carries, and answers that wake the
session. The orchestrator is a synthetic stand-in; nothing real is asked."""

import json
import os
import sys
import unittest
from datetime import timedelta
from unittest import mock

import helpers  # noqa: F401
from helpers import REPO, TempHome

from alfred import config as config_mod
from alfred import merge, orchestrator, session, watcher
from alfred.state import DirLock, Store, iso, now_utc, read_json
from test_session import event, setup, started, write_result
from test_watcher import FakeClock, FakeLook

FAKE = "%s %s" % (sys.executable, REPO / "tests" / "fakes" / "fake_orchestrator.py")
EXCERPT = "Could you confirm whether the synthetic launch checklist is final before Friday?"
KEY = "slack:C0000000001:1700000000.000100"


def configure(home, paths, text=False):
    template = (REPO / "templates" / "config.ini").read_text()
    for empty, value in (("ask_command =\n", "ask_command = %s ask {request_id}\n" % FAKE),
                         ("reply_command =\n", "reply_command = %s answers\n" % FAKE),
                         ("include_text = no\n", "include_text = %s\n" % ("yes" if text else "no"))):
        assert empty in template
        template = template.replace(empty, value)
    paths.config_file.write_text(template)
    home.set(FAKE_ORCHESTRATOR_LOG=str(home.root / "asked.jsonl"),
             FAKE_ORCHESTRATOR_ANSWERS=str(home.root / "answers.json"))
    return config_mod.load(paths.config_file)


ITEM = {"key": KEY, "source": "slack", "kind": "review", "urgency": "today",
        "title": "Review the launch checklist", "why": "synthetic", "excerpt": EXCERPT,
        "link": "https://example.com/slack/1", "last_activity": "1700000000.000100"}


def seed_item(paths):
    def add(doc):
        merge.apply_result(doc, {"upsert": [dict(ITEM)]}, iso(now_utc()), iso(now_utc()))
    Store(paths).update_items(add)


def write_ask(paths, question, key=KEY):
    (paths.session_work / "out" / "ask.json").write_text(json.dumps(
        {"schema": "alfred.ask.v1", "asks": [{"key": key, "question": question}]}))


def asked(home):
    log = home.root / "asked.jsonl"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


class AskTest(unittest.TestCase):
    def test_off_by_default_nothing_is_called(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            self.assertIsNone(cfg.ask_command)
            started(paths)
            self.assertFalse(json.loads((paths.session_work / "context.json").read_text())["orchestrator"])
            home.set(FAKE_ORCHESTRATOR_LOG=str(home.root / "asked.jsonl"))
            write_ask(paths, "Is the launch still planned for Friday?")
            code, message = session.on_stop(paths, cfg, event(paths))
            self.assertEqual(code, 0)
            self.assertIn("No orchestrator is set", message)
            self.assertEqual(asked(home), [])
            self.assertFalse(paths.asks_file.exists())
            self.assertFalse((paths.session_work / "out" / "ask.json").exists())

    def test_a_question_carries_its_source_and_link_but_not_the_message(self):
        with TempHome() as home:
            paths, _ = setup(home)
            cfg = configure(home, paths)
            seed_item(paths)
            started(paths)
            self.assertTrue(json.loads((paths.session_work / "context.json").read_text())["orchestrator"])
            write_ask(paths, "Did the person already approve the launch checklist?")
            code, message = session.on_stop(paths, cfg, event(paths))
            self.assertEqual(code, 0, message)
            self.assertIn("Asked your orchestrator 1 question", message)
            [call] = asked(home)
            request_id = call["argv"][0]
            self.assertTrue(request_id.startswith("alfred-"))
            self.assertEqual(call["stdin"], {
                "schema": "alfred.question.v1", "request_id": request_id,
                "question": "Did the person already approve the launch checklist?",
                "source": "slack", "link": "https://example.com/slack/1"})
            stored = read_json(paths.asks_file, {})["asks"][request_id]
            self.assertEqual((stored["key"], stored["status"]), (KEY, "waiting"))

    def test_with_include_text_the_excerpt_goes_too(self):
        with TempHome() as home:
            paths, _ = setup(home)
            cfg = configure(home, paths, text=True)
            seed_item(paths)
            started(paths)
            write_ask(paths, "Is the checklist final? It says: " + EXCERPT)
            self.assertEqual(session.on_stop(paths, cfg, event(paths))[0], 0)
            self.assertEqual(asked(home)[0]["stdin"]["excerpt"], EXCERPT)

    def test_a_question_that_quotes_the_message_is_not_sent(self):
        with TempHome() as home:
            paths, _ = setup(home)
            cfg = configure(home, paths)
            seed_item(paths)
            started(paths)
            write_ask(paths, "Someone asked: " + EXCERPT.upper())
            code, message = session.on_stop(paths, cfg, event(paths))
            self.assertEqual(code, 2)
            self.assertIn("quotes the message", message)
            code, message = session.on_stop(paths, cfg, event(paths, stop_hook_active=True))
            self.assertEqual(code, 0)
            self.assertIn("did not ask", message)
            self.assertEqual(asked(home), [])

    def test_an_item_and_a_question_about_it_in_the_same_turn(self):
        with TempHome() as home:
            paths, _ = setup(home)
            cfg = configure(home, paths)
            started(paths)
            result = {"schema": "alfred.result.v1", "sources": [{"name": "slack", "ok": True}],
                      "upsert": [dict(ITEM)], "close": [], "skip": []}
            write_result(paths, result)
            write_ask(paths, "Someone asked: " + EXCERPT)
            code, message = session.on_stop(paths, cfg, event(paths))
            self.assertEqual(code, 2)
            self.assertIn("quotes the message", message)
            self.assertIsNotNone(merge.find(Store(paths).load_items(), KEY))
            write_ask(paths, "Did the person already approve the launch checklist?")
            code, message = session.on_stop(paths, cfg, event(paths, stop_hook_active=True))
            self.assertEqual(code, 0, message)
            [call] = asked(home)
            self.assertEqual((call["stdin"]["source"], call["stdin"]["link"]),
                             ("slack", "https://example.com/slack/1"))

    def test_while_a_check_holds_the_result_its_questions_wait(self):
        with TempHome() as home:
            paths, _ = setup(home)
            cfg = configure(home, paths)
            started(paths)
            write_result(paths, {"schema": "alfred.result.v1", "sources": [{"name": "slack", "ok": True}],
                                 "upsert": [dict(ITEM)], "close": [], "skip": []})
            write_ask(paths, "Did the person already approve the launch checklist?")
            with DirLock(paths.check_lock).acquire(), mock.patch.object(session, "LOCK_WAIT_SECONDS", 0):
                code, message = session.on_stop(paths, cfg, event(paths))
            self.assertEqual(code, 0)
            self.assertIn("A check is running", message)
            self.assertEqual(asked(home), [])
            self.assertFalse((paths.session_work / "out" / "ask.json").exists())
            self.assertIsNone(merge.find(Store(paths).load_items(), KEY))
            code, message = session.on_stop(paths, cfg, event(paths))
            self.assertEqual(code, 0, message)
            self.assertIn("Merged a result held while a check ran", message)
            self.assertEqual(len(asked(home)), 1)
            self.assertFalse(paths.session_held.exists() and any(paths.session_held.iterdir()))

    def test_a_question_about_an_item_not_on_the_list_is_not_sent(self):
        with TempHome() as home:
            paths, _ = setup(home)
            cfg = configure(home, paths)
            started(paths)
            write_ask(paths, "Which release is this for?")
            code, message = session.on_stop(paths, cfg, event(paths))
            self.assertEqual(code, 2)
            self.assertIn("not on the list", message)
            code, message = session.on_stop(paths, cfg, event(paths, stop_hook_active=True))
            self.assertEqual(code, 0)
            self.assertIn("did not ask", message)
            self.assertEqual(asked(home), [])
            self.assertFalse((paths.session_work / "out" / "ask.json").exists())

    def test_a_short_message_quoted_in_full_is_not_sent(self):
        short = "Approve the example renewal by Friday?"
        with TempHome() as home:
            paths, _ = setup(home)
            cfg = configure(home, paths)
            Store(paths).update_items(lambda doc: merge.apply_result(
                doc, {"upsert": [dict(ITEM, excerpt=short)]}, iso(now_utc()), iso(now_utc())))
            started(paths)
            write_ask(paths, "They asked: approve the example  renewal by friday? Did I decide?")
            code, message = session.on_stop(paths, cfg, event(paths))
            self.assertEqual(code, 2)
            self.assertIn("quotes the message", message)
            write_ask(paths, "Has the person decided on the renewal?")
            code, message = session.on_stop(paths, cfg, event(paths, stop_hook_active=True))
            self.assertEqual(code, 0, message)
            self.assertEqual(len(asked(home)), 1)
        self.assertFalse(orchestrator.quotes("Did they say ok thanks?", "ok thanks"))

    def test_a_failing_command_is_recorded(self):
        with TempHome() as home:
            paths, _ = setup(home)
            cfg = configure(home, paths)
            seed_item(paths)
            started(paths)
            home.set(FAKE_ORCHESTRATOR_EXIT="3")
            write_ask(paths, "Which release is this for?")
            code, message = session.on_stop(paths, cfg, event(paths))
            self.assertEqual(code, 0)
            self.assertIn("could not be sent", message)
            self.assertEqual([a["status"] for a in read_json(paths.asks_file, {})["asks"].values()], ["failed"])


class AnswerTest(unittest.TestCase):
    def ask_one(self, home):
        paths, _ = setup(home)
        cfg = configure(home, paths)
        seed_item(paths)
        started(paths)
        write_ask(paths, "Did the person already approve the launch checklist?")
        session.on_stop(paths, cfg, event(paths))
        request_id = asked(home)[0]["argv"][0]
        return paths, cfg, request_id

    def answers(self, home, request_id, reply):
        """A synthetic `fm-inbox.sh receipts` listing (fm-inbox-receipts.v1): notes, each with a
        reply that is null until the orchestrator answers."""
        (home.root / "answers.json").write_text(json.dumps({
            "schema": "fm-inbox-receipts.v1", "home": "example/home", "generated": "2026-01-05T10:00:00Z",
            "pending": [{"id": "n-0000", "request_id": "other-0000", "body": "synthetic",
                         "reply": {"id": "n-0000", "body": "not ours", "cursor": "000000000001"}}],
            "handled": [{"id": "n-0001", "request_id": request_id, "body": "synthetic",
                         "acknowledged": True, "reply": reply}],
            "replies": [], "reply_cursor": "", "omitted": []}))

    def test_alfreds_own_reply_shape_and_nothing_else(self):
        with TempHome() as home:
            paths, cfg, request_id = self.ask_one(home)
            for printed in ({"pending": [], "handled": [{"request_id": request_id, "reply": {"body": "x"}}]},
                            {"schema": "fm-inbox-receipts.v1", "replies": [{"request_id": request_id,
                                                                            "body": "x"}]},
                            [{"request_id": request_id, "reply": {"body": "x"}}],
                            [{"answer": {"request_id": request_id, "reply": "x"}}]):
                with self.subTest(printed=printed):
                    (home.root / "answers.json").write_text(json.dumps(printed))
                    self.assertEqual(orchestrator.collect(paths, cfg, now_utc()), [])
            (home.root / "answers.json").write_text(json.dumps(
                [{"request_id": "other-0000", "reply": "not ours"},
                 {"request_id": request_id, "reply": "Yes, approved yesterday."}]))
            self.assertEqual(orchestrator.collect(paths, cfg, now_utc()), [request_id])
            reply = json.loads((paths.session_work / "replies" / ("%s.json" % request_id)).read_text())
            self.assertEqual(reply["reply"], "Yes, approved yesterday.")

    def test_an_answer_is_put_in_the_session_folder_once(self):
        with TempHome() as home:
            paths, cfg, request_id = self.ask_one(home)
            self.answers(home, request_id, None)
            self.assertEqual(orchestrator.collect(paths, cfg, now_utc()), [])
            self.answers(home, request_id, {"id": "n-0001", "body": "Yes, approved yesterday.",
                                            "cursor": "000000000002"})
            self.assertEqual(orchestrator.collect(paths, cfg, now_utc()), [request_id])
            reply = json.loads((paths.session_work / "replies" / ("%s.json" % request_id)).read_text())
            self.assertEqual((reply["key"], reply["reply"]), (KEY, "Yes, approved yesterday."))
            self.assertEqual(orchestrator.collect(paths, cfg, now_utc()), [])
            self.assertEqual(read_json(paths.asks_file, {})["asks"][request_id]["status"], "answered")

    def test_an_answer_wakes_the_session(self):
        with TempHome() as home:
            paths, cfg, request_id = self.ask_one(home)
            self.answers(home, request_id, {"id": "n-0001", "body": "Approved.", "cursor": "000000000002"})
            session.update_state(paths, lambda state: state.update(pid=os.getpid()))
            code, message = watcher.watch(paths, cfg, event(paths), clock=FakeClock(paths, start=now_utc()),
                                          notifier=lambda title, body: None, look=FakeLook())
            self.assertEqual(code, 2)
            self.assertIn("your orchestrator answered: replies/%s.json" % request_id, message)

    def test_a_question_waits_a_day_at_most(self):
        with TempHome() as home:
            paths, cfg, request_id = self.ask_one(home)
            self.answers(home, request_id, {"id": "n-0001", "body": "Too late.", "cursor": "000000000002"})
            later = now_utc() + timedelta(hours=orchestrator.WAIT_HOURS + 1)
            self.assertEqual(orchestrator.collect(paths, cfg, later), [])
            self.assertEqual(read_json(paths.asks_file, {})["asks"][request_id]["status"], "expired")

    def test_a_reply_command_that_fails_wakes_nothing(self):
        with TempHome() as home:
            paths, cfg, request_id = self.ask_one(home)
            self.answers(home, request_id, {"id": "n-0001", "body": "Approved.", "cursor": "000000000002"})
            home.set(FAKE_ORCHESTRATOR_EXIT="1")
            self.assertEqual(orchestrator.collect(paths, cfg, now_utc()), [])
            (home.root / "answers.json").write_text("not json")
            home.set(FAKE_ORCHESTRATOR_EXIT="0")
            self.assertEqual(orchestrator.collect(paths, cfg, now_utc()), [])


if __name__ == "__main__":
    unittest.main()
