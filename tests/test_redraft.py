"""A fresh draft on request, against the fake harness with the real guard. Synthetic data only:
every address, id and message here is invented."""

import io
import json
import unittest
from unittest import mock

import helpers  # noqa: F401
from helpers import FIXTURES, TempHome, alfred_signals, press

from alfred import cli
from alfred import config as config_mod
from alfred import merge, sources
from alfred.harness import claude
from alfred.redraft import create, redraft
from alfred.state import DirLock, Store, iso, now_utc, write_json

GET = "mcp__claude_ai_Gmail__get_draft"
UPDATE = "mcp__claude_ai_Gmail__update_draft"
CREATE = "mcp__claude_ai_Gmail__create_draft"
THREAD = "mcp__claude_ai_Gmail__get_thread"
SLACK_THREAD = "mcp__claude_ai_Slack__slack_read_thread"
SEND = "mcp__claude_ai_Slack__slack_send_message"
MAIL = "gmail:t0000001"
SLACK = "slack:C0000000001:1700000000.000100"
OLD = "Thursday at 10 works."
NEW = "Thursday at 11 works better for me."
NOTE = "make it 11, synthetic note"
QUOTE = "\n\nOn Mon, Jan 5, 2026 Pat Example <pat@example.com> wrote:\n> Does Thursday at 10 work?"


def seed(home, source="gmail", status=None, **draft):
    paths = home.paths()
    paths.ensure()
    paths.config_file.write_text("[alfred]\nharness = claude\n")
    tools = json.loads((FIXTURES / "claude-tools.json").read_text())
    write_json(paths.tools_cache, {"harness": "claude", "at": iso(now_utc()), "tools": tools["tools"]})
    if source == "gmail":
        up = {"key": MAIL, "source": "gmail", "kind": "meeting", "urgency": "now",
              "title": "Confirm Thursday's sync", "why": "Scheduling question", "last_activity": "m0000001",
              "refs": {"thread_id": "t0000001", "message_id": "m0000001"},
              "draft": dict({"text": OLD, "to": "gmail", "based_on": "m0000001", "gmail_draft_id": "r0000001",
                             "url": "https://example.com/mail/draft/r0000001",
                             "recipients": ["pat@example.com"], "subject": "Re: Sync next week"}, **draft)}
    else:
        up = {"key": SLACK, "source": "slack", "kind": "reply", "urgency": "today", "title": "Synthetic ask",
              "why": "Direct question", "last_activity": "1700000000.000100",
              "refs": {"channel_id": "C0000000001", "thread_ts": "1700000000.000100"},
              "draft": {"text": OLD, "to": "slack", "based_on": "1700000000.000100"}}
    store = Store(paths)

    def put(doc):
        merge.apply_result(doc, {"upsert": [up], "close": [], "skip": [], "sources": []},
                           iso(now_utc()), iso(now_utc()))
        item = doc["items"][0]
        if source == "gmail":  # what keep_own_drafts records from a create call
            item["draft"].update(recipients=up["draft"]["recipients"], subject=up["draft"]["subject"])
        if status:
            merge.set_status(doc, item["id"], status, iso(now_utc()))
    store.update_items(put)
    return paths, config_mod.load(paths.config_file), store


FACT = {"text": "Synthetic internal fact.", "link": "https://example.com/0000", "internal": True,
        "value": "Thursday at 10"}


def warned(store):
    """The item's research as a check leaves it after warning about its draft."""
    store.update_items(lambda doc: doc["items"][0].update(research={
        "brief": "", "facts": [FACT], "warnings": ["Check the Gmail draft before sending: synthetic."]}))


def fetched(**fields):
    message = {"id": "m0000099", "toRecipients": ["Pat Example <pat@example.com>"],
               "subject": "Re: Sync next week", "plaintextBody": OLD}
    message.update(fields)
    return json.dumps({"id": "r0000001", "message": message})


