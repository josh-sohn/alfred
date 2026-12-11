"""Sending one approved Slack reply, against the fake harness with the real guard. Synthetic."""

import json
import os
import signal
import subprocess
import sys
import time
import unittest
from unittest import mock

import helpers  # noqa: F401
from helpers import FIXTURES, REPO, TempHome, alfred_signals, item_view, press, process_gone, signal_when

from alfred import config as config_mod
from alfred import merge
from alfred.render import render_list
from alfred.send import send_item
from alfred.state import Store, iso, now_utc, write_json

SEND = "mcp__claude_ai_Slack__slack_send_message"
THREAD = "mcp__claude_ai_Slack__slack_read_thread"
CHANNEL = "mcp__claude_ai_Slack__slack_read_channel"
TEXT = "Yes, I'll review it by Thursday."


def seed(home, thread_ts="1700000000.000100", text=TEXT, needs_input=False, channel="C0000000001"):
    paths = home.paths()
    paths.ensure()
    paths.config_file.write_text("[alfred]\nharness = claude\n")
    tools = json.loads((FIXTURES / "claude-tools.json").read_text())
    write_json(paths.tools_cache, {"harness": "claude", "at": iso(now_utc()), "tools": tools["tools"]})
    refs = {"channel_id": channel}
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
    return paths, config_mod.load(paths.config_file), store, store.load_items()["items"][0]


def change_draft(store, item, **fields):
    """What a check finishing in the background does to the stored item."""
    def change(doc):
        target = merge.find(doc, item["id"])
        target["draft"]["text"] = fields.get("text", target["draft"]["text"])
        target["refs"].update(fields.get("refs", {}))
    store.update_items(change)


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


def send_let_through(paths):
    return any(
        any(json.loads(line) == {"allowed": True, "tool": SEND}
            for line in (run / "guard.log").read_text().splitlines() if line.startswith("{"))
        for run in send_runs(paths) if (run / "guard.log").exists())


SEND_IN_A_CHILD = """
import sys
sys.path.insert(0, sys.argv[1])
from alfred import config
from alfred.paths import Paths
from alfred.send import send_item
from alfred.state import Store
paths = Paths.from_env()
send_item(paths, config.load(paths.config_file), Store(paths).load_items()["items"][0])
"""


def awaiting_choice(store):
    return [item for item in merge.visible(store.load_items()) if item["status"] == "awaiting_choice"]


def events(paths, kind):
    lines = paths.events_file.read_text().splitlines() if paths.events_file.exists() else []
    return [e for e in map(json.loads, lines) if e["event"] == kind]


