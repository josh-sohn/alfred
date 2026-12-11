"""Alfred's app, the screens of the second round: the bat signal and the moon, the sources tab,
one item with the rail beside its body, and talking about one item. Synthetic data only."""

import unittest
from argparse import Namespace
from unittest import mock

import helpers  # noqa: F401
from helpers import TempHome, press
from test_app import SLACK, StubConversation, app_for, screen, seed, upserts

from alfred import config as config_mod
from alfred import merge, setup
from alfred.app import art, model, views
from alfred.state import Store, iso, now_utc


def signal_cells(canvas):
    return [(x, y) for y, row in enumerate(canvas.cells) for x, (_, style) in enumerate(row)
            if style.startswith("px:%d:" % art.LIGHT)]


class SignalTest(unittest.TestCase):
    def test_the_signal_never_covers_text_or_moves_the_table(self):
        with TempHome() as home:
            _, app = app_for(home, name="R" * setup.NAME_LIMIT)
            for cols in (80, 90, 100, 115, 160):
                for turn in range(len(app.wording.lines["count"])):
                    app.witty_turn = turn
                    canvas = app.render(cols, 26)
                    with mock.patch.object(views.art, "bat_signal", return_value=False):
                        plain = app.render(cols, 26)
                    for y, row in enumerate(canvas.cells):
                        for x, cell in enumerate(row):
                            if cell != plain.cells[y][x]:
                                self.assertEqual(plain.cells[y][x], [" ", "base"], (cols, turn, x, y))
                                self.assertTrue(cell[1].startswith("px:"), (cols, turn, x, y))
                    header = [y for y, line in enumerate(canvas.text().splitlines()) if "WHAT THEY NEED" in line]
                    tall = max([y for _, y in signal_cells(canvas)] + [0])
                    self.assertEqual(header, [max(4, tall) + 1])  # the table starts below the signal

    def test_his_pane_gets_a_five_row_signal_and_still_shows_every_item(self):
        extra = [dict(upserts(now_utc())[1], key="slack:C0000000001:9.0", last_activity="9.0",
                      title="Still on for the 2pm design review?", **{"from": "Jordan Lee"})]
        with TempHome() as home:
            _, app = app_for(home, extra=extra)
            canvas = app.render(115, 26)
            self.assertEqual(sorted({y for _, y in signal_cells(canvas)}), [1, 2, 3, 4, 5])
            text = canvas.text()
            self.assertNotIn("more below", text)
            self.assertIn("Jordan Lee", text)
            self.assertIn("Shall we go through them one by one, sir?", text)
            for _, style in (cell for row in canvas.cells for cell in row):
                self.assertNotIn("px:%d:%d" % (art.LIGHT, art.LIGHT), style)  # solid: no cell is light on light

    def test_it_keeps_its_size_and_shape_whatever_the_width(self):
        with TempHome() as home:
            _, app = app_for(home)
            shapes = set()
            for cols in (80, 115, 160, 220):
                cells = signal_cells(app.render(cols, 26))
                self.assertTrue(cells, cols)
                right = cols - 3
                shapes.add(frozenset((right - x, y) for x, y in cells))
            self.assertEqual(len(shapes), 1)

    def test_it_is_five_rows_with_smaller_steps_only_where_five_do_not_fit(self):
        with TempHome() as home:
            _, app = app_for(home)
            for rows in (20, 26, 40, 60):
                self.assertEqual(sorted({y for _, y in signal_cells(app.render(115, rows))}), [1, 2, 3, 4, 5])
        self.assertEqual(art.signal_rows(71, [44, 44]), 5)
        self.assertEqual(art.signal_rows(70, [44, 44]), 4)  # narrower: a smaller step
        self.assertEqual(art.signal_rows(64, [44, 44]), 3)
        self.assertIsNone(art.signal_rows(62, [44, 44]))
        self.assertGreater(art.signal_width(5, 0.4), art.signal_width(5, 0.5))  # it follows the cell's shape
        lit = art.emblem(4)
        self.assertEqual(max(y for _, y in lit) + 1, 12)  # 3 pixels down a cell
        self.assertNotIn((13, 6), lit)  # the bat is dark in the middle of the oval
        self.assertIn((13, 1), lit)

    def test_it_is_drawn_in_solid_blocks(self):
        self.assertEqual(art.glyph([1, 0, 0, 0, 0, 0], art.SEXTANTS), chr(0x1FB00))
        self.assertEqual(art.glyph([0, 1, 1, 1, 1, 1], art.SEXTANTS), chr(0x1FB3B))
        self.assertEqual(art.glyph([1, 0, 1, 0, 1, 0], art.SEXTANTS), "▌")
        self.assertEqual(art.glyph([1, 1, 1, 1, 1, 1], art.SEXTANTS), "█")
        self.assertEqual(art.glyph([0, 0, 1, 1], art.QUADRANTS), "▄")
        self.assertEqual(art.grid_for({"TERM_PROGRAM": "WezTerm"}), art.SEXTANTS)
        self.assertEqual(art.grid_for({"TERM_PROGRAM": "Apple_Terminal"}), art.QUADRANTS)

    def test_talk_from_the_list_keeps_the_signal(self):
        with TempHome() as home:
            _, app = app_for(home, conversation=StubConversation())
            press(app, "t")
            self.assertTrue(signal_cells(app.render(115, 26)))