GET_STEP = {"tool": GET, "input": {"draftId": "r0000001", "messageFormat": "FULL_CONTENT"}}
READ_STEP = {"tool": THREAD, "input": {"threadId": "t0000001"}, "response": "synthetic thread"}


def read_session(get_response=None, steps=None, **result):
    get = dict(GET_STEP, response=get_response or fetched())
    structured = {"schema": "alfred.redraft-result.v1", "outcome": "ok", "text": NEW,
                  "to": ["pat@example.com"], "subject": "Re: Sync next week", "reply_to": "m0000002"}
    structured.update(result)
    return {"steps": steps if steps is not None else [READ_STEP, get], "structured": structured}


def write_session(tool, args, response=None, extra=None):
    steps = [{"tool": tool, "input": args, "response": response or json.dumps(
        {"id": "r0000002" if tool == CREATE else "r0000001", "threadId": "t0000001",
         "viewUrl": "https://example.com/mail/draft/r0000002"})}]
    return {"steps": steps + (extra or [])}


def script(home, first, second=None):
    body = {"synthetic": True, "by_prompt": {"REDRAFT.md": first, "WRITE.md": second or {"steps": []}}}
    path = home.root / "redraft-script.json"
    path.write_text(json.dumps(body))
    home.set(FAKE_CLAUDE_SCRIPT=str(path))


def runs(paths, label):
    return sorted(d for d in paths.runs_dir.iterdir() if d.name.endswith("-" + label))


def argv_of(run_dir):
    argv = json.loads((run_dir / "fake-argv.json").read_text())
    return (argv[argv.index("--allowedTools") + 1].split(","),
            argv[argv.index("--disallowedTools") + 1].split(","))


def guard_log(run_dir):
    return [json.loads(line) for line in (run_dir / "guard.log").read_text().splitlines()]


def events(paths):
    return [json.loads(line) for line in paths.events_file.read_text().splitlines()] \
        if paths.events_file.exists() else []


UPDATE_ARGS = {"draftId": "r0000001", "to": ["pat@example.com"], "subject": "Re: Sync next week", "body": NEW}
CREATE_ARGS = {"replyToMessageId": "m0000002", "to": ["pat@example.com"], "subject": "Re: Sync next week",
               "body": NEW}


