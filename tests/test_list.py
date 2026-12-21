"""The list: merging check results, the person's actions, rendering, notifications."""

import io
import re
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import helpers  # noqa: F401
from helpers import fixture, item_view

from alfred import merge, notify, sources
from alfred.app import model
from alfred.harness import claude
from alfred.render import clean, render_list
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

    def test_the_same_moment_written_another_way_is_not_new_activity(self):
        doc = {"items": []}
        key = "linear:ENG-0000"
        merge.apply_result(doc, result(upsert(key, "2026-12-18T10:00:00Z", "none")), T0, T0)
        merge.set_status(doc, key, "dismissed", T0)
        for same in ("2026-12-18T10:00:00.000Z", "2026-12-18T10:00:00+00:00", "2026-12-18T11:00:00+01:00"):
            summary = merge.apply_result(doc, result(upsert(key, same, "none")), T1, T1)
            self.assertEqual((merge.find(doc, key)["status"], summary.reopened), ("dismissed", []))
        summary = merge.apply_result(doc, result(upsert(key, "2026-12-18T10:00:01Z", "none")), T1, T1)
        self.assertEqual((merge.find(doc, key)["status"], len(summary.reopened)), ("open", 1))

    def test_only_an_item_that_changed_counts_as_updated(self):
        doc = {"items": []}
        linear = "linear:ENG-0000"
        merge.apply_result(doc, result(upsert(), upsert(linear, "2026-12-18T10:00:00Z", "none")), T0, T0)
        # reworded, and the same moment written another way: nothing the person acts on changed
        summary = merge.apply_result(doc, result(
            upsert(why="Asked directly in the thread"),
            upsert(linear, "2026-12-18T10:00:00.000Z", "none", title="Reply on the ticket")), T1, T1, True)
        self.assertEqual(summary.updated, [])
        self.assertEqual(merge.find(doc, linear)["last_activity"], "2026-12-18T10:00:00Z")
        summary = merge.apply_result(doc, result(upsert(urgency="now"), upsert(linear, "2026-12-18T10:00:00Z", "none")),
                                     T2, T2, True)
        self.assertEqual([item["key"] for item in summary.updated], ["slack:C0000000001:1.0"])

    def test_a_reopened_item_joins_the_checklist_at_the_end(self):
        doc = {"items": []}
        first, second = upsert("slack:C0000000001:1.0"), upsert("slack:C0000000001:2.0", last="2.0")
        merge.apply_result(doc, result(first), T0, T0)
        merge.apply_result(doc, result(second), T1, T1)
        merge.set_status(doc, first["key"], "dismissed", T1)
        merge.apply_result(doc, result(dict(first, last_activity="3.0")), T2, T2)
        self.assertEqual([item["key"] for item in merge.checklist(doc)], [second["key"], first["key"]])
        numbers = {entry["key"]: entry["number"] for entry in merge.open_snapshot(doc)}
        self.assertEqual(numbers, {second["key"]: 1, first["key"]: 2})

    def test_a_draft_goes_through_the_source_its_item_came_from(self):
        doc = {"items": []}
        merge.apply_result(doc, result(upsert("gmail:t1", "m1", draft_to="slack"),
                                       upsert("linear:ENG-0000", "c1", draft_to="none")), T0, T0)
        drafts = {item["source"]: (item["draft"]["to"], item["status"]) for item in doc["items"]}
        self.assertEqual(drafts, {"gmail": ("gmail", "open"), "linear": ("none", "open")})

    def test_a_new_draft_without_research_drops_warnings_about_the_old_one(self):
        doc = {"items": []}
        fact = {"text": "Synthetic fact.", "link": "https://example.com/0000", "value": "x"}
        merge.apply_result(doc, result(upsert(research={"facts": [fact], "warnings": ["Check it."]})), T0, T0)
        merge.apply_result(doc, result(upsert(last="2.0", draft={"text": "New.", "to": "slack"})), T1, T1)
        research = doc["items"][0]["research"]
        self.assertEqual((research["facts"][0]["text"], research["warnings"]), ("Synthetic fact.", []))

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

    def test_a_refresh_keeps_an_edited_draft_even_after_newer_activity(self):
        doc = {"items": []}
        merge.apply_result(doc, result(upsert()), T0, T0)
        slack = doc["items"][0]
        slack["draft"].update(text="My own words.", edited=True)
        merge.apply_result(doc, result(upsert(last="2.0")), T1, T1, refresh=True)
        self.assertEqual((slack["draft"]["text"], slack["updated_at"]), ("My own words.", T1))
        self.assertTrue(slack["draft"]["outdated"])
        self.assertEqual(model.state(slack), "draft out of date")

    def test_open_question_marks_the_draft_whatever_the_model_says(self):
        doc = {"items": []}
        up = upsert()
        up["draft"].update(text="Sure, [which day works?]", needs_input=False)
        merge.apply_result(doc, result(up), T0, T0)
        self.assertTrue(doc["items"][0]["draft"]["needs_input"])
        self.assertIn("needs your input", item_view(doc["items"][0]))

    def test_draft_is_stored_as_the_screen_shows_it(self):
        doc = {"items": []}
        up = upsert()
        up["draft"]["text"] = "\nSure,\u200b  Thursday\u202e.\tThanks \ufdd0\n\nSam\n"
        merge.apply_result(doc, result(up), T0, T0)
        self.assertEqual(doc["items"][0]["draft"]["text"], "Sure, Thursday. Thanks\n\nSam")
        lines = [line.strip(" │") for line in item_view(doc["items"][0]).splitlines()]
        at = lines.index("Sure, Thursday. Thanks")
        self.assertEqual(lines[at:at + 3], ["Sure, Thursday. Thanks", "", "Sam"])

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

    def test_the_conversation_is_kept_trimmed_and_kept_only_while_nothing_new_happened(self):
        messages = [{"from": "Person %d" % n, "text": "Synthetic %d." % n} for n in range(25)]
        messages[-1] = {"from": "Sam Example", "to": "you", "at": "2026-01-05T09:00:00.000+01:00",
                        "text": "x" * 9000, "asks": True}
        doc = {"items": []}
        merge.apply_result(doc, result(upsert(messages=messages)), T0, T0)
        kept = doc["items"][0]["messages"]
        self.assertEqual(len(kept), merge.MAX_MESSAGES)
        self.assertEqual(kept[0], {"from": "Person 5", "to": "", "at": "", "text": "Synthetic 5.", "asks": False})
        self.assertEqual((kept[-1]["at"], len(kept[-1]["text"]), kept[-1]["asks"]),
                         ("2026-01-05T08:00:00Z", merge.MESSAGE_LIMIT, True))
        merge.apply_result(doc, result(upsert(excerpt="Same as before?")), T1, T1)
        self.assertEqual(doc["items"][0]["messages"], kept)  # no new activity: the conversation still holds
        merge.apply_result(doc, result(upsert(last="2.0", excerpt="And the new ask?")), T1, T1)
        item = doc["items"][0]
        self.assertEqual((item["messages"], item["excerpt"]), ([], "And the new ask?"))  # never the stale one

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

    def test_an_item_refreshed_without_newer_activity_still_goes_stale(self):
        doc = {"items": []}
        merge.apply_result(doc, result(upsert()), T0, T0)
        later = datetime(2026, 1, 20, tzinfo=timezone.utc)
        merge.apply_result(doc, result(upsert(title="Refreshed ask")), iso(later), iso(later), refresh=True)
        self.assertEqual(doc["items"][0]["status"], "stale")


    def test_a_date_is_kept_once_per_key_a_later_check_moves_or_removes_it_and_a_passed_one_drops(self):
        now = datetime(2026, 2, 1, 12, tzinfo=timezone.utc)
        today = now.astimezone().date()

        def date(key, at, title="Design review"):
            return {"key": key, "source": key.split(":")[0], "at": at, "title": title,
                    "from": "Pat Example", "link": "https://example.com/mail/t0000001"}
        doc = {"items": []}
        first = result()
        first["dates"] = [date("gmail:t1:meeting", "2026-02-03T10:00:00-08:00"),
                          date("linear:ENG-0042:due", (today + timedelta(days=5)).isoformat(), "Partition plan"),
                          date("slack:C1:1.0:deadline", "next Friday")]  # not a day or a time: dropped
        merge.apply_result(doc, first, iso(now), iso(now))
        self.assertEqual([(d["key"], d["at"]) for d in doc["dates"]],
                         [("gmail:t1:meeting", "2026-02-03T18:00:00Z"),
                          ("linear:ENG-0042:due", (today + timedelta(days=5)).isoformat())])

        later = result()
        later["dates"] = [date("gmail:t1:meeting", "2026-02-04T18:00:00Z", "Design review, moved")]
        later["dates_gone"] = [{"key": "linear:ENG-0042:due"}]
        merge.apply_result(doc, later, iso(now), iso(now))
        self.assertEqual([(d["key"], d["at"], d["title"]) for d in doc["dates"]],
                         [("gmail:t1:meeting", "2026-02-04T18:00:00Z", "Design review, moved")])

        doc["dates"] += [date("gmail:t2:meeting", iso(now - timedelta(minutes=1))),
                         date("gmail:t3:deadline", (today - timedelta(days=1)).isoformat()),
                         date("gmail:t4:deadline", today.isoformat())]
        self.assertTrue(merge.housekeeping(doc, now))
        self.assertEqual([d["key"] for d in doc["dates"]], ["gmail:t1:meeting", "gmail:t4:deadline"])
        self.assertFalse(merge.housekeeping(doc, now))


