"""Sending one approved Slack reply, against the fake harness with the real guard. Synthetic."""

import json
import unittest

import helpers  # noqa: F401
from helpers import FIXTURES, TempHome

from alfred import config as config_mod
from alfred import merge, review
from alfred.check import run_check
from alfred.send import send_item
from alfred.state import Store, iso, now_utc, write_json

SEND = "mcp__claude_ai_Slack__slack_send_message"
THREAD = "mcp__claude_ai_Slack__slack_read_thread"
CHANNEL = "mcp__claude_ai_Slack__slack_read_channel"
TEXT = "Yes, I'll review it by Thursday."


def seed(home, thread_ts="1700000000.000100", text=TEXT, needs_input=False):
    paths = home.paths()
    paths.ensure()
    paths.config_file.write_text("[alfred]\nharness = claude\n")
    paths.preferences_file.write_text("# My preferences\n\n## Learned\n")
    tools = json.loads((FIXTURES / "claude-tools.json").read_text())
    write_json(paths.tools_cache, {"harness": "claude", "at": iso(now_utc()), "tools": tools["tools"]})
    refs = {"channel_id": "C0000000001"}
    if thread_ts:
        refs["thread_ts"] = thread_ts
    up = {"key": "slack:C0000000001:1700000000.000100", "source": "slack", "kind": "reply",
          "urgency": "today", "title": "Synthetic ask", "why": "Direct question",
          "last_activity": "1700000000.000100", "refs": refs,
          "draft": {"text": text, "to": "slack", "based_on": "1700000000.000100",
                    "needs_input": needs_input}}
    store = Store(paths)
    store.update_items(lambda doc: merge.apply_result(
        doc, {"upsert": [up], "close": [], "skip": [], "sources": []}, iso(now_utc()), iso(now_utc())))
    return paths, config_mod.load(paths.config_file), store, store.load_items()["items"][0]["id"]


def script(home, steps, outcome=None, **extra):
    body = {"synthetic": True, "steps": steps}
    if outcome:
        body["structured"] = dict({"schema": "alfred.send-result.v1", "outcome": outcome}, **extra)
    path = home.root / "send-script.json"
    path.write_text(json.dumps(body))
    home.set(FAKE_CLAUDE_SCRIPT=str(path))


def send_step(text=TEXT, **extra):
    args = {"channel_id": "C0000000001", "thread_ts": "1700000000.000100", "message": text}
    args.update(extra)
    return {"tool": SEND, "input": args,
            "response": "{\"permalink\": \"https://example.com/slack/archives/C0000000001/p1\"}"}


READ = {"tool": THREAD, "input": {"channel_id": "C0000000001", "message_ts": "1700000000.000100"},
        "response": "synthetic thread"}


def send_runs(paths):
    return sorted(d for d in paths.runs_dir.iterdir() if d.name.endswith("-send"))


def events(paths, kind):
    lines = paths.events_file.read_text().splitlines() if paths.events_file.exists() else []
    return [e for e in map(json.loads, lines) if e["event"] == kind]