class MailRedraftTest(unittest.TestCase):
    def test_a_draft_still_alfreds_own_is_updated_in_place(self):
        with TempHome() as home:
            paths, cfg, store = seed(home)
            script(home, read_session(), write_session(UPDATE, UPDATE_ARGS))
            result = redraft(paths, cfg, MAIL, NOTE)
            self.assertEqual(result.outcome, "updated", result.message)
            draft = merge.find(store.load_items(), MAIL)["draft"]
            self.assertEqual((draft["text"], draft["gmail_draft_id"], draft["recipients"]),
                             (NEW, "r0000001", ["pat@example.com"]))
            self.assertFalse(draft.get("outdated"))
            # The first session reads and has no write tool; the second has exactly one.
            allowed, denied = argv_of(runs(paths, "redraft")[-1])
            self.assertEqual(set(allowed), {"Read", THREAD, GET})
            for tool in (UPDATE, CREATE, SEND, "mcp__claude_ai_Gmail__delete_draft"):
                self.assertIn(tool, denied)
            allowed, denied = argv_of(runs(paths, "redraft-write")[-1])
            self.assertEqual(set(allowed), {"Read", UPDATE})
            self.assertIn(CREATE, denied)
            # His note is kept on the item, in the private state folder, and nowhere in events.
            self.assertEqual(merge.find(store.load_items(), MAIL)["redraft"]["note"], NOTE)
            self.assertNotIn("synthetic note", paths.events_file.read_text())
            self.assertEqual([e["outcome"] for e in events(paths) if e["event"] == "redraft"], ["updated"])

    def test_a_fresh_draft_drops_the_warnings_about_the_old_one_and_keeps_the_facts(self):
        with TempHome() as home:
            paths, cfg, store = seed(home)
            warned(store)
            script(home, read_session(), write_session(UPDATE, UPDATE_ARGS))
            self.assertEqual(redraft(paths, cfg, MAIL, NOTE).outcome, "updated")
            research = merge.find(store.load_items(), MAIL)["research"]
            self.assertEqual((research["facts"][0]["text"], research["warnings"]), (FACT["text"], []))

    def test_gmails_quoted_history_is_kept_on_an_update(self):
        with TempHome() as home:
            paths, cfg, store = seed(home)
            args = dict(UPDATE_ARGS, body=NEW + QUOTE)
            script(home, read_session(fetched(plaintextBody=OLD + QUOTE)), write_session(UPDATE, args))
            self.assertEqual(redraft(paths, cfg, MAIL).outcome, "updated")
            self.assertEqual(merge.find(store.load_items(), MAIL)["draft"]["text"], NEW)

    def test_an_untouched_draft_with_indents_double_spaces_and_tabs_is_updated_in_place(self):
        written = "Thursday at 10 works.\r\n  - bring  the\tnumbers\r\n"
        with TempHome() as home:
            paths, cfg, store = seed(home, text=written)
            self.assertEqual(merge.find(store.load_items(), MAIL)["draft"]["text"],
                             "Thursday at 10 works.\n- bring the numbers")
            script(home, read_session(fetched(plaintextBody=written)), write_session(UPDATE, UPDATE_ARGS))
            result = redraft(paths, cfg, MAIL)
            self.assertEqual(result.outcome, "updated", result.message)
            self.assertEqual(merge.find(store.load_items(), MAIL)["draft"]["text"], NEW)

    def test_one_changed_word_in_an_indented_draft_is_left_alone(self):
        written = "Thursday at 10 works.\n  - bring  the\tnumbers"
        with TempHome() as home:
            paths, cfg, store = seed(home, text=written)
            script(home, read_session(fetched(plaintextBody=written.replace("numbers", "slides"))),
                   write_session(CREATE, CREATE_ARGS))
            result = redraft(paths, cfg, MAIL)
            self.assertEqual(result.outcome, "beside", result.message)
            self.assertEqual(merge.find(store.load_items(), MAIL)["draft"]["gmail_draft_id"], "r0000002")

    def test_a_draft_the_person_touched_is_left_alone_and_a_new_one_written_beside_it(self):
        touched = [{"plaintextBody": OLD + " Also bringing the numbers."},
                   {"plaintextBody": OLD + "\n\nThanks, Sam"},
                   {"plaintextBody": OLD + " \ufdd0"},
                   {"ccRecipients": ["sam@example.com"]}, {"bccRecipients": ["sam@example.com"]},
                   {"attachmentIds": ["a0000001"]}, {"attachments": [{"filename": "synthetic.pdf"}]},
                   {"toRecipients": ["pat@example.com", "sam@example.com"]},
                   {"subject": "Re: Sync next week (moved)"}]
        for change in touched:
            with TempHome() as home:
                paths, cfg, store = seed(home)
                # A session that tries the update anyway cannot: the tool is not in its session.
                script(home, read_session(fetched(**change)),
                       write_session(UPDATE, UPDATE_ARGS, extra=write_session(CREATE, CREATE_ARGS)["steps"]))
                result = redraft(paths, cfg, MAIL)
                self.assertEqual(result.outcome, "beside", (change, result.message))
                self.assertIn("Left your draft alone", result.message)
                log = guard_log(runs(paths, "redraft-write")[-1])
                self.assertEqual([(e["tool"], e["allowed"]) for e in log if e["tool"] != "Read"],
                                 [(CREATE, True)], change)
                self.assertIn(UPDATE, argv_of(runs(paths, "redraft-write")[-1])[1])
                draft = merge.find(store.load_items(), MAIL)["draft"]
                self.assertEqual((draft["gmail_draft_id"], draft["text"], draft["based_on"]),
                                 ("r0000002", NEW, "m0000002"))
                self.assertIn({"draft": "r0000001", "key": MAIL},
                              [{"draft": e["draft"], "key": e["key"]} for e in events(paths)
                               if e["event"] == "unshown_draft"])

    def test_a_draft_whose_fields_cannot_be_told_is_treated_as_his(self):
        no_body = json.dumps({"id": "r0000001", "message": {"toRecipients": ["pat@example.com"]}})
        for answer in (json.dumps({"id": "r0000001", "snippet": "synthetic"}), "not json", no_body):
            with TempHome() as home:
                paths, cfg, store = seed(home)
                script(home, read_session(answer), write_session(CREATE, CREATE_ARGS))
                self.assertEqual(redraft(paths, cfg, MAIL).outcome, "beside", answer)

    def test_a_draft_that_cannot_be_read_or_is_gone_changes_nothing_and_a_new_one_is_offered(self):
        gone = dict(GET_STEP, response="Requested entity was not found (synthetic)", error=True)
        for steps in ([READ_STEP], [READ_STEP, gone], [READ_STEP, dict(GET_STEP, input={"draftId": "r0000077"})]):
            with TempHome() as home:
                paths, cfg, store = seed(home)
                script(home, read_session(steps=steps), write_session(CREATE, CREATE_ARGS))
                before = store.load_items()
                result = redraft(paths, cfg, MAIL)
                self.assertEqual((result.outcome, result.offer_new), ("unchanged", True), result.message)
                self.assertIn("could not read the draft", result.message)
                self.assertEqual(runs(paths, "redraft-write"), [])
                self.assertEqual(store.load_items()["items"], before["items"])

            with TempHome() as home:
                paths, cfg, store = seed(home)
                script(home, read_session(steps=[READ_STEP]), write_session(CREATE, CREATE_ARGS))
                result = redraft(paths, cfg, MAIL, new=True)
                self.assertEqual(result.outcome, "beside", result.message)
                allowed, _ = argv_of(runs(paths, "redraft")[-1])
                self.assertNotIn(GET, allowed)

    def test_the_write_must_be_exactly_what_alfred_decided(self):
        for wrong in (dict(UPDATE_ARGS, body=NEW + " P.S. synthetic"), dict(UPDATE_ARGS, cc=["sam@example.com"]),
                      dict(UPDATE_ARGS, draftId="r0000077"), dict(UPDATE_ARGS, to=["sam@example.com"])):
            with TempHome() as home:
                paths, cfg, store = seed(home)
                script(home, read_session(), write_session(UPDATE, wrong))
                result = redraft(paths, cfg, MAIL)
                self.assertEqual(result.outcome, "unchanged", wrong)
                self.assertEqual(merge.find(store.load_items(), MAIL)["draft"]["text"], OLD)
        with TempHome() as home:
            paths, cfg, store = seed(home)
            script(home, read_session(), write_session(UPDATE, UPDATE_ARGS,
                                                       extra=write_session(UPDATE, UPDATE_ARGS)["steps"]))
            self.assertEqual(redraft(paths, cfg, MAIL).outcome, "updated")
            log = guard_log(runs(paths, "redraft-write")[-1])
            self.assertEqual([e["allowed"] for e in log if e["tool"] == UPDATE], [True, False])

    def test_a_write_cut_off_before_its_answer_is_reported_unknown(self):
        with TempHome() as home:
            paths, cfg, store = seed(home)
            step = dict(write_session(UPDATE, UPDATE_ARGS)["steps"][0], die=True)
            script(home, read_session(), {"steps": [step]})
            result = redraft(paths, cfg, MAIL)
            self.assertEqual(result.outcome, "unknown", result.message)
            self.assertEqual(merge.find(store.load_items(), MAIL)["draft"]["text"], OLD)

    def test_a_new_draft_on_another_thread_is_named_not_shown(self):
        with TempHome() as home:
            paths, cfg, store = seed(home)
            script(home, read_session(steps=[READ_STEP]), write_session(
                CREATE, CREATE_ARGS, response=json.dumps({"id": "r0000002", "threadId": "t0000099"})))
            result = redraft(paths, cfg, MAIL, new=True)
            self.assertEqual(result.outcome, "unknown", result.message)
            self.assertEqual(merge.find(store.load_items(), MAIL)["draft"]["gmail_draft_id"], "r0000001")
            self.assertIn(("r0000002", "gmail:t0000099"),
                          [(e["draft"], e["key"]) for e in events(paths) if e["event"] == "unshown_draft"])

    def test_a_reply_not_in_the_mailbox_yet_is_stored_and_shown_and_written_nowhere(self):
        from alfred.app.app import App

        def in_the_app(paths, cfg):  # no session behind it, as in a popup
            app = App(paths, cfg)
            press(app, "enter", "r", "2", *NOTE, "enter")
            self.assertEqual(app.screen, "respond")
            return app.render(115, 30).text()

        def in_a_shell(paths, cfg):
            with mock.patch("sys.stdout", io.StringIO()) as out, alfred_signals():
                self.assertEqual(cli.main(["redraft", MAIL, "--note", NOTE, "--new"]), 0)
            return out.getvalue()

        for ask in (in_the_app, in_a_shell):
            with TempHome() as home:
                paths, cfg, store = seed(home, gmail_draft_id="", url="")
                script(home, read_session(steps=[READ_STEP]), write_session(CREATE, CREATE_ARGS))
                self.assertIn(NEW, ask(paths, cfg))
                item = merge.find(store.load_items(), MAIL)
                self.assertEqual((item["status"], item["draft"]["text"], item["draft"]["gmail_draft_id"]),
                                 ("open", NEW, ""))
                self.assertEqual(item["refs"], {"thread_id": "t0000001", "message_id": "m0000002"})
                self.assertIn(CREATE, argv_of(runs(paths, "redraft")[-1])[1])
                self.assertEqual(runs(paths, "redraft-write"), [])
                # Option 1 then creates exactly that text, answering the message it was written for.
                self.assertEqual(create(paths, cfg, item).outcome, "new")

    def test_bad_recipients_or_a_failed_session_change_nothing(self):
        for first in (read_session(to=["not an address"]), read_session(to=[]),
                      dict(read_session(), structured={"schema": "alfred.redraft-result.v1", "outcome": "error",
                                                       "note": "signed out"})):
            with TempHome() as home:
                paths, cfg, store = seed(home)
                script(home, first, write_session(UPDATE, UPDATE_ARGS))
                self.assertEqual(redraft(paths, cfg, MAIL).outcome, "unchanged")
                self.assertEqual(runs(paths, "redraft-write"), [])