class SourcesTest(unittest.TestCase):
    def test_bundled_sources_resolve_against_claude_names(self):
        tools = fixture("claude-tools.json")["tools"]
        loaded = sources.load_all()
        self.assertTrue({"slack", "gmail"} <= set(loaded))
        slack, problems = sources.resolve(loaded["slack"], tools, claude)
        self.assertEqual(problems, [])
        self.assertEqual(slack.tools("send"), ["mcp__claude_ai_Slack__slack_send_message"])
        self.assertNotIn("mcp__claude_ai_Slack__slack_send_message", slack.tools("read"))
        gmail, problems = sources.resolve(loaded["gmail"], tools, claude)
        self.assertEqual(problems, [])
        rules = gmail.guard_rules("draft")
        self.assertEqual(rules["mcp__claude_ai_Gmail__create_draft"]["nonempty"], ["replyToMessageId"])

    def test_only_gmail_drafts_only_slack_sends_and_every_other_source_only_reads(self):
        # The fixture's harness has no Atlassian connector; these synthetic names stand in for it.
        atlassian = ["mcp__claude_ai_Atlassian__%s" % name for name in (
            "getAccessibleAtlassianResources", "atlassianUserInfo", "searchJiraIssuesUsingJql", "getJiraIssue",
            "getVisibleJiraProjects", "editJiraIssue", "addCommentToJiraIssue")]
        tools = fixture("claude-tools.json")["tools"] + atlassian
        writes = re.compile(r"save|create|update|delete|send|upsert|merge|add|trash|share|resolve")
        for name, source in sources.load_all().items():
            with self.subTest(source=name):
                found, problems = sources.resolve(source, tools, claude)
                self.assertEqual(problems, [])
                self.assertTrue(found.tools("probe"))
                self.assertLessEqual(set(found.tools("probe")), set(found.tools("read")))
                for tool in found.tools("read"):
                    self.assertIsNone(writes.search(tool.split("__")[-1]), tool)
                if name in ("slack", "gmail"):
                    continue
                for role in ("draft", "send", "send_read", "redraft_read", "redraft_write"):
                    self.assertEqual(found.server.get(role, []), [], role)
                self.assertEqual(source.drafts_to, "none")

    def test_every_connected_source_not_watched_is_looked_up_in_and_a_broken_one_is_named(self):
        from alfred import check, config as config_mod

        tools = fixture("claude-tools.json")["tools"]
        cfg = config_mod.loads("[source.slack]\nmode = watched\n[source.notion]\nmode = off\n")
        lookups, problems = check.resolve_lookups(cfg, tools, claude)
        self.assertEqual((sorted(lookups), problems), (["attio", "drive", "notion"], {}))
        broken = [tool for tool in tools if not tool.endswith("__search_files")]  # Drive, half shown
        lookups, problems = check.resolve_lookups(cfg, broken, claude)
        self.assertEqual((sorted(lookups), sorted(problems)), (["attio", "notion"], ["drive"]))
        lookups, problems = check.resolve_lookups(cfg, [tool for tool in tools if "Drive" not in tool], claude)
        self.assertEqual((sorted(lookups), problems), (["attio", "notion"], {}))  # not connected: no problem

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


