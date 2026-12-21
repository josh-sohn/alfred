"""Alfred's app, the screens of the second round: the bat signal and the moon, the settings tab,
one item with the rail beside its body, and talking about one item. Synthetic data only."""

import unittest
from argparse import Namespace
from datetime import timedelta
from unittest import mock

import helpers  # noqa: F401
from helpers import TempHome, press
from test_app import LINEAR, MAIL, SLACK, Recording, StubConversation, app_for, click, screen, seed, upserts

from alfred import config as config_mod
from alfred import merge, setup
from alfred.app import art, model, views
from alfred.state import Store, iso, now_utc, parse_iso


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


class SettingsTabTest(unittest.TestCase):
    def open_tab(self, home, extra=""):
        paths, cfg = seed(home)
        if extra:
            paths.config_file.write_text(paths.config_file.read_text() + extra)
        from alfred.app.app import App
        app = App(paths, config_mod.load(paths.config_file))
        press(app, "tab", "tab")  # past the calendar
        return paths, app

    def on(self, app, name):
        """Put the cursor on a connection, as ↑ and ↓ would."""
        app.setting_key = ("connection", name)
        return next(c for c in app.connections if c.name == name)

    def test_the_settings_tab_lists_every_connection_and_tab_goes_back_to_the_checklist(self):
        with TempHome() as home:
            _, app = self.open_tab(home)
            text = screen(app, 115, 40)
            self.assertEqual(app.screen, "settings")
            self.assertIn("What I watch for you, sir, how often I look, and how I work.", text)
            self.assertIn("CONNECTED TO YOUR ACCOUNT", text)
            for column in ("CONNECTION", "MODE", "EVERY", "LAST LOOK", "NEXT LOOK", "SINCE YOU LOOKED"):
                self.assertIn(column, text)
            # what the agent CLI shows connected, and only that: Jira is known but not connected
            self.assertEqual([c.title for c in app.connections],
                             ["Gmail", "Linear", "Slack", "Attio", "Drive", "Notion",
                              "Claude Docs", "Google Docs", "Notes"])
            self.assertNotIn("Jira", text)
            self.assertRegex(text, r"Notion +watched +off +· +looked up when an item needs it")
            self.assertRegex(text, r"Google Docs +Alfred cannot read it yet")
            self.assertRegex(text, r"Looking hours +Mon-Fri, 08:00-18:00 +↵ change")
            self.assertRegex(text, r"What I call you +Rowan +↵ change")
            narrow = screen(app, 80, 40)
            self.assertNotIn("LAST LOOK", narrow)
            self.assertIn("NEXT", narrow)
            self.assertTrue(all(len(line) <= 80 for line in narrow.splitlines()))
            press(app, "tab")
            self.assertEqual(app.screen, "list")

    def test_jira_shows_like_linear_once_its_connector_is_connected(self):
        from alfred.state import read_json, write_json

        with TempHome() as home:
            paths, app = self.open_tab(home)
            self.assertNotIn("Jira", screen(app, 115, 40))  # known, not connected: not listed at all
            cache = read_json(paths.tools_cache, {})
            cache["tools"] += ["mcp__claude_ai_Atlassian__%s" % name for name in (  # synthetic names
                "getAccessibleAtlassianResources", "atlassianUserInfo", "searchJiraIssuesUsingJql",
                "getJiraIssue", "getVisibleJiraProjects")]
            cache["servers"].append({"name": "claude.ai Atlassian", "status": "connected"})
            write_json(paths.tools_cache, cache)
            app.reload()
            jira = self.on(app, "jira")
            self.assertEqual((jira.mode, jira.modes), ("off", ["watched", "off"]))
            self.assertNotIn("Atlassian", [c.title for c in app.connections])  # Jira's own connector
            press(app, "left")
            self.assertEqual(app.toast[2], "alfred setup source jira --mode watched")
            press(app, "enter")
            text = screen(app, 115, 40)
            self.assertIn("Always reaches you: Mentions of you, issues assigned to you", text)
            self.assertRegex(text, r"READ IN FULL\n +none yet: a to add a project or board, such as ENG")
            self.assertIn("· status changes  always", text)

    def test_each_key_writes_exactly_what_alfred_setup_source_writes(self):
        with TempHome() as home, TempHome() as other:
            paths, app = self.open_tab(home)
            twin, _ = seed(other)
            self.on(app, "linear")
            press(app, "+")
            interval = app.cfg.sources["linear"].interval_minutes
            self.assertEqual(app.toast[2], "alfred setup source linear --interval %d" % interval)
            self.assertIn("Linear is now looked at every", app.toast[0])
            setup.run(twin, Namespace(action="source", name="linear", mode=None, interval=interval), out=lambda _: None)
            self.assertEqual(paths.config_file.read_text(), twin.config_file.read_text())
            self.on(app, "notion")
            press(app, "left")
            self.assertEqual(app.toast[2], "alfred setup source notion --mode watched")
            setup.run(twin, Namespace(action="source", name="notion", mode="watched", interval=None),
                      out=lambda _: None)
            self.assertEqual(paths.config_file.read_text(), twin.config_file.read_text())
            self.assertEqual(app.cfg.sources["notion"].mode, "watched")
            for minutes, shown in ((90, "90 min"), (60, "1 h"), (120, "2 h")):
                app.set_source(self.on(app, "linear"), ["--interval", str(minutes)])
                self.assertIn("every %s." % shown, app.toast[0])
                self.assertIn(shown, next(line for line in screen(app, 115, 40).splitlines() if "Linear" in line))

    def test_the_cursor_stays_on_the_source_whose_mode_moved_it(self):
        # Watching a source moves its row up the table. The next key must still change that
        # source: → right after watching Drive undoes it, and leaves Notion as it was.
        with TempHome() as home:
            _, app = self.open_tab(home)
            self.on(app, "drive")
            press(app, "left")
            self.assertEqual(app.cfg.sources["drive"].mode, "watched")
            self.assertEqual(app.setting().connection.name, "drive")
            press(app, "right")
            self.assertEqual(app.toast[2], "alfred setup source drive --mode off")
            self.assertEqual(app.toast[0], "Drive is not watched now. I still look things up in it "
                                           "when an item needs it.")
            self.assertEqual(app.cfg.sources["drive"].mode, "off")
            self.assertEqual(app.cfg.sources["notion"].mode, "off")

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
        extra = "\n[source.attio]\nmode = off\ncommand = /opt/example/reader\nsubcommands = search\n"
        with TempHome() as home:
            paths, app = self.open_tab(home, extra)
            row = self.on(app, "attio")
            self.assertEqual(row.modes, ["off"])
            self.assertIn("through reader, set by hand", row.since)
            before = paths.config_file.read_text()
            press(app, "left")  # off is its only mode: nothing to the left
            self.assertEqual(paths.config_file.read_text(), before)
            press(app, "+")
            self.assertIn("is not watched", app.toast[0])
            self.assertEqual(paths.config_file.read_text(), before)

    def test_a_refused_change_leaves_config_ini_as_it_was(self):
        with TempHome() as home:
            paths, app = self.open_tab(home)
            row = self.on(app, "slack")
            before = paths.config_file.read_text()
            app.set_source(row, ["--interval", "1"])
            self.assertEqual(paths.config_file.read_text(), before)
            self.assertEqual(app.toast[1], "warn")
            self.assertIn("Not changed", app.toast[0])
            for _ in model.INTERVAL_STEPS:  # down to the shortest, a bounded number of presses
                press(app, "-")
            self.assertEqual(app.setting().connection.interval, model.INTERVAL_STEPS[0])
            before = paths.config_file.read_text()
            press(app, "-")  # at the shortest interval already: nothing to write
            self.assertEqual(paths.config_file.read_text(), before)

    def test_a_connection_opens_its_lists_and_each_change_is_one_setup_command(self):
        with TempHome() as home:
            paths, app = self.open_tab(home)
            self.on(app, "linear")
            screen(app, 115, 40)
            click(app, "Linear")  # a click opens it, as enter does
            text = screen(app, 115, 40)
            self.assertIn("Always reaches you: Mentions of you, issues assigned to you", text)
            self.assertRegex(text, r"READ IN FULL\n +none yet: a to add a team or project")
            self.assertRegex(text, r"IGNORED\n +· status changes  always\n +· your own actions  always")
            self.assertNotIn("Channels", text)  # Slack's lists stay under Slack
            press(app, "down")
            self.assertEqual(app.setting().key, ("empty", "linear", "read"))
            press(app, "a", *"ENG: the platform team", "enter")
            self.assertEqual(app.toast[2], "alfred setup read linear 'ENG: the platform team'")
            self.assertIn("## Linear: read in full\n\n- ENG: the platform team", paths.preferences_file.read_text())
            self.assertEqual(app.screen, "settings")
            self.assertEqual(app.setting().key, ("entry", "linear", "read", "ENG: the platform team"))
            press(app, "down", "a", *"weekly digests", "enter")
            press(app, "up", "d")
            self.assertEqual(app.toast[2], "alfred setup read linear ENG --remove")
            text = paths.preferences_file.read_text()
            self.assertNotIn("ENG", text)
            self.assertIn("- weekly digests", text.split("## Linear: ignore", 1)[1].split("## ", 1)[0])
            app.setting_key = ("entry", "linear", "ignore", "weekly digests")
            press(app, "a", *"x", "esc")  # esc leaves the box: nothing is written
            self.assertEqual((app.screen, paths.preferences_file.read_text()), ("settings", text))
            self.on(app, "linear")
            press(app, "enter")
            self.assertNotIn("Always reaches you", screen(app, 115, 40))
            app.setting_key = ("connection", "Claude Docs")
            press(app, "enter")
            self.assertIn("Alfred cannot read Claude Docs yet", app.toast[0])

    def test_the_hours_and_the_name_change_from_their_lines(self):
        with TempHome() as home:
            paths, app = self.open_tab(home)
            app.setting_key = ("general", "hours")
            press(app, "enter")
            self.assertEqual((app.screen, app.edit_text), ("setting_edit", "Mon-Fri 08:00-18:00"))
            self.assertIn("The days and hours I look, such as Mon-Fri 08:00-18:00", screen(app, 115, 40))
            press(app, "clear", *"mon-thu 09:00-17:30", "enter")
            self.assertEqual(app.toast[2], "alfred setup hours --days mon-thu --hours 09:00-17:30")
            self.assertEqual((app.cfg.days, app.cfg.hours), ({0, 1, 2, 3}, (9 * 60, 17 * 60 + 30)))
            press(app, "enter", "clear", *"someday 09:00-17:00", "enter")
            self.assertEqual((app.screen, app.toast[1]), ("setting_edit", "warn"))  # refused: the box stays
            press(app, "esc", "down", "enter", "clear", *"Example", "enter")
            self.assertEqual(app.cfg.name, "Example")
            self.assertIn("Master Example", app.wording.opening())

    def test_changing_only_the_hours_keeps_days_that_are_not_in_a_row(self):
        for days, shown, kept in (("mon, wed, fri", "Mon, Wed, Fri", {0, 2, 4}), ("sat, sun", "Sat, Sun", {5, 6})):
            with TempHome() as home:
                paths, app = self.open_tab(home)
                setup.run(paths, Namespace(action="hours", days=days, hours=None), out=lambda _: None)
                app.cfg = config_mod.load(paths.config_file)
                app.reload()
                app.setting_key = ("general", "hours")
                press(app, "enter")
                self.assertEqual(app.edit_text, "%s 08:00-18:00" % shown)
                press(app, *["backspace"] * len("08:00-18:00"), *"09:00-17:00", "enter")
                self.assertEqual(app.screen, "settings")
                self.assertEqual((app.cfg.days, app.cfg.hours), (kept, (9 * 60, 17 * 60)))
            with TempHome() as home:
                paths, app = self.open_tab(home)
                app.setting_key = ("general", "hours")
                press(app, "enter", "clear", *"%s 09:00-17:00" % shown.replace(",", ""), "enter")
                self.assertEqual(app.cfg.days, kept)  # typed with spaces only, every day still counts

    def test_lists_an_earlier_version_kept_show_under_the_connections_that_still_read_them(self):
        older = ("\n## Watched channels\n\n- #example-launch: release talk\n"
                 "\n## Ignore\n\n- #example-noise\n")
        with TempHome() as home:
            paths, app = self.open_tab(home)
            paths.preferences_file.write_text(older)
            app.reload()
            self.on(app, "slack")
            press(app, "enter")
            text = screen(app, 115, 60)
            self.assertRegex(text, r'READ IN FULL\n +- #example-launch: release talk  from your older list, '
                                   r'"Watched channels"\n')
            shared = '- #example-noise  from your older list, "Ignore", which Gmail and Slack both use'
            self.assertIn(shared, text)
            self.on(app, "gmail")
            press(app, "enter")
            gmail = screen(app, 115, 60).split("Gmail", 1)[1].split("Linear", 1)[0]
            self.assertIn(shared, gmail)
            self.assertNotIn("#example-launch", gmail)  # Gmail never read the older Slack channel list
            app.setting_key = ("entry", "slack", "read", "#example-launch: release talk", "Watched channels")
            press(app, "a", *"#example-design", "enter")  # added under the new heading, not the older one
            text = paths.preferences_file.read_text()
            self.assertIn("- #example-design", text.split("## Slack: read in full", 1)[1].split("## ", 1)[0])
            self.assertIn("- #example-launch: release talk", text)  # nothing else changed on a
            app.setting_key = ("entry", "slack", "read", "#example-launch: release talk", "Watched channels")
            press(app, "d")
            self.assertEqual(app.toast[2], "alfred setup read slack '#example-launch' --remove")
            text = paths.preferences_file.read_text()
            self.assertNotIn("#example-launch", text)
            self.assertIn("## Watched channels", text)  # only the line goes, the heading stays
            self.assertNotIn("#example-launch", "\n".join(screen(app, 115, 60).splitlines()[:-1]))