class RedraftRulesTest(unittest.TestCase):
    def test_runs_under_the_check_lock(self):
        with TempHome() as home:
            paths, cfg, store = seed(home)
            with DirLock(paths.check_lock).acquire():
                result = redraft(paths, cfg, MAIL)
            self.assertIn("A check is running", result.message)
            self.assertEqual(runs(paths, "redraft"), [])

    def test_closed_or_possibly_sent_items_are_refused(self):
        with TempHome() as home:
            paths, cfg, store = seed(home, source="slack")
            store.update_items(lambda doc: doc["items"][0].update(
                status="waiting_on_you", sent={"confirmed": False, "approved_at": "x"}))
            self.assertIn("may have been sent", redraft(paths, cfg, SLACK).message)
            store.update_items(lambda doc: merge.set_status(doc, SLACK, "done", iso(now_utc())))
            self.assertIn("closed", redraft(paths, cfg, SLACK).message)
            self.assertEqual(runs(paths, "redraft"), [])

    def test_a_connection_without_the_redraft_tools_still_checks(self):
        tools = [t for t in json.loads((FIXTURES / "claude-tools.json").read_text())["tools"]
                 if not t.endswith(("get_draft", "update_draft"))]
        gmail, problems = sources.resolve(sources.load_all()["gmail"], tools, claude)
        self.assertEqual(problems, [])
        self.assertIsNone(gmail.name("update_draft"))
        self.assertEqual(gmail.tools("draft"), [CREATE])