class CellAspectTest(unittest.TestCase):
    def test_the_cells_shape_comes_from_the_size_the_terminal_reports(self):
        import fcntl
        import os
        import struct
        import termios

        from alfred.app import terminal

        main, follower = os.openpty()
        try:
            fcntl.ioctl(follower, termios.TIOCSWINSZ, struct.pack("HHHH", 26, 115, 1035, 468))
            self.assertAlmostEqual(terminal.cell_aspect(follower), (1035 / 115) / (468 / 26))
            fcntl.ioctl(follower, termios.TIOCSWINSZ, struct.pack("HHHH", 26, 115, 0, 0))
            self.assertIsNone(terminal.cell_aspect(follower))  # no pixels reported: the default holds
        finally:
            os.close(main)
            os.close(follower)


class SourcesTabTest(unittest.TestCase):
    def open_tab(self, home, extra=""):
        paths, cfg = seed(home)
        if extra:
            paths.config_file.write_text(paths.config_file.read_text() + extra)
        from alfred.app.app import App
        app = App(paths, config_mod.load(paths.config_file))
        press(app, "tab")
        return paths, app

    def test_tab_switches_between_the_checklist_and_the_sources(self):
        with TempHome() as home:
            _, app = self.open_tab(home)
            text = screen(app)
            self.assertEqual(app.screen, "sources")
            self.assertIn("What I watch for you, sir, and how often I look.", text)
            for column in ("SOURCE", "MODE", "EVERY", "LAST LOOK", "NEXT LOOK", "SINCE YOU LOOKED"):
                self.assertIn(column, text)
            self.assertIn("Looks Mon-Fri, 08:00-18:00.", text)
            narrow = screen(app, 80, 26)
            self.assertNotIn("LAST LOOK", narrow)
            self.assertIn("NEXT", narrow)
            self.assertTrue(all(len(line) <= 80 for line in narrow.splitlines()))
            press(app, "tab")
            self.assertEqual(app.screen, "list")

    def test_each_key_writes_exactly_what_alfred_setup_source_writes(self):
        with TempHome() as home, TempHome() as other:
            paths, app = self.open_tab(home)
            twin, _ = seed(other)
            names = [row.name for row in app.source_rows]
            app.source_cursor = names.index("linear")
            press(app, "+")
            interval = app.cfg.sources["linear"].interval_minutes
            self.assertEqual(app.toast[2], "alfred setup source linear --interval %d" % interval)
            self.assertIn("Linear is now looked at every", app.toast[0])
            setup.run(twin, Namespace(action="source", name="linear", mode=None, interval=interval), out=lambda _: None)
            self.assertEqual(paths.config_file.read_text(), twin.config_file.read_text())
            app.source_cursor = [row.name for row in app.source_rows].index("notion")
            press(app, "right")
            self.assertEqual(app.toast[2], "alfred setup source notion --mode off")
            setup.run(twin, Namespace(action="source", name="notion", mode="off", interval=None), out=lambda _: None)
            self.assertEqual(paths.config_file.read_text(), twin.config_file.read_text())
            self.assertEqual(app.cfg.sources["notion"].mode, "off")
            for minutes, shown in ((90, "90 min"), (60, "1 h"), (120, "2 h")):
                row = next(r for r in app.source_rows if r.name == "linear")
                app.set_source(row, ["--interval", str(minutes)])
                self.assertIn("every %s." % shown, app.toast[0])
                self.assertIn(shown, next(line for line in screen(app).splitlines() if "Linear" in line))

    def test_the_cursor_stays_on_the_source_whose_mode_moved_it(self):
        # Turning a source off moves its row down the table. The next key must still change that
        # source: ← right after turning Drive off undoes it, and leaves Notion as it was.
        with TempHome() as home:
            _, app = self.open_tab(home, "\n[source.drive]\nmode = lookup\n")
            app.source_cursor = [row.name for row in app.source_rows].index("drive")
            press(app, "right")
            self.assertEqual(app.cfg.sources["drive"].mode, "off")
            self.assertEqual(app.source_rows[app.source_cursor].name, "drive")
            press(app, "left")
            self.assertEqual(app.toast[2], "alfred setup source drive --mode lookup")
            self.assertEqual(app.cfg.sources["drive"].mode, "lookup")
            self.assertEqual(app.cfg.sources["notion"].mode, "lookup")

    def test_next_look_is_when_the_watcher_will_look(self):
        from datetime import timedelta
        with TempHome() as home:
            paths, _ = seed(home)
            cfg = config_mod.loads(paths.config_file.read_text().replace(
                "hours = 08:00-18:00", "hours = 00:00-24:00").replace(
                "days = mon, tue, wed, thu, fri", "days = mon, tue, wed, thu, fri, sat, sun"))
        now = now_utc()
        tried = {"tried_at": iso(now - timedelta(minutes=10))}
        at = lambda moment: moment.astimezone().strftime("%H:%M")  # noqa: E731
        self.assertEqual(model.next_look(cfg, tried, 15, now), at(now + timedelta(minutes=5)))
        started = now - timedelta(minutes=2)  # the session started after that try: it caught up itself
        self.assertEqual(model.next_look(cfg, tried, 15, now, started), at(started + timedelta(minutes=15)))
        self.assertEqual(model.next_look(cfg, {}, 15, now, started), at(started + timedelta(minutes=15)))
        self.assertEqual(model.next_look(cfg, tried, 5, now), "now")

    def test_a_source_read_through_a_command_is_never_offered_watched(self):
        extra = "\n[source.attio]\nmode = lookup\ncommand = /opt/example/reader\nsubcommands = search\n"
        with TempHome() as home:
            paths, app = self.open_tab(home, extra)
            row = next(r for r in app.source_rows if r.name == "attio")
            self.assertNotIn("watched", row.modes)
            self.assertIn("through reader, set by hand", row.since)
            app.source_cursor = app.source_rows.index(row)
            before = paths.config_file.read_text()
            press(app, "left")  # lookup is its first mode: nothing further left
            self.assertEqual(paths.config_file.read_text(), before)
            press(app, "+")
            self.assertIn("is not watched", app.toast[0])
            self.assertEqual(paths.config_file.read_text(), before)

    def test_a_refused_change_leaves_config_ini_as_it_was(self):
        with TempHome() as home:
            paths, app = self.open_tab(home)
            row = next(r for r in app.source_rows if r.name == "slack")
            before = paths.config_file.read_text()
            app.set_source(row, ["--interval", "1"])
            self.assertEqual(paths.config_file.read_text(), before)
            self.assertEqual(app.toast[1], "warn")
            self.assertIn("Not changed", app.toast[0])
            app.source_cursor = app.source_rows.index(row)
            while model.step(app.source_rows[app.source_cursor].interval, False) != \
                    app.source_rows[app.source_cursor].interval:
                press(app, "-")
            before = paths.config_file.read_text()
            press(app, "-")  # at the shortest interval already: nothing to write
            self.assertEqual(paths.config_file.read_text(), before)


