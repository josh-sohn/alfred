"""The list: merging check results, the person's actions, schedule, rendering, notifications."""

import unittest
from datetime import datetime, timedelta, timezone

import helpers  # noqa: F401
from helpers import fixture

from alfred import merge, notify, schedule, sources
from alfred.harness import claude
from alfred.render import clean, render_detail, render_list
from alfred.state import iso

T0 = "2026-01-05T10:00:00Z"
T1 = "2026-01-05T11:00:00Z"
T2 = "2026-01-05T12:00:00Z"


def upsert(key="slack:C0000000001:1.0", last="1.0", draft_to="slack", **extra):
    item = {"key": key, "source": key.split(":")[0], "kind": "reply", "urgency": "today",
            "title": "Answer the question", "why": "Direct question", "last_activity": last}
    if draft_to:
        item["draft"] = {"text": "Sure, Thursday.", "to": draft_to, "based_on": last}
    item.update(extra)
    return item


def result(*ups, close=()):
    return {"schema": "alfred.result.v1", "sources": [], "upsert": list(ups),
            "close": list(close), "skip": []}


class MergeTest(unittest.TestCase):
    def test_new_items_get_status_by_destination(self):
        doc = {"items": []}
        summary = merge.apply_result(doc, result(upsert(), upsert("gmail:t1", "m1", "gmail")), T0, T0)
        self.assertEqual(len(summary.new), 2)
        statuses = {i["source"]: i["status"] for i in doc["items"]}
        self.assertEqual(statuses, {"slack": "awaiting_choice", "gmail": "open"})
        self.assertEqual(len({i["id"] for i in doc["items"]}), 2)

    def test_person_acting_during_a_check_wins(self):
        doc = {"items": []}
        merge.apply_result(doc, result(upsert()), T0, T0)
        item = doc["items"][0]
        merge.set_status(doc, item["id"], "waiting_on_you", T2)
        merge.apply_result(doc, result(upsert(last="2.0")), T1, T2)
        self.assertEqual(item["status"], "waiting_on_you")

    def test_new_activity_brings_back_waiting_item(self):
        doc = {"items": []}
        merge.apply_result(doc, result(upsert()), T0, T0)
        merge.set_status(doc, doc["items"][0]["id"], "waiting_on_you", T0)
        merge.apply_result(doc, result(upsert(last="2.0")), T1, T1)
        self.assertEqual(doc["items"][0]["status"], "awaiting_choice")

    def test_closed_item_reopens_only_on_new_activity(self):
        doc = {"items": []}
        merge.apply_result(doc, result(upsert()), T0, T0)
        merge.set_status(doc, doc["items"][0]["id"], "dismissed", T0)
        summary = merge.apply_result(doc, result(upsert()), T1, T1)
        self.assertEqual(doc["items"][0]["status"], "dismissed")
        self.assertEqual(summary.reopened, [])
        summary = merge.apply_result(doc, result(upsert(last="3.0")), T1, T1)
        self.assertEqual(doc["items"][0]["status"], "awaiting_choice")
        self.assertEqual(len(summary.reopened), 1)

    def test_close_and_edited_draft_kept(self):
        doc = {"items": []}
        merge.apply_result(doc, result(upsert(), upsert("gmail:t1", "m1", "gmail")), T0, T0)
        slack = merge.find(doc, "slack:C0000000001:1.0")
        slack["draft"]["text"] = "My own words."
        slack["draft"]["edited"] = True
        merge.apply_result(doc, result(upsert(), close=[{"key": "gmail:t1", "reason": "answered"}]), T1, T1)
        self.assertEqual(slack["draft"]["text"], "My own words.")
        self.assertEqual(merge.find(doc, "gmail:t1")["status"], "answered")

    def test_edit_made_during_a_check_survives_its_new_draft(self):
        # The check started at T0 with the model's draft; the person edited at T1; the check
        # finishes at T2 having seen new activity. The person's words must stay.
        doc = {"items": []}
        merge.apply_result(doc, result(upsert()), T0, T0)
        slack = doc["items"][0]
        slack["draft"]["text"] = "My own words."
        slack["draft"]["edited"] = True
        slack["user_changed_at"] = T1
        merge.apply_result(doc, result(upsert(last="2.0")), T0, T2)
        self.assertEqual(slack["draft"]["text"], "My own words.")
        self.assertTrue(slack["draft"]["edited"])
        # A later check with new activity, started after the edit, may redraft.
        merge.apply_result(doc, result(upsert(last="3.0")), T2, T2)
        self.assertEqual(slack["draft"]["text"], "Sure, Thursday.")

    def test_open_question_marks_the_draft_whatever_the_model_says(self):
        doc = {"items": []}
        up = upsert()
        up["draft"].update(text="Sure, [which day works?]", needs_input=False)
        merge.apply_result(doc, result(up), T0, T0)
        self.assertTrue(doc["items"][0]["draft"]["needs_input"])
        self.assertIn("needs your input", render_detail(doc["items"][0]))

    def test_draft_is_stored_as_the_screen_shows_it(self):
        doc = {"items": []}
        up = upsert()
        up["draft"]["text"] = "\nSure,\u200b  Thursday\u202e.\tThanks \n\nSam\n"
        merge.apply_result(doc, result(up), T0, T0)
        self.assertEqual(doc["items"][0]["draft"]["text"], "Sure, Thursday. Thanks\n\nSam")
        self.assertIn("  Sure, Thursday. Thanks\n  \n  Sam", render_detail(doc["items"][0]))

    def test_a_sent_reply_is_not_offered_again_when_the_thread_moves_on(self):
        doc = {"items": []}
        merge.apply_result(doc, result(upsert()), T0, T0)
        merge.set_status(doc, doc["items"][0]["id"], "sent", T0, reason="sent for you")
        merge.apply_result(doc, result(upsert(last="2.0", draft_to=None)), T1, T1)
        item = doc["items"][0]
        self.assertEqual((item["status"], item["draft"]), ("open", None))

    def test_mail_draft_is_out_of_date_only_after_newer_mail(self):
        # Gmail's thread view leaves drafts out, so a check that saw only Alfred's own draft
        # reports the same newest message: that must not mark the draft out of date.
        doc = {"items": []}
        first = upsert("gmail:t1", "m1", "gmail")
        first["draft"]["gmail_draft_id"] = "r1"
        merge.apply_result(doc, result(first), T0, T0)
        merge.apply_result(doc, result(upsert("gmail:t1", "m1", None)), T1, T1)
        item = merge.find(doc, "gmail:t1")
        self.assertFalse(item["draft"].get("outdated"))
        self.assertEqual(item["status"], "open")
        merge.apply_result(doc, result(upsert("gmail:t1", "m2", None)), T2, T2)
        self.assertTrue(item["draft"]["outdated"])

    def test_gmail_draft_id_survives_a_later_check_without_one(self):
        doc = {"items": []}
        first = upsert("gmail:t1", "m1", "gmail")
        first["draft"]["gmail_draft_id"] = "r1"
        merge.apply_result(doc, result(first), T0, T0)
        merge.apply_result(doc, result(upsert("gmail:t1", "m2", "gmail")), T1, T1)
        self.assertEqual(merge.find(doc, "gmail:t1")["draft"]["gmail_draft_id"], "r1")

    def test_long_text_is_trimmed_not_rejected(self):
        doc = {"items": []}
        merge.apply_result(doc, result(upsert(title="x" * 500)), T0, T0)
        self.assertEqual(len(doc["items"][0]["title"]), 200)

    def test_housekeeping(self):
        now = datetime(2026, 2, 1, tzinfo=timezone.utc)
        doc = {"items": [
            {"id": "aaa", "key": "k1", "status": "open", "origin": "check", "updated_at": iso(now)},
            {"id": "bbb", "key": "k2", "status": "open", "origin": "check",
             "updated_at": iso(now - timedelta(days=20))},
            {"id": "ccc", "key": "k3", "status": "done", "closed_at": iso(now - timedelta(days=30))},
        ]}
        self.assertTrue(merge.housekeeping(doc, now))
        statuses = {i["id"]: i["status"] for i in doc["items"]}
        self.assertEqual(statuses, {"aaa": "open", "bbb": "stale"})