class SlackRedraftTest(unittest.TestCase):
    def test_a_fresh_slack_reply_waits_for_the_choice_again_and_nothing_goes_to_slack(self):
        with TempHome() as home:
            paths, cfg, store = seed(home, source="slack", status="waiting_on_you")
            store.update_items(lambda doc: doc["items"][0]["draft"].update(text="My own edit.", edited=True))
            read = {"tool": SLACK_THREAD, "input": {"channel_id": "C0000000001", "message_ts": "1700000000.000100"},
                    "response": "synthetic thread"}
            send = {"tool": SEND, "input": {"channel_id": "C0000000001", "message": NEW}}
            script(home, {"steps": [read, send], "structured": {
                "schema": "alfred.redraft-result.v1", "outcome": "ok", "text": NEW,
                "based_on": "1700000000.000200"}})
            result = redraft(paths, cfg, SLACK, NOTE)
            self.assertEqual(result.outcome, "list", result.message)
            item = merge.find(store.load_items(), SLACK)
            self.assertEqual(item["status"], "awaiting_choice")
            self.assertEqual((item["draft"]["text"], item["draft"]["edited"], item["draft"]["based_on"]),
                             (NEW, False, "1700000000.000200"))
            self.assertEqual(item["asked"]["waiting_on"], "choice")
            run_dir = runs(paths, "redraft")[-1]
            allowed, denied = argv_of(run_dir)
            self.assertEqual(set(allowed), {"Read", SLACK_THREAD})
            for tool in (SEND, "mcp__claude_ai_Slack__slack_send_message_draft"):
                self.assertIn(tool, denied)
            # The send the session tried was not even in its session, so it never reached Slack.
            self.assertEqual([(e["tool"], e["allowed"]) for e in guard_log(run_dir)
                              if e["tool"].startswith("mcp__")], [(SLACK_THREAD, True)])
            self.assertEqual(runs(paths, "redraft-write"), [])


    def test_a_fresh_slack_reply_drops_the_warnings_about_the_old_one(self):
        with TempHome() as home:
            paths, cfg, store = seed(home, source="slack")
            warned(store)
            read = {"tool": SLACK_THREAD, "input": {"channel_id": "C0000000001", "message_ts": "1700000000.000100"},
                    "response": "synthetic thread"}
            script(home, {"steps": [read], "structured": {
                "schema": "alfred.redraft-result.v1", "outcome": "ok", "text": NEW}})
            self.assertEqual(redraft(paths, cfg, SLACK, NOTE).outcome, "list")
            research = merge.find(store.load_items(), SLACK)["research"]
            self.assertEqual((research["facts"][0]["text"], research["warnings"]), (FACT["text"], []))