class RenderTest(unittest.TestCase):
    def test_clean_strips_terminal_control(self):
        hostile = "hi\x1b]0;owned\x07\x1b[2J there‮\tyou"
        self.assertEqual(clean(hostile), "hi]0;owned[2J there you")
        self.assertEqual(clean("x" * 20, 10), "xxxxxxx...")

    def test_list_and_detail(self):
        doc = {"items": []}
        merge.apply_result(doc, result(upsert(where="#example", asked_at="2026-01-05T09:00:00.000+01:00")),
                           T0, T0)
        now = datetime(2026, 1, 6, 10, tzinfo=timezone.utc)
        text = render_list(doc, {"last_result": {"ok": True, "at": T0}}, now)
        self.assertIn("1 needs you", text)
        self.assertIn("needs your choice", text)
        self.assertIn("(#example, 26h)", text)
        self.assertIn("Sure, Thursday.", item_view(doc["items"][0]))
        merge.apply_result(doc, result(upsert(last="2.0", where="#example", asked_at="yesterday", refs={
            "channel_id": "C0000000001", "thread_ts": "1.0"})), T1, T1)
        self.assertIn("(#example, 24h)", render_list(doc, {}, now))  # no time it can read: since first seen
        self.assertIn("DRAFT  →  Slack · #example · in ", item_view(doc["items"][0]))
        empty = render_list({"items": []}, {}, now)
        self.assertIn("Nothing needs you", empty)

    def test_a_time_stored_by_an_older_alfred_is_read(self):
        # The version before stored asked_at as the model wrote it: valid ISO 8601 UTC with
        # milliseconds or an offset. Asked 09:00 UTC, now 10:00 UTC: one hour of waiting.
        now = datetime(2026, 1, 5, 10, tzinfo=timezone.utc)
        for stamp in ("2026-01-05T09:00:00.123Z", "2026-01-05T09:00:00+00:00",
                      "2026-01-05T10:00:00+01:00"):
            doc = {"items": []}
            merge.apply_result(doc, result(upsert(where="#example")), T0, T0)
            doc["items"][0]["asked_at"] = stamp
            self.assertTrue(merge.housekeeping(doc, now))
            self.assertIn("(#example, 1h)", render_list(doc, {}, now), stamp)
            self.assertFalse(merge.housekeeping(doc, now))

    def test_the_list_shows_each_fact_and_its_link_whole(self):
        # The README promises every fact under its item "with the link it came from", so the
        # person can check it: at the default width a long fact wraps, and no part is cut.
        link = "https://example.com/attio/deals/record-0000-0000-0000/overview"
        fact = {"text": "List price for Example Co is $42,000 a year, per the deal record",
                "link": link, "internal": True, "value": "$42,000"}
        warning = "Check the Gmail draft before sending: it may show someone outside this fact"
        doc = {"items": []}
        merge.apply_result(doc, result(upsert(research={"brief": "Synthetic brief.", "facts": [fact],
                                                        "warnings": [warning]})), T0, T0)
        text = render_list(doc, {}, datetime(2026, 1, 6, 10, tzinfo=timezone.utc))
        words = " ".join(text.split())
        self.assertIn("- %s (internal) %s" % (fact["text"], link), words)
        self.assertIn("Check: %s" % warning, words)
        self.assertNotIn("...", text)
        self.assertTrue(all(len(line) <= 100 for line in text.splitlines()))


