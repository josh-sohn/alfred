"""The setup: first use, what is missing, the one command that changes it, and how the session may
run that command. Synthetic config only; nothing here touches a real config folder."""

import json
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401
from helpers import REPO, TempHome

from alfred import config as config_mod
from alfred import session, setup
from test_session import guard, guard_answer, option, started

LINEAR = "mcp__claude_ai_Linear__get_notifications"
ATTIO_SEARCH = "mcp__claude_ai_Attio__search-records"
READER = REPO / "tests" / "fakes" / "fake_reader.py"
DRIVE_SEARCH = "mcp__claude_ai_Google_Drive__search_files"
DRIVE_RECENT = "mcp__claude_ai_Google_Drive__list_recent_files"


def alfred_setup(home, *words):
    return subprocess.run([sys.executable, str(REPO / "bin" / "alfred"), "setup"] + list(words),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=home.env(),
                          universal_newlines=True)


class EditTest(unittest.TestCase):
    TEXT = ("# mine\n[schedule]\n# when\ndays = mon\n\n[source.slack]\nenabled = yes\n"
            "# pin a tool here\n")

    def test_a_setting_is_replaced_added_or_given_its_section(self):
        text = setup.set_option(self.TEXT, "schedule", "days", "mon, tue")
        self.assertIn("days = mon, tue\n", text)
        self.assertIn("# when\n", text)
        text = setup.set_option(text, "source.slack", "interval_minutes", "20")
        self.assertIn("enabled = yes\ninterval_minutes = 20\n# pin a tool here\n", text)
        text = setup.set_option(text, "source.linear", "enabled", "yes")
        self.assertTrue(text.endswith("# pin a tool here\n\n[source.linear]\nenabled = yes\n"))
        cfg = config_mod.loads(text)
        self.assertEqual(cfg.sources["slack"].interval_minutes, 20)
        self.assertEqual(cfg.listed, {"slack", "linear"})

    def test_a_list_entry_is_added_once_and_removed(self):
        text = (REPO / "templates" / "preferences.md").read_text()
        text, changed = setup.add_entry(text, "Ignore", "#example-noise")
        self.assertTrue(changed)
        self.assertIn("## Ignore\n", text)
        section = text.split("## Ignore", 1)[1].split("## ", 1)[0]
        self.assertIn("- #example-noise", section)
        self.assertNotIn("\n-\n", section)  # the empty placeholder is used
        self.assertEqual(setup.add_entry(text, "Ignore", "example-noise")[1], False)
        text, _ = setup.add_entry(text, "ignore", "#example-alerts: only outages")
        text, changed = setup.remove_entry(text, "Ignore", "#example-alerts")
        self.assertTrue(changed)
        self.assertNotIn("example-alerts", text)
        self.assertIn("- #example-noise", text)
        text, changed = setup.add_entry("# My preferences\n", "Watched channels", "#example-launch")
        self.assertEqual(text, "# My preferences\n\n## Watched channels\n\n- #example-launch\n")