class SourcesTest(unittest.TestCase):
    def test_bundled_sources_resolve_against_claude_names(self):
        tools = fixture("claude-tools.json")["tools"]
        loaded = sources.load_all()
        self.assertEqual(set(loaded), {"slack", "gmail"})
        slack, problems = sources.resolve(loaded["slack"], tools, claude)
        self.assertEqual(problems, [])
        self.assertEqual(slack.tools("send"), ["mcp__claude_ai_Slack__slack_send_message"])
        self.assertNotIn("mcp__claude_ai_Slack__slack_send_message", slack.tools("read"))
        gmail, problems = sources.resolve(loaded["gmail"], tools, claude)
        self.assertEqual(problems, [])
        rules = gmail.guard_rules("draft")
        self.assertEqual(rules["mcp__claude_ai_Gmail__create_draft"]["nonempty"], ["replyToMessageId"])

    def test_ambiguous_missing_and_pinned(self):
        tools = fixture("claude-tools.json")["tools"] + ["mcp__other_slack__slack_read_thread"]
        slack = sources.load_all()["slack"]
        found, problems = sources.resolve(slack, tools, claude)
        self.assertIsNone(found)
        self.assertTrue(any("ambiguous" in p for p in problems))
        found, problems = sources.resolve(
            slack, tools, claude, {"slack_read_thread": "mcp__other_slack__slack_read_thread"})
        self.assertEqual(problems, [])
        self.assertEqual(found.name("slack_read_thread"), "mcp__other_slack__slack_read_thread")
        found, problems = sources.resolve(slack, ["Read"], claude)
        self.assertTrue(any("not found" in p for p in problems))


