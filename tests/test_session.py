"""The session the person starts (`alfred start`) and its hooks, on the fake harness with
synthetic data. Nothing here starts a real agent session."""

import json
import os
import subprocess
import sys
import unittest
import uuid
from unittest import mock

import helpers  # noqa: F401
from helpers import REPO, TempHome, fixture

from alfred import config as config_mod
from alfred import merge, session, state, watcher
from alfred.render import render_list
from alfred.state import DirLock, Store, now_utc

CREATE = "mcp__claude_ai_Gmail__create_draft"
SEND = "mcp__claude_ai_Slack__slack_send_message"


def setup(home):
    paths = home.paths()
    paths.ensure()
    paths.config_file.write_text((REPO / "templates" / "config.ini").read_text())
    paths.preferences_file.write_text("# My preferences\n\n## Ignore\n\n- #example-noise\n")
    return paths, config_mod.load(paths.config_file)


def started(paths):
    """Run `alfred start` up to the point of starting the CLI; return the command it would run."""
    calls = []
    code = session.start(paths, execute=lambda command, cwd: calls.append((command, cwd)),
                         out=lambda text: None)
    assert code == 0 and len(calls) == 1, code
    command, cwd = calls[0]
    assert cwd == paths.session_work
    return command


def closed(paths):
    """The session's agent CLI has exited: its pid belongs to no running process."""
    proc = subprocess.Popen([sys.executable, "-c", ""])
    proc.wait()
    session.update_state(paths, lambda state: state.update(pid=proc.pid))


def hold_a_gmail_turn(paths, cfg):
    """A turn that created a mail draft and ended while a check held the list."""
    full = fixture("check-script.json")["structured"]
    record_create(paths)
    write_result(paths, dict(full, sources=[{"name": "gmail", "ok": True}],
                             upsert=[u for u in full["upsert"] if u["key"] == "gmail:t0000001"], skip=[]))
    with DirLock(paths.check_lock).acquire(), mock.patch.object(session, "LOCK_WAIT_SECONDS", 0):
        code, message = session.on_stop(paths, cfg, event(paths))
    assert code == 0 and "as soon as the check finishes" in message, message


def gmail_draft(paths):
    """The draft id the list shows for the synthetic mail item, or None when it is not listed."""
    items = [i for i in Store(paths).load_items()["items"] if i["key"] == "gmail:t0000001"]
    return items[0]["draft"]["gmail_draft_id"] if items else None


def unshown(paths):
    if not paths.events_file.exists():
        return []
    return [e.get("draft") for e in map(json.loads, paths.events_file.read_text().splitlines())
            if e["event"] == "unshown_draft"]


def option(command, name):
    return command[command.index(name) + 1]


