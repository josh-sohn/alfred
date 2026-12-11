"""The setup: first use, what is missing, the one command that changes it, and how the session may
run that command. Synthetic config only; nothing here touches a real config folder."""

import json
import subprocess
import sys
import unittest

import helpers  # noqa: F401
from helpers import REPO, TempHome

from alfred import config as config_mod
from alfred import session, setup
from test_session import guard, guard_answer, option, started

LINEAR = "mcp__claude_ai_Linear__get_notifications"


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
            proc = alfred_setup(home, "source", "linear", "--enabled", "yes", "--interval", "120")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout.strip(), "config.ini [source.linear]: enabled = yes, interval_minutes = 120")
            text = paths.config_file.read_text()
            self.assertIn("# If `alfred doctor` cannot find a tool, pin it", text)  # the template's comments stay
            cfg = config_mod.load(paths.config_file)
            self.assertIn("linear", cfg.enabled_sources())
            self.assertEqual(cfg.sources["linear"].interval_minutes, 120)

    def test_a_change_that_would_break_the_config_is_refused(self):
        with TempHome() as home:
            paths = home.paths()
            self.assertEqual(alfred_setup(home, "source", "slack", "--interval", "30").returncode, 0)
            before = paths.config_file.read_text()
            for words in (("source", "slack", "--interval", "1"), ("hours", "--hours", "18:00-08:00"),
                          ("hours", "--days", "someday"), ("source", "fax", "--enabled", "yes")):
                with self.subTest(words=words):
                    proc = alfred_setup(home, *words)
                    self.assertEqual(proc.returncode, 1)
                    self.assertTrue(proc.stdout.startswith("Not changed"), proc.stdout)
                    self.assertEqual(paths.config_file.read_text(), before)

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
            self.assertFalse(rows["linear"]["enabled"])
            self.assertEqual(rows["linear"]["interval_minutes"], 120)
            self.assertEqual(rows["slack"]["interval_minutes"], 15)
            self.assertEqual(status["connected_without_source"],
                             ["claude.ai Claude Docs", "claude.ai Google Docs", "claude.ai Notes"])
            self.assertEqual(status["hours"], "08:00-18:00")

            alfred_setup(home, "source", "linear", "--enabled", "yes")
            alfred_setup(home, "source", "attio", "--enabled", "no")
            alfred_setup(home, "done")
            status = json.loads((paths.session_work / "setup.json").read_text())
            self.assertEqual(status["missing"], ["Drive is connected but not in the setup",
                                                 "Notion is connected but not in the setup"])
            alfred_setup(home, "source", "drive", "--enabled", "no")
            alfred_setup(home, "source", "notion", "--enabled", "yes", "--interval", "60")
            status = json.loads((paths.session_work / "setup.json").read_text())
            self.assertTrue(status["complete"])
            self.assertEqual(config_mod.load(paths.config_file).enabled_sources(),
                             ["gmail", "linear", "notion", "slack"])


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
            alfred_setup(home, "source", "linear", "--enabled", "yes")
            self.assertEqual(guard(paths, LINEAR, {}), 0)
            context = json.loads((paths.session_work / "context.json").read_text())
            self.assertIn("linear", [entry["name"] for entry in context["sources"]])
            self.assertTrue((paths.session_work / "source-linear.md").exists())
            alfred_setup(home, "source", "linear", "--enabled", "no")
            self.assertEqual(guard(paths, LINEAR, {}), 2)

    def test_a_setup_change_without_a_session_touches_no_session_folder(self):
        with TempHome() as home:
            self.assertEqual(alfred_setup(home, "done").returncode, 0)
            self.assertFalse(home.paths().session_work.exists())
            self.assertTrue(config_mod.load(home.paths().config_file).setup_done)
            session.reconfigure(home.paths())


if __name__ == "__main__":
    unittest.main()
