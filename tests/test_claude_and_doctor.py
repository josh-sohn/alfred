import io
import json
import os
import stat
import subprocess
import sys
import time
import unittest
from unittest import mock

import helpers  # noqa: F401
from helpers import FIXTURES, REPO, TempHome

from alfred import config as config_mod
from alfred.doctor import run_doctor
from alfred.harness import claude
from alfred.state import Hangup


class ClaudeAdapterTest(unittest.TestCase):
    def test_command_has_the_safety_flags(self):
        command = claude.build_command("go", ["Read", "mcp__a__read"], ["mcp__a__send"],
                                       "/tmp/rules.json", schema={"type": "object"}, model="m")
        joined = " ".join(command)
        for flag in ("--permission-prompts none", "--no-session-persistence",
                     "--allowedTools Read,mcp__a__read", "--disallowedTools mcp__a__send",
                     "--tools Read", "--model m", "--output-format stream-json"):
            self.assertIn(flag, joined)
        settings = json.loads(command[command.index("--settings") + 1])
        hook = settings["hooks"]["PreToolUse"][0]
        self.assertEqual(hook["matcher"], ".*")
        self.assertIn("guard.py", hook["hooks"][0]["command"])
        self.assertIn(" -I ", hook["hooks"][0]["command"])

    def test_match_tool(self):
        name = "mcp__claude_ai_Slack__slack_read_thread"
        self.assertTrue(claude.match_tool(name, "slack_read_thread", "slack"))
        self.assertFalse(claude.match_tool(name, "slack_read_thread", "gmail"))
        self.assertFalse(claude.match_tool(name, "read_thread", "slack"))
        self.assertFalse(claude.match_tool("Read", "Read", ""))

    def test_parse_stream(self):
        outcome = claude.parse_stream(FIXTURES / "claude-stream.jsonl")
        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.structured, {"answer": 42})
        self.assertEqual(len(outcome.init_tools), 2)
        self.assertEqual([c.name for c in outcome.tool_calls], ["mcp__claude_ai_Slack__slack_read_thread"])
        self.assertTrue(outcome.tool_calls[0].ok)
        self.assertEqual(outcome.denials, ["Write"])

    def test_interrupt_while_waiting_stops_the_session(self):
        with TempHome() as home:
            script = home.root / "slow.json"
            script.write_text(json.dumps({"synthetic": True, "sleep": 60, "steps": []}))
            home.set(FAKE_CLAUDE_SCRIPT=str(script))
            run_dir = home.root / "run"
            run_dir.mkdir()
            rules = run_dir / "guard-rules.json"
            rules.write_text(json.dumps({"allow": {}}))

            def interrupted(process, timeout, cancel):
                deadline = time.monotonic() + 10
                while not (run_dir / "fake-pid").exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                raise KeyboardInterrupt

            with mock.patch.object(claude, "_wait", interrupted):
                with self.assertRaises(KeyboardInterrupt):
                    claude.run(run_dir, "go", [], [], rules, timeout=60)
            pid = int((run_dir / "fake-pid").read_text())
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)

    def _stop_session(self, ends_wait, during_kill):
        """Run a slow fake session; _wait ends with ends_wait, the first kill wait raises during_kill."""
        with TempHome() as home:
            script = home.root / "slow.json"
            script.write_text(json.dumps({"synthetic": True, "sleep": 60, "steps": []}))
            home.set(FAKE_CLAUDE_SCRIPT=str(script))
            run_dir = home.root / "run"
            run_dir.mkdir()
            rules = run_dir / "guard-rules.json"
            rules.write_text(json.dumps({"allow": {}}))

            def waited(process, timeout, cancel):
                deadline = time.monotonic() + 10
                while not (run_dir / "fake-pid").exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                if isinstance(ends_wait, BaseException):
                    raise ends_wait
                return ends_wait

            real_wait = subprocess.Popen.wait
            presses = []

            def wait(process, timeout=None):
                if not presses:
                    presses.append(timeout)
                    raise during_kill
                return real_wait(process, timeout=timeout)

            raised = None
            with mock.patch.object(claude, "_wait", waited), \
                    mock.patch.object(subprocess.Popen, "wait", wait):
                try:
                    claude.run(run_dir, "go", [], [], rules, timeout=60)
                except BaseException as exc:
                    raised = exc
            self.assertEqual(len(presses), 1)
            pid = int((run_dir / "fake-pid").read_text())
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)
            return raised

    def test_second_interrupt_while_stopping_still_reaps_the_session(self):
        first = KeyboardInterrupt("first")
        raised = self._stop_session(first, KeyboardInterrupt("second"))
        self.assertIs(raised, first)

    def test_hangup_after_ctrl_c_while_stopping_wins(self):
        hangup = Hangup()
        raised = self._stop_session(KeyboardInterrupt("first"), hangup)
        self.assertIs(raised, hangup)

    def test_hangup_while_stopping_a_timed_out_session_is_not_swallowed(self):
        for reason in ("stopped", "timed out after 1 minutes"):
            with self.subTest(reason=reason):
                hangup = Hangup()
                raised = self._stop_session(reason, hangup)
                self.assertIs(raised, hangup)