class SendTest(unittest.TestCase):
    def test_sends_exactly_the_approved_text(self):
        with TempHome() as home:
            paths, cfg, store, item_id = seed(home)
            script(home, [READ, send_step()], "sent",
                   permalink="https://example.com/slack/archives/C0000000001/p1")
            result = send_item(paths, cfg, item_id)
            self.assertEqual(result.outcome, "sent", result.message)
            item = store.load_items()["items"][0]
            self.assertEqual(item["status"], "sent")
            self.assertEqual(item["sent"]["permalink"], "https://example.com/slack/archives/C0000000001/p1")
            sent = events(paths, "sent")
            self.assertEqual(len(sent), 1)
            self.assertTrue(sent[0]["matches_approval"])
            argv = json.loads((send_runs(paths)[-1] / "fake-argv.json").read_text())
            allowed = set(argv[argv.index("--allowedTools") + 1].split(","))
            self.assertEqual(allowed, {"Read", SEND, THREAD, CHANNEL})
            denied = argv[argv.index("--disallowedTools") + 1].split(",")
            for tool in ("mcp__claude_ai_Slack__slack_send_message_draft",
                         "mcp__claude_ai_Slack__slack_schedule_message",
                         "mcp__claude_ai_Gmail__send_message"):
                self.assertIn(tool, denied)

    def test_changed_text_is_blocked(self):
        with TempHome() as home:
            paths, cfg, store, item_id = seed(home)
            script(home, [READ, send_step(TEXT + " Thanks!")], "error", note="blocked")
            result = send_item(paths, cfg, item_id)
            self.assertEqual(result.outcome, "error")
            self.assertEqual(store.load_items()["items"][0]["status"], "awaiting_choice")
            self.assertEqual(events(paths, "sent"), [])

    def test_extra_arguments_are_blocked(self):
        with TempHome() as home:
            paths, cfg, store, item_id = seed(home)
            script(home, [send_step(reply_broadcast=True)], "error")
            self.assertEqual(send_item(paths, cfg, item_id).outcome, "error")
            self.assertEqual(store.load_items()["items"][0]["status"], "awaiting_choice")

    def test_only_one_send(self):
        with TempHome() as home:
            paths, cfg, store, item_id = seed(home)
            script(home, [send_step(), send_step()], "sent")
            self.assertEqual(send_item(paths, cfg, item_id).outcome, "sent")
            log = [json.loads(line) for line in (send_runs(paths)[-1] / "guard.log").read_text().splitlines()]
            self.assertEqual([e["allowed"] for e in log if e["tool"] == SEND], [True, False])

    def test_stale_conversation_is_not_sent(self):
        with TempHome() as home:
            paths, cfg, store, item_id = seed(home)
            script(home, [READ], "stale", note="a new question arrived")
            result = send_item(paths, cfg, item_id)
            self.assertEqual(result.outcome, "stale")
            self.assertIn("moved on", result.message)
            self.assertEqual(store.load_items()["items"][0]["status"], "awaiting_choice")

    def test_already_answered_closes(self):
        with TempHome() as home:
            paths, cfg, store, item_id = seed(home)
            script(home, [READ], "already_answered")
            self.assertEqual(send_item(paths, cfg, item_id).outcome, "already_answered")
            self.assertEqual(store.load_items()["items"][0]["status"], "answered")

    def test_tool_log_beats_the_models_story(self):
        with TempHome() as home:
            paths, cfg, store, item_id = seed(home)
            script(home, [READ], "sent")
            self.assertEqual(send_item(paths, cfg, item_id).outcome, "error")
            self.assertEqual(store.load_items()["items"][0]["status"], "awaiting_choice")
        with TempHome() as home:
            paths, cfg, store, item_id = seed(home)
            script(home, [send_step()], "error", note="confused")
            self.assertEqual(send_item(paths, cfg, item_id).outcome, "sent")
            self.assertEqual(store.load_items()["items"][0]["status"], "sent")

    def test_one_send_at_a_time(self):
        from alfred.state import DirLock

        with TempHome() as home:
            paths, cfg, store, item_id = seed(home)
            with DirLock(paths.state_dir / "send.lock").acquire():
                result = send_item(paths, cfg, item_id)
            self.assertIn("Another send", result.message)
            self.assertEqual(send_runs(paths), [])

    def test_open_question_must_be_answered_first(self):
        with TempHome() as home:
            paths, cfg, store, item_id = seed(home, text="Sure, [which day works?]", needs_input=True)
            result = send_item(paths, cfg, item_id)
            self.assertIn("question for you", result.message)
            self.assertEqual(send_runs(paths), [])

    def test_direct_message_reply_has_no_thread(self):
        with TempHome() as home:
            paths, cfg, store, item_id = seed(home, thread_ts=None)
            dm = {"tool": SEND, "input": {"channel_id": "C0000000001", "message": TEXT}}
            script(home, [dict(send_step(), input=dict(send_step()["input"])), dm], "sent")
            self.assertEqual(send_item(paths, cfg, item_id).outcome, "sent")
            log = [json.loads(line) for line in (send_runs(paths)[-1] / "guard.log").read_text().splitlines()]
            self.assertEqual([e["allowed"] for e in log if e["tool"] == SEND], [False, True])


class ReviewLearningTest(unittest.TestCase):
    def test_send_key_dismiss_reason_and_edits(self):
        from test_review_and_watch import FakeActions, ScriptedTerminal

        with TempHome() as home:
            paths, cfg, store, item_id = seed(home)

            class Actions(FakeActions):
                calls = []

                @classmethod
                def send(cls, paths_, cfg_, ref):
                    cls.calls.append(ref)
                    return type("R", (), {"message": "Sent.", "permalink": "https://example.com/p"})()

            term = ScriptedTerminal(keys=["s"])
            review.run_review(paths, cfg, term, Actions)
            self.assertEqual(Actions.calls, [item_id])
            self.assertIn("Sent.  https://example.com/p", term.output)

        with TempHome() as home:
            paths, cfg, store, item_id = seed(home, text="Sure, [which day works?]", needs_input=True)
            FakeActions.edited_to = "Sure, Thursday works."
            term = ScriptedTerminal(keys=["e", "x"], answers=["Release-bot threads never need me"])
            review.run_review(paths, cfg, term, FakeActions)
            FakeActions.edited_to = None
            item = store.load_items()["items"][0]
            self.assertFalse(item["draft"]["needs_input"])
            self.assertEqual(item["status"], "dismissed")
            prefs = paths.preferences_file.read_text()
            self.assertIn("- Release-bot threads never need me (from a dismissed slack item", prefs)
            voice = [json.loads(line) for line in paths.voice_file.read_text().splitlines()]
            self.assertEqual(voice[-1]["after"], "Sure, Thursday works.")

            # The next check shows the edit to the drafter.
            (paths.config_file).write_text("[alfred]\nharness = claude\n[source.slack]\nenabled = yes\n"
                                           "[source.gmail]\nenabled = no\n")
            home.set(FAKE_CLAUDE_SCRIPT=str(FIXTURES / "check-script.json"))
            run_check(paths, config_mod.load(paths.config_file))
            run_dir = sorted(d for d in paths.runs_dir.iterdir() if d.name.endswith("-check"))[-1]
            shown = json.loads((run_dir / "VOICE.json").read_text())
            self.assertEqual(shown[-1]["after"], "Sure, Thursday works.")


if __name__ == "__main__":
    unittest.main()
