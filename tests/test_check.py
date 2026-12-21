"""A check end to end against the fake harness: real guard, real merge, synthetic data."""

import json
import signal
import subprocess
import sys
import unittest
from datetime import timedelta
from types import SimpleNamespace

import helpers  # noqa: F401
from helpers import FIXTURES, TempHome, alfred_signals, fixture, press, process_gone, signal_when

from alfred import config as config_mod
from alfred import merge
from alfred.app import model
from alfred.check import run_check
from alfred.paths import REPO_DIR
from alfred.render import render_list
from alfred.state import Busy, DirLock, Store, iso, now_utc, parse_iso, read_json, write_json


def setup(home, script=None):
    paths = home.paths()
    paths.ensure()
    (paths.config_file).write_text((REPO_DIR / "templates" / "config.ini").read_text())
    (paths.preferences_file).write_text("# My preferences\n\n## Slack: read in full\n\n- #example-launch\n")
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
MAIL_KEY = "gmail:t0000001"


def gmail_row(paths):
    shown = render_list(Store(paths).load_items(), {}, now_utc())
    lines = shown.splitlines()
    at = [i for i, line in enumerate(lines) if "Confirm Thursday" in line][0]
    more = []
    for line in lines[at + 1:]:
        if not line.startswith(" "):
            break
        more.append(line.strip())
    return lines[at], " ".join(more)


def new_mail_check(home, claimed):
    """The next check: new mail on the thread, and a reply reported with the claimed draft id."""
    script = fixture("check-script.json")
    script["steps"] = []
    gmail = script["structured"]["upsert"][1]
    gmail["last_activity"] = "m0000002"
    if claimed is None:
        del gmail["draft"]
    else:
        gmail["draft"].update(gmail_draft_id=claimed, text="A second reply.")
    path = home.root / "next.json"
    path.write_text(json.dumps(script))
    home.set(FAKE_CLAUDE_SCRIPT=str(path))


def with_dates(home, script, dates):
    """The fake check script, returning these dates too."""
    script["structured"]["dates"] = dates
    path = home.root / "dated.json"
    path.write_text(json.dumps(script))
    home.set(FAKE_CLAUDE_SCRIPT=str(path))