def guard_answer(paths, tool, tool_input):
    """(exit code, decision) of the session's guard for one call; the decision is the
    permissionDecision it printed, or None."""
    event = json.dumps({"tool_name": tool, "tool_input": tool_input}).encode()
    proc = subprocess.run([sys.executable, "-I", str(REPO / "alfred" / "guard.py"),
                           str(paths.session_dir / "guard-rules.json")], input=event,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    output = json.loads(proc.stdout) if proc.stdout.strip() else {}
    return proc.returncode, (output.get("hookSpecificOutput") or {}).get("permissionDecision")


def guard(paths, tool, tool_input):
    return guard_answer(paths, tool, tool_input)[0]


def event(paths, **fields):
    fields.setdefault("session_id", session.load_state(paths)["session_id"])
    return fields


def write_result(paths, result):
    (paths.session_work / "out" / "result.json").write_text(json.dumps(result))


def record_create(paths, draft_id="r0000001", thread="t0000001", answer=None, **args):
    session.on_record(paths, None, event(
        paths, tool_name=CREATE,
        tool_input=dict({"replyToMessageId": "m0000001", "to": ["pat@example.com"],
                         "body": "Thursday at 10 works."}, **args),
        tool_response=[{"type": "text", "text": json.dumps(dict({"id": draft_id, "threadId": thread},
                                                                **(answer or {})))}]))


class AppSessionTest(unittest.TestCase):
    """The session behind the app: the app's own code makes every write, so the session can run
    no setup or send command and call no draft tool; only the lookup commands the person named."""

    def test_the_guard_allows_lookups_only(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            reader = home.root / "reader-0000"
            with open(paths.config_file, "a") as handle:
                handle.write("\n[source.attio]\nmode = lookup\ncommand = %s\nsubcommands = search\n" % reader)
            plan = session.plan_start(paths, session.APP, out=lambda line: None)
            self.assertEqual(plan.command[plan.command.index("--tools") + 1], "Read,Write,Bash")
            self.assertEqual(guard_answer(paths, "Bash", {"command": "%s search 'Example Co'" % reader}),
                             (0, "allow"))
            for command in (session.setup.command_prefix() + "ignore '#example-noise'",
                            "%s 7f8 --text 'hi'" % session.send_command(), "%s record x" % reader):
                self.assertEqual(guard(paths, "Bash", {"command": command}), 2, command)
            self.assertEqual(guard(paths, CREATE, {"replyToMessageId": "m0000001", "body": "x"}), 2)
            self.assertEqual(guard(paths, SEND, {"channel_id": "C0000000001", "message": "hi"}), 2)
            self.assertEqual(guard(paths, "Write", {"file_path": str(paths.session_work / "out" / "setup.json")}), 0)


    def test_a_result_cannot_close_an_item_in_the_app(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            session.plan_start(paths, session.APP, out=lambda line: None)
            full = fixture("check-script.json")["structured"]
            slack = full["upsert"][0]
            write_result(paths, dict(full, upsert=[slack]))
            self.assertEqual(session.on_stop(paths, cfg, event(paths))[0], 0)
            write_result(paths, dict(full, upsert=[], close=[], skip=[], sources=[],
                                     actions=[{"key": slack["key"], "action": "acknowledge"}]))
            self.assertEqual(session.on_stop(paths, cfg, event(paths))[0], 0)
            item = merge.find(Store(paths).load_items(), slack["key"])
            self.assertEqual(item["status"], "awaiting_choice")


class StartTest(unittest.TestCase):
    def test_start_runs_a_restricted_session_with_no_send_tool(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            command = started(paths)
            self.assertIn("--restricted", command)
            self.assertEqual(option(command, "--tools"), "Read,Write,Bash")
            allowed = option(command, "--allowedTools").split(",")
            self.assertNotIn("Bash", allowed)  # every command asks the person
            denied = option(command, "--disallowedTools").split(",")
            # a mail draft is written only once the person chose to respond: each call asks them
            self.assertNotIn(CREATE, allowed)
            self.assertNotIn(CREATE, denied)
            self.assertEqual(guard_answer(paths, CREATE, {"replyToMessageId": "m0000001",
                                                          "to": ["pat@example.com"], "body": "Synthetic."}),
                             (0, "ask"))
            self.assertIn("mcp__claude_ai_Slack__slack_list_user_channels", allowed)
            for tool in (SEND, "mcp__claude_ai_Gmail__send_message", "mcp__claude_ai_Gmail__update_draft",
                         "mcp__claude_ai_Gmail__delete_draft", "mcp__claude_ai_Notes__search"):
                self.assertIn(tool, denied)
                self.assertNotIn(tool, allowed)
            self.assertIn("Alfred, the session", option(command, "--append-system-prompt"))
            uuid.UUID(option(command, "--session-id"))
            self.assertTrue(command[len(session.harness_mod.get("claude")._base_command())]
                            .startswith("Alfred: the session started"))

            hooks = json.loads(option(command, "--settings"))["hooks"]
            self.assertIn("guard.py", hooks["PreToolUse"][0]["hooks"][0]["command"])
            self.assertEqual(hooks["PostToolUse"][0]["matcher"], CREATE)
            stop, wake = hooks["Stop"][0]["hooks"]
            self.assertTrue(stop["command"].endswith("hook stop"))
            self.assertNotIn("asyncRewake", stop)
            self.assertTrue(wake["command"].endswith("hook wake"))
            self.assertTrue(wake["asyncRewake"])
            self.assertEqual(hooks["StopFailure"][0]["hooks"], [wake])
            self.assertTrue(hooks["SessionEnd"][0]["hooks"][0]["command"].endswith("hook end"))

            work = paths.session_work
            for name in ("CHECK.md", "TRIAGE.md", "DRAFTING.md", "PREFERENCES.md", "STYLE.md",
                         "source-slack.md", "source-gmail.md", "context.json", "open-items.json",
                         "drafts.json", "seen.json"):
                self.assertTrue((work / name).exists(), name)
            self.assertTrue((work / "out").is_dir())
            state = session.load_state(paths)
            self.assertFalse(state["resumed"])
            self.assertEqual(state["turns"], 0)

    def test_the_session_reads_its_folder_writes_only_out_and_cannot_send(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            started(paths)
            work = paths.session_work
            self.assertEqual(guard(paths, "Read", {"file_path": str(work / "context.json")}), 0)
            self.assertEqual(guard(paths, "Read", {"file_path": str(paths.items_file)}), 2)
            self.assertEqual(guard(paths, "Write", {"file_path": str(work / "out" / "result.json")}), 0)
            self.assertEqual(guard(paths, "Write", {"file_path": str(work / "context.json")}), 2)
            self.assertEqual(guard(paths, "Write", {"file_path": str(paths.items_file)}), 2)
            self.assertEqual(guard(paths, SEND, {"channel_id": "C0000000001", "message": "hi"}), 2)
            self.assertEqual(guard(paths, "Bash", {"command": "true"}), 2)
            self.assertEqual(guard(paths, CREATE, {"to": ["pat@example.com"], "body": "x"}), 2)
            reply = {"replyToMessageId": "m0000001", "to": ["pat@example.com"], "subject": "Re: Sync", "body": "x"}
            self.assertEqual(guard(paths, CREATE, reply), 0)
            for extra in ({"bcc": ["someone@example.com"]}, {"cc": ["someone@example.com"]},
                          {"htmlBody": "<p>x</p>"}, {"attachments": ["synthetic.pdf"]},
                          {"includeSignature": True}):
                self.assertEqual(guard(paths, CREATE, dict(reply, **extra)), 2)

    def test_a_second_start_the_same_day_resumes_the_conversation(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            first = option(started(paths), "--session-id")
            session.on_end(paths, cfg, event(paths))
            again = started(paths)  # no turn ended yet: nothing to resume
            self.assertNotIn("--resume", again)
            session.on_stop(paths, cfg, event(paths))
            closed(paths)
            resumed = started(paths)
            self.assertEqual(option(resumed, "--resume"), option(again, "--session-id"))
            self.assertNotEqual(first, option(again, "--session-id"))
            self.assertTrue(session.load_state(paths)["resumed"])

            session.update_state(paths, lambda state: state.update(day="2000-01-01"))
            closed(paths)
            tomorrow = started(paths)
            self.assertNotIn("--resume", tomorrow)

    def test_a_second_start_while_the_session_is_open_is_refused(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            started(paths)
            record_create(paths)
            before = session.load_state(paths)
            said = []
            self.assertEqual(session.start(paths, execute=lambda *a: self.fail("started"), out=said.append), 1)
            self.assertIn("already running in another terminal", said[-1])
            self.assertEqual(session.load_state(paths), before)
            write_result(paths, fixture("check-script.json")["structured"])
            self.assertEqual(session.on_stop(paths, cfg, event(paths))[0], 0)
            gmail = [i for i in Store(paths).load_items()["items"] if i["source"] == "gmail"][0]
            self.assertEqual(gmail["draft"]["gmail_draft_id"], "r0000001")

    def test_a_pid_now_used_by_another_process_is_not_an_open_session(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            started(paths)
            self.assertTrue(session.is_open(paths))
            session.update_state(paths, lambda state: state.update(pid_started="Thu Jan  1 00:00:00 1970"))
            self.assertFalse(session.is_open(paths))
            started(paths)
            self.assertTrue(session.is_open(paths))
            with mock.patch("alfred.state.process_started", return_value=None):
                self.assertTrue(session.is_open(paths))

    def test_ps_confirms_a_process_at_most_every_half_minute(self):
        state._confirmed.clear()
        with mock.patch("alfred.state.process_started", return_value="Mon Jan  5 10:00:00 2026") as ps:
            for _ in range(5):
                self.assertTrue(state.same_process(os.getpid(), "Mon Jan  5 10:00:00 2026"))
            self.assertEqual(ps.call_count, 1)
            self.assertFalse(state.same_process(os.getpid(), "Thu Jan  1 00:00:00 1970"))
            self.assertEqual(ps.call_count, 2)
            with mock.patch("alfred.state.time.monotonic", return_value=10 ** 9):
                self.assertTrue(state.same_process(os.getpid(), "Mon Jan  5 10:00:00 2026"))
            self.assertEqual(ps.call_count, 3)

    def test_with_no_source_ready_the_session_still_starts_for_the_setup(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            tools = home.root / "tools.json"
            tools.write_text(json.dumps({"synthetic": True, "tools": [], "servers": []}))
            home.set(FAKE_CLAUDE_TOOLS=str(tools))
            said = []
            self.assertEqual(session.start(paths, execute=lambda *a: None, out=said.append), 0)
            self.assertTrue(any("slack is not ready" in line for line in said))
            status = json.loads((paths.session_work / "setup.json").read_text())
            self.assertFalse(status["complete"])

    def test_start_refuses_without_the_agent_cli(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            home.set(ALFRED_CLAUDE_BIN="/nonexistent/claude")
            said = []
            self.assertEqual(session.start(paths, execute=lambda *a: self.fail("started"),
                                           out=said.append), 1)
            self.assertIn("Cannot start Alfred", said[-1])


class HookTest(unittest.TestCase):
    def test_stop_merges_the_result_like_a_check(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            started(paths)
            record_create(paths)
            result = fixture("check-script.json")["structured"]
            write_result(paths, result)
            notes = []
            code, message = session.on_stop(paths, cfg, event(paths), lambda title, body: notes.append(body))
            self.assertEqual(code, 0, message)
            self.assertIn("2 new", message)
            self.assertEqual(notes, ["2 new: 1 Gmail, 1 Slack. 2 need you, oldest 0m"])
            items = {item["source"]: item for item in Store(paths).load_items()["items"]}
            self.assertEqual(items["slack"]["status"], "awaiting_choice")
            self.assertEqual(items["gmail"]["draft"]["gmail_draft_id"], "r0000001")
            self.assertEqual(items["gmail"]["draft"]["recipients"], ["pat@example.com"])
            self.assertFalse((paths.session_work / "out" / "result.json").exists())
            snapshot = json.loads((paths.session_work / "open-items.json").read_text())
            self.assertEqual({entry["id"] for entry in snapshot}, {item["id"] for item in items.values()})
            seen = Store(paths).load_seen()
            self.assertEqual(set(seen["sources"]), {"slack", "gmail"})
            state = session.load_state(paths)
            self.assertEqual((state["turns"], state["calls_seen"]), (1, 1))

    def test_an_item_leaves_the_checklist_after_each_action_and_mail_waits_for_respond(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            started(paths)
            full = fixture("check-script.json")["structured"]
            slack, mail = full["upsert"][:2]
            other = dict(slack, key="slack:C0000000003:1700000000.000300", title="Synthetic third")
            prepared = dict(mail, draft={"text": "Thursday at 10 works.", "to": "gmail"})  # no draft yet
            write_result(paths, dict(full, upsert=[slack, prepared, other]))
            self.assertEqual(session.on_stop(paths, cfg, event(paths))[0], 0)

            def checklist():
                snapshot = json.loads((paths.session_work / "open-items.json").read_text())
                return [entry["key"] for entry in sorted(snapshot, key=lambda e: e["number"] or 99)
                        if entry["number"]]
            self.assertEqual(checklist(), [slack["key"], mail["key"], other["key"]])
            shown = render_list(Store(paths).load_items(), {}, now_utc())
            self.assertIn(" 1) ", shown)
            self.assertIn("3 need you", shown)
            self.assertNotIn("draft in Gmail", shown)  # the session wrote no mail draft
            no_actions = dict(full, upsert=[], close=[], skip=[], sources=[])

            # respond to the mail without the draft having been written: it stays
            write_result(paths, dict(no_actions, actions=[{"key": mail["key"], "action": "respond"}]))
            session.on_stop(paths, cfg, event(paths))
            self.assertEqual(checklist(), [slack["key"], mail["key"], other["key"]])

            # acknowledge
            write_result(paths, dict(no_actions, actions=[{"key": slack["key"], "action": "acknowledge"}]))
            session.on_stop(paths, cfg, event(paths))
            self.assertEqual(checklist(), [mail["key"], other["key"]])

            # respond to the mail once its draft is written, with the person's yes
            record_create(paths)
            write_result(paths, dict(no_actions, upsert=[mail], actions=[{"key": mail["key"], "action": "respond"}]))
            session.on_stop(paths, cfg, event(paths))
            self.assertEqual(checklist(), [other["key"]])

            # they send it themselves
            write_result(paths, dict(no_actions, actions=[{"key": other["key"], "action": "myself"}]))
            session.on_stop(paths, cfg, event(paths))
            self.assertEqual(checklist(), [])
            items = {item["key"]: item for item in Store(paths).load_items()["items"]}
            self.assertEqual([(items[key]["status"], items[key]["close_reason"]) for key in
                              (slack["key"], mail["key"], other["key"])],
                             [("dismissed", "acknowledged"), ("done", "responded"),
                              ("done", "you send it yourself")])
            self.assertEqual(items[mail["key"]]["draft"]["gmail_draft_id"], "r0000001")
            self.assertIn("Nothing needs you right now.", render_list(Store(paths).load_items(), {}, now_utc()))

    def test_a_warning_on_a_mail_draft_an_action_closed_is_named_at_the_turns_end(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            started(paths)
            full = fixture("check-script.json")["structured"]
            mail = full["upsert"][1]
            fact = {"text": "Thursday 10:00 is the synthetic board slot.", "link": "https://example.com/0000",
                    "internal": True, "value": "Thursday at 10"}
            prepared = dict(mail, research={"facts": [fact]},
                            draft={"text": "Thursday at 10 works.", "to": "gmail", "audience": "internal"})
            no_actions = dict(full, upsert=[], close=[], skip=[], sources=[])
            write_result(paths, dict(no_actions, upsert=[prepared]))
            code, message = session.on_stop(paths, cfg, event(paths))
            self.assertEqual(code, 0, message)
            self.assertNotIn("Check the Gmail draft", message)

            # created in the mailbox for pat@example.com, outside an organization never named
            record_create(paths)
            write_result(paths, dict(no_actions, upsert=[mail], actions=[{"key": mail["key"], "action": "respond"}]))
            code, message = session.on_stop(paths, cfg, event(paths))
            self.assertEqual(code, 0, message)
            item = Store(paths).load_items()["items"][0]
            self.assertEqual(item["status"], "done")  # it leaves the checklist all the same
            self.assertIn('"Confirm Thursday\'s sync": Check the Gmail draft before sending', message)
            self.assertIn(fact["text"], message)

    def test_turns_that_end_while_a_check_runs_are_merged_later_with_their_own_start(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            started(paths)
            full = fixture("check-script.json")["structured"]
            gmail_turn = dict(full, sources=[{"name": "gmail", "ok": True}],
                              upsert=[u for u in full["upsert"] if u["key"] == "gmail:t0000001"], skip=[])
            slack_turn = dict(full, sources=[{"name": "slack", "ok": True}],
                              upsert=[u for u in full["upsert"] if u["source"] == "slack"
                                      and u["key"].startswith("slack:")], skip=[])
            first_start = "2026-01-05T10:00:00Z"
            session.update_state(paths, lambda state: state.update(turn_started_at=first_start))
            record_create(paths)
            write_result(paths, gmail_turn)
            with DirLock(paths.check_lock).acquire(), mock.patch.object(session, "LOCK_WAIT_SECONDS", 0):
                code, message = session.on_stop(paths, cfg, event(paths))
                self.assertEqual(code, 0, message)
                self.assertIn("A check is running", message)
                self.assertFalse((paths.session_work / "out" / "result.json").exists())
                second_start = session.load_state(paths)["turn_started_at"]
                write_result(paths, slack_turn)
                code, message = session.on_stop(paths, cfg, event(paths))
                self.assertEqual(code, 0, message)
            self.assertEqual(Store(paths).load_items()["items"], [])
            code, message = session.on_stop(paths, cfg, event(paths))
            self.assertEqual(code, 0, message)
            self.assertEqual(message.count("Merged a result held while a check ran"), 2)
            items = {item["source"]: item for item in Store(paths).load_items()["items"]}
            self.assertEqual(set(items), {"gmail", "slack"})
            self.assertEqual(items["gmail"]["draft"]["gmail_draft_id"], "r0000001")
            cursors = {name: entry["cursor"] for name, entry in Store(paths).load_seen()["sources"].items()}
            self.assertEqual(cursors, {"gmail": first_start, "slack": second_start})

    def test_the_watcher_merges_a_held_turn_once_the_check_finishes(self):
        from test_watcher import FakeClock, FakeLook

        with TempHome() as home:
            paths, cfg = setup(home)
            started(paths)
            hold_a_gmail_turn(paths, cfg)
            self.assertIsNone(gmail_draft(paths))
            code, _ = watcher.watch(paths, cfg, event(paths), clock=FakeClock(paths, start=now_utc()),
                                    notifier=lambda title, body: None, look=FakeLook())
            self.assertEqual(code, 0)
            self.assertEqual(gmail_draft(paths), "r0000001")
            snapshot = json.loads((paths.session_work / "open-items.json").read_text())
            self.assertIn("gmail:t0000001", {entry["key"] for entry in snapshot})
            self.assertEqual(list(paths.session_held.iterdir()), [])

    def test_a_held_entry_still_being_written_is_left_alone(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            started(paths)
            hold_a_gmail_turn(paths, cfg)
            self.assertEqual([e.name.startswith(".") for e in paths.session_held.iterdir()], [False])
            building = paths.session_held / ".20260105T100000000000-000000"
            building.mkdir()
            self.assertEqual(len(session.merge_held(paths, cfg, 0)), 1)
            self.assertEqual(gmail_draft(paths), "r0000001")
            self.assertEqual(list(paths.session_held.iterdir()), [building])

    def test_the_end_merges_a_held_turn_when_the_check_has_finished(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            started(paths)
            hold_a_gmail_turn(paths, cfg)
            session.on_end(paths, cfg, event(paths, reason="prompt_input_exit"))
            self.assertEqual(gmail_draft(paths), "r0000001")
            self.assertEqual(unshown(paths), [])

    def test_a_turn_still_held_at_the_end_is_merged_by_the_next_start(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            started(paths)
            hold_a_gmail_turn(paths, cfg)
            with DirLock(paths.check_lock).acquire(), mock.patch.object(session, "END_LOCK_WAIT_SECONDS", 0):
                session.on_end(paths, cfg, event(paths, reason="prompt_input_exit"))
                said = []
                self.assertEqual(session.start(paths, execute=lambda *a: None, out=said.append), 0)
                self.assertTrue(any("as soon as it finishes" in line for line in said), said)
            self.assertIsNone(gmail_draft(paths))
            self.assertEqual(unshown(paths), [])
            closed(paths)
            started(paths)
            self.assertEqual(gmail_draft(paths), "r0000001")
            self.assertEqual(unshown(paths), [])

    def claimed_draft(self, paths, cfg, claimed="r0000001", **item):
        """End a turn whose result claims a mail draft id; return the mail item as listed."""
        result = fixture("check-script.json")["structured"]
        result["upsert"][1].update(item)
        result["upsert"][1]["draft"]["gmail_draft_id"] = claimed
        write_result(paths, result)
        self.assertEqual(session.on_stop(paths, cfg, event(paths))[0], 0)
        return merge.find(Store(paths).load_items(), "gmail:t0000001")

    def test_a_draft_id_no_create_call_of_the_session_made_is_not_shown(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            started(paths)
            self.assertEqual(self.claimed_draft(paths, cfg)["draft"]["gmail_draft_id"], "")
            # nor is one created on another thread, or an id only the answer's text holds
            record_create(paths, "r0000002", "t0000099")
            self.assertEqual(self.claimed_draft(paths, cfg, "r0000002")["draft"]["gmail_draft_id"], "")
            self.assertEqual(unshown(paths), ["r0000002"])
            record_create(paths, answer={"message": {"body": "Thursday works. r0000077"}})
            self.assertEqual(self.claimed_draft(paths, cfg, "r0000077")["draft"]["gmail_draft_id"], "")

    def test_the_list_shows_the_mail_draft_the_create_call_wrote(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            started(paths)
            record_create(paths, to=["pat@example.com", "sam@example.com"], subject="Re: Sync",
                          body="Thursday at 10 works. Bringing the numbers.")
            draft = self.claimed_draft(paths, cfg)["draft"]
            self.assertEqual((draft["gmail_draft_id"], draft["text"], draft["subject"]),
                             ("r0000001", "Thursday at 10 works. Bringing the numbers.", "Re: Sync"))
            shown = render_list(Store(paths).load_items(), {}, now_utc())
            self.assertTrue(any(line.endswith("draft in Gmail") for line in shown.splitlines()), shown)
            self.assertIn("Gmail draft to pat@example.com, sam@example.com\n", shown + "\n")

    def test_a_second_draft_where_one_stands_is_recorded_not_dropped(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            started(paths)
            record_create(paths)
            self.claimed_draft(paths, cfg)
            record_create(paths, "r0000002", body="A second reply.")
            item = self.claimed_draft(paths, cfg, "r0000002", last_activity="m0000002")
            self.assertEqual(item["draft"]["gmail_draft_id"], "r0000001")
            self.assertEqual(unshown(paths), ["r0000002"])

    def test_a_draft_for_an_item_dismissed_during_the_turn_is_recorded(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            started(paths)
            item = self.claimed_draft(paths, cfg, "")
            record_create(paths)
            Store(paths).update_items(
                lambda doc: merge.set_status(doc, item["id"], "dismissed", "2999-01-01T00:00:00Z"))
            item = self.claimed_draft(paths, cfg, last_activity="m0000002")
            self.assertEqual((item["status"], item["draft"]["gmail_draft_id"]), ("dismissed", ""))
            self.assertEqual(unshown(paths), ["r0000001"])

    def test_a_result_that_does_not_validate_goes_back_once(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            started(paths)
            write_result(paths, {"schema": "alfred.result.v1", "sources": []})
            code, message = session.on_stop(paths, cfg, event(paths))
            self.assertEqual(code, 2)
            self.assertIn("could not use out/result.json", message)
            code, message = session.on_stop(paths, cfg, event(paths, stop_hook_active=True))
            self.assertEqual(code, 0)
            self.assertIn("could not use", message)
            self.assertEqual(Store(paths).load_items()["items"], [])
            self.assertTrue((paths.session_dir / "rejected-result.json").exists())

    def test_hooks_of_an_older_session_do_nothing(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            started(paths)
            write_result(paths, fixture("check-script.json")["structured"])
            other = {"session_id": str(uuid.uuid4())}
            self.assertEqual(session.on_stop(paths, cfg, other), (0, ""))
            session.on_record(paths, cfg, dict(other, tool_name=CREATE, tool_input={}, tool_response="{}"))
            self.assertEqual(Store(paths).load_items()["items"], [])
            self.assertFalse(paths.session_calls.exists())

    def test_the_draft_limit_holds_per_turn(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            started(paths)
            draft = {"replyToMessageId": "m0000001", "body": "x"}
            for _ in range(25):
                self.assertEqual(guard(paths, CREATE, draft), 0)
            self.assertEqual(guard(paths, CREATE, draft), 2)
            session.on_stop(paths, cfg, event(paths))
            self.assertEqual(guard(paths, CREATE, draft), 0)

    def test_end_names_a_draft_no_result_showed(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            started(paths)
            record_create(paths, "r0000005", "t0000005")
            session.on_end(paths, cfg, event(paths, reason="prompt_input_exit"))
            logged = [json.loads(line) for line in paths.events_file.read_text().splitlines()]
            self.assertIn(("unshown_draft", "r0000005", "gmail:t0000005"),
                          [(e["event"], e.get("draft"), e.get("key")) for e in logged])
            self.assertIsNotNone(session.load_state(paths)["ended_at"])

    def test_a_new_start_names_a_draft_a_crashed_session_left(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            started(paths)
            record_create(paths, "r0000006", "t0000006")
            session.update_state(paths, lambda state: state.update(day="2000-01-01"))
            closed(paths)
            started(paths)
            logged = [json.loads(line) for line in paths.events_file.read_text().splitlines()]
            self.assertIn(("unshown_draft", "r0000006"), [(e["event"], e.get("draft")) for e in logged])
            self.assertFalse(paths.session_calls.exists())

    def test_the_cli_hook_never_fails_with_exit_2(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            started(paths)
            paths.config_file.write_text("[alfred]\nharness = other\n")
            proc = subprocess.run([sys.executable, str(REPO / "bin" / "alfred"), "hook", "stop"],
                                  input=json.dumps(event(paths)).encode(), stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, env=home.env())
            self.assertEqual(proc.returncode, 1, proc.stderr)

    def test_the_cli_hook_sends_a_bad_result_back_with_exit_2(self):
        with TempHome() as home:
            paths, cfg = setup(home)
            started(paths)
            write_result(paths, {"schema": "something else"})
            proc = subprocess.run([sys.executable, str(REPO / "bin" / "alfred"), "hook", "stop"],
                                  input=json.dumps(event(paths)).encode(), stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, env=home.env())
            self.assertEqual(proc.returncode, 2)
            self.assertIn(b"could not use out/result.json", proc.stderr)


if __name__ == "__main__":
    unittest.main()