class DoctorTest(unittest.TestCase):
    def test_doctor_with_probes_on_fake_harness(self):
        with TempHome() as home:
            paths = home.paths()
            paths.ensure()
            (paths.config_file).write_text("[alfred]\nharness = claude\n")
            lines = []
            code = run_doctor(paths, config_mod.load(paths.config_file), probe=True, out=lines.append)
            self.assertEqual(code, 0, "\n".join(lines))
            self.assertEqual(sum(1 for line in lines if "probe" in line and line.startswith("ok")), 4)
            cache = json.loads(paths.tools_cache.read_text())
            self.assertIn("mcp__claude_ai_Slack__slack_read_thread", cache["tools"])
            run_dir = [d for d in paths.runs_dir.iterdir() if d.name.endswith("-doctor")][0]
            self.assertEqual(stat.S_IMODE(run_dir.stat().st_mode), 0o700)

    def test_doctor_names_a_setting_that_is_no_longer_used(self):
        with TempHome() as home:
            paths = home.paths()
            paths.ensure()
            paths.config_file.write_text("[schedule]\ntimes = 08:30, 11:30\n")
            lines = []
            code = run_doctor(paths, config_mod.load(paths.config_file), out=lines.append)
            self.assertEqual(code, 0, "\n".join(lines))
            todo = [line for line in lines if line.startswith("todo")]
            self.assertEqual(len(todo), 1)
            self.assertIn("[schedule] times", todo[0])
            self.assertIn("interval_minutes", todo[0])

    def test_doctor_names_each_sources_mode(self):
        with TempHome() as home:
            paths = home.paths()
            paths.ensure()
            paths.config_file.write_text("[setup]\ndone = yes\n[source.slack]\nmode = watched\n"
                                         "[source.gmail]\nenabled = no\n[source.drive]\nmode = off\n"
                                         "[source.linear]\nmode = off\n[source.notion]\nmode = off\n"
                                         "command = /nonexistent/reader\nsubcommands = search\n"
                                         "[source.attio]\nmode = off\ncommand = %s -I reader.py\n"
                                         "subcommands = search, record\n" % sys.executable)
            proc = subprocess.run([sys.executable, str(REPO / "bin" / "alfred"), "doctor"],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=home.env(),
                                  universal_newlines=True)
            lines = proc.stdout.splitlines()
            self.assertEqual(proc.returncode, 1, proc.stdout)  # Notion's reader is missing
            self.assertIn("ok    slack    watched: 7 read, 0 draft, 1 send tool(s) found", lines)
            self.assertIn("ok    drive    looked up in: 3 lookup tool(s) found", lines)
            self.assertIn("todo  config   [source.gmail] enabled: replaced by mode (watched, off); "
                          "`alfred setup source gmail --mode off` writes it in its place", lines)
            self.assertIn("ok    attio    looked up in, through a command: search, record", lines)
            self.assertIn("FAIL  notion   looked up in, through a command: /nonexistent/reader was not found",
                          lines)
            # Linear is off and has nothing to look up in; Jira is not connected: neither is named
            self.assertFalse([line for line in lines if " linear " in line or " jira " in line], lines)

    def test_doctor_without_config(self):
        with TempHome() as home:
            out = io.StringIO()
            code = run_doctor(home.paths(), config_mod.load("/nonexistent"),
                              out=lambda line: out.write(line + "\n"))
            self.assertEqual(code, 1)
            self.assertIn("alfred init", out.getvalue())


if __name__ == "__main__":
    unittest.main()