class SendTest(unittest.TestCase):
    def test_sends_exactly_the_approved_text(self):
        with TempHome() as home:
            paths, cfg, store, shown = seed(home)
            script(home, [READ, send_step()], "sent",
                   permalink="https://example.com/slack/archives/C0000000001/p1")
            result = send_item(paths, cfg, shown)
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
            paths, cfg, store, shown = seed(home)
            script(home, [READ, send_step(TEXT + " Thanks!")], "error", note="blocked")
            result = send_item(paths, cfg, shown)
            self.assertEqual(result.outcome, "error")
            item = store.load_items()["items"][0]
            self.assertEqual((item["status"], item["sent"]), ("awaiting_choice", None))
            self.assertEqual(events(paths, "sent"), [])

    def test_extra_arguments_are_blocked(self):
        with TempHome() as home:
            paths, cfg, store, shown = seed(home)
            script(home, [send_step(reply_broadcast=True)], "error")
            self.assertEqual(send_item(paths, cfg, shown).outcome, "error")
            self.assertEqual(store.load_items()["items"][0]["status"], "awaiting_choice")

    def test_only_one_send(self):
        with TempHome() as home:
            paths, cfg, store, shown = seed(home)
            script(home, [send_step(), send_step()], "sent")
            self.assertEqual(send_item(paths, cfg, shown).outcome, "sent")
            log = [json.loads(line) for line in (send_runs(paths)[-1] / "guard.log").read_text().splitlines()]
            self.assertEqual([e["allowed"] for e in log if e["tool"] == SEND], [True, False])

    def test_stale_conversation_is_not_sent(self):
        with TempHome() as home:
            paths, cfg, store, shown = seed(home)
            script(home, [READ], "stale", note="a new question arrived")
            result = send_item(paths, cfg, shown)
            self.assertEqual(result.outcome, "stale")
            self.assertIn("moved on", result.message)
            self.assertEqual(store.load_items()["items"][0]["status"], "awaiting_choice")

    def test_already_answered_closes(self):
        with TempHome() as home:
            paths, cfg, store, shown = seed(home)
            script(home, [READ], "already_answered")
            self.assertEqual(send_item(paths, cfg, shown).outcome, "already_answered")
            self.assertEqual(store.load_items()["items"][0]["status"], "answered")

    def test_tool_log_beats_the_models_story(self):
        with TempHome() as home:
            paths, cfg, store, shown = seed(home)
            script(home, [READ], "sent")
            self.assertEqual(send_item(paths, cfg, shown).outcome, "error")
            self.assertEqual(store.load_items()["items"][0]["status"], "awaiting_choice")
        with TempHome() as home:
            paths, cfg, store, shown = seed(home)
            script(home, [send_step()], "error", note="confused")
            self.assertEqual(send_item(paths, cfg, shown).outcome, "sent")
            self.assertEqual(store.load_items()["items"][0]["status"], "sent")

    def test_one_send_at_a_time(self):
        from alfred.state import DirLock

        with TempHome() as home:
            paths, cfg, store, shown = seed(home)
            with DirLock(paths.state_dir / "send.lock").acquire():
                result = send_item(paths, cfg, shown)
            self.assertIn("Another send", result.message)
            self.assertEqual(send_runs(paths), [])

    def test_open_question_must_be_answered_first(self):
        with TempHome() as home:
            paths, cfg, store, shown = seed(home, text="Sure, [which day works?]", needs_input=False)
            result = send_item(paths, cfg, shown)
            self.assertIn("question for you", result.message)
            self.assertEqual(send_runs(paths), [])

    def test_direct_message_reply_has_no_thread(self):
        with TempHome() as home:
            paths, cfg, store, shown = seed(home, thread_ts=None)
            dm = {"tool": SEND, "input": {"channel_id": "C0000000001", "message": TEXT}}
            script(home, [dict(send_step(), input=dict(send_step()["input"])), dm], "sent")
            self.assertEqual(send_item(paths, cfg, shown).outcome, "sent")
            log = [json.loads(line) for line in (send_runs(paths)[-1] / "guard.log").read_text().splitlines()]
            self.assertEqual([e["allowed"] for e in log if e["tool"] == SEND], [False, True])


    def test_draft_changed_after_it_was_shown_is_not_sent(self):
        for change in ({"text": "Something you never saw."},
                       {"refs": {"thread_ts": "1700000000.000999"}}):
            with TempHome() as home:
                paths, cfg, store, shown = seed(home)
                change_draft(store, shown, **change)
                script(home, [READ, send_step("Something you never saw."), send_step()], "sent")
                result = send_item(paths, cfg, shown)
                self.assertEqual(result.outcome, "changed", result.message)
                self.assertEqual(send_runs(paths), [])
                self.assertEqual(store.load_items()["items"][0]["status"], "awaiting_choice")

    def test_destination_must_be_the_conversation_the_item_answers(self):
        with TempHome() as home:
            paths, cfg, store, shown = seed(home, channel="C0000000009")
            script(home, [send_step(channel_id="C0000000009")], "sent")
            result = send_item(paths, cfg, shown)
            self.assertIn("does not match", result.message)
            self.assertEqual(send_runs(paths), [])

    def test_a_send_killed_outright_before_it_settles_stays_possibly_sent(self):
        with TempHome() as home:
            paths, cfg, store, shown = seed(home)
            script(home, [READ, dict(send_step(), pause=60)])
            child = subprocess.Popen([sys.executable, "-c", SEND_IN_A_CHILD, str(REPO)])
            deadline = time.monotonic() + 30
            while not send_let_through(paths) and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(send_let_through(paths))
            child.kill()
            child.wait()
            os.kill(int((send_runs(paths)[-1] / "fake-pid").read_text()), signal.SIGKILL)
            item = store.load_items()["items"][0]
            self.assertEqual(item["status"], "waiting_on_you")
            self.assertIs(item["sent"]["confirmed"], False)
            self.assertEqual(awaiting_choice(store), [])
            again = send_item(paths, cfg, item)
            self.assertIn("may already have gone", again.message)
            self.assertEqual(len(send_runs(paths)), 1)

    def test_a_send_cut_off_by_sigterm_is_stopped_marked_possibly_sent_and_alfred_exits(self):
        with TempHome() as home, alfred_signals():
            paths, cfg, store, shown = seed(home)
            script(home, [READ, dict(send_step(), pause=60)])
            signal_when(lambda: send_let_through(paths), signal.SIGTERM, times=2)
            with self.assertRaises(KeyboardInterrupt):
                send_item(paths, cfg, shown)
            pid = int((send_runs(paths)[-1] / "fake-pid").read_text())
            self.assertTrue(process_gone(pid))
            item = store.load_items()["items"][0]
            self.assertEqual(item["status"], "waiting_on_you")
            self.assertIs(item["sent"]["confirmed"], False)

    def test_ctrl_c_during_a_send_settles_it_and_returns(self):
        def read_let_through():
            return any(THREAD in (run / "guard.log").read_text()
                       for run in send_runs(paths) if (run / "guard.log").exists())

        with TempHome() as home:
            paths, cfg, store, shown = seed(home)
            script(home, [dict(READ, pause=60), send_step()])
            signal_when(read_let_through, signal.SIGINT)
            result = send_item(paths, cfg, shown)
            self.assertEqual((result.outcome, result.message), ("error", "Not sent: stopped"))
            item = store.load_items()["items"][0]
            self.assertEqual((item["status"], item["sent"]), ("awaiting_choice", None))
        with TempHome() as home:
            paths, cfg, store, shown = seed(home)
            script(home, [READ, dict(send_step(), pause=60)])
            signal_when(lambda: send_let_through(paths), signal.SIGINT)
            result = send_item(paths, cfg, shown)
            self.assertEqual(result.outcome, "unknown", result.message)
            item = store.load_items()["items"][0]
            self.assertEqual(item["status"], "waiting_on_you")
            self.assertIs(item["sent"]["confirmed"], False)

    def test_an_item_closed_while_its_send_ran_stays_closed(self):
        from alfred import cli
        from alfred.harness import claude

        real_run = claude.run
        for status, close in (
                ("answered", lambda paths, store, item: store.update_items(lambda doc: merge.apply_result(
                    doc, {"upsert": [], "close": [{"key": item["key"], "reason": "answered"}], "skip": [],
                          "sources": []}, iso(now_utc()), iso(now_utc())))),
                ("done", lambda paths, store, item: cli._set(paths, item["id"], "done"))):
            with TempHome() as home:
                paths, cfg, store, shown = seed(home)
                script(home, [READ], "stale", note="a new question arrived")

                def run_while_closing(*args, **kwargs):
                    close(paths, store, shown)
                    return real_run(*args, **kwargs)

                with mock.patch.object(claude, "run", run_while_closing):
                    result = send_item(paths, cfg, shown)
                self.assertEqual(result.outcome, "stale")
                item = store.load_items()["items"][0]
                self.assertEqual((item["status"], item["sent"]), (status, None), status)

    def test_send_that_may_have_gone_is_not_offered_again(self):
        with TempHome() as home:
            paths, cfg, store, shown = seed(home)
            script(home, [READ, dict(send_step(), die=True)])
            result = send_item(paths, cfg, shown)
            self.assertEqual(result.outcome, "unknown", result.message)
            self.assertIn("may have been sent", result.message)
            item = store.load_items()["items"][0]
            self.assertEqual(item["status"], "waiting_on_you")
            self.assertEqual(awaiting_choice(store), [])
            self.assertEqual(len(events(paths, "send_unknown")), 1)
            doc = store.load_items()
            self.assertIn("may have been sent", render_list(doc, {}, now_utc()))
            self.assertNotIn("you're sending it", render_list(doc, {}, now_utc()))
            self.assertIn("may have been sent already", item_view(doc["items"][0]))

            # Offered again later (say a check reopened it): s must not send it blindly.
            store.update_items(lambda d: d["items"][0].update(status="awaiting_choice"))
            script(home, [READ, send_step()], "sent")
            again = send_item(paths, cfg, store.load_items()["items"][0])
            self.assertIn("may already have gone", again.message)
            self.assertEqual(len(send_runs(paths)), 1)
            self.assertEqual(events(paths, "sent"), [])