SHOWN_ARGS = {"replyToMessageId": "m0000001", "to": ["pat@example.com"], "subject": "Re: Sync next week",
              "body": OLD}


class CreateShownTest(unittest.TestCase):
    """Mail option 1 in the app: one write session creates exactly the draft on screen."""

    def unwritten(self, home):
        paths, cfg, store = seed(home, gmail_draft_id="", url="")
        return paths, cfg, store, store.load_items()["items"][0]

    def test_it_creates_exactly_what_was_shown_and_closes_the_item(self):
        with TempHome() as home:
            paths, cfg, store, shown = self.unwritten(home)
            script(home, {"steps": []}, write_session(CREATE, SHOWN_ARGS))
            result = create(paths, cfg, shown)
            self.assertEqual(result.outcome, "new", result.message)
            self.assertIn("Saved in Gmail", result.message)
            item = merge.find(store.load_items(), MAIL)
            self.assertEqual((item["status"], item["draft"]["gmail_draft_id"]), ("done", "r0000002"))
            self.assertEqual(len(runs(paths, "redraft-write")), 1)
            self.assertEqual(runs(paths, "redraft"), [])  # no reading session: nothing to decide

    def test_the_guard_blocks_any_other_write(self):
        with TempHome() as home:
            paths, cfg, store, shown = self.unwritten(home)
            for changed in (dict(SHOWN_ARGS, to=["someone@example.com"]), dict(SHOWN_ARGS, body="Other."),
                            dict(SHOWN_ARGS, cc=["pat@example.com"])):
                script(home, {"steps": []}, write_session(CREATE, changed))
                self.assertEqual(create(paths, cfg, shown).outcome, "unchanged")
                self.assertEqual(merge.find(store.load_items(), MAIL)["draft"]["gmail_draft_id"], "")

    def test_nothing_is_written_when_the_draft_changed_since_it_was_shown(self):
        with TempHome() as home:
            paths, cfg, store, shown = self.unwritten(home)
            store.update_items(lambda doc: doc["items"][0]["draft"].update(recipients=["other@example.com"]))
            script(home, {"steps": []}, write_session(CREATE, SHOWN_ARGS))
            self.assertEqual(create(paths, cfg, shown).outcome, "changed")
            self.assertEqual(runs(paths, "redraft-write"), [])

    def test_a_draft_with_a_question_or_no_recipient_is_not_created(self):
        with TempHome() as home:
            paths, cfg, store, _ = self.unwritten(home)
            store.update_items(lambda doc: doc["items"][0]["draft"].update(text="Thursday [which time?]"))
            self.assertIn("question", create(paths, cfg, store.load_items()["items"][0]).message)
            store.update_items(lambda doc: doc["items"][0]["draft"].update(text=OLD, recipients=[]))
            self.assertIn("whom the reply goes to", create(paths, cfg, store.load_items()["items"][0]).message)
            self.assertEqual(runs(paths, "redraft-write"), [])

    def test_it_creates_the_recipients_and_subject_as_the_screen_shows_them(self):
        with TempHome() as home:
            paths, cfg, store, _ = self.unwritten(home)
            store.update_items(lambda doc: doc["items"][0]["draft"].update(
                recipients=["pat@exam\u200bple.com"], subject="Re:  Sync\u202e next week "))
            script(home, {"steps": []}, write_session(CREATE, SHOWN_ARGS))
            result = create(paths, cfg, store.load_items()["items"][0])
            self.assertEqual(result.outcome, "new", result.message)