class CheckTest(unittest.TestCase):
    def test_check_end_to_end(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            ahead = iso(now_utc() + timedelta(days=2))
            meeting = {"key": "gmail:t0000001:meeting", "source": "gmail", "at": ahead, "title": "Thursday's sync",
                       "from": "Pat Example", "link": "https://example.com/mail/t0000001", "item": "gmail:t0000001"}
            with_dates(home, fixture("check-script.json"), [
                meeting,
                dict(meeting, key="gmail:t0000009:meeting", source="slack"),  # under another source's key
                dict(meeting, key="notion:p0000001:due", source="notion")])  # not watched
            report = run_check(paths, cfg)
            self.assertTrue(report.ok, report.error)
            self.assertEqual(len(report.summary.new), 2)
            store = Store(paths)
            items = {item["source"]: item for item in store.load_items()["items"]}
            self.assertEqual(items["slack"]["status"], "awaiting_choice")
            self.assertEqual([(m["from"], m["asks"]) for m in items["slack"]["messages"]],
                             [("Sam Example", True), ("Pat Example", False)])
            self.assertIn("It has the rollback steps now.", items["slack"]["messages"][0]["text"])
            self.assertEqual(items["gmail"]["status"], "open")
            # The mail reply is text only, whatever id the model claims: the person creates it.
            draft = items["gmail"]["draft"]
            self.assertEqual((draft["text"], draft["gmail_draft_id"], draft["url"]), ("Thursday at 10 works.", "", ""))
            self.assertEqual((draft["recipients"], draft["subject"]), (["pat@example.com"], "Re: Sync next week"))
            self.assertEqual(model.respond_options(items["gmail"])[0][1], "Create the draft for you")

            run_dir = last_run(paths)
            argv = json.loads((run_dir / "fake-argv.json").read_text())
            allowed = argv[argv.index("--allowedTools") + 1].split(",")
            denied = argv[argv.index("--disallowedTools") + 1].split(",")
            for tool in (CREATE, "mcp__claude_ai_Slack__slack_send_message",
                         "mcp__claude_ai_Gmail__send_message", "mcp__claude_ai_Gmail__delete_draft",
                         "mcp__claude_ai_Slack__slack_send_message_draft", "mcp__claude_ai_Notes__search"):
                self.assertIn(tool, denied)
                self.assertNotIn(tool, allowed)

            guard_log = [json.loads(line) for line in (run_dir / "guard.log").read_text().splitlines()]
            decisions = [(entry["tool"], entry["allowed"]) for entry in guard_log]
            self.assertIn(("Read", False), decisions)  # /etc/hosts is outside the run folder
            self.assertEqual(guard_code(run_dir, CREATE, {"replyToMessageId": "m0000001", "to": ["pat@example.com"],
                                                          "body": "Thursday at 10 works."}), 2)
            self.assertNotIn("mcp__claude_ai_Slack__slack_send_message", [t for t, _ in decisions])

            context = json.loads((run_dir / "context.json").read_text())
            self.assertEqual({s["name"] for s in context["sources"]}, {"slack", "gmail"})
            self.assertNotIn(CREATE, json.dumps(context))
            self.assertIn("Synthetic style guide", (run_dir / "STYLE.md").read_text())
            self.assertIn("#example-launch", (run_dir / "PREFERENCES.md").read_text())

            seen = store.load_seen()
            self.assertEqual(seen["keys"]["slack:C0000000002:1700000000.000200"]["verdict"], "skip")
            self.assertIn("cursor", seen["sources"]["slack"])
            status = store.load_status()
            self.assertEqual(status["consecutive_failures"], 0)
            self.assertEqual(store.load_items()["dates"], [meeting])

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
            self.assertEqual(json.loads((last_run(paths) / "dates.json").read_text()), [meeting])
            items = {item["source"]: item for item in store.load_items()["items"]}
            self.assertEqual(items["gmail"]["status"], "answered")

    def test_refresh_reads_the_whole_window_again_and_refreshes_every_open_item(self):
        # Pressing c in the app: the open chat item, filed before Alfred kept the full message,
        # gets it; its edited draft stays; the acknowledged mail item, with no newer activity,
        # stays closed; and the bookmarks move forward as a check moves them.
        from alfred.app.app import App

        with TempHome() as home:
            paths, cfg = setup(home)
            home.set(FAKE_CLAUDE_SCRIPT=str(FIXTURES / "check-script.json"))
            self.assertTrue(run_check(paths, cfg).ok)
            store = Store(paths)
            slack_key = "slack:C0000000001:1700000000.000100"

            def before(doc):
                slack = merge.find(doc, slack_key)
                slack["messages"] = []
                slack["draft"].update(text="My own words.", edited=True)
                merge.set_status(doc, MAIL_KEY, "dismissed", iso(now_utc()), reason="acknowledged")
            store.update_items(before)
            filed = merge.find(store.load_items(), slack_key)["updated_at"]
            script = fixture("check-script.json")
            script["steps"] = []
            slack, mail = script["structured"]["upsert"][:2]
            slack.update(urgency="now", draft=dict(slack["draft"], text="A newer draft."))
            script["structured"].update(upsert=[slack, mail], skip=[])
            home.root.joinpath("refresh.json").write_text(json.dumps(script))
            home.set(FAKE_CLAUDE_SCRIPT=str(home.root / "refresh.json"))

            app = App(paths, cfg)
            press(app, "c")
            self.assertEqual(app.toast[:2], ("Refreshed: 0 new, 0 closed, 1 updated.", "ok"))
            items = store.load_items()
            slack_item, mail_item = merge.find(items, slack_key), merge.find(items, MAIL_KEY)
            self.assertEqual([m["from"] for m in slack_item["messages"]], ["Sam Example", "Pat Example"])
            self.assertEqual((slack_item["urgency"], slack_item["draft"]["text"]), ("now", "My own words."))
            self.assertEqual(slack_item["updated_at"], filed)  # refreshed, but no newer activity
            self.assertEqual(mail_item["status"], "dismissed")

            run_dir = sorted(paths.runs_dir.glob("*-refresh"))[-1]
            context = json.loads((run_dir / "context.json").read_text())
            self.assertTrue(context["refresh"])
            window = parse_iso(context["now"]) - parse_iso(context["sources"][0]["since"])
            self.assertEqual(window.days, cfg.max_lookback_days)
            self.assertEqual(json.loads((run_dir / "seen.json").read_text()), {})
            seen = store.load_seen()
            self.assertGreater(seen["sources"]["slack"]["cursor"], context["sources"][0]["since"])
            self.assertIn("slack:C0000000002:1700000000.000200", seen["keys"])  # still remembered
            self.assertEqual(store.load_status()["last_success_at"], app.refreshed_at)
            press(app, "c")  # nothing has changed since
            self.assertEqual(app.toast[:2], ("Refreshed: 0 new, 0 closed, 0 updated.", "ok"))

    def a_draft_from_an_earlier_check(self, home, status):
        """The mail item with a draft in the mailbox, as a check used to leave it, then closed."""
        paths, cfg = setup(home)
        home.set(FAKE_CLAUDE_SCRIPT=str(FIXTURES / "check-script.json"))
        self.assertTrue(run_check(paths, cfg).ok)
        store = Store(paths)

        def change(doc):
            merge.find(doc, MAIL_KEY)["draft"]["gmail_draft_id"] = "r0000001"
            if status != "open":
                merge.set_status(doc, MAIL_KEY, status, "2000-01-01T00:00:00Z")
        store.update_items(change)
        return paths, cfg, store

    def test_a_standing_draft_is_kept_and_marked_out_of_date(self):
        for status, claimed in (("open", None), ("open", "r0000077"), ("stale", None), ("dismissed", None)):
            with TempHome() as home:
                paths, cfg, store = self.a_draft_from_an_earlier_check(home, status)
                new_mail_check(home, claimed)
                self.assertTrue(run_check(paths, cfg).ok)
                run_dir = last_run(paths)
                self.assertEqual(json.loads((run_dir / "drafts.json").read_text()), {MAIL_KEY: "r0000001"})
                item = merge.find(store.load_items(), MAIL_KEY)
                self.assertEqual(item["status"], "open", status)
                self.assertEqual(item["draft"]["gmail_draft_id"], "r0000001")
                self.assertEqual(item["draft"]["text"], "Thursday at 10 works.")
                self.assertEqual(model.respond_options(item)[0][1], "Keep the draft in Gmail")
                row, line = gmail_row(paths)
                self.assertTrue(row.endswith("draft out of date"), row)
                self.assertEqual(line, "Gmail draft to pat@example.com, written before the latest mail")
                # A check never reads or changes a draft.
                argv = json.loads((run_dir / "fake-argv.json").read_text())
                for tool in (GET_DRAFT, UPDATE):
                    self.assertIn(tool, argv[argv.index("--disallowedTools") + 1].split(","))
                    self.assertEqual(guard_code(run_dir, tool, {"draftId": "r0000001"}), 2)

    def test_a_new_round_drops_the_finished_rounds_draft(self):
        for status, claimed in (("answered", None), ("answered", ""), ("done", "")):
            with TempHome() as home:
                paths, cfg, store = self.a_draft_from_an_earlier_check(home, status)
                new_mail_check(home, claimed)
                self.assertTrue(run_check(paths, cfg).ok)
                self.assertEqual(json.loads((last_run(paths) / "drafts.json").read_text()), {})
                item = merge.find(store.load_items(), MAIL_KEY)
                self.assertEqual(item["status"], "open")
                draft = item.get("draft") or {"text": None, "gmail_draft_id": ""}
                self.assertEqual((draft["text"], draft["gmail_draft_id"]),
                                 ("A second reply." if claimed == "" else None, ""))
                row, line = gmail_row(paths)
                self.assertNotIn("out of date", row)
                self.assertEqual(line, "")

    def test_a_check_that_fails_or_stops_changes_nothing(self):
        for ending, stops, error in (({"exit": 1}, False, "claude exited with 1"),
                                     ({"is_error": True}, False, "claude reported error_during_execution"),
                                     ({"structured": {"schema": "alfred.result.v1"}}, False,
                                      "did not match alfred.result.v1"),
                                     ({"sleep": 60}, True, "stopped")):
            with TempHome() as home:
                paths, cfg = setup(home, dict({"synthetic": True, "steps": []}, **ending))
                stop = SimpleNamespace(is_set=lambda: any(paths.runs_dir.glob("*-check/fake-pid"))) if stops else None
                write_json(paths.tools_cache, {"harness": "claude", "at": iso(now_utc()),
                                               "tools": fixture("claude-tools.json")["tools"]})
                report = run_check(paths, cfg, cancel=stop)
                self.assertFalse(report.ok, ending)
                self.assertIn(error, report.error)
                self.assertEqual(Store(paths).load_items()["items"], [])

    def test_a_hangup_stops_the_check_session(self):
        with TempHome() as home, alfred_signals():
            paths, cfg = setup(home, {"synthetic": True, "steps": [], "sleep": 60})
            write_json(paths.tools_cache, {"harness": "claude", "at": iso(now_utc()),
                                           "tools": fixture("claude-tools.json")["tools"]})
            signal_when(lambda: any(paths.runs_dir.glob("*-check/fake-pid")), signal.SIGHUP)
            with self.assertRaises(KeyboardInterrupt):
                run_check(paths, cfg)
            pid = int(next(paths.runs_dir.glob("*-check/fake-pid")).read_text())
            self.assertTrue(process_gone(pid))

    def test_a_double_hangup_while_the_app_runs_a_check_stops_its_session(self):
        from alfred.app.app import App

        with TempHome() as home, alfred_signals():
            paths, cfg = setup(home, {"synthetic": True, "steps": [], "sleep": 60})
            write_json(paths.tools_cache, {"harness": "claude", "at": iso(now_utc()),
                                           "tools": fixture("claude-tools.json")["tools"]})
            signal_when(lambda: any(paths.runs_dir.glob("*-refresh/fake-pid")), signal.SIGHUP, times=2)
            app = App(paths, cfg)
            app.key("c")
            with self.assertRaises(KeyboardInterrupt):  # the app's loop, until the pane closes
                while True:
                    app.pump(0.1)
            app.shutdown()  # what closing the app does with an action under way
            pid = int(next(paths.runs_dir.glob("*-refresh/fake-pid")).read_text())
            self.assertTrue(process_gone(pid))
            self.assertFalse(app.worker.is_alive())

    def test_invalid_result_changes_nothing(self):
        from alfred.app.app import App

        with TempHome() as home:
            paths, cfg = setup(home, {"synthetic": True, "steps": [],
                                      "structured": {"schema": "alfred.result.v1"}})
            app = App(paths, cfg)
            press(app, "c")
            self.assertRegex(app.render(160, 30).text().splitlines()[-1], "!  Refresh failed: .*did not match")
            store = Store(paths)
            self.assertEqual(store.load_items()["items"], [])
            status = store.load_status()
            self.assertEqual(status["consecutive_failures"], 1)
            self.assertFalse(status["last_result"]["ok"])

    def test_dry_run_saves_nothing(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            home.set(FAKE_CLAUDE_SCRIPT=str(FIXTURES / "check-script.json"))
            report = run_check(paths, cfg, dry_run=True)
            self.assertTrue(report.ok, report.error)
            self.assertEqual(len(report.dry_items), 2)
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
            self.assertIn("not found", status["last_error"])

    def test_one_check_at_a_time(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            with DirLock(paths.check_lock).acquire():
                with self.assertRaises(Busy):
                    run_check(paths, cfg)

    def test_a_source_not_watched_is_only_looked_up_in(self):
        with TempHome() as home:
            script = fixture("check-script.json")
            search = "mcp__claude_ai_Google_Drive__search_files"
            recent = "mcp__claude_ai_Google_Drive__list_recent_files"
            script["steps"] = [{"tool": search, "input": {"query": "name contains 'checklist'"},
                                "response": "synthetic file list"},
                               {"tool": recent, "input": {}}]
            slack = script["structured"]["upsert"][0]
            script["structured"]["upsert"] = [slack, dict(slack, key="drive:f0000001", source="drive")]
            script["structured"]["sources"].append({"name": "drive", "ok": True})
            paths, _ = setup(home, script)
            report = run_check(paths, config_mod.load(paths.config_file))
            self.assertTrue(report.ok, report.error)

            run_dir = last_run(paths)
            context = json.loads((run_dir / "context.json").read_text())
            self.assertEqual({s["name"] for s in context["sources"]}, {"slack", "gmail"})
            # every connected source with lookup.md that is not watched, with nothing set for it
            self.assertEqual([lookup["name"] for lookup in context["lookups"]], ["attio", "drive", "notion"])
            self.assertTrue((run_dir / "lookup-drive.md").exists())
            self.assertFalse((run_dir / "source-drive.md").exists())
            guard_log = [json.loads(line) for line in (run_dir / "guard.log").read_text().splitlines()]
            self.assertEqual([(entry["tool"], entry["allowed"]) for entry in guard_log],
                             [(search, True), ("StructuredOutput", True)])
            argv = json.loads((run_dir / "fake-argv.json").read_text())
            self.assertIn(recent, argv[argv.index("--disallowedTools") + 1].split(","))  # not for lookups
            # an item under a looked up source's key is dropped: such a source never makes an item
            self.assertEqual([item["key"] for item in Store(paths).load_items()["items"]], [slack["key"]])
            self.assertNotIn("drive", Store(paths).load_seen().get("sources", {}))

    def test_a_lookup_command_runs_in_a_check_and_its_output_reaches_the_model(self):
        with TempHome() as home:
            reader = "%s -I %s" % (sys.executable, REPO_DIR / "tests" / "fakes" / "fake_reader.py")
            script = fixture("check-script.json")
            script["steps"] = [{"tool": "Bash", "input": {"command": reader + " search 'Example Co'"}},
                               {"tool": "Bash", "input": {"command": reader + " notes deals 0000-0001"}},
                               {"tool": "mcp__claude_ai_Attio__search-records", "input": {}},
                               {"tool": "Bash", "input": {"command": reader + " search --profile other"}},
                               {"tool": "Bash", "input": {"command": reader + " search ''--output=/tmp/x"}}]
            paths, _ = setup(home, script)
            with open(paths.config_file, "a") as handle:
                handle.write("\n[source.attio]\nmode = lookup\ncommand = %s\nsubcommands = search, record\n"
                             % reader)
            report = run_check(paths, config_mod.load(paths.config_file))
            self.assertTrue(report.ok, report.error)
            run_dir = last_run(paths)
            argv = json.loads((run_dir / "fake-argv.json").read_text())
            self.assertEqual(argv[argv.index("--tools") + 1], "Read,Bash")
            self.assertNotIn("Bash", argv[argv.index("--allowedTools") + 1].split(","))  # the guard allows it
            answers = [json.loads(line) for line in (run_dir / "stream.jsonl").read_text().splitlines()
                       if '"tool_result"' in line]
            results = [event["message"]["content"][0] for event in answers][:5]
            self.assertEqual(results[0]["content"].strip(), "synthetic reader: search | Example Co")
            self.assertFalse(results[0]["is_error"])
            self.assertTrue(results[1]["is_error"])  # notes is not one of its subcommands
            self.assertTrue(results[2]["is_error"])  # nor is its connector used
            self.assertTrue(results[3]["is_error"])  # an option could change what the reader does
            self.assertTrue(results[4]["is_error"])  # however it is quoted
            self.assertNotIn("synthetic reader", results[3]["content"] + results[4]["content"])

    def test_an_unattended_check_acts_for_nobody(self):
        with TempHome() as home:
            script = fixture("check-script.json")
            script["structured"]["actions"] = [{"key": script["structured"]["upsert"][0]["key"],
                                                "action": "acknowledge"}]
            paths, cfg = setup(home, script)
            report = run_check(paths, cfg)
            self.assertTrue(report.ok, report.error)
            item = Store(paths).load_items()["items"][0]
            self.assertEqual(item["status"], "awaiting_choice")  # only the person acts, in the session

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