class ItemBodyTest(unittest.TestCase):
    def test_the_rail_says_who_and_where_and_the_body_starts_with_the_summary(self):
        with TempHome() as home:
            _, app = app_for(home)
            press(app, "down", "enter")
            lines = screen(app).splitlines()
            rail = [line[:30] for line in lines]
            body = [line[32:] for line in lines]
            self.assertTrue(any("Sam Rivera" in part for part in rail))
            self.assertTrue(any("#example-launch" in part for part in rail))
            self.assertFalse(any("sign-off" in part for part in rail))  # the summary is in the body
            self.assertTrue(body[2].startswith("Wants your sign-off on the launch checklist by Friday."))
            self.assertNotIn("NOW", "\n".join(body))
            self.assertIn("THE ASK", body[4])

    def test_a_blank_row_separates_what_i_found_from_the_draft(self):
        with TempHome() as home:
            _, app = app_for(home)
            press(app, "down", "enter")
            for cols, x in ((115, 32), (80, 3)):
                lines = screen(app, cols, 30).splitlines()
                frame = next(y for y, line in enumerate(lines) if "╭─ DRAFT" in line)
                self.assertEqual(lines[frame - 1][x:].strip(), "")
                self.assertIn("https://example.com/doc/0000", lines[frame - 2])

    def test_at_80_columns_the_rail_folds_into_one_line(self):
        with TempHome() as home:
            _, app = app_for(home)
            press(app, "down", "enter")
            lines = screen(app, 80, 26).splitlines()
            self.assertRegex(lines[1], r"●  2   Slack · #example-launch · \d\d:\d\d   Sam Rivera")
            self.assertTrue(lines[3].startswith("   Wants your sign-off"))
            self.assertIn("t  talk ", lines[-1])