class AppAndShellTest(unittest.TestCase):
    @mock.patch("alfred.app.app.ANSWER_SECONDS", 0)
    def test_changing_a_draft_in_the_mailbox_offers_a_new_one_when_it_cannot_be_read(self):
        from alfred.app.app import App

        for key, outcome in (("y", "r0000002"), ("n", "r0000001")):
            with TempHome() as home:
                paths, cfg, store = seed(home)
                script(home, read_session(steps=[READ_STEP]), write_session(CREATE, CREATE_ARGS))
                app = App(paths, cfg)
                press(app, "enter", "r", "2", *NOTE, "enter")
                self.assertIn("could not read the draft", app.toast[0])
                self.assertIsNotNone(app.confirm)
                self.assertNotIn("synthetic note", app.render(115, 30).text())
                press(app, key)
                self.assertEqual("✓" in app.render(115, 30).text().splitlines()[-1], key == "y")
                self.assertEqual(merge.find(store.load_items(), MAIL)["draft"]["gmail_draft_id"], outcome)

    def test_alfred_redraft_from_a_shell(self):
        with TempHome() as home:
            paths, cfg, store = seed(home)
            script(home, read_session(), write_session(UPDATE, UPDATE_ARGS))
            with mock.patch("sys.stdout"), alfred_signals():
                self.assertEqual(cli.main(["redraft", MAIL, "--note", NOTE]), 0)
                self.assertEqual(cli.main(["redraft", "nope"]), 1)
            self.assertEqual(merge.find(store.load_items(), MAIL)["draft"]["text"], NEW)


if __name__ == "__main__":
    unittest.main()