class CommandTest(unittest.TestCase):
    def test_a_change_says_exactly_what_it_wrote_and_keeps_the_rest(self):
        with TempHome() as home:
            paths = home.paths()
            proc = alfred_setup(home, "source", "linear", "--mode", "watched", "--interval", "120")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout.strip(), "config.ini [source.linear]: mode = watched, interval_minutes = 120")
            text = paths.config_file.read_text()
            self.assertIn("# If `alfred doctor` cannot find a tool, pin it", text)  # the template's comments stay
            cfg = config_mod.load(paths.config_file)
            self.assertIn("linear", cfg.watched_sources())
            self.assertEqual(cfg.sources["linear"].interval_minutes, 120)

    def test_a_change_that_would_break_the_config_is_refused(self):
        with TempHome() as home:
            paths = home.paths()
            self.assertEqual(alfred_setup(home, "source", "slack", "--interval", "30").returncode, 0)
            before = paths.config_file.read_text()
            for words in (("source", "slack", "--interval", "1"), ("hours", "--hours", "18:00-08:00"),
                          ("hours", "--days", "someday"), ("source", "fax", "--mode", "watched"),
                          ("source", "slack", "--mode", "lookup"), ("source", "drive")):
                with self.subTest(words=words):
                    proc = alfred_setup(home, *words)
                    self.assertEqual(proc.returncode, 1)
                    self.assertTrue(proc.stdout.startswith("Not changed"), proc.stdout)
                    self.assertEqual(paths.config_file.read_text(), before)

    def test_mode_takes_the_place_of_an_earlier_versions_enabled(self):
        with TempHome() as home:
            paths = home.paths()
            paths.ensure()
            paths.config_file.write_text("[source.drive]\nenabled = yes\ninterval_minutes = 120\n"
                                         "[source.gmail]\nenabled = yes\n")
            proc = alfred_setup(home, "source", "drive", "--mode", "lookup")
            self.assertEqual(proc.stdout.strip(), "config.ini [source.drive]: mode = lookup")
            self.assertEqual(paths.config_file.read_text(), "[source.drive]\ninterval_minutes = 120\n"
                                                            "mode = lookup\n[source.gmail]\nenabled = yes\n")
            alfred_setup(home, "source", "drive", "--interval", "60")  # an interval alone keeps the mode
            cfg = config_mod.load(paths.config_file)
            self.assertEqual((cfg.lookup_sources(), cfg.watched_sources()), (["drive"], ["gmail"]))
            proc = alfred_setup(home, "source", "slack", "--mode", "lookup")
            self.assertEqual(proc.stdout.strip(), "Not changed: Slack cannot be looked up only; it can be "
                                                  "watched or off.")

    def test_channels_to_ignore_and_watch(self):
        with TempHome() as home:
            paths = home.paths()
            proc = alfred_setup(home, "ignore", "#example-noise")
            self.assertEqual(proc.stdout.strip(), "preferences.md, Ignore: added #example-noise")
            alfred_setup(home, "watch", "#example-launch")
            text = paths.preferences_file.read_text()
            self.assertIn("- #example-noise", text.split("## Ignore", 1)[1])
            self.assertIn("- #example-launch", text.split("## Watched channels", 1)[1].split("## ", 1)[0])
            alfred_setup(home, "ignore", "#example-noise", "--remove")
            self.assertNotIn("example-noise", paths.preferences_file.read_text())


class StatusTest(unittest.TestCase):
    def test_first_use_is_incomplete_until_done_and_names_new_connectors(self):
        with TempHome() as home:
            paths = home.paths()
            started(paths)  # first use: no config yet
            self.assertTrue(paths.config_file.exists())
            status = json.loads((paths.session_work / "setup.json").read_text())
            self.assertFalse(status["complete"])
            rows = {row["name"]: row for row in status["sources"]}
            self.assertTrue(rows["linear"]["connected"])
            self.assertFalse(rows["linear"]["in_setup"])
            self.assertEqual(rows["linear"]["mode"], "off")
            self.assertEqual(rows["linear"]["modes"], ["watched", "off"])
            self.assertEqual(rows["drive"]["modes"], ["watched", "lookup", "off"])
            self.assertEqual({name: row["default_mode"] for name, row in rows.items()},
                             {"slack": "watched", "gmail": "watched", "linear": "watched",
                              "drive": "lookup", "notion": "lookup", "attio": "lookup"})
            self.assertEqual(rows["slack"]["mode"], "watched")
            self.assertEqual(rows["linear"]["interval_minutes"], 120)
            self.assertEqual(rows["slack"]["interval_minutes"], 15)
            self.assertEqual(status["connected_without_source"],
                             ["claude.ai Claude Docs", "claude.ai Google Docs", "claude.ai Notes"])
            self.assertEqual(status["hours"], "08:00-18:00")

            alfred_setup(home, "source", "linear", "--mode", "watched")
            alfred_setup(home, "source", "attio", "--mode", "off")
            alfred_setup(home, "done")
            status = json.loads((paths.session_work / "setup.json").read_text())
            self.assertEqual(status["missing"], ["how Alfred should address the person (their name)",
                                                 "Drive is connected but not in the setup",
                                                 "Notion is connected but not in the setup"])
            self.assertEqual(alfred_setup(home, "name", "  Example   Person ").stdout.strip(),
                             "config.ini [setup]: name = Example Person")
            self.assertEqual(alfred_setup(home, "name", "x" * 61).returncode, 1)
            alfred_setup(home, "source", "drive", "--mode", "lookup")
            alfred_setup(home, "source", "notion", "--mode", "watched", "--interval", "60")
            status = json.loads((paths.session_work / "setup.json").read_text())
            self.assertTrue(status["complete"])
            cfg = config_mod.load(paths.config_file)
            self.assertEqual(cfg.watched_sources(), ["gmail", "linear", "notion", "slack"])
            self.assertEqual(cfg.lookup_sources(), ["drive"])
            self.assertEqual({row["name"]: row["mode"] for row in status["sources"]}["drive"], "lookup")
            self.assertEqual(status["name"], "Example Person")
            # the checklist's wording, from the person's own editable copy
            self.assertEqual(paths.checklist_file.read_text(), (REPO / "templates" / "checklist.md").read_text())
            paths.checklist_file.write_text("open: Synthetic {name}\n")
            alfred_setup(home, "name", "Example")
            self.assertEqual((paths.session_work / "CHECKLIST.md").read_text(), "open: Synthetic {name}\n")