class ScheduleTest(unittest.TestCase):
    TIMES = [(8, 30), (11, 30), (14, 30), (17, 30)]
    DAYS = {0, 1, 2, 3, 4}

    def status(self, attempt_local):
        return {"last_attempt_at": iso(attempt_local.astimezone()), "last_success_at": "x"}

    def test_first_check_is_due(self):
        self.assertTrue(schedule.is_due(datetime(2026, 1, 5, 9), {}, self.TIMES, self.DAYS)[0])

    def test_scheduled_and_not_twice(self):
        monday = datetime(2026, 1, 5, 11, 31)
        self.assertTrue(schedule.is_due(monday, self.status(datetime(2026, 1, 5, 8, 35)),
                                        self.TIMES, self.DAYS)[0])
        self.assertFalse(schedule.is_due(monday, self.status(datetime(2026, 1, 5, 11, 30, 30)),
                                         self.TIMES, self.DAYS)[0])

    def test_after_sleep_one_catch_up(self):
        # Asleep from Friday 18:00 to Monday 10:00: one check is due, and after it none until 11:30.
        monday = datetime(2026, 1, 5, 10, 0)
        self.assertTrue(schedule.is_due(monday, self.status(datetime(2026, 1, 2, 17, 31)),
                                        self.TIMES, self.DAYS)[0])
        self.assertFalse(schedule.is_due(monday, self.status(monday), self.TIMES, self.DAYS)[0])
        self.assertEqual(schedule.next_slot(monday, self.TIMES, self.DAYS), datetime(2026, 1, 5, 11, 30))

    def test_weekend_has_no_slots(self):
        saturday = datetime(2026, 1, 3, 12, 0)
        self.assertFalse(schedule.is_due(saturday, self.status(datetime(2026, 1, 2, 17, 31)),
                                         self.TIMES, self.DAYS)[0])
        self.assertEqual(schedule.next_slot(saturday, self.TIMES, self.DAYS), datetime(2026, 1, 5, 8, 30))

    def test_retry(self):
        now = datetime(2026, 1, 5, 9, 0)
        status = self.status(datetime(2026, 1, 5, 8, 31))
        status["retry_at"] = iso((now - timedelta(minutes=1)).astimezone())
        self.assertEqual(schedule.is_due(now, status, self.TIMES, self.DAYS), (True, "retry after a failed check"))


class RenderTest(unittest.TestCase):
    def test_clean_strips_terminal_control(self):
        hostile = "hi\x1b]0;owned\x07\x1b[2J there‮\tyou"
        self.assertEqual(clean(hostile), "hi]0;owned[2J there you")
        self.assertEqual(clean("x" * 20, 10), "xxxxxxx...")

    def test_list_and_detail(self):
        doc = {"items": []}
        merge.apply_result(doc, result(upsert(where="#example", asked_at=T0)), T0, T0)
        now = datetime(2026, 1, 6, 10, tzinfo=timezone.utc)
        text = render_list(doc, {"last_result": {"ok": True, "at": T0}}, now)
        self.assertIn("1 needs you", text)
        self.assertIn("needs your choice", text)
        self.assertIn("(#example, 24h)", text)
        detail = render_detail(doc["items"][0])
        self.assertIn("Sure, Thursday.", detail)
        merge.apply_result(doc, result(upsert(last="2.0", where="#example", refs={
            "channel_id": "C0000000001", "thread_ts": "1.0"})), T1, T1)
        self.assertIn("Draft, replying in C0000000001, thread 1.0:", render_detail(doc["items"][0]))
        empty = render_list({"items": []}, {}, now)
        self.assertIn("Nothing needs you", empty)


class NotifyTest(unittest.TestCase):
    def test_counts_only_by_default(self):
        items = [{"source": "slack", "title": "Secret title"}, {"source": "gmail", "title": "x"},
                 {"source": "slack", "title": "y"}]
        self.assertEqual(notify.summary_text(items), "3 new: 1 Gmail, 2 Slack")
        self.assertIn("Secret title", notify.summary_text(items, show_titles=True))

    def test_command_choice(self):
        which = {"herdr": "/x/herdr", "osascript": "/x/osascript"}.get
        cmd = notify.command_for("Alfred", "2 new", env={"HERDR_PANE_ID": "p1"}, platform="darwin", which=which)
        self.assertEqual(cmd[:3], ["herdr", "notification", "show"])
        cmd = notify.command_for("Alfred", 'say "hi"', env={}, platform="darwin", which=which)
        self.assertEqual(cmd[0], "osascript")
        self.assertIn('\\"hi\\"', cmd[2])
        cmd = notify.command_for("Alfred", "x", env={}, platform="linux", which={"notify-send": "/x"}.get)
        self.assertEqual(cmd[0], "notify-send")
        self.assertIsNone(notify.command_for("Alfred", "x", env={}, platform="linux", which=lambda _: None))


if __name__ == "__main__":
    unittest.main()
