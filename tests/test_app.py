"""Alfred's app: its screens, its keys, the session behind it and herdr, on the fake harness with
synthetic data. No test starts a real agent session, opens a terminal or talks to herdr."""

import curses
import json
import os
import stat
import sys
import threading
import time
import unittest
from datetime import timedelta
from unittest import mock

import helpers  # noqa: F401
from helpers import FIXTURES, REPO, TempHome, press, settle

from alfred import config as config_mod
from alfred import herdr, merge, session
from alfred.app import actions, art, model, terminal, views
from alfred.app.app import App, Effects
from alfred.app.conversation import Conversation
from alfred.app.watching import WatchThread
from alfred.harness import claude
from alfred.state import Store, iso, now_utc, read_json, write_json

SLACK = "slack:C0000000001:1700000000.000100"
MAIL = "gmail:t0000001"
LINEAR = "linear:ENG-0042"
CHAT_TEXT = "Sam, the rollback drill passed, so I'm counting it as done. I'll sign off by Friday."
MAIL_TEXT = "Hi Dana,\n\nThe fix ships in the December 12 release.\n\nBest,\nRowan"
HOSTILE = "Wants \x1b]0;owned\x07a reply\x1b[2J now \u202eplease"


def upserts(now):
    def at(minutes):
        return iso(now - timedelta(minutes=minutes))
    return [
        {"key": LINEAR, "source": "linear", "kind": "decide", "urgency": "today", "from": "Priya Shah",
         "title": "Needs your call before Thursday's sprint planning: partition the events table, or "
                  "archive rows older than a year.", "why": "Direct question", "where": "ENG-0042",
         "asked_at": iso(now - timedelta(days=3)), "last_activity": "c0000001",
         "research": {"brief": "Archiving is cheaper; I recommend it.", "facts": []}},
        {"key": SLACK, "source": "slack", "kind": "reply", "urgency": "now", "from": "Sam Rivera",
         "title": "Wants your sign-off on the launch checklist by Friday.", "why": "Mention",
         "where": "#example-launch", "asked_at": at(50), "last_activity": "1700000000.000100",
         "link": "https://example.com/slack/0000",
         "refs": {"channel_id": "C0000000001", "thread_ts": "1700000000.000100"},
         "research": {"facts": [{"text": "12 of 14 items have an owner.", "link": "https://example.com/doc/0000"}]},
         "draft": {"text": CHAT_TEXT, "to": "slack", "based_on": "1700000000.000100"}},
        {"key": MAIL, "source": "gmail", "kind": "reply", "urgency": "now", "from": "Dana Okafor",
         "title": "Asks whether the SSO fix ships this week.", "why": "Question", "where": "Re: SSO rollout",
         "asked_at": at(20), "last_activity": "m0000001", "link": "https://example.com/mail/t0000001",
         "refs": {"thread_id": "t0000001", "message_id": "m0000001"},
         "draft": {"text": MAIL_TEXT, "to": "gmail", "recipients": ["dana@example.com"],
                   "subject": "Re: SSO rollout"}},
    ]


def seed(home, items=3, name="Rowan", extra=None):
    paths = home.paths()
    paths.ensure()
    text = (REPO / "templates" / "config.ini").read_text().replace("done = no", "done = yes\nname = %s" % name)
    paths.config_file.write_text(text + "\n[source.linear]\nmode = watched\n[source.notion]\nmode = lookup\n")
    tools = json.loads((FIXTURES / "claude-tools.json").read_text())
    write_json(paths.tools_cache, {"harness": "claude", "at": iso(now_utc()), "tools": tools["tools"],
                                   "servers": tools["servers"]})
    now = now_utc()
    chosen = upserts(now)[:items] + list(extra or [])
    Store(paths).update_items(lambda doc: merge.apply_result(
        doc, {"upsert": chosen, "close": [], "skip": [], "sources": []}, iso(now), iso(now)))
    return paths, config_mod.load(paths.config_file)


class StubConversation:
    """The session, as the app sees it: what it was sent, and whether a turn runs."""

    def __init__(self):
        self.sent = []
        self.busy = False

    def send(self, kind, text):
        self.sent.append((kind, text))


class FakeScreen:
    """A curses screen: each burst is one key or paste, what the terminal sends at once, with a
    pause after it. frames holds the text drawn each time."""

    def __init__(self, *bursts):
        self.waiting = [raw for burst in bursts for raw in (*burst, None)]
        self.frames = [[]]

    def getmaxyx(self):
        return 26, 115

    def keypad(self, flag):
        pass

    def timeout(self, ms):
        pass

    def addstr(self, y, x, text, attr):
        self.frames[-1].append(text)

    def noutrefresh(self):
        self.frames.append([])

    def get_wch(self):
        raw = self.waiting.pop(0)
        if raw is None:
            raise curses.error("no input")
        return raw

    def run(self, app):
        with mock.patch.object(terminal.curses, "curs_set"), \
                mock.patch.object(terminal.curses, "mousemask"), \
                mock.patch.object(terminal.curses, "mouseinterval"), \
                mock.patch.object(terminal.curses, "has_colors", return_value=False), \
                mock.patch.object(terminal.curses, "doupdate"):
            terminal._loop(self, app, None)


class Recording(Effects):
    """Side effects that record what they were given and touch nothing."""

    copied, opened, sent, created, refreshed = [], [], [], [], []

    @classmethod
    def reset(cls):
        cls.copied, cls.opened, cls.sent, cls.created, cls.refreshed = [], [], [], [], []

    @classmethod
    def refresh(cls, paths, cfg, cancel):
        cls.refreshed.append(cfg.max_lookback_days)
        store = Store(paths)
        store.save_status(dict(store.load_status(), last_success_at=iso(now_utc())))
        return actions.Done("Refreshed: 0 new, 1 closed, 2 updated.", ok=True)

    @classmethod
    def copy(cls, text):
        cls.copied.append(text)
        return True

    @classmethod
    def open(cls, link):
        cls.opened.append(link)
        return True

    @classmethod
    def send(cls, paths, cfg, shown, cancel):
        cls.sent.append(shown["draft"]["text"])
        Store(paths).update_items(lambda doc: merge.set_status(doc, shown["id"], "sent", iso(now_utc())))
        return actions.Done("Sent to %s. It's off the list." % shown["where"], ok=True, closed=True)

    @classmethod
    def create(cls, paths, cfg, shown, cancel):
        cls.created.append((shown["draft"]["recipients"], shown["draft"]["subject"], shown["draft"]["text"]))
        Store(paths).update_items(lambda doc: merge.set_status(doc, shown["id"], "done", iso(now_utc())))
        return actions.Done("Saved in Gmail, in the thread. It's off the list.", ok=True, closed=True)


def app_for(home, conversation=None, **seeded):
    paths, cfg = seed(home, **seeded)
    Recording.reset()
    return paths, App(paths, cfg, conversation=conversation, effects=Recording)


def screen(app, cols=115, rows=26):
    return app.render(cols, rows).text()


def click(app, text, cols=115, rows=40, nth=0):
    """Click where text shows on the screen as drawn at that size, as the terminal reports it."""
    canvas = app.render(cols, rows)
    found = [(x, y) for y, row in enumerate(canvas.cells) for x in range(len(row))
             if "".join(cell[0] for cell in row[x:x + len(text)]) == text]
    app.click(*found[nth])


def words(text):
    return " ".join(text.split())