def thread(now, lines=3):
    """A synthetic mail thread: an earlier message, the one that asks, and a reply after it."""
    from datetime import timedelta

    body = "Hi Rowan,\n\nDoes the SSO fix ship this week?\n\n\n\n" + "".join(
        "Point %02d.\n" % n for n in range(lines)) + "Thanks,\nDana"
    return [{"from": "Dana Okafor", "to": "you", "at": iso(now - timedelta(days=2)), "text": "An earlier note."},
            {"from": "Dana Okafor", "to": "you · cc Sam Rivera", "at": iso(now - timedelta(minutes=20)),
             "text": body, "asks": True},
            {"from": "Sam Rivera", "at": iso(now - timedelta(minutes=5)), "text": "Following this one."}]


class CalendarTabTest(unittest.TestCase):
    def seeded(self, home):
        """The app with three items and synthetic dates: two in Gmail, three in Linear, one in
        Slack, and one in Notion, which is not watched."""
        paths, app = app_for(home)
        Recording.reset()
        now = now_utc()
        local = now.astimezone()

        def day(n):
            return (local + timedelta(days=n)).date().isoformat()

        def date(key, at, title, item=""):
            return {"key": key, "source": key.split(":")[0], "at": at, "title": title, "from": "Example team",
                    "link": "https://example.com/%s" % key.replace(":", "/"), "item": item}
        self.meeting = iso(now + timedelta(minutes=30))
        result = {"upsert": [], "close": [], "skip": [], "sources": [], "dates": [
            date("linear:ENG-0042:due", day(4), "Partition plan due", LINEAR),
            date("slack:C0000000001:1700000000.000100:deadline", day(1), "Sign off the checklist", SLACK),
            date("gmail:t0000002:meeting", self.meeting, "Design review"),
            date("linear:ENG-0077:review", iso((local + timedelta(days=1)).replace(hour=9, minute=30)),
                 "Staging review"),
            date("linear:ENG-0077:due", day(1), "Rotate the staging keys"),
            date("gmail:t0000001:deadline", day(2), "Confirm the SSO date", MAIL),
            date("notion:p0000001:due", day(1), "A page in a source not watched")]}
        Store(paths).update_items(lambda doc: merge.apply_result(doc, result, iso(now), iso(now)))
        app.reload()
        return paths, app

    def test_tab_goes_round_and_the_calendar_groups_its_dates_by_connection_soonest_first(self):
        with TempHome() as home:
            _, app = self.seeded(home)
            press(app, "tab")
            self.assertEqual(app.screen, "calendar")
            text = screen(app, 115, 40)
            self.assertIn("checklist 3  │  calendar  │  settings", text.splitlines()[0])
            # one group per watched connection, in the settings tab's order; Notion is not watched
            self.assertEqual([title for title, _ in app.calendar], ["Gmail", "Linear", "Slack"])
            self.assertNotIn("A page in a source not watched", text)
            self.assertEqual([line.strip() for line in text.splitlines()
                              if line.strip() in ("GMAIL", "LINEAR", "NOTION", "SLACK")], ["GMAIL", "LINEAR", "SLACK"])
            # soonest first; on one day, a date with no time before one with a time
            titles = [row.title for _, group in app.calendar for row in group]
            self.assertEqual(titles, ["Design review", "Confirm the SSO date", "Rotate the staging keys",
                                      "Staging review", "Partition plan due", "Sign off the checklist"])
            self.assertRegex(text, r"Tomorrow +Sign off the checklist +Example team")
            self.assertRegex(text, r"Tomorrow +09:30 +Staging review")
            self.assertIn(parse_iso(self.meeting).astimezone().strftime("%H:%M"), text)
            self.assertRegex(text, r"#\d on the checklist  ·  https://example.com/gmail/t0000001/deadline")
            self.assertTrue(all(len(line) <= 80 for line in screen(app, 80, 40).splitlines()))
            press(app, "tab")
            self.assertEqual(app.screen, "settings")
            press(app, "tab")
            self.assertEqual(app.screen, "list")

    def test_enter_opens_a_dates_item_and_esc_comes_back_else_it_opens_the_link(self):
        with TempHome() as home:
            _, app = self.seeded(home)
            press(app, "tab", "enter")  # the meeting belongs to no item: its link opens
            self.assertEqual((app.screen, Recording.opened),
                             ("calendar", ["https://example.com/gmail/t0000002/meeting"]))
            press(app, "down")
            mail = next(row for row in app.rows if row.item["key"] == MAIL)
            self.assertIn("↵  open #%d" % mail.number, screen(app).splitlines()[-1])
            press(app, "enter")
            self.assertEqual((app.screen, app.open_id), ("item", mail.id))
            self.assertIn("esc  calendar", screen(app).splitlines()[-1])
            press(app, "esc")
            self.assertEqual(app.screen, "calendar")
            click(app, "Partition plan due")
            self.assertEqual(app.open_row().item["key"], LINEAR)
            press(app, "o")
            self.assertEqual(Recording.opened[-1], app.open_row().item.get("link", ""))

    def test_an_empty_calendar_says_so_in_one_line(self):
        with TempHome() as home:
            _, app = app_for(home)
            press(app, "tab")
            lines = [line.strip() for line in screen(app).splitlines()[1:-1] if line.strip()]
            self.assertEqual(lines, ["Calendar", views.CALENDAR_EMPTY])