def reader_config(paths, mode="lookup"):
    """config.ini with Attio read through the synthetic reader instead of its connector."""
    paths.ensure()
    paths.config_file.write_text((REPO / "templates" / "config.ini").read_text() + (
        "\n[source.attio]\nmode = %s\ncommand = %s -I %s\nsubcommands = search, record\n"
        % (mode, sys.executable, READER)))
    return "%s -I %s" % (shlex.quote(sys.executable), shlex.quote(str(READER)))


class GuardTest(unittest.TestCase):
    def answer(self, commands, command):
        with tempfile.TemporaryDirectory() as folder:
            rules = Path(folder) / "rules.json"
            rules.write_text(json.dumps({"allow": {"Bash": {"commands": commands}}}))
            proc = subprocess.run([sys.executable, "-I", str(REPO / "alfred" / "guard.py"), str(rules)],
                                  input=json.dumps({"tool_name": "Bash", "tool_input": {"command": command}}),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        output = json.loads(proc.stdout) if proc.stdout.strip() else {}
        return proc.returncode, (output.get("hookSpecificOutput") or {}).get("permissionDecision")

    def test_a_command_rule_can_never_turn_a_prompt_into_none(self):
        commands = {"/x/alfred setup": "ask", "/x/alfred": "allow"}  # a careless lookup command
        self.assertEqual(self.answer(commands, "/x/alfred setup done"), (0, "ask"))
        self.assertEqual(self.answer(commands, "/x/alfred list"), (0, "allow"))
        self.assertEqual(self.answer({"/x/reader search": "deny"}, "/x/reader search a"), (2, None))
        self.assertEqual(self.answer({"/x/reader search": "allow"}, "/x/reader searchall"), (2, None))


class SessionTest(unittest.TestCase):
    def test_the_session_can_run_only_the_setup_command_with_plain_arguments(self):
        with TempHome() as home:
            paths = home.paths()
            started(paths)
            prefix = setup.command_prefix()
            for call in ({"command": prefix + "watch '#example-launch'"},
                         {"command": prefix + "hours --hours 08:00-18:00", "description": "Set the hours"},
                         {"command": prefix.strip()}):
                with self.subTest(call=call):
                    # "ask": the person approves each run in the prompt, even in auto mode
                    self.assertEqual(guard_answer(paths, "Bash", call), (0, "ask"))
            for command in ("true", prefix + "done; curl https://example.com", prefix + "done && true",
                            prefix + "watch $(whoami)", prefix + "watch `id`", prefix + "done\ntrue",
                            prefix + "done > /tmp/x", prefix + 'watch "#x"', "x" + prefix + "done", prefix.strip() + "x done"):
                with self.subTest(command=command):
                    self.assertEqual(guard(paths, "Bash", {"command": command}), 2)
            self.assertEqual(guard(paths, "Bash", {"command": prefix + "done", "run_in_background": True}), 2)

    def test_turning_a_connected_source_on_works_in_the_open_session(self):
        with TempHome() as home:
            paths = home.paths()
            command = started(paths)
            self.assertIn(LINEAR, option(command, "--allowedTools").split(","))
            self.assertEqual(guard(paths, LINEAR, {}), 2)  # connected, not enabled yet
            alfred_setup(home, "source", "linear", "--mode", "watched")
            self.assertEqual(guard(paths, LINEAR, {}), 0)
            context = json.loads((paths.session_work / "context.json").read_text())
            self.assertIn("linear", [entry["name"] for entry in context["sources"]])
            self.assertTrue((paths.session_work / "source-linear.md").exists())
            alfred_setup(home, "source", "linear", "--mode", "off")
            self.assertEqual(guard(paths, LINEAR, {}), 2)

    def test_a_lookup_source_gives_only_its_lookup_tools_and_is_never_read_for_news(self):
        with TempHome() as home:
            paths = home.paths()
            command = started(paths)
            self.assertIn(DRIVE_SEARCH, option(command, "--allowedTools").split(","))
            self.assertEqual(guard(paths, DRIVE_SEARCH, {}), 2)  # connected, not in the setup yet
            alfred_setup(home, "source", "drive", "--mode", "lookup")
            self.assertEqual(guard(paths, DRIVE_SEARCH, {"query": "name contains 'plan'"}), 0)
            self.assertEqual(guard(paths, DRIVE_RECENT, {}), 2)  # a read tool, but not for lookups
            work = paths.session_work
            context = json.loads((work / "context.json").read_text())
            self.assertNotIn("drive", [entry["name"] for entry in context["sources"]])
            self.assertEqual(context["lookups"], [{"name": "drive", "tools": {
                "get_file_metadata": "mcp__claude_ai_Google_Drive__get_file_metadata",
                "read_file_content": "mcp__claude_ai_Google_Drive__read_file_content",
                "search_files": DRIVE_SEARCH}}])
            self.assertTrue((work / "lookup-drive.md").exists())
            self.assertFalse((work / "source-drive.md").exists())

            alfred_setup(home, "source", "drive", "--mode", "watched")
            self.assertEqual(guard(paths, DRIVE_RECENT, {}), 0)
            self.assertFalse((work / "lookup-drive.md").exists())
            self.assertTrue((work / "source-drive.md").exists())
            alfred_setup(home, "source", "drive", "--mode", "off")
            self.assertEqual(guard(paths, DRIVE_SEARCH, {}), 2)
            self.assertEqual(json.loads((work / "context.json").read_text())["lookups"], [])
            self.assertFalse(list(work.glob("*-drive.md")))

    def test_a_source_read_through_a_command_runs_only_its_subcommands_and_never_its_connector(self):
        with TempHome() as home:
            paths = home.paths()
            reader = reader_config(paths)
            command = started(paths)
            self.assertNotIn(ATTIO_SEARCH, option(command, "--allowedTools").split(","))
            self.assertEqual(guard(paths, ATTIO_SEARCH, {}), 2)  # its connector is not used
            context = json.loads((paths.session_work / "context.json").read_text())
            self.assertEqual(context["lookups"], [{"name": "attio", "command": reader,
                                                   "subcommands": ["search", "record"]}])
            self.assertTrue((paths.session_work / "lookup-attio.md").exists())
            for call in ({"command": reader + " search Example Co"},
                         {"command": reader + " record companies 0000-0001", "description": "Look up"}):
                with self.subTest(call=call):
                    # it only reads, so it runs without a prompt
                    self.assertEqual(guard_answer(paths, "Bash", call), (0, "allow"))
            for text in (reader + " notes companies 0000-0001", reader + " search a; true",
                         reader + " search $(id)", reader + " search a > /tmp/x", reader + "x search a",
                         "python3 -I " + str(READER) + " search a"):
                with self.subTest(text=text):
                    self.assertEqual(guard(paths, "Bash", {"command": text}), 2)
            self.assertEqual(guard(paths, "Bash", {"command": reader + " search a",
                                                   "run_in_background": True}), 2)
            prefix = setup.command_prefix()
            self.assertEqual(guard_answer(paths, "Bash", {"command": prefix + "done"}), (0, "ask"))
            rows = {row["name"]: row for row in json.loads((paths.session_work / "setup.json").read_text())["sources"]}
            self.assertEqual((rows["attio"]["modes"], rows["attio"]["through_command"]), (["lookup", "off"], True))

            proc = alfred_setup(home, "source", "attio", "--mode", "watched")
            self.assertTrue(proc.stdout.startswith("Not changed: [source.attio] a source read through a "
                                                   "command can only be looked up in"), proc.stdout)
            alfred_setup(home, "source", "attio", "--mode", "off")
            self.assertEqual(guard(paths, "Bash", {"command": reader + " search a"}), 2)

    def test_a_setup_change_without_a_session_touches_no_session_folder(self):
        with TempHome() as home:
            self.assertEqual(alfred_setup(home, "done").returncode, 0)
            self.assertFalse(home.paths().session_work.exists())
            self.assertTrue(config_mod.load(home.paths().config_file).setup_done)
            session.reconfigure(home.paths())


if __name__ == "__main__":
    unittest.main()
