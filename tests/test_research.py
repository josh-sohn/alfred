"""Research before drafting: facts reach the list with their links, the audience rule's backstop,
and what research could not settle. A check on the fake harness with synthetic stand-in sources;
nothing here reads a real account."""

import json
import unittest

import helpers  # noqa: F401
from helpers import TempHome, fixture

from alfred import config as config_mod
from alfred import research
from alfred.check import run_check
from alfred.render import render_detail, render_list
from alfred.state import Store, now_utc
from test_check import setup

PREFERENCES = ("# My preferences\n\n## About me\n\n"
               "- My organization's mail domains (mail to anyone else is external): example.com\n")
PRICE = "$42,000"
FACT = {"text": "The renewal is quoted at $42,000 a year.", "link": "https://example.com/crm/deal/0000",
        "internal": True, "value": PRICE}
SEARCH = "mcp__claude_ai_Slack__slack_search_public_and_private"
DRIVE = "mcp__claude_ai_Google_Drive__search_files"
CREATE = "mcp__claude_ai_Gmail__create_draft"


def researched_check(home, slack_draft, audience=None, mail_to="pat@example.com", mail_body="Thanks."):
    """One check where research found an internal price on Drive and in an earlier Slack thread,
    then drafted a Slack reply and a mail reply."""
    script = fixture("check-script.json")
    slack, mail = script["structured"]["upsert"][:2]
    script["structured"]["upsert"] = [slack, mail]
    script["steps"] = [
        {"tool": SEARCH, "input": {"query": "renewal price"}, "response": "synthetic: an earlier thread"},
        {"tool": DRIVE, "input": {"query": "name contains 'renewal'"}, "response": "synthetic: a pricing sheet"},
        {"tool": CREATE, "input": {"replyToMessageId": "m0000001", "to": [mail_to], "body": mail_body},
         "response": json.dumps({"id": "r0000001", "threadId": "t0000001"})}]
    slack["research"] = {"facts": [FACT, {"text": "The checklist lives in the launch doc.",
                                          "link": "https://example.com/docs/0000"}]}
    slack["draft"] = dict(slack["draft"], text=slack_draft)
    if audience:
        slack["draft"]["audience"] = audience
    slack["kind"] = "decide"
    slack["research"]["brief"] = "Asked to approve the renewal price; the sheet says $42,000; approve."
    mail["research"] = {"facts": [FACT]}
    mail["draft"] = dict(mail["draft"], text=mail_body)
    paths, _ = setup(home, script)
    paths.preferences_file.write_text(PREFERENCES)
    with open(paths.config_file, "a") as handle:
        handle.write("\n[source.drive]\nmode = lookup\n")
    report = run_check(paths, config_mod.load(paths.config_file))
    assert report.ok, report.error
    return paths, {item["source"]: item for item in Store(paths).load_items()["items"]}