class NotifyTest(unittest.TestCase):
    def test_counts_only_by_default(self):
        items = [{"source": "slack", "title": "Secret title"}, {"source": "gmail", "title": "x"},
                 {"source": "slack", "title": "y"}]
        self.assertEqual(notify.summary_text(items), "3 new: 1 Gmail, 2 Slack")
        self.assertIn("Secret title", notify.summary_text(items, show_titles=True))

    def test_command_choice(self):
        which = {"herdr": "/x/herdr", "osascript": "/x/osascript"}.get
        herdr_pane = {"HERDR_ENV": "1", "HERDR_BIN_PATH": "/x/herdr-0000", "HERDR_PANE_ID": "p0000"}
        cmd = notify.command_for("Alfred", "2 new", env=herdr_pane, platform="darwin", which=which)
        self.assertEqual(cmd, ["/x/herdr-0000", "notification", "show", "Alfred", "--body", "2 new",
                               "--sound", "none"])
        # only inside a herdr pane, with all three of herdr's variables
        cmd = notify.command_for("Alfred", "2 new", env={"HERDR_PANE_ID": "p0000"}, platform="darwin",
                                 which=which)
        self.assertEqual(cmd[0], "osascript")
        cmd = notify.command_for("Alfred", 'say "hi"', env={}, platform="darwin", which=which)
        self.assertEqual(cmd[0], "osascript")
        self.assertIn('\\"hi\\"', cmd[2])
        cmd = notify.command_for("Alfred", "x", env={}, platform="linux", which={"notify-send": "/x"}.get)
        self.assertEqual(cmd[0], "notify-send")
        self.assertIsNone(notify.command_for("Alfred", "x", env={}, platform="linux", which=lambda _: None))

    def test_with_no_way_to_notify_the_bell_rings_on_stderr_never_on_stdout(self):
        # A hook's stdout is the JSON the agent CLI reads, so a bell there would spoil it.
        def fails(*args, **kwargs):
            raise OSError("no notifier")

        for command, run in ((None, fails), (["notify-send", "Alfred", "x"], fails)):
            with mock.patch.object(notify, "command_for", return_value=command), \
                    mock.patch.object(notify.sys, "stdout", io.StringIO()) as out, \
                    mock.patch.object(notify.sys, "stderr", io.StringIO()) as err:
                notify.notify("Alfred", "x", run=run)
            self.assertEqual((out.getvalue(), err.getvalue()), ("", "\a"))


if __name__ == "__main__":
    unittest.main()