class AppSendTest(unittest.TestCase):
    def test_option_1_sends_what_was_shown_and_reshows_a_changed_draft(self):
        from alfred.app.app import App, Effects

        new_text = "Thursday works, thanks."
        with TempHome() as home:
            paths, cfg, store, item = seed(home)
            script(home, [READ, send_step(new_text)], "sent")

            class Shown(Effects):
                texts = []

                @classmethod
                def send(cls, paths_, cfg_, shown, cancel):
                    cls.texts.append(shown["draft"]["text"])
                    if len(cls.texts) == 1:  # a check merges a new draft while the person reads
                        change_draft(store, item, text=new_text)
                    return Effects.send(paths_, cfg_, shown, cancel)

            app = App(paths, cfg, effects=Shown)
            press(app, "enter", "r", "1")
            self.assertEqual((app.screen, app.toast[1]), ("respond", "warn"))
            self.assertIn("changed since it was shown", app.toast[0])
            self.assertIn(new_text, " ".join(app.render(115, 30).text().split()))
            press(app, "1")
            self.assertEqual(Shown.texts, [TEXT, new_text])
            self.assertEqual(len(send_runs(paths)), 1)
            self.assertEqual([e["text"] for e in events(paths, "sent")], [new_text])
            self.assertEqual(store.load_items()["items"][0]["status"], "sent")
            self.assertEqual((app.screen, app.rows), ("list", []))
            self.assertIn("off the list", app.toast[0])

    def test_a_draft_stored_by_an_older_alfred_is_sent_as_the_screen_shows_it(self):
        from alfred.app.app import App

        # The version before kept characters this Python cannot name, which the screen hides.
        stored = TEXT.replace("review", "\ufdd0 review") + " \ufdd0"
        with TempHome() as home:
            paths, cfg, store, item = seed(home)
            change_draft(store, item, text=stored)
            script(home, [READ, send_step(stored), send_step(TEXT)], "sent")
            app = App(paths, cfg)
            press(app, "enter", "r")
            self.assertIn(TEXT, " ".join(app.render(115, 30).text().split()))
            press(app, "1")
            self.assertEqual([e["text"] for e in events(paths, "sent")], [TEXT])
            self.assertEqual(store.load_items()["items"][0]["status"], "sent")