class TalkAboutItemTest(unittest.TestCase):
    def test_talk_about_an_item_researches_answers_and_redrafts(self):
        with TempHome() as home:
            conversation = StubConversation()
            paths, app = app_for(home, conversation=conversation)
            press(app, "down", "enter", "t")
            self.assertEqual(app.screen, "talk_item")
            text = screen(app)
            self.assertIn("TALK ABOUT #2", text)
            self.assertIn("2 of 3  ›  talk", text)
            self.assertIn("Ask about this item", text)
            press(app, *"who owns it?", "enter")
            item = app.open_row().item
            self.assertEqual(conversation.sent[-1], (
                "item", "Alfred app: talk about item %s (%s), #2 on the checklist: who owns it?" % (
                    item["id"], SLACK)))
            app.handle(("text", ("item", "\n\n")))
            app.handle(("tool", ("item", "mcp__claude_ai_Linear__list_issues")))
            app.handle(("text", ("item", "\n\n")))
            app.handle(("text", ("item", "Morgan wrote the last two. https://example.com/doc/0001")))
            redraft = dict(item, draft=dict(item["draft"], text="Sam, Morgan can own the status page copy."))
            Store(paths).update_items(lambda doc: merge.apply_result(
                doc, {"upsert": [redraft], "close": [], "skip": [], "sources": []},
                item["first_seen_at"], item["first_seen_at"]))
            app.handle(("turn_end", ("item", True, "Redrafted. Press r to see it in respond.")))
            text = screen(app, 115, 30)
            self.assertIn("you  who owns it?", text)
            self.assertIn("alfred  ⋯ looked in Linear", text)
            self.assertIn("Morgan wrote the last two.", text)
            self.assertIn("REDRAFT  →  Slack · #example-launch", text)
            self.assertIn("Sam, Morgan can own the status page copy.", text)
            self.assertEqual([who for who, _ in app.item_talk[item["id"]]], ["you", "looked", "alfred", "redraft"])
            self.assertIn("r ↵  respond with this draft", text)
            self.assertEqual(app.transcript, [])  # the list's talk is untouched
            press(app, "r")
            self.assertEqual(app.screen, "talk_item")  # a letter is text until enter
            press(app, "enter")
            self.assertEqual(app.screen, "respond")
            self.assertIn("NEW DRAFT, FROM YOUR TALK  →", screen(app))
            press(app, "esc")
            self.assertEqual(app.screen, "item")
            self.assertIn("╭─ DRAFT  →", screen(app, 115, 40))

    def test_r_is_a_message_until_there_is_a_redraft(self):
        with TempHome() as home:
            conversation = StubConversation()
            _, app = app_for(home, conversation=conversation)
            press(app, "down", "enter", "t", "r", "enter")
            self.assertEqual((app.screen, len(conversation.sent)), ("talk_item", 1))
            app.handle(("said", "Alfred could not use the session's result: upsert is missing."))
            app.handle(("said", "Check done: nothing new. 3 need you."))
            app.handle(("turn_end", ("item", True, "Redrafted. Type r and press enter.")))
            self.assertNotIn("Check done", screen(app))
            self.assertIn("could not use the session's result: upsert is missing.", screen(app))
            press(app, "r", "enter")
            self.assertEqual((app.screen, len(conversation.sent)), ("talk_item", 2))
            press(app, "esc")
            self.assertEqual(app.screen, "item")


if __name__ == "__main__":
    unittest.main()
