"""A check end to end against the fake harness: real guard, real merge, synthetic data."""

import json
import subprocess
import sys
import unittest

import helpers  # noqa: F401
from helpers import FIXTURES, TempHome

from alfred import config as config_mod
from alfred import merge
from alfred.check import run_check
from alfred.paths import REPO_DIR
from alfred.render import render_list
from alfred.state import Busy, DirLock, Store, now_utc, read_json


def setup(home, script=None):
    paths = home.paths()
    paths.ensure()
    (paths.config_file).write_text((REPO_DIR / "templates" / "config.ini").read_text())
    (paths.preferences_file).write_text("# My preferences\n\n## Watched channels\n\n- #example-launch\n")
    (paths.style_dir / "voice.md").write_text("Short sentences. Synthetic style guide.\n")
    if script is not None:
        path = home.root / "script.json"
        path.write_text(json.dumps(script))
        home.set(FAKE_CLAUDE_SCRIPT=str(path))
    return paths, config_mod.load(paths.config_file)


def last_run(paths):
    return sorted(d for d in paths.runs_dir.iterdir() if d.name.endswith("-check"))[-1]


def guard_code(run_dir, tool, tool_input):
    """What the guard, with the rules a check wrote, answers for one call (0 runs, 2 refused)."""
    event = json.dumps({"tool_name": tool, "tool_input": tool_input}).encode()
    return subprocess.run([sys.executable, "-I", str(REPO_DIR / "alfred" / "guard.py"),
                           str(run_dir / "guard-rules.json")], input=event,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE).returncode


UPDATE = "mcp__claude_ai_Gmail__update_draft"
CREATE = "mcp__claude_ai_Gmail__create_draft"
GET_DRAFT = "mcp__claude_ai_Gmail__get_draft"
CREATED = json.dumps({"id": "r0000001", "threadId": "t0000001"})
MAIL_KEY = "gmail:t0000001"


def gmail_row(paths):
    shown = render_list(Store(paths).load_items(), {}, now_utc())
    lines = shown.splitlines()
    at = [i for i, line in enumerate(lines) if "Confirm Thursday" in line][0]
    return lines[at], " ".join(line.strip() for line in lines[at + 1:at + 3])


def new_mail_check(home, script, steps, claimed):
    """The next check: new mail on the thread, the given tool steps, and a reported draft id."""
    script = json.loads(json.dumps(script))
    script["steps"] = steps
    gmail = script["structured"]["upsert"][1]
    gmail["last_activity"] = "m0000002"
    gmail["draft"].update(gmail_draft_id=claimed, text="A second reply.")
    path = home.root / "next.json"
    path.write_text(json.dumps(script))
    home.set(FAKE_CLAUDE_SCRIPT=str(path))