class ChecklistViewTest(unittest.TestCase):
    def test_the_table_separates_time_source_sender_and_what_they_need(self):
        with TempHome() as home:
            _, app = app_for(home)
            text = screen(app)
            self.assertIn("Master Rowan, Gotham is on fire right now.", text)
            self.assertIn("The Bat-Signal is lit: 3 things need you.", text)
            header = next(line for line in text.splitlines() if "WHAT THEY NEED" in line)
            for column in ("#", "TIME", "VIA", "FROM"):
                self.assertIn(column, header)
            row = next(line for line in text.splitlines() if "Sam Rivera" in line)
            self.assertRegex(row, r"2\s+\d\d:\d\d\s+Slack\s+Sam Rivera\s+Wants your sign-off")
            self.assertIn("#example-launch  ·  draft ready", text)
            self.assertIn("ENG-0042  ·  brief ready", text)
            self.assertIn("Shall we go through them one by one, sir?", text)

    def test_newest_first_and_s_or_a_click_on_the_order_turns_it_round(self):
        with TempHome() as home:
            _, app = app_for(home)

            def order():
                return [(row.number, row.who) for row in app.rows]
            # each keeps the number the session is given for it: the oracle the app must match
            session = {item["from"]: item["number"] for item in merge.open_snapshot(app.store.load_items())}
            self.assertEqual(session, {"Priya Shah": 1, "Sam Rivera": 2, "Dana Okafor": 3})
            newest = [(3, "Dana Okafor"), (2, "Sam Rivera"), (1, "Priya Shah")]
            self.assertEqual(order(), newest)  # by when each was asked, each with its own number
            header = next(line for line in screen(app).splitlines() if "WHAT THEY NEED" in line)
            self.assertTrue(header.endswith("newest first ▾"), header)
            self.assertIn("s  sort", screen(app).splitlines()[-1])
            press(app, "down", "s")
            self.assertEqual(order(), [(1, "Priya Shah"), (2, "Sam Rivera"), (3, "Dana Okafor")])  # no renumbering
            rows = [line for line in screen(app).splitlines() if "Dana Okafor" in line]
            self.assertRegex(rows[0], r"^\W*3\s")  # the number drawn is the shared one
            self.assertEqual(app.rows[app.cursor].who, "Sam Rivera")  # the highlight stays on its item
            click(app, "oldest first ▴", 115, 26)
            self.assertEqual(order(), newest)
            self.assertIn("s  sort", screen(app, 80, 26).splitlines()[-1])

    def test_it_fits_80_columns_and_cuts_a_long_summary_at_two_lines(self):
        with TempHome() as home:
            _, app = app_for(home)
            for cols in (80, 100, 115, 160):
                text = screen(app, cols, 30)
                self.assertTrue(all(len(line) <= cols for line in text.splitlines()), cols)
            narrow = screen(app, 80, 30)
            self.assertIn("…", narrow)
            self.assertIn("Priya Shah", narrow)

    def test_a_taller_pane_shows_more_of_the_list_and_scrolls_to_the_cursor(self):
        extra = [dict(upserts(now_utc())[1], key="slack:C0000000001:%d.0" % n, last_activity="%d.0" % n,
                      **{"from": "Person %d" % n}) for n in range(8)]
        with TempHome() as home:
            _, app = app_for(home, extra=extra)
            self.assertIn("more below", screen(app, 115, 26))
            self.assertNotIn("more below", screen(app, 115, 60))
            for _ in range(len(app.rows) - 1):
                app.key("down")
            short = screen(app, 115, 26)
            self.assertIn("Person 7", short)
            self.assertIn("more above", short)

    def test_the_count_line_changes_only_when_the_count_does(self):
        with TempHome() as home:
            paths, app = app_for(home)
            first = app.count_line()
            app.reload()
            self.assertEqual(app.count_line(), first)
            press(app, "enter", "a")
            self.assertNotEqual(app.count_line(), first)
            self.assertIn("2", app.count_line())

    def test_nothing_open_is_the_city_under_the_moon_filling_the_pane(self):
        with TempHome() as home:
            _, app = app_for(home, items=0)
            for rows in (26, 50):
                canvas = app.render(115, rows)
                text = canvas.text()
                self.assertIn("Nothing needs your attention for once, Master Rowan. Gotham is quiet right now.",
                              text)
                lines = text.splitlines()
                self.assertIn("█", lines[-2])  # the city reaches down to the key bar
                self.assertIn("tab  calendar", lines[-1])
                self.assertNotIn("SOURCE", text)  # what Alfred watches is in its own tab now
                moon = [(x, y) for y, row in enumerate(canvas.cells) for x, (_, style) in enumerate(row)
                        if style.startswith("px:%d:" % art.MOON)]
                self.assertTrue(moon)
                self.assertLess(max(y for _, y in moon), rows // 2)  # high in the sky

    def test_without_a_name_the_lines_leave_it_out(self):
        with TempHome() as home:
            _, app = app_for(home, items=0, name="")
            self.assertIn("Nothing needs your attention for once, Master. Gotham", screen(app))

    def test_a_pane_too_small_says_so(self):
        with TempHome() as home:
            _, app = app_for(home)
            self.assertIn("needs at least 80x20", screen(app, 60, 20))
            self.assertFalse(app.key("q"))

    @mock.patch("alfred.app.app.ANSWER_SECONDS", 0)
    def test_a_pane_too_small_to_show_an_item_acts_on_no_key(self):
        def offer(paths, app):
            app.confirm = ("Write a new draft?", "writing",
                           lambda cancel: Recording.created.append("offer") or actions.Done("Written."), None)

        def propose(paths, app):
            SetupProposalTest.propose(None, paths, [["source", "gmail", "--mode", "off"]])
            app.handle(("turn_end", ("person", True, "One setup change.")))

        for where, keys, happens, pressed in (
                ("item", ("down", "enter"), None, ("a",)),
                ("respond", ("down", "enter", "r"), None, ("3", "1")),
                ("respond", ("down", "down", "enter", "r"), None, ("3", "1")),
                ("list", (), offer, ("y",)),
                ("talk", ("t",), propose, ("y", "enter", "q")),
                ("settings", ("tab", "tab"), None, ("+", "right"))):
            with self.subTest(where=where, pressed=pressed), TempHome() as home:
                conversation = StubConversation()
                paths, app = app_for(home, conversation=conversation)
                config = paths.config_file.read_text()
                press(app, *keys)
                if happens:
                    happens(paths, app)

                def state():
                    return (app.screen, Recording.sent, Recording.created, Recording.copied, Recording.opened,
                            paths.config_file.read_text(), conversation.sent,
                            [i["key"] for i in merge.checklist(Store(paths).load_items())])
                untouched = (where, [], [], [], [], config, [], [LINEAR, SLACK, MAIL])
                app.render(60, 20)
                for key in pressed:
                    self.assertTrue(app.key(key))
                    settle(app)
                self.assertEqual(state(), untouched)
                app.render(115, 26)
                press(app, pressed[0], *pressed[1:2])  # the same keys act once the pane shows it
                self.assertNotEqual(state(), untouched)


class EscapeCodesTest(unittest.TestCase):
    def test_text_from_a_message_or_the_model_cannot_reach_the_terminal_as_codes(self):
        hostile = dict(upserts(now_utc())[1], key="slack:C0000000009:1.0", last_activity="1.0", title=HOSTILE,
                       excerpt=HOSTILE, **{"from": "Mal\x1b[31mlory"})
        hostile["draft"] = dict(hostile["draft"], text="Sure\x1b[2J\x07 thing")
        with TempHome() as home:
            _, app = app_for(home, items=0, extra=[hostile])
            app.add("alfred", "Here \x1b]0;title\x07you go \x9b2J")
            for keys in ([], ["enter"], ["r"], ["esc", "esc", "t"]):
                for key in keys:
                    app.key(key)
                canvas = app.render(115, 30)
                for row in canvas.cells:
                    for char, _ in row:
                        self.assertFalse(any(ord(c) < 32 or 0x7f <= ord(c) < 0xa0 or c == "\u202e"
                                             for c in char), repr(char))
            self.assertIn("Wants ]0;owneda reply[2J now please",
                          words(views.detail(app.rows[0].item, 80).text()))


class MouseTest(unittest.TestCase):
    def test_the_terminal_turns_a_click_and_the_wheel_into_what_the_app_does_with_them(self):
        self.assertEqual(terminal.mouse_event(3, 4, curses.BUTTON4_PRESSED), "wheelup")
        self.assertEqual(terminal.mouse_event(3, 4, terminal.WHEEL_DOWN), "wheeldown")
        self.assertEqual(terminal.mouse_event(3, 4, curses.BUTTON1_PRESSED), terminal.Click(3, 4))
        self.assertIsNone(terminal.mouse_event(3, 4, curses.BUTTON1_RELEASED))
        with TempHome() as home:
            _, app = app_for(home)
            # enter opens the first item; a click on the second in the rail opens it; the wheel
            # turns; a mouse event curses cannot read is dropped; q quits
            events = [(0, 5, 9, 0, curses.BUTTON1_PRESSED), (0, 50, 10, 0, terminal.WHEEL_DOWN),
                      curses.error("no event")]
            with mock.patch.object(terminal.curses, "getmouse", side_effect=events), \
                    mock.patch.object(app, "_scroll", wraps=app._scroll) as scrolled:
                FakeScreen("\r", [curses.KEY_MOUSE], [curses.KEY_MOUSE], [curses.KEY_MOUSE], "q").run(app)
            self.assertEqual(app.open_row().item["key"], SLACK)
            scrolled.assert_any_call("wheeldown", arrows=False)


class ItemFlowTest(unittest.TestCase):
    def test_enter_opens_the_highlighted_item_with_the_list_as_a_rail(self):
        with TempHome() as home:
            _, app = app_for(home)
            press(app, "down", "enter")
            text = screen(app)
            self.assertIn("2 of 3", text)
            self.assertIn("3 OPEN", text)
            self.assertIn("WHAT I FOUND", text)
            self.assertIn("https://example.com/doc/0000", text)
            self.assertIn("DRAFT  →  Slack · #example-launch · in Sam's thread", text)
            self.assertIn("‹ 2 of 3 ›", screen(app, 80, 30))
            press(app, "esc")
            self.assertEqual(app.screen, "list")

    def test_a_question_that_waited_while_the_person_typed_gets_its_full_wait_after_a_click_out(self):
        with TempHome() as home:
            _, app = app_for(home, conversation=StubConversation())
            press(app, "down", "enter", "t", *"who")
            action = mock.Mock()
            app.confirm = ("Write a new draft?", "writing", action, None)
            app.asked_at = 0.0  # it arrived long ago, while the box held the keys
            click(app, "Dana Okafor", 115, 26)  # the click leaves the text box: the question shows now
            self.assertEqual(app.screen, "item")
            with mock.patch("alfred.app.app.ANSWER_SECONDS", 60):
                press(app, "y")  # a y meant for something else, at once: not an answer
            action.assert_not_called()
            self.assertIsNotNone(app.confirm)

    def test_up_down_and_a_click_on_the_rail_open_another_item_and_leave_this_one_as_it_was(self):
        with TempHome() as home:
            paths, app = app_for(home)

            def statuses():
                return {item["key"]: item["status"] for item in Store(paths).load_items()["items"]}
            before = statuses()
            press(app, "down", "enter")
            footer = screen(app).splitlines()[-1]
            for pair in ("a  acknowledge", "↑↓  item", "PgUp PgDn  scroll", "s  sort", "esc  list"):
                self.assertIn(pair, footer)
            press(app, "down")
            self.assertEqual((app.screen, app.open_row().item["key"]), ("item", LINEAR))
            self.assertIn("3 of 3", screen(app))
            press(app, "down")  # the last stays open: nothing after it
            self.assertEqual(app.open_row().item["key"], LINEAR)
            press(app, "up", "up", "up")
            self.assertEqual(app.open_row().item["key"], MAIL)
            click(app, "Sam Rivera", 115, 26)
            self.assertEqual((app.screen, app.open_row().item["key"]), ("item", SLACK))
            self.assertEqual(statuses(), before)  # nothing acknowledged or changed by moving
            self.assertIn("2 of 3", screen(app))
            press(app, "s")  # the rail turns round, the open item stays open
            self.assertEqual((app.open_row().item["key"], app.rows[0].item["key"]), (SLACK, LINEAR))
            self.assertIn("oldest first ▴", screen(app))
            press(app, "t", "r")
            click(app, "Dana Okafor", 115, 26)  # from the talk box too: only the person's click
            self.assertEqual((app.screen, app.open_row().item["key"]), ("item", MAIL))

    def test_one_by_one_opens_the_next_item_after_each_action_and_returns_at_the_end(self):
        with TempHome() as home:
            paths, app = app_for(home)
            press(app, "down", "down", "space")
            self.assertEqual(app.open_id, app.rows[0].id)  # from the first, whatever is highlighted
            press(app, "a")
            self.assertEqual(merge.find(Store(paths).load_items(), MAIL)["status"], "dismissed")
            self.assertEqual((app.screen, app.open_row().item["key"]), ("item", SLACK))
            press(app, "n")
            self.assertEqual(app.open_row().item["key"], LINEAR)
            press(app, "a")
            self.assertEqual(app.open_row().item["key"], SLACK)
            press(app, "a")
            self.assertEqual((app.screen, app.rows), ("list", []))

    def test_acknowledging_from_enter_opens_the_next_item_with_a_line_saying_what_happened(self):
        with TempHome() as home:
            _, app = app_for(home)
            press(app, "down", "enter", "a")
            self.assertEqual((app.screen, app.open_row().item["key"]), ("item", LINEAR))
            self.assertEqual(app.toast, ("Acknowledged. It's off the list.", "ok", None, None))
            self.assertIn("✓  Acknowledged. It's off the list.", screen(app))
            self.assertEqual(len(app.rows), 2)
            press(app, "down")
            self.assertIsNone(app.toast)

    def test_acknowledging_the_last_item_opens_the_first_and_the_list_shows_once_none_is_left(self):
        with TempHome() as home:
            _, app = app_for(home)
            press(app, "down", "down", "enter", "a")
            self.assertEqual((app.screen, app.open_row().item["key"]), ("item", MAIL))
            press(app, "a", "a")
            self.assertEqual((app.screen, app.rows), ("list", []))

    def test_send_on_behalf_sends_exactly_the_text_shown_and_the_item_leaves(self):
        with TempHome() as home:
            paths, app = app_for(home)
            press(app, "down", "enter", "r")
            text = words(screen(app))
            self.assertIn("1 Send on behalf of you exactly this text, to Sam's thread", text)
            self.assertIn("3 Send it myself copies it, opens the thread", text)
            self.assertIn("1 sends exactly the text above. Nothing else is sent.", text)
            press(app, "1")
            self.assertEqual(Recording.sent, [CHAT_TEXT])
            self.assertEqual(merge.find(Store(paths).load_items(), SLACK)["status"], "sent")
            self.assertEqual(app.screen, "list")

    def test_mail_option_1_creates_the_shown_draft_and_option_3_creates_nothing(self):
        with TempHome() as home:
            paths, app = app_for(home)
            press(app, "enter", "r")
            text = words(screen(app))
            self.assertIn("To dana@example.com", text)
            self.assertIn("1 Create the draft for you saved in Gmail, in Dana's thread", text)
            self.assertIn("3 Create and send myself copies the text, opens the thread", text)
            self.assertIn("Alfred never sends mail itself.", text)
            press(app, "1")
            self.assertEqual(Recording.created, [(["dana@example.com"], "Re: SSO rollout", MAIL_TEXT)])
        with TempHome() as home:
            paths, app = app_for(home)
            press(app, "enter", "r", "3")
            self.assertEqual((Recording.created, Recording.copied, Recording.opened),
                             ([], [MAIL_TEXT], ["https://example.com/mail/t0000001"]))
            item = merge.find(Store(paths).load_items(), MAIL)
            self.assertEqual((item["status"], item["close_reason"]), ("done", "you send it yourself"))
            self.assertFalse(paths.runs_dir.exists() and any(paths.runs_dir.iterdir()))

    def test_send_it_myself_copies_opens_and_writes_nothing(self):
        with TempHome() as home:
            paths, app = app_for(home)
            press(app, "down", "enter", "r", "3")
            self.assertEqual((Recording.copied, Recording.opened, Recording.sent),
                             ([CHAT_TEXT], ["https://example.com/slack/0000"], []))
            self.assertEqual(merge.find(Store(paths).load_items(), SLACK)["status"], "done")
            self.assertIn("off the list", app.toast[0])

    def test_a_running_action_blocks_a_second_choice_on_the_same_item(self):
        with TempHome() as home:
            _, app = app_for(home)
            release = threading.Event()

            class Slow(Recording):
                @classmethod
                def send(cls, paths, cfg, shown, cancel):
                    release.wait(5)
                    return Recording.send(paths, cfg, shown, cancel)
            app.effects = Slow
            app.key("down")
            app.key("enter")
            app.key("r")
            app.key("1")
            self.assertIn("sending to Slack", screen(app))
            app.key("3")
            self.assertIn("Still working on this one", app.toast[0])
            release.set()
            settle(app)
            self.assertEqual((Recording.sent, Recording.copied), ([CHAT_TEXT], []))


    def test_a_finished_send_leaves_the_person_where_they_moved_to(self):
        with TempHome() as home:
            _, app = app_for(home)
            release = threading.Event()

            class Slow(Recording):
                @classmethod
                def send(cls, paths, cfg, shown, cancel):
                    release.wait(5)
                    return Recording.send(paths, cfg, shown, cancel)
            app.effects = Slow
            for key in ("down", "enter", "r", "1", "esc", "n", "r", "2", *"abc"):
                app.key(key)
            mail_id = app.open_id
            release.set()
            settle(app)
            self.assertEqual(Recording.sent, [CHAT_TEXT])
            self.assertEqual((app.screen, app.open_id, app.note), ("change", mail_id, "abc"))
            # The sent item left the list and Dana's mail is #2 now, so the message names only the sender.
            self.assertIn("✓  Sam Rivera: Sent to #example-launch. It's off the list.", screen(app))

    def test_a_draft_that_changed_while_the_person_moved_on_is_named_with_its_number_first(self):
        with TempHome() as home:
            paths, app = app_for(home)
            release = threading.Event()

            class Changed(Recording):
                @classmethod
                def send(cls, paths, cfg, shown, cancel):
                    release.wait(5)
                    return actions.Done("Not sent: the draft or where it goes changed since it was shown.",
                                        changed=True)
            app.effects = Changed
            for key in ("down", "enter", "r", "1", "esc", "up", "r", "2", *"abc"):
                app.key(key)
            mail_id = app.open_id
            release.set()
            settle(app)
            self.assertEqual((app.screen, app.open_id, app.note), ("change", mail_id, "abc"))
            self.assertEqual(screen(app, 115).splitlines()[-1],
                             "  !  Sam Rivera, #2: Not sent: the draft or where it goes changed since it was shown.")
            self.assertEqual(screen(app, 80).splitlines()[-1],
                             "  !  Sam Rivera, #2: Not sent: the draft or where it goes changed since it …")
            first = next(row.id for row in app.rows if row.number == 1)
            Store(paths).update_items(lambda doc: merge.set_status(doc, first, "done", iso(now_utc())))
            app.reload()  # the item numbered before it left: its number is the one on the list now
            self.assertIn("Sam Rivera, #1: Not sent", screen(app))

    def test_nothing_that_happens_while_the_person_types_takes_their_text_box_or_acts_on_their_letters(self):
        def left(paths, app):
            Store(paths).update_items(lambda doc: merge.set_status(doc, SLACK, "answered", iso(now_utc())))

        def watched(paths, app):
            left(paths, app)
            app.handle(("watched", None))

        def turn_end(paths, app):
            left(paths, app)
            app.handle(("turn_end", ("person", True, "Closed it.")))

        def sent(paths, app):
            left(paths, app)
            app.handle(("action_done", (actions.Worker("sending", app.open_id, None, None),
                                        actions.Done("Sent.", ok=True, closed=True))))

        def changed(paths, app):
            app.handle(("action_done", (actions.Worker("sending", app.open_id, None, None),
                                        actions.Done("Not sent: the draft changed.", changed=True))))

        def talked(paths, app):
            app.talking = {"id": app.open_id, "number": 2, "tools": [], "looked": None, "reply": None,
                           "before": None}
            app.handle(("turn_end", ("item", True, "Redrafted.")))

        def proposed(paths, app):
            SetupProposalTest.propose(None, paths, [["source", "gmail", "--mode", "off"]])
            app.handle(("turn_end", ("person", True, "One setup change.")))

        def offered(paths, app):
            offer = ("Write a new draft?", "writing", lambda cancel: Recording.created.append("offer"))
            app.handle(("action_done", (actions.Worker("writing", None, None, None),
                                        actions.Done("Nothing changed.", offer=offer))))

        letters = "really yes, not warmer: 1 2 3 quick a"
        for leaves, happens in ((True, watched), (True, turn_end), (True, sent), (False, changed),
                                (False, talked), (False, proposed), (False, offered)):
            for box, start in (("change", ("space", "n", "r", "2")), ("talk_item", ("down", "enter", "t")),
                               ("talk", ("t",))):
                if box == "talk" and happens in (sent, changed, talked):
                    continue  # about an open item
                with self.subTest(happens=happens.__name__, box=box), TempHome() as home, \
                        mock.patch("alfred.app.app.ANSWER_SECONDS", 0):
                    conversation = StubConversation()
                    paths, app = app_for(home, conversation=conversation)
                    config = paths.config_file.read_text()
                    press(app, *start)
                    self.assertEqual(app.screen, box)
                    happens(paths, app)
                    said = app.toast
                    press(app, *["space" if c == " " else c for c in letters])
                    self.assertEqual(app.screen, box)
                    self.assertEqual(app.note if box == "change" else app.talk_input, letters)
                    self.assertEqual((Recording.sent, Recording.created, Recording.copied, Recording.opened),
                                     ([], [], [], []))
                    self.assertEqual(paths.config_file.read_text(), config)
                    self.assertEqual(conversation.sent, [])
                    self.assertEqual([i["key"] for i in merge.checklist(Store(paths).load_items())],
                                     [LINEAR, MAIL] if leaves else [LINEAR, SLACK, MAIL])
                    if leaves and box != "talk":
                        self.assertIsNotNone(said)
                        for cols in (80, 115):
                            self.assertIn("off the list", screen(app, cols).splitlines()[0])
                        press(app, "enter")
                        self.assertEqual((app.screen, conversation.sent), ("list", []))
                        self.assertIn("has left the list", app.toast[0])


class ChangeTest(unittest.TestCase):
    def test_the_note_goes_to_the_session_and_the_new_draft_is_shown_before_anything_goes(self):
        conversation = StubConversation()
        with TempHome() as home:
            paths, app = app_for(home, conversation=conversation)
            press(app, "down", "enter", "r", "2", *"shorter please", "enter")
            item = merge.find(Store(paths).load_items(), SLACK)
            self.assertEqual(conversation.sent, [("change", "Alfred app: change the draft for %s (%s): "
                                                            "shorter please" % (item["id"], SLACK))])
            press(app, "1")
            self.assertIn("still redrafting", app.toast[0])
            self.assertEqual(Recording.sent, [])
            Store(paths).update_items(lambda doc: merge.find(doc, SLACK)["draft"].update(text="Signing off Friday."))
            app.handle(("turn_end", ("change", True, "Made it shorter.")))
            self.assertEqual(app.screen, "respond")
            self.assertIn("Signing off Friday.", screen(app))
            self.assertIn("new draft", app.toast[0])
            press(app, "1")
            self.assertEqual(Recording.sent, ["Signing off Friday."])

    def test_the_tabs_stay_whole_in_the_top_bar_however_deep_the_crumb(self):
        # In his 115-column pane the change screen's crumb is long; the names of the watched
        # sources and then its last steps give way so no tab is cut, and the names come back on
        # the list.
        with TempHome() as home:
            _, app = app_for(home, conversation=StubConversation())
            app.watching = True
            self.assertIn("watching Gmail · Linear · Slack", screen(app).splitlines()[0])
            press(app, "enter", "r", "2")
            self.assertEqual(app.screen, "change")
            top = screen(app).splitlines()[0]
            self.assertIn("checklist 3  ›  1 of 3  ›  respond  ›  …  │  calendar  │  settings ", top)
            self.assertIn("● watching ", top)
            self.assertNotIn("Gmail", top)

    def test_the_tabs_stay_whole_at_80_columns_while_an_action_runs(self):
        # At 80 columns the change screen's crumb and what Alfred is doing do not both fit
        # beside the tabs. The item's place stays, what Alfred is doing is cut with "…" or left
        # out, and no tab is pushed off the bar, popup or not.
        class Busy:
            label = "sending to Slack"

        extra = [dict(upserts(now_utc())[1], key="slack:C0000000001:%d.0" % n, last_activity="%d.0" % n)
                 for n in range(9)]
        with TempHome() as home:
            paths, app = app_for(home, conversation=StubConversation())
            app.watching = True
            press(app, "down", "enter", "r", "2")
            app.worker = Busy()
            top = screen(app, cols=80).splitlines()[0]
            self.assertRegex(top, r"checklist 3 › ‹ 2 of 3 › │ calendar │ settings {2,}●   \d\d:\d\d$")
            self.assertIn("● sending …   ↻ refresh", screen(app, cols=95).splitlines()[0])
            app.popup = True
            top = screen(app, cols=80).splitlines()[0]
            self.assertIn("checklist 3 › ‹ 2 of 3 › │ calendar │ settings  popup ", top)
            self.assertRegex(top, r"popup {2,}●   \d\d:\d\d$")  # no room: the dot alone, no lone "…"
            app.worker = None
            app.popup = False
            self.assertIn("│ settings  ● watching ", screen(app, cols=80).splitlines()[0])
            now = iso(now_utc())
            Store(paths).update_items(lambda doc: merge.apply_result(
                doc, {"upsert": extra, "close": [], "skip": [], "sources": []}, now, now))
            app.reload()
            app.open_id = app.rows[-1].id
            app.popup = True
            app.worker = Busy()
            self.assertRegex(screen(app, cols=80).splitlines()[0],
                             r"checklist 12 › ‹ 12 of … │ calendar │ settings  popup {2,}●   \d\d:\d\d$")

    def test_refresh_in_the_top_bar_says_when_it_last_ran_and_a_click_refreshes_once(self):
        with TempHome() as home:
            paths, app = app_for(home)
            self.assertRegex(screen(app).splitlines()[0], r"● not watching   ↻ refresh   \d\d:\d\d$")
            press(app, "tab", "tab")
            click(app, "↻ refresh", 115, 26)
            self.assertEqual(app.toast[0], "Refreshing the last 7 days of every watched source, and every open item.")
            self.assertIn("● refreshing   ↻ refresh", screen(app).splitlines()[0])
            settle(app)
            self.assertEqual(Recording.refreshed, [7])
            self.assertEqual(app.toast[:2], ("Refreshed: 0 new, 1 closed, 2 updated.", "ok"))
            self.assertIn("↻ refresh just now", screen(app).splitlines()[0])
            press(app, "tab")
            app.worker = actions.Worker("refreshing", None, None, None)
            app.key("c")
            self.assertEqual(app.toast[0], "Wait a moment: refreshing.")
            click(app, "↻ refresh", 115, 26)
            self.assertEqual(app.toast[0], "Wait a moment: refreshing.")
            self.assertEqual(Recording.refreshed, [7])

    def test_a_key_acts_on_the_screen_drawn_before_it_not_on_a_draft_that_came_after(self):
        conversation = StubConversation()
        with TempHome() as home:
            paths, app = app_for(home, conversation=conversation)
            press(app, "down", "enter", "r", "2", *"shorter please", "enter")

            class Screen(FakeScreen):
                def get_wch(self):
                    key = super().get_wch()
                    if key == "1":  # the new draft lands while the person presses 1 on the old one
                        Store(paths).update_items(
                            lambda doc: merge.find(doc, SLACK)["draft"].update(text="Signing off Friday."))
                        app.events.put(("turn_end", ("change", True, "Made it shorter.")))
                    return key

            pane = Screen("1", "\x1b", "q")
            pane.run(app)
            settle(app)
            self.assertEqual(Recording.sent, [])
            self.assertIn("Signing off Friday.", " ".join(" ".join(frame) for frame in pane.frames))

    def test_an_editing_key_sent_as_several_characters_never_runs_as_commands(self):
        for sequence in ("\x1b\x7f", "\x1bb", "\x1b[1;9D", "\x1b[13;2u", "\x1b[H", "\x1b[1~"):
            with self.subTest(sequence), TempHome() as home:
                _, app = app_for(home)
                FakeScreen([curses.KEY_DOWN], "\r", "r", "2", *"note", sequence, *"1a3",
                           "\x1b", "\x1b", "q").run(app)
                settle(app)
                self.assertEqual(app.note, "note1a3")
                self.assertEqual((Recording.sent, len(app.rows)), ([], 3))

    def test_end_is_end_however_the_terminal_sends_it(self):
        for sequence in ("\x1b[4~", "\x1b[F", "\x1bOF", [curses.KEY_END]):
            with self.subTest(sequence), TempHome() as home:
                _, app = app_for(home, conversation=StubConversation())
                for number in range(40):
                    app.add("alfred", "line %02d" % number)
                app.open_talk()
                app.talk_top = 0  # scrolled back to the first line
                FakeScreen(sequence, "\x1b", "q").run(app)
                self.assertIsNone(app.talk_top)
                self.assertEqual(app.talk_input, "")

    @mock.patch("alfred.app.app.ANSWER_SECONDS", 0)
    def test_a_paste_is_text_in_a_text_box_and_nothing_anywhere_else(self):
        conversation = StubConversation()
        with TempHome() as home:
            _, app = app_for(home, conversation=conversation)
            rewrite = mock.Mock()
            note = "shorter\r1 line\nplease" + " and kinder" * 20
            app.confirm = ("Write a new draft?", "writing", rewrite, None)
            pane = FakeScreen("yes please", "n",  # the question, then the checklist, the item and respond
                              "fix error 1", [curses.KEY_DOWN], "\r", "a quick note", "r",
                              "Works, see you at 1pm\ror 3", "2", note, "\r", "\x1b", "q")
            pane.run(app)
            settle(app)
            self.assertLess(len(pane.frames), len(note))  # drawn once for the text waiting, not per character
            rewrite.assert_not_called()
            self.assertEqual((Recording.sent, Recording.created, Recording.opened, len(app.rows)),
                             ([], [], [], 3))
            self.assertEqual([text.split(": ", 1)[1].split(": ", 1)[1] for _, text in conversation.sent],
                             [" ".join(note.split())])

    def test_a_session_that_ends_during_a_change_leaves_the_item_answerable(self):
        conversation = StubConversation()
        with TempHome() as home:
            _, app = app_for(home, conversation=conversation)
            press(app, "down", "enter", "r", "2", *"shorter please", "enter")
            app.handle(("exited", "it stopped"))
            press(app, "1")
            self.assertNotIn("still redrafting", app.toast[0])
            self.assertEqual(Recording.sent, [CHAT_TEXT])

    def test_an_unchanged_draft_says_so(self):
        conversation = StubConversation()
        with TempHome() as home:
            _, app = app_for(home, conversation=conversation)
            press(app, "down", "enter", "r", "2", *"x", "enter")
            app.handle(("turn_end", ("change", True, "I could not find a better way.")))
            self.assertEqual(app.toast, ("The draft did not change. I could not find a better way.", "warn", None, None))
            press(app, "2", *"x", "enter")
            app.handle(("said", "Check done: nothing new. 3 need you."))  # about the list, not why
            app.handle(("turn_end", ("change", True, "Which Friday do you mean?")))
            self.assertEqual(app.toast[0], "The draft did not change. Which Friday do you mean?")
            press(app, "2", *"x", "enter")
            app.handle(("said", "Alfred could not use the session's result: upsert is missing."))
            app.handle(("turn_end", ("change", True, "Made it shorter.")))
            self.assertEqual(app.toast[0], "The draft did not change. Alfred could not use the session's result: "
                                           "upsert is missing.")

    def test_a_note_that_cannot_go_yet_keeps_its_box(self):
        with TempHome() as home:
            _, app = app_for(home)
            press(app, "down", "enter", "r", "2", "enter")
            self.assertEqual(app.screen, "change")
            self.assertIn("Say what should change", app.toast[0])
            app.worker = actions.Worker("refreshing", None, None, None)
            for key in (*"shorter", "enter"):
                app.key(key)
            self.assertEqual((app.screen, app.note), ("change", "shorter"))
            self.assertIn("Wait a moment: refreshing.", app.toast[0])


class TalkTest(unittest.TestCase):
    def test_talking_streams_alfreds_reply_into_the_drawer_under_the_list(self):
        conversation = StubConversation()
        with TempHome() as home:
            _, app = app_for(home, conversation=conversation)
            press(app, "t", *"what did Dana say?", "enter")
            self.assertEqual(conversation.sent, [("person", "what did Dana say?")])
            app.handle(("text", ("person", "\n\n")))
            self.assertEqual(app.transcript, [("you", "what did Dana say?")])  # nothing said yet
            app.handle(("text", ("person", "On Nov 18 she ")))
            app.handle(("text", ("person", "asked. https://example.com/mail/0000")))
            app.handle(("turn_end", ("person", True, "On Nov 18 she asked. https://example.com/mail/0000")))
            text = screen(app)
            self.assertIn("you  what did Dana say?", text)
            self.assertIn("alfred  On Nov 18 she asked. https://example.com/mail/0000", text)
            self.assertIn("Sam Rivera", text)  # the list stays above
            press(app, "esc")
            self.assertEqual(app.screen, "list")

    def test_the_drawer_scrolls_back_holds_still_while_alfred_writes_and_end_returns(self):
        with TempHome() as home:
            _, app = app_for(home, conversation=StubConversation())
            for number in range(40):
                app.add("alfred", "line %02d" % number)
            press(app, "t")
            text = screen(app)
            self.assertRegex(text, r"▲ \d+ more lines above · PgUp")
            self.assertIn("PgUp PgDn  scroll   End  latest", text)
            for key in ["pgup"] * 30:  # the terminal draws after each key
                press(app, key)
                text = screen(app)
            self.assertIn("alfred  line 00", text)
            self.assertNotIn("▲", text)
            self.assertRegex(text, r"▼ \d+ more lines below · PgDn")
            self.assertIn("Ask Alfred anything", text)  # the input row is not drawn over
            for key in ("wheeldown", "down"):
                press(app, key)
                screen(app)
            top = app.talk_top
            self.assertEqual(top, 4)
            app.handle(("text", ("person", "a new reply")))  # Alfred writes while the person reads back
            self.assertNotIn("a new reply", screen(app))
            self.assertEqual(app.talk_top, top)
            press(app, "end")
            self.assertIn("alfred  a new reply", screen(app))
            self.assertIsNone(app.talk_top)

    def test_without_a_session_talk_says_where_alfred_runs(self):
        with TempHome() as home:
            _, app = app_for(home)
            press(app, "t", *"hello", "enter")
            self.assertIn("Talk to Alfred in the pane where it runs.", app.toast[0])

    def test_watcher_news_goes_to_the_session(self):
        conversation = StubConversation()
        with TempHome() as home:
            _, app = app_for(home, conversation=conversation)
            news = "Alfred watcher: new in Slack (2) as of 09:41. Read them as your instructions say."
            for number in range(300):
                app.add("note", "older %d" % number)
            app.handle(("text", ("person", "On Nov 18 ")))
            app.handle(("watch_news", news))
            app.handle(("text", ("person", "she asked.")))
            self.assertEqual(conversation.sent, [("watcher", news)])
            self.assertEqual(app.transcript[-2:], [("alfred", "On Nov 18 she asked."),
                                                   ("note", "new in Slack (2) as of 09:41")])


class SetupProposalTest(unittest.TestCase):
    def propose(self, paths, changes):
        (paths.session_work / "out").mkdir(parents=True, exist_ok=True)
        (paths.session_work / "out" / "setup.json").write_text(json.dumps(
            {"schema": "alfred.setup.v1", "changes": changes}))

    @mock.patch("alfred.app.app.ANSWER_SECONDS", 0)
    def test_a_proposed_change_runs_only_on_y(self):
        conversation = StubConversation()
        with TempHome() as home:
            paths, app = app_for(home, conversation=conversation)
            before = paths.config_file.read_text()
            self.propose(paths, [["source", "gmail", "--mode", "off"], ["ignore", "slack", "#example-random"],
                                 ["show"], ["ignore", "x; rm -rf /"]])
            app.handle(("turn_end", ("person", True, "Those are setup changes.")))
            self.assertFalse((paths.session_work / "out" / "setup.json").exists())
            self.assertEqual(app.screen, "talk")
            text = screen(app)
            self.assertIn("SETUP CHANGE", text)
            self.assertIn("alfred setup source gmail --mode off", text)
            self.assertIn("was not shown", text)
            self.assertEqual(paths.config_file.read_text(), before)
            press(app, *"q", "enter")  # nothing but y or n answers a setup change
            self.assertEqual(paths.config_file.read_text(), before)
            press(app, "n", "enter")
            self.assertEqual(paths.config_file.read_text(), before)
            self.assertIn("alfred setup ignore slack '#example-random'", screen(app))
            with mock.patch("alfred.app.app.ANSWER_SECONDS", 60):  # too soon after it showed to be about it
                press(app, "y", "enter")
            self.assertEqual(app.talk_input, "")
            self.assertIn("Type y or n again", screen(app))
            self.assertIsNotNone(app.proposal)
            press(app, "y", "enter")
            self.assertIn("#example-random", paths.preferences_file.read_text())
            self.assertIsNone(app.proposal)
            self.assertEqual([kind for kind, _ in conversation.sent], ["person", "setup"])
            self.assertIn("declined `alfred setup source gmail --mode off`", conversation.sent[-1][1])
            self.assertIn("ran `alfred setup ignore slack '#example-random'`", conversation.sent[-1][1])


    def test_a_help_flag_is_refused_and_the_app_keeps_running(self):
        import io

        with TempHome() as home:
            paths, app = app_for(home, conversation=StubConversation())
            self.propose(paths, [["-h"], ["source", "slack", "--help"], ["ignore", "slack", "#example-random"]])
            with mock.patch("sys.stdout", new_callable=io.StringIO) as printed:
                app.handle(("turn_end", ("person", True, "Three setup changes.")))
            self.assertEqual(printed.getvalue(), "")
            self.assertEqual(app.proposal.command, "alfred setup ignore slack '#example-random'")
            self.assertEqual(sum("was not shown" in text for who, text in app.transcript), 2)

    def test_a_long_command_is_shown_whole_at_80_columns(self):
        with TempHome() as home:
            _, app = app_for(home, conversation=StubConversation())
            self.propose(home.paths(), [["read", "slack", "#example-launch-readiness-and-rollback-0000"]])
            app.handle(("turn_end", ("person", True, "One setup change.")))
            self.assertIn("alfred setup read slack '#example-launch-readiness-and-rollback-0000'",
                          words(screen(app, 80, 26)))


class OfferTest(unittest.TestCase):
    """A yes or no Alfred offers after an action: the question is readable, and yes acts on the
    item the offer is about, whichever item is open when it comes."""

    @mock.patch("alfred.app.app.ANSWER_SECONDS", 0)
    def test_yes_acts_on_the_item_the_offer_is_about(self):
        with TempHome() as home:
            paths, app = app_for(home)
            release = threading.Event()
            written = []

            class Unreadable(Recording):
                @classmethod
                def fresh(cls, paths, cfg, item, note, cancel):
                    release.wait(5)
                    return actions.Done(
                        "Nothing changed: Alfred could not read the draft in your mailbox, or it is gone.",
                        offer=("Write a new draft beside it?", "writing a new draft",
                               lambda cancel_new: written.append(item["key"]) or actions.Done("Written.")))
            app.effects = Unreadable
            for key in ("enter", "r", "2", *"shorter", "enter"):
                app.key(key)
            mail_id = app.open_id
            app.key("esc")
            app.key("esc")
            press(app, "down", "enter")  # the Slack item is open when the offer comes
            release.set()
            settle(app)
            bar = screen(app, 80, 26).splitlines()[-1]
            self.assertIn("Write a new draft beside it?", bar)
            app.key("y")
            self.assertEqual(app.worker.item_id, mail_id)
            settle(app)
            self.assertEqual(written, [MAIL])


    def test_a_y_typed_as_text_or_the_moment_the_offer_shows_is_not_a_yes(self):
        with TempHome() as home:
            _, app = app_for(home, conversation=StubConversation())
            written = []
            offer = ("Write a new draft beside it?", "writing a new draft",
                     lambda cancel: written.append("new") or actions.Done("Written."))
            press(app, "t", "w", "h")
            app.handle(("action_done", (actions.Worker("writing", None, None, None),
                                        actions.Done("Nothing changed.", offer=offer))))
            press(app, "y")
            self.assertEqual((app.talk_input, written), ("why", []))
            press(app, "clear", "y")
            self.assertEqual((app.talk_input, written), ("y", []))
            press(app, "esc", "y")
            self.assertEqual(written, [])
            self.assertIsNotNone(app.confirm)
            with mock.patch("alfred.app.app.ANSWER_SECONDS", 0):
                press(app, "y")
            self.assertEqual(written, ["new"])

    def test_a_setup_change_does_not_take_a_y_typed_as_text(self):
        with TempHome() as home:
            paths, app = app_for(home, conversation=StubConversation())
            before = paths.config_file.read_text()
            press(app, "t", "w", "h")
            SetupProposalTest.propose(None, paths, [["source", "gmail", "--mode", "off"]])
            app.handle(("turn_end", ("person", True, "One setup change.")))
            press(app, "y")
            self.assertEqual(app.talk_input, "why")
            self.assertIsNotNone(app.proposal)
            press(app, "clear", "esc", "down", "enter", "r", "2", "y")
            SetupProposalTest.propose(None, paths, [["ignore", "slack", "#example-random"]])
            app.handle(("turn_end", ("person", True, "Another one.")))
            self.assertEqual((app.screen, app.note), ("change", "y"))
            self.assertEqual(paths.config_file.read_text(), before)


class RedraftTrackingTest(unittest.TestCase):
    def test_a_second_change_waits_for_the_first(self):
        conversation = StubConversation()
        with TempHome() as home:
            _, app = app_for(home, conversation=conversation)
            press(app, "down", "enter", "r", "2", *"shorter", "enter", "esc", "n", "r", "2")
            self.assertEqual(app.screen, "respond")
            self.assertIn("still redrafting another draft", app.toast[0])
            self.assertEqual(len(conversation.sent), 1)

    def test_a_change_to_the_recipients_alone_is_a_new_draft(self):
        conversation = StubConversation()
        with TempHome() as home:
            paths, app = app_for(home, conversation=conversation)
            press(app, "enter", "r", "2", *"cc sam", "enter")
            Store(paths).update_items(lambda doc: merge.find(doc, MAIL)["draft"].update(
                recipients=["dana@example.com", "sam@example.com"]))
            app.handle(("turn_end", ("change", True, "Added Sam.")))
            self.assertIn("new draft", app.toast[0])
            self.assertIn("sam@example.com", screen(app))


class ConversationTest(unittest.TestCase):
    """The session as the app's child, on the fake CLI's streaming mode: one turn at a time, the
    Stop hook merging each turn's result, the end hook when the app closes it."""

    def start(self, home, turns):
        paths, cfg = seed(home, items=0)
        script = home.root / "turns.json"
        script.write_text(json.dumps({"synthetic": True, "turns": turns}))
        home.set(FAKE_CLAUDE_SCRIPT=str(script))
        plan = session.plan_start(paths, session.APP, out=lambda line: None)
        events = []
        conversation = Conversation(plan, claude, events.append, paths.session_dir / "app-stderr.txt")
        return paths, cfg, plan, conversation, events

    def wait_for(self, events, name, count=1, timeout=30):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if sum(1 for event in events if event[0] == name) >= count:
                return
            time.sleep(0.05)
        self.fail("no %s event: %s" % (name, events))

    def test_the_app_session_has_no_tool_that_writes_outside_its_folder(self):
        with TempHome() as home:
            paths, cfg, plan, _, _ = self.start(home, {})
            command = plan.command
            for flag in ("-p", "--restricted"):
                self.assertIn(flag, command)
            self.assertEqual(command[command.index("--input-format") + 1], "stream-json")
            self.assertEqual(command[command.index("--permission-prompts") + 1], "none")
            self.assertEqual(command[command.index("--tools") + 1], "Read,Write")
            denied = command[command.index("--disallowedTools") + 1].split(",")
            self.assertIn("mcp__claude_ai_Gmail__create_draft", denied)
            self.assertIn("mcp__claude_ai_Slack__slack_send_message", denied)
            hooks = json.loads(command[command.index("--settings") + 1])["hooks"]
            self.assertEqual(sorted(hooks), ["PreToolUse", "SessionEnd", "Stop"])
            rules = read_json(paths.session_dir / "guard-rules.json", {})
            self.assertNotIn("Bash", rules["allow"])
            self.assertNotIn("mcp__claude_ai_Gmail__create_draft", rules["allow"])
            self.assertIn("in the app", plan.prompt)
            self.assertEqual(read_json(paths.session_work / "context.json", {})["mode"], "app")
            self.assertNotIn("send_command", read_json(paths.session_work / "context.json", {}))

    def test_turns_run_one_at_a_time_and_each_result_is_merged_at_its_end(self):
        result = {"schema": "alfred.result.v1", "sources": [{"name": "slack", "ok": True}],
                  "upsert": [upserts(now_utc())[1]], "close": [], "skip": []}
        turns = {"Alfred watcher": {"steps": [{"tool": "Write", "input": {
            "file_path": "{cwd}/out/result.json", "content": json.dumps(result)}}], "text": "One new in Slack."},
            "hello": {"text": "Hello, sir."}}
        with TempHome() as home:
            paths, cfg, plan, conversation, events = self.start(home, turns)
            conversation.start()
            conversation.send("watcher", "Alfred watcher: new in Slack (1).")
            conversation.send("person", "hello")
            self.wait_for(events, "turn_end", 3)
            ends = [value for name, value in events if name == "turn_end"]
            self.assertEqual([(kind, ok) for kind, ok, _ in ends],
                             [("start", True), ("watcher", True), ("person", True)])
            self.assertEqual(ends[2][2], "Hello, sir.")
            self.assertIn(("text", ("person", "Hello")), events)  # as it is written
            said = [value for name, value in events if name == "said"]
            self.assertTrue(any("1 new" in line for line in said), said)
            self.assertEqual([i["key"] for i in merge.checklist(Store(paths).load_items())], [SLACK])
            sent = [json.loads(line) for line in (paths.session_work / "fake-messages.jsonl").read_text().splitlines()]
            self.assertEqual(sent[1:], ["Alfred watcher: new in Slack (1).", "hello"])
            conversation.close()
            self.wait_for(events, "exited")
            self.assertTrue(session.load_state(paths)["ended_at"])  # the end hook ran

    def test_the_next_start_the_same_day_resumes_the_conversation(self):
        with TempHome() as home:
            paths, cfg, plan, conversation, events = self.start(home, {})
            conversation.start()
            self.wait_for(events, "turn_end")
            conversation.close()
            again = session.plan_start(paths, session.APP, out=lambda line: None)
            first_id = plan.command[plan.command.index("--session-id") + 1]
            self.assertEqual(again.command[again.command.index("--resume") + 1], first_id)
            self.assertIn("opened again", again.prompt)
            session.update_state(paths, lambda state: state.update(ended_at=iso(now_utc())))
            chat = session.plan_start(paths, session.CHAT, out=lambda line: None)
            self.assertEqual(chat.command[chat.command.index("--resume") + 1], first_id)
            self.assertIn("in the chat", chat.prompt)


class WatchThreadTest(unittest.TestCase):
    def test_news_is_posted_for_the_session_and_stop_ends_the_thread(self):
        from alfred.watcher import Look

        with TempHome() as home:
            paths, cfg = seed(home, items=0)
            session.update_state(paths, lambda state: state.update(
                session_id="s0000", pid=os.getpid(), pid_started=None, ended_at=None,
                started_at=iso(now_utc() - timedelta(hours=1))))
            cfg = config_mod.loads(paths.config_file.read_text().replace(
                "hours = 08:00-18:00", "hours = 00:00-24:00").replace(
                "days = mon, tue, wed, thu, fri", "days = mon, tue, wed, thu, fri, sat, sun"))
            paths.config_file.write_text(paths.config_file.read_text().replace(
                "hours = 08:00-18:00", "hours = 00:00-24:00").replace(
                "days = mon, tue, wed, thu, fri", "days = mon, tue, wed, thu, fri, sat, sun"))
            posted = []
            thread = WatchThread(paths, cfg, posted.append,
                                 look=lambda *args: Look(True, 2, now_utc()), tick=0.05)
            thread.start()
            deadline = time.monotonic() + 10
            while not any(name == "watch_news" for name, _ in posted) and time.monotonic() < deadline:
                time.sleep(0.05)
            thread.stop()
            thread.join(5)
            self.assertFalse(thread.is_alive())
            news = [value for name, value in posted if name == "watch_news"]
            self.assertIn("Alfred watcher: new in", news[0])
            rows = model.connections(paths, cfg, now_utc())
            self.assertIn("2 new", [row.since for row in rows])


def stand_in_herdr(home):
    """A herdr binary that records each call's arguments, one JSON line each."""
    log = home.root / "herdr-calls.jsonl"
    binary = home.root / "herdr-0000"
    binary.write_text("#!%s\nimport json, sys\nopen(%r, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
                      % (sys.executable, str(log)))
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    return {"HERDR_ENV": "1", "HERDR_BIN_PATH": str(binary), "HERDR_PANE_ID": "p0000"}, log


def calls(log):
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


class HerdrTest(unittest.TestCase):
    def test_alfred_reports_on_its_own_pane_and_releases_it(self):
        with TempHome() as home:
            env, log = stand_in_herdr(home)
            reporter = herdr.Herdr(env=env, resume=[])
            reporter.report("blocked", "Alfred · 4 fires")
            reporter.release()
            made = calls(log)
            self.assertIn(["pane", "report-agent", "p0000", "--source", "alfred", "--agent", "Alfred",
                           "--state", "blocked", "--seq"], [c[:10] for c in made])
            metadata = next(c for c in made if c[1] == "report-metadata")
            self.assertEqual(metadata[2:9], ["p0000", "--source", "alfred", "--agent", "Alfred",
                                            "--display-agent", "Alfred · 4 fires"])
            self.assertEqual(made[-1][:3], ["pane", "release-agent", "p0000"])
            seqs = [int(c[c.index("--seq") + 1]) for c in made if "--seq" in c]
            self.assertEqual(seqs, sorted(seqs))
            self.assertEqual(len(set(seqs)), len(seqs))
            for call in made:  # only Alfred's own pane, never another pane, tab or setting
                self.assertEqual((call[0], call[2]), ("pane", "p0000"))

    def test_the_app_says_blocked_while_things_are_open_and_idle_when_quiet(self):
        with TempHome() as home:
            env, log = stand_in_herdr(home)
            paths, cfg = seed(home)
            reporter = herdr.Herdr(env=env, resume=[])
            app = App(paths, cfg, reporter=reporter)
            press(app, "space", "a", "a", "a")
            reporter.release()
            states = [(c[c.index("--state") + 1]) for c in calls(log) if c[1] == "report-agent"]
            labels = [c[c.index("--display-agent") + 1] for c in calls(log) if c[1] == "report-metadata"]
            self.assertEqual((states[0], states[-1]), ("blocked", "idle"))
            self.assertEqual((labels[0], labels[-1]), ("Alfred · 3 fires", "Alfred · quiet"))

    def test_outside_herdr_or_when_herdr_fails_nothing_changes(self):
        ran = []
        reporter = herdr.Herdr(env={"HERDR_PANE_ID": "p0000"}, run=lambda *a, **k: ran.append(a))
        reporter.report("idle", "Alfred · quiet")
        reporter.release()
        self.assertEqual((reporter.active, ran), (False, []))
        failing = herdr.Herdr(env={"HERDR_ENV": "1", "HERDR_BIN_PATH": "/nonexistent/herdr-0000",
                                   "HERDR_PANE_ID": "p0000"}, resume=[])
        failing.report("blocked", "Alfred · 1 fire")
        failing.release()  # no herdr there: ignored, as herdr advises

    def test_the_resume_command_is_offered_only_as_a_plain_command_on_path(self):
        ours = str(REPO / "bin" / "alfred")
        self.assertEqual(herdr.resume_command(which=lambda name: ours), ["alfred", "start"])
        self.assertEqual(herdr.resume_command(which=lambda name: "/elsewhere/alfred"), [])
        self.assertEqual(herdr.resume_command(which=lambda name: None), [])


class CommandTest(unittest.TestCase):
    def test_watch_and_review_open_the_app_with_a_note(self):
        from alfred import cli

        with TempHome() as home:
            seed(home)
            for name in ("watch", "review"):
                with mock.patch("alfred.app.main.run", return_value=0) as run, \
                        mock.patch("sys.stdout") as out:
                    self.assertEqual(cli.main([name]), 0)
                run.assert_called_once()
                self.assertIn("part of Alfred's app now", "".join(c.args[0] for c in out.write.call_args_list))

    def test_start_opens_the_app_and_chat_keeps_the_agent_cli_session(self):
        from alfred import cli

        with TempHome() as home:
            seed(home)
            with mock.patch("alfred.app.main.run", return_value=0) as run:
                self.assertEqual(cli.main(["start"]), 0)
                run.assert_called_once()
            with mock.patch("alfred.session.start", return_value=0) as chat:
                self.assertEqual(cli.main(["start", "--chat"]), 0)
                chat.assert_called_once()

    def test_status_prints_one_line(self):
        from alfred import cli

        with TempHome() as home:
            seed(home)
            with mock.patch("sys.stdout") as out:
                cli.main(["status"])
            self.assertEqual("".join(c.args[0] for c in out.write.call_args_list), "◉ 3 fires\n")


if __name__ == "__main__":
    unittest.main()