class SessionSendTest(unittest.TestCase):
    """Sending a chat reply from the session: one `alfred send` command carrying the item and the
    exact text, which the guard always puts to the person, and which sends only that stored
    draft, through the same guarded send session, once."""

    def alfred_send(self, home, item_id, text):
        return subprocess.run([sys.executable, str(REPO / "bin" / "alfred"), "send", item_id, "--text", text],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=dict(os.environ, **home.env(
                                  FAKE_CLAUDE_SCRIPT=os.environ.get("FAKE_CLAUDE_SCRIPT", ""))),
                              universal_newlines=True)

    def session_command(self, item_id, text):
        from alfred import session

        return "%s %s --text '%s'" % (session.send_command(), item_id, text.replace("'", "'\\''"))

    def test_the_guard_always_asks_and_allows_only_one_quoted_text(self):
        from test_session import guard_answer, started

        with TempHome() as home:
            paths, cfg, store, item = seed(home)
            started(paths)
            command = self.session_command(item["id"], TEXT)
            self.assertIn("I'\\''ll", command)
            self.assertEqual(guard_answer(paths, "Bash", {"command": command, "timeout": 600000}), (0, "ask"))
            prefix = command.split(" --text ")[0]
            for bad in (command + "; true", command + " && true", prefix + ' --text "x"',
                        prefix + " --text 'x' 'y'", prefix + " --text 'x", prefix + " --text $(id)",
                        prefix + " $(id) --text 'x'", prefix):
                with self.subTest(bad=bad):
                    self.assertEqual(guard_answer(paths, "Bash", {"command": bad})[0], 2)

    def test_a_send_is_refused_unprompted(self):
        from alfred.harness import claude
        from test_session import started

        with TempHome() as home:
            paths, cfg, store, item = seed(home)
            started(paths)
            script(home, [{"tool": "Bash", "input": {"command": self.session_command(item["id"], TEXT)}}])
            outcome = claude.run(paths.session_work, "synthetic", allow=[], deny=[],
                                 guard_rules=paths.session_dir / "guard-rules.json", tools="Bash")
            self.assertEqual(outcome.denials, ["Bash"])  # "ask", and nobody here to say yes
            self.assertEqual(send_runs(paths), [])
            self.assertEqual(store.load_items()["items"][0]["status"], "awaiting_choice")

    def test_a_text_that_differs_from_the_stored_draft_is_not_sent(self):
        with TempHome() as home:
            paths, cfg, store, item = seed(home)
            script(home, [READ, send_step("Something else.")], "sent")
            proc = self.alfred_send(home, item["id"], "Something else.")
            self.assertEqual(proc.returncode, 1)
            self.assertIn("Not sent: that text is not the reply Alfred holds", proc.stdout)
            self.assertEqual(send_runs(paths), [])
            self.assertEqual(store.load_items()["items"][0]["status"], "awaiting_choice")

    def test_an_approved_send_happens_once(self):
        with TempHome() as home:
            paths, cfg, store, item = seed(home)
            script(home, [READ, send_step()], "sent",
                   permalink="https://example.com/slack/archives/C0000000001/p1")
            proc = self.alfred_send(home, item["id"], TEXT)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertTrue(proc.stdout.startswith("Sent."), proc.stdout)
            self.assertEqual(store.load_items()["items"][0]["status"], "sent")
            again = self.alfred_send(home, item["id"], TEXT)
            self.assertEqual(again.returncode, 1)
            self.assertEqual(len(send_runs(paths)), 1)
            self.assertEqual(len(events(paths, "sent")), 1)


if __name__ == "__main__":
    unittest.main()