class CheckTest(unittest.TestCase):
    def test_check_end_to_end(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            home.set(FAKE_CLAUDE_SCRIPT=str(FIXTURES / "check-script.json"))
            report = run_check(paths, cfg)
            self.assertTrue(report.ok, report.error)
            self.assertEqual(len(report.summary.new), 2)
            store = Store(paths)
            items = {item["source"]: item for item in store.load_items()["items"]}
            self.assertEqual(items["slack"]["status"], "awaiting_choice")
            self.assertEqual(items["gmail"]["status"], "open")
            self.assertEqual(items["gmail"]["draft"]["gmail_draft_id"], "r0000001")

            run_dir = last_run(paths)
            argv = json.loads((run_dir / "fake-argv.json").read_text())
            allowed = argv[argv.index("--allowedTools") + 1].split(",")
            denied = argv[argv.index("--disallowedTools") + 1].split(",")
            self.assertIn("mcp__claude_ai_Gmail__create_draft", allowed)
            for tool in ("mcp__claude_ai_Slack__slack_send_message",
                         "mcp__claude_ai_Gmail__send_message", "mcp__claude_ai_Gmail__delete_draft",
                         "mcp__claude_ai_Slack__slack_send_message_draft", "mcp__claude_ai_Notes__search"):
                self.assertIn(tool, denied)
                self.assertNotIn(tool, allowed)

            guard_log = [json.loads(line) for line in (run_dir / "guard.log").read_text().splitlines()]
            decisions = [(entry["tool"], entry["allowed"]) for entry in guard_log]
            self.assertIn(("Read", False), decisions)  # /etc/hosts is outside the run folder
            self.assertIn(("mcp__claude_ai_Gmail__create_draft", False), decisions)  # not a reply
            self.assertIn(("mcp__claude_ai_Gmail__create_draft", True), decisions)
            self.assertNotIn("mcp__claude_ai_Slack__slack_send_message", [t for t, _ in decisions])

            context = json.loads((run_dir / "context.json").read_text())
            self.assertEqual({s["name"] for s in context["sources"]}, {"slack", "gmail"})
            self.assertIn("Synthetic style guide", (run_dir / "STYLE.md").read_text())
            self.assertIn("#example-launch", (run_dir / "PREFERENCES.md").read_text())

            seen = store.load_seen()
            self.assertEqual(seen["keys"]["slack:C0000000002:1700000000.000200"]["verdict"], "skip")
            self.assertIn("cursor", seen["sources"]["slack"])
            status = store.load_status()
            self.assertEqual(status["consecutive_failures"], 0)

            # A second check passes the open items back and closes the answered one.
            script = json.loads((FIXTURES / "check-script.json").read_text())
            script["steps"] = []
            script["structured"]["upsert"] = []
            script["structured"]["close"] = [{"key": "gmail:t0000001", "reason": "answered"}]
            path = home.root / "second.json"
            path.write_text(json.dumps(script))
            home.set(FAKE_CLAUDE_SCRIPT=str(path))
            report = run_check(paths, cfg)
            self.assertTrue(report.ok, report.error)
            open_items = json.loads((last_run(paths) / "open-items.json").read_text())
            self.assertEqual(len(open_items), 2)
            items = {item["source"]: item for item in store.load_items()["items"]}
            self.assertEqual(items["gmail"]["status"], "answered")
            # Alfred never changes a mail draft it made, so no check may update one.
            argv = json.loads((last_run(paths) / "fake-argv.json").read_text())
            self.assertIn(UPDATE, argv[argv.index("--disallowedTools") + 1].split(","))
            self.assertEqual(guard_code(last_run(paths), UPDATE, {"draftId": "r0000001",
                                                                  "body": "synthetic"}), 2)

    def test_only_draft_ids_alfred_created_are_trusted(self):
        with TempHome() as home:
            script = json.loads((FIXTURES / "check-script.json").read_text())
            gmail = script["structured"]["upsert"][1]
            # The person's own draft, seen while reading, claimed as if Alfred had made it.
            gmail["draft"]["gmail_draft_id"] = "r0000077"
            gmail["draft"]["url"] = "https://example.com/mail/draft/r0000077"
            paths, cfg = setup(home, script)
            report = run_check(paths, cfg)
            self.assertTrue(report.ok, report.error)
            store = Store(paths)
            items = {item["source"]: item for item in store.load_items()["items"]}
            self.assertEqual(items["gmail"]["draft"]["gmail_draft_id"], "")

            # Claiming it again in a later check does not make it Alfred's.
            script["steps"] = []
            path = home.root / "second.json"
            path.write_text(json.dumps(script))
            home.set(FAKE_CLAUDE_SCRIPT=str(path))
            self.assertTrue(run_check(paths, cfg).ok)
            items = {item["source"]: item for item in store.load_items()["items"]}
            self.assertEqual(items["gmail"]["draft"]["gmail_draft_id"], "")

    def test_draft_id_must_be_the_create_answers_id_not_text_in_it(self):
        # The connector answers in MCP text blocks and echoes the body, which a message talked
        # the model into filling with the id of the person's own draft.
        answer = json.dumps({"id": "r0000001", "threadId": "t0000001",
                             "message": {"body": "Thursday works. r0000077"}})
        for claimed, kept in (("r0000077", ""), ("r0000001", "r0000001")):
            with TempHome() as home:
                script = json.loads((FIXTURES / "check-script.json").read_text())
                script["steps"][-1]["response"] = [{"type": "text", "text": answer}]
                script["structured"]["upsert"][1]["draft"]["gmail_draft_id"] = claimed
                paths, cfg = setup(home, script)
                self.assertTrue(run_check(paths, cfg).ok)
                items = {item["source"]: item for item in Store(paths).load_items()["items"]}
                self.assertEqual(items["gmail"]["draft"]["gmail_draft_id"], kept)

    def test_mail_drafts_take_only_a_plain_reply(self):
        create = "mcp__claude_ai_Gmail__create_draft"
        reply = {"replyToMessageId": "m0000001", "to": ["pat@example.com"], "subject": "Re: Sync",
                 "body": "Thursday at 10 works."}
        extras = [{"bcc": ["someone@example.com"]}, {"cc": ["someone@example.com"]},
                  {"htmlBody": "<p>Thursday at 10 works.</p>"}, {"attachments": ["synthetic.pdf"]},
                  {"includeSignature": True}]
        with TempHome() as home:
            script = json.loads((FIXTURES / "check-script.json").read_text())
            script["steps"] = [{"tool": create, "input": dict(reply, **extra), "response": "{}"}
                               for extra in extras]
            script["steps"].append({"tool": create, "input": reply, "response": CREATED})
            paths, cfg = setup(home, script)
            self.assertTrue(run_check(paths, cfg).ok)
            log = [json.loads(line) for line in (last_run(paths) / "guard.log").read_text().splitlines()]
            self.assertEqual([e["allowed"] for e in log if e["tool"] == create],
                             [False] * len(extras) + [True])

    def test_list_shows_the_mail_draft_the_tool_call_wrote_and_when_it_is_out_of_date(self):
        with TempHome() as home:
            script = json.loads((FIXTURES / "check-script.json").read_text())
            script["steps"] = [{"tool": "mcp__claude_ai_Gmail__create_draft", "input": {
                "replyToMessageId": "m0000001", "to": ["pat@example.com", "sam@example.com"],
                "subject": "Re: Sync", "body": "Thursday at 10 works. Bringing the numbers."},
                "response": CREATED}]
            script["structured"]["upsert"][1]["draft"]["text"] = "Thursday at 10 works."
            paths, cfg = setup(home, script)
            self.assertTrue(run_check(paths, cfg).ok)
            items = {item["source"]: item for item in Store(paths).load_items()["items"]}
            draft = items["gmail"]["draft"]
            self.assertEqual(draft["text"], "Thursday at 10 works. Bringing the numbers.")
            self.assertEqual(draft["recipients"], ["pat@example.com", "sam@example.com"])
            shown = render_list(Store(paths).load_items(), {}, now_utc())
            row = [line for line in shown.splitlines() if "Confirm Thursday" in line][0]
            self.assertTrue(row.endswith("draft in Gmail"), row)
            self.assertIn("Gmail draft to pat@example.com, sam@example.com\n", shown + "\n")

            # New mail on the thread: the session may not touch the draft, and the list says the
            # draft was written before that mail. Text reported without a write changes nothing.
            script["steps"] = [{"tool": UPDATE, "input": {"draftId": "r0000001", "body": "New text."}}]
            script["structured"]["upsert"][1]["draft"]["text"] = "Text that is not in the mailbox."
            script["structured"]["upsert"][1]["last_activity"] = "m0000002"
            path = home.root / "second.json"
            path.write_text(json.dumps(script))
            home.set(FAKE_CLAUDE_SCRIPT=str(path))
            self.assertTrue(run_check(paths, cfg).ok)
            items = {item["source"]: item for item in Store(paths).load_items()["items"]}
            self.assertEqual(items["gmail"]["draft"]["text"], "Thursday at 10 works. Bringing the numbers.")
            argv = json.loads((last_run(paths) / "fake-argv.json").read_text())
            self.assertNotIn(UPDATE, argv[argv.index("--allowedTools") + 1].split(","))
            self.assertEqual(guard_code(last_run(paths), UPDATE, {"draftId": "r0000001"}), 2)
            shown = render_list(Store(paths).load_items(), {}, now_utc())
            row = [line for line in shown.splitlines() if "Confirm Thursday" in line][0]
            self.assertTrue(row.endswith("draft out of date"), row)
            self.assertIn("Gmail draft to pat@example.com, sam@example.com, written before the latest",
                          " ".join(line.strip() for line in shown.splitlines()))

    def test_a_thread_keeps_one_alfred_draft_whatever_its_status(self):
        # The recorded draft still exists. Even if the session reads it and then creates
        # another, the item keeps its one draft and says newer mail came after it.
        second = {"tool": CREATE, "input": {"replyToMessageId": "m0000002", "to": ["pat@example.com"],
                                            "body": "A second reply."},
                  "response": json.dumps({"id": "r0000002", "threadId": "t0000001"})}
        for status in ("stale", "dismissed", "open"):
            with TempHome() as home:
                paths, cfg = setup(home)
                home.set(FAKE_CLAUDE_SCRIPT=str(FIXTURES / "check-script.json"))
                self.assertTrue(run_check(paths, cfg).ok)
                store = Store(paths)
                if status != "open":
                    store.update_items(lambda doc: merge.set_status(doc, MAIL_KEY, status, "2000-01-01T00:00:00Z"))
                script = json.loads((FIXTURES / "check-script.json").read_text())
                new_mail_check(home, script, [{"tool": GET_DRAFT, "input": {"draftId": "r0000001"},
                                               "response": CREATED}, second], "r0000002")
                self.assertTrue(run_check(paths, cfg).ok)
                run_dir = last_run(paths)
                self.assertEqual(json.loads((run_dir / "drafts.json").read_text()), {MAIL_KEY: "r0000001"})
                item = merge.find(store.load_items(), MAIL_KEY)
                self.assertEqual(item["status"], "open", status)
                self.assertEqual(item["draft"]["gmail_draft_id"], "r0000001")
                self.assertEqual(item["draft"]["text"], "Thursday at 10 works.")
                row, line = gmail_row(paths)
                self.assertTrue(row.endswith("draft out of date"), row)
                self.assertIn("written before the latest mail", line)
                # The session may read only drafts Alfred made.
                self.assertEqual(guard_code(run_dir, GET_DRAFT, {"draftId": "r0000001"}), 0)
                self.assertEqual(guard_code(run_dir, GET_DRAFT, {"draftId": "r0000077"}), 2)

    def test_a_draft_that_is_gone_is_replaced_and_a_failed_read_changes_nothing(self):
        second = {"tool": CREATE, "input": {"replyToMessageId": "m0000002", "to": ["sam@example.com"],
                                            "body": "A second reply."},
                  "response": json.dumps({"id": "r0000002", "threadId": "t0000001"})}
        for answer, kept in (("404 Requested entity was not found.", "r0000002"),
                             ("500 Backend error. Try again later.", "r0000001")):
            with TempHome() as home:
                paths, cfg = setup(home)
                home.set(FAKE_CLAUDE_SCRIPT=str(FIXTURES / "check-script.json"))
                self.assertTrue(run_check(paths, cfg).ok)
                store = Store(paths)
                store.update_items(lambda doc: merge.set_status(doc, MAIL_KEY, "answered", "2000-01-01T00:00:00Z"))
                script = json.loads((FIXTURES / "check-script.json").read_text())
                read = {"tool": GET_DRAFT, "input": {"draftId": "r0000001"}, "response": answer, "error": True}
                new_mail_check(home, script, [read, second], "r0000002")
                self.assertTrue(run_check(paths, cfg).ok)
                draft = merge.find(store.load_items(), MAIL_KEY)["draft"]
                self.assertEqual(draft["gmail_draft_id"], kept, answer)
                row, line = gmail_row(paths)
                if kept == "r0000002":
                    self.assertEqual((draft["text"], draft["recipients"]), ("A second reply.", ["sam@example.com"]))
                    self.assertTrue(row.endswith("draft in Gmail"), row)
                else:
                    self.assertTrue(row.endswith("draft not checked"), row)
                    self.assertIn("could not check it is still in Gmail", line)

    def test_a_draft_on_another_thread_is_not_recorded(self):
        with TempHome() as home:
            script = json.loads((FIXTURES / "check-script.json").read_text())
            script["steps"][-1]["response"] = json.dumps({"id": "r0000001", "threadId": "t0000099"})
            paths, cfg = setup(home, script)
            self.assertTrue(run_check(paths, cfg).ok)
            self.assertEqual(merge.find(Store(paths).load_items(), MAIL_KEY)["draft"]["gmail_draft_id"], "")

    def test_invalid_result_changes_nothing(self):
        with TempHome() as home:
            paths, cfg = setup(home, {"synthetic": True, "steps": [],
                                      "structured": {"schema": "alfred.result.v1"}})
            report = run_check(paths, cfg)
            self.assertFalse(report.ok)
            self.assertIn("did not match", report.error)
            store = Store(paths)
            self.assertEqual(store.load_items()["items"], [])
            status = store.load_status()
            self.assertEqual(status["consecutive_failures"], 1)
            self.assertTrue(status["retry_at"])

    def test_dry_run_writes_no_drafts_and_saves_nothing(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            home.set(FAKE_CLAUDE_SCRIPT=str(FIXTURES / "check-script.json"))
            report = run_check(paths, cfg, dry_run=True)
            self.assertTrue(report.ok, report.error)
            self.assertEqual(len(report.dry_items), 2)
            run_dir = sorted(paths.runs_dir.iterdir())[-1]
            argv = json.loads((run_dir / "fake-argv.json").read_text())
            allowed = argv[argv.index("--allowedTools") + 1]
            self.assertNotIn("create_draft", allowed)
            store = Store(paths)
            self.assertEqual(store.load_items()["items"], [])
            self.assertEqual(store.load_status(), {})
            self.assertFalse(paths.seen_file.exists())

    def test_missing_harness_is_recorded(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            home.set(ALFRED_CLAUDE_BIN="/nonexistent/claude")
            report = run_check(paths, cfg)
            self.assertFalse(report.ok)
            self.assertIn("not found", report.error)
            status = Store(paths).load_status()
            self.assertEqual(status["consecutive_failures"], 1)
            self.assertTrue(status["last_attempt_at"])

    def test_one_check_at_a_time(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            with DirLock(paths.check_lock).acquire():
                with self.assertRaises(Busy):
                    run_check(paths, cfg)

    def test_missing_connection_is_reported(self):
        with TempHome() as home:
            tools = home.root / "tools.json"
            tools.write_text(json.dumps({"synthetic": True, "servers": [], "tools": [
                "mcp__claude_ai_Gmail__search_threads"]}))
            home.set(FAKE_CLAUDE_TOOLS=str(tools))
            paths, cfg = setup(home)
            report = run_check(paths, cfg)
            self.assertFalse(report.ok)
            self.assertIn("no source is ready", report.error)
            notes = {s["name"]: s["note"] for s in report.sources}
            self.assertIn("slack_read_thread not found", notes["slack"])
            self.assertTrue(read_json(paths.tools_cache, None))


if __name__ == "__main__":
    unittest.main()