class ItemBodyTest(unittest.TestCase):
    def test_the_message_shows_whole_under_the_ask_with_the_earlier_ones_folded(self):
        now = now_utc()
        mail = dict(upserts(now)[2], messages=thread(now), excerpt="Does the SSO fix ship this week?")
        with TempHome() as home:
            _, app = app_for(home, items=0, extra=[mail])
            press(app, "enter")
            text = screen(app, 115, 60)
            body = [line[32:] for line in text.splitlines()]
            start = body.index("MESSAGE")
            self.assertLess(body.index("THE ASK"), start)
            self.assertNotIn("“", text)  # the excerpt gives way to the message itself
            self.assertRegex(body[start + 1], r"^Dana Okafor → you · cc Sam Rivera · \w{3} \d+, \d\d:\d\d$")
            self.assertEqual(body[start + 2:start + 7], ["│ Hi Rowan,", "│", "│ Does the SSO fix ship this week?",
                                                         "│", "│ Point 00."])  # blank lines kept to one
            self.assertRegex("\n".join(body), r"│ Dana\n\n↳ Sam Rivera · .*\n│ Following this one.\n\n"
                                              r"▸ 1 earlier in this thread · e to show")
            self.assertNotIn("An earlier note.", text)
            press(app, "e")
            text = screen(app, 115, 60)
            self.assertIn("▾ 1 earlier in this thread · e to hide", text)
            self.assertIn("│ An earlier note.", text)
            self.assertLess(text.index("An earlier note."), text.index("╭─ DRAFT"))
            press(app, "esc", "enter")  # opened again: folded again
            self.assertNotIn("An earlier note.", screen(app, 115, 60))

    def test_the_pane_says_what_is_above_and_below_and_page_keys_space_and_the_wheel_scroll_it(self):
        now = now_utc()
        mail = dict(upserts(now)[2], messages=thread(now, lines=40))
        with TempHome() as home:
            _, app = app_for(home, items=0, extra=[mail])
            press(app, "enter")
            lines = screen(app).splitlines()
            self.assertRegex(lines[-3], r"▼ \d+ more lines below · PgDn / Space")
            self.assertNotIn("▲", "\n".join(lines))
            whole = screen(app, 115, 200).splitlines()  # tall enough for all of it: the oracle
            points = ["Point %02d." % n for n in range(40)]

            def shown_points():
                return {point for line in screen(app).splitlines() for point in points if point in line}
            seen = shown_points()
            for key in ("space", "pgdn") * 15:
                press(app, key)
                seen |= shown_points()
            self.assertEqual(seen, set(points))  # paging down, no line is ever left under a note
            self.assertNotIn("▼", screen(app))
            self.assertIn("╰", screen(app))  # the draft's frame, whole at the end
            seen = shown_points()
            for _ in range(30):
                press(app, "pgup")
                seen |= shown_points()
            self.assertEqual((seen, app.scroll), (set(points), 0))
            press(app, "wheeldown")
            lines = screen(app).splitlines()
            first = next(y for y, line in enumerate(lines) if y > 2 and line[32:].strip())
            # the body's rows above the pane's first row the note leaves showing, row 3
            above = [line[32:] for line in whole].index(lines[first][32:]) - 2 - (first - 3)
            self.assertRegex(lines[2], r"▲ %d more lines above · PgUp" % above)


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

    def test_without_a_draft_an_fyi_item_needs_no_reply_and_any_other_has_no_draft_yet(self):
        now = now_utc()
        decide, chat = upserts(now)[:2]
        for item, shown in ((decide, "No draft yet."), (dict(decide, kind="fyi"), "No reply needed."),
                            (dict(chat, kind="fyi"), "╭─ DRAFT")):
            with self.subTest(kind=item["kind"], draft=bool(item.get("draft"))), TempHome() as home:
                _, app = app_for(home, items=0, extra=[item])
                press(app, "enter")
                text = screen(app, 115, 60)
                self.assertIn(shown, text)
                for other in {"No draft yet.", "No reply needed.", "╭─ DRAFT"} - {shown}:
                    self.assertNotIn(other, text)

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