class ResearchTest(unittest.TestCase):
    def test_a_researched_fact_reaches_an_internal_draft_with_its_link_in_the_note(self):
        with TempHome() as home:
            paths, items = researched_check(home, "Approved at %s a year." % PRICE, audience="internal")
            slack = items["slack"]
            self.assertEqual(slack["draft"]["text"], "Approved at $42,000 a year.")
            self.assertFalse(slack["draft"]["needs_input"])
            self.assertNotIn("https://", slack["draft"]["text"])
            shown = render_list(Store(paths).load_items(), {}, now_utc(), width=160)
            self.assertIn("- The renewal is quoted at $42,000 a year. (internal) "
                          "https://example.com/crm/deal/0000", shown)
            self.assertIn("- The checklist lives in the launch doc. https://example.com/docs/0000", shown)
            self.assertIn("Brief: Asked to approve the renewal price", shown)
            detail = render_detail(slack, width=160)
            self.assertIn("What Alfred found:", detail)
            self.assertIn("https://example.com/crm/deal/0000", detail)
            run_dir = sorted(d for d in paths.runs_dir.iterdir() if d.name.endswith("-check"))[-1]
            self.assertTrue((run_dir / "RESEARCH.md").exists())
            self.assertEqual(json.loads((run_dir / "context.json").read_text())["lookups_per_item"], 5)

    def test_an_internal_fact_is_kept_out_of_a_draft_for_outsiders(self):
        with TempHome() as home:
            # a Slack reply not marked internal, and a mail draft to someone outside example.com
            paths, items = researched_check(home, "Approved at %s a year." % PRICE,
                                            mail_to="sam@partner.example.net",
                                            mail_body="We can do %s a year." % PRICE)
            slack = items["slack"]
            self.assertNotIn(PRICE, slack["draft"]["text"])
            self.assertEqual(slack["draft"]["text"], "Approved at %s a year." % research.LEFT_OUT)
            self.assertTrue(slack["draft"]["needs_input"])  # Alfred will not send it unedited
            mail = items["gmail"]
            self.assertEqual(mail["draft"]["recipients"], ["sam@partner.example.net"])
            self.assertEqual(len(mail["research"]["warnings"]), 1)
            shown = render_list(Store(paths).load_items(), {}, now_utc(), width=200)
            self.assertIn("check the draft", shown)
            self.assertIn("Check: Check the Gmail draft before sending", shown)
            events = [json.loads(line) for line in paths.events_file.read_text().splitlines()]
            self.assertEqual([e["held_back"] for e in events if e["event"] == "check"], [2])

    def test_mail_inside_the_organization_may_carry_an_internal_fact(self):
        with TempHome() as home:
            _, items = researched_check(home, "Approved.", mail_to="Pat <pat@sales.example.com>",
                                        mail_body="It is %s a year." % PRICE)
            self.assertIsNone(items["gmail"]["research"].get("warnings") or None)

    def test_what_research_could_not_settle_stays_a_bracketed_question(self):
        with TempHome() as home:
            _, items = researched_check(home, "Approved. [which quarter does it start?]", audience="internal")
            self.assertTrue(items["slack"]["draft"]["needs_input"])
            self.assertIn("[which quarter does it start?]", items["slack"]["draft"]["text"])

    def test_only_the_value_as_its_own_words_is_held_back(self):
        five = dict(FACT, value="5")
        up = {"key": "slack:C0000000001:1.0", "source": "slack", "research": {"facts": [five, FACT]},
              "draft": {"to": "slack", "text": "Meet at 15:00 for 5 minutes; it is %s." % PRICE}}
        self.assertEqual(research.hold_back([up], {"example.com"}), 1)
        self.assertEqual(up["draft"]["text"], "Meet at 15:00 for %s minutes; it is %s." % (
            research.LEFT_OUT, research.LEFT_OUT))

    def test_a_mail_reply_not_yet_in_the_mailbox_goes_by_its_audience_like_chat(self):
        def mail(key, **draft):
            return {"key": key, "source": "gmail", "research": {"facts": [FACT]},
                    "draft": dict({"to": "gmail", "text": "It is %s." % PRICE}, **draft)}
        internal = mail("gmail:t0000001", audience="internal")
        external = mail("gmail:t0000002", audience="external")
        written = mail("gmail:t0000003", gmail_draft_id="r0000001", recipients=["sam@example.net"])
        self.assertEqual(research.hold_back([internal, external, written], {"example.com"}), 2)
        self.assertEqual(internal["draft"]["text"], "It is %s." % PRICE)  # fine for colleagues
        self.assertEqual(external["draft"]["text"], "It is %s." % research.LEFT_OUT)
        self.assertEqual(external["research"].get("warnings") or [], [])
        self.assertEqual(written["draft"]["text"], "It is %s." % PRICE)  # never changed in the mailbox
        self.assertEqual(len(written["research"]["warnings"]), 1)

    def test_a_redraft_is_held_back_by_what_earlier_research_found(self):
        item = {"key": "slack:C0000000001:1.0", "research": {"brief": "", "facts": [FACT], "warnings": []}}
        chat = {"key": item["key"], "source": "slack", "draft": {"to": "slack", "text": "Yes, %s." % PRICE}}
        mail = {"key": "gmail:t0000001", "source": "gmail",
                "draft": {"to": "gmail", "text": "Yes, %s." % PRICE, "gmail_draft_id": "r0000001"}}
        stored = [item, {"key": mail["key"], "research": {"brief": "b", "facts": [FACT], "warnings": []}}]
        self.assertEqual(research.hold_back([chat, mail], {"example.com"}, stored), 2)
        self.assertEqual(chat["draft"]["text"], "Yes, %s." % research.LEFT_OUT)
        self.assertEqual(mail["research"]["facts"], [FACT])  # what research found stays with the item
        self.assertEqual(len(mail["research"]["warnings"]), 1)

    def test_who_is_inside(self):
        org = research.org_domains(PREFERENCES + "\n- My role: synthetic\n")
        self.assertEqual(org, {"example.com"})
        self.assertEqual(research.org_domains("- My organization's mail domains:\n"), set())
        written = {"to": "gmail", "gmail_draft_id": "r0000001"}
        for draft, outside in ((dict(written, recipients=["a@example.com", "b@eu.example.com"]), False),
                               (dict(written, recipients=["a@example.com", "c@example.net"]), True),
                               (dict(written, recipients=["a@notexample.com"]), True),
                               (dict(written, recipients=[], audience="internal"), True),
                               ({"to": "gmail", "audience": "internal"}, False),
                               ({"to": "gmail"}, True),
                               ({"to": "slack", "audience": "internal"}, False),
                               ({"to": "slack"}, True)):
            with self.subTest(draft=draft):
                self.assertEqual(research.for_outsiders(draft, org), outside)
        self.assertTrue(research.for_outsiders(dict(written, recipients=["a@example.com"]), set()))


if __name__ == "__main__":
    unittest.main()
