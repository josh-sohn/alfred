import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401  (puts the repository on sys.path)
from helpers import REPO, TempHome

from alfred import config as config_mod
from alfred.jsonschema import load_schema, validate
from alfred.paths import Paths, UnsafeLocation, git_work_tree_root
from alfred.state import Busy, DirLock, Store, read_json, write_json


class PathsTest(unittest.TestCase):
    def test_env_overrides_and_xdg(self):
        paths = Paths.from_env({"HOME": "/h", "XDG_CONFIG_HOME": "/x"})
        self.assertEqual(paths.config_dir, Path("/x/alfred"))
        self.assertEqual(paths.state_dir, Path("/h/.local/state/alfred"))
        paths = Paths.from_env({"HOME": "/h", "ALFRED_STATE_DIR": "/s"})
        self.assertEqual(paths.state_dir, Path("/s"))

    def test_refuses_git_work_tree(self):
        with tempfile.TemporaryDirectory() as root:
            (Path(root) / "repo" / ".git").mkdir(parents=True)
            inside = Path(root) / "repo" / "state"
            self.assertIsNotNone(git_work_tree_root(inside))
            paths = Paths(Path(root) / "cfg", inside)
            with self.assertRaises(UnsafeLocation):
                paths.ensure()
            self.assertFalse(inside.exists())

    def test_ensure_makes_private_dirs(self):
        with TempHome() as home:
            paths = home.paths()
            paths.ensure()
            mode = stat.S_IMODE(os.stat(paths.state_dir).st_mode)
            self.assertEqual(mode, 0o700)


class ConfigTest(unittest.TestCase):
    def test_defaults(self):
        cfg = config_mod.load("/nonexistent/config.ini")
        self.assertEqual(cfg.harness, "claude")
        self.assertEqual(cfg.hours, (8 * 60, 18 * 60))
        self.assertEqual(cfg.days, {0, 1, 2, 3, 4})
        self.assertEqual(cfg.watched_sources(), ["gmail", "slack"])
        self.assertIsNone(cfg.sources["slack"].interval_minutes)
        self.assertIsNone(cfg.watch_model)
        self.assertEqual(cfg.obsolete, [])

    def test_template_parses(self):
        cfg = config_mod.load(REPO / "templates" / "config.ini")
        self.assertIsNone(cfg.model)
        self.assertEqual(cfg.watched_sources(), ["gmail", "slack"])
        self.assertEqual((cfg.sources["slack"].interval_minutes, cfg.sources["gmail"].interval_minutes),
                         (15, 60))
        self.assertFalse(cfg.notify_titles)
        self.assertEqual(cfg.lookups_per_item, 5)
        self.assertEqual(cfg.obsolete, [])

    def test_pins_and_errors(self):
        with tempfile.NamedTemporaryFile("w", suffix=".ini", delete=False) as handle:
            handle.write("[schedule]\ntimes = 09:00,13:15\ndays = sat\nhours = 07:30-24:00\n"
                         "[watch]\nmodel = fast-model\n"
                         "[source.slack]\nenabled = yes\ninterval_minutes = 10\n"
                         "tool.slack_read_thread = mcp__x__slack_read_thread\n"
                         "[source.gmail]\nenabled = no\n")
        try:
            cfg = config_mod.load(handle.name)
            self.assertEqual(cfg.hours, (7 * 60 + 30, 24 * 60))
            self.assertEqual(cfg.days, {5})
            self.assertEqual(cfg.sources["slack"].interval_minutes, 10)
            self.assertEqual(cfg.watch_model, "fast-model")
            self.assertEqual(len(cfg.obsolete), 3)
            self.assertIn("[schedule] times", cfg.obsolete[0])
            # an earlier version's enabled still means watched or off, and doctor names it
            self.assertIn("[source.slack] enabled: replaced by mode", cfg.obsolete[1])
            self.assertIn("alfred setup source gmail --mode off", cfg.obsolete[2])
            self.assertEqual(cfg.watched_sources(), ["slack"])
            self.assertEqual(cfg.sources["slack"].tools["slack_read_thread"], "mcp__x__slack_read_thread")
        finally:
            os.unlink(handle.name)
        for text in ("[schedule]\nhours = 25:00-26:00\n", "[schedule]\nhours = 18:00-08:00\n",
                     "[schedule]\nhours = 8-18\n", "[source.slack]\ninterval_minutes = 1\n"):
            with self.subTest(text=text):
                with tempfile.NamedTemporaryFile("w", suffix=".ini", delete=False) as handle:
                    handle.write(text)
                try:
                    with self.assertRaises(config_mod.ConfigError):
                        config_mod.load(handle.name)
                finally:
                    os.unlink(handle.name)

    def test_a_source_is_watched_or_off(self):
        cfg = config_mod.loads("[source.slack]\nmode = watched\n[source.drive]\nmode = Lookup\n"
                               "[source.notion]\nmode = off\n[source.linear]\n"
                               "[source.attio]\nmode = off\nenabled = yes\n")
        self.assertEqual(cfg.watched_sources(), ["linear", "slack"])  # a section alone is watched
        self.assertEqual({name: cfg.sources[name].mode for name in ("attio", "drive", "notion")},
                         {"attio": "off", "drive": "off", "notion": "off"})  # mode wins over enabled
        self.assertIn("[source.drive] mode = lookup: every source Alfred can look things up in is looked "
                      "up in now; `alfred setup source drive --mode off` writes off in its place", cfg.obsolete)
        with self.assertRaises(config_mod.ConfigError) as caught:
            config_mod.loads("[source.drive]\nmode = sometimes\n")
        self.assertIn("watched, off", str(caught.exception))

    def test_days_are_listed_or_a_range(self):
        for text, days in (("mon, wed", {0, 2}), ("Mon-Fri", {0, 1, 2, 3, 4}), ("fri-mon", {4, 5, 6, 0}),
                           ("mon-wed, sat", {0, 1, 2, 5})):
            with self.subTest(text=text):
                self.assertEqual(config_mod.loads("[schedule]\ndays = %s\n" % text).days, days)
        with self.assertRaises(config_mod.ConfigError):
            config_mod.loads("[schedule]\ndays = mon-someday\n")

    def test_a_source_read_through_a_command(self):
        cfg = config_mod.loads("[source.attio]\nmode = off\n"
                               "command = /opt/example/reader --profile 'two words'\n"
                               "subcommands = search, record; notes\n")
        attio = cfg.sources["attio"]
        self.assertEqual(attio.command, ["/opt/example/reader", "--profile", "two words"])
        self.assertEqual(attio.subcommands, ("search", "record", "notes"))
        self.assertIsNone(config_mod.loads("[source.drive]\nmode = off\n").sources["drive"].command)
        for text, said in (
                ("[source.attio]\ncommand = /opt/example/reader\nsubcommands = search\n", "only be looked up"),
                ("[source.attio]\nmode = off\ncommand = /opt/example/reader\n", "needs subcommands"),
                ("[source.attio]\nmode = off\nsubcommands = search\n", "needs a command"),
                ("[source.attio]\nmode = off\ncommand = /opt/example/reader\nsubcommands = search|rm\n",
                 "not one plain word"),
                ("[source.attio]\nmode = off\ncommand = /opt/example/reader\nsubcommands = a b\n",
                 "not one plain word"),
                ("[source.attio]\nmode = off\ncommand = 'unclosed\nsubcommands = search\n",
                 "not a command line")):
            with self.subTest(text=text):
                with self.assertRaises(config_mod.ConfigError) as caught:
                    config_mod.loads(text)
                self.assertIn(said, str(caught.exception))

    def test_bad_values_are_config_errors(self):
        cases = [
            ("[alfred]\ncheck_timeout_minutes = soon\n", "check_timeout_minutes", "soon"),
            ("[schedule]\nfirst_lookback_days = three\n", "first_lookback_days", "three"),
            ("[schedule]\nmax_lookback_days = 1.5\n", "max_lookback_days", "1.5"),
            ("[research]\nlookups_per_item = many\n", "lookups_per_item", "many"),
            ("[alfred]\nharness = other\n", "harness", "other"),
        ]
        for text, key, value in cases:
            with self.subTest(key=key):
                with tempfile.NamedTemporaryFile("w", suffix=".ini", delete=False) as handle:
                    handle.write(text)
                try:
                    with self.assertRaises(config_mod.ConfigError) as caught:
                        config_mod.load(handle.name)
                finally:
                    os.unlink(handle.name)
                self.assertIn(key, str(caught.exception))
                self.assertIn(value, str(caught.exception))
        self.assertIn("claude", str(caught.exception))



class SourceTest(unittest.TestCase):
    def test_a_source_proposes_watched_or_off_and_keeps_only_known_lists(self):
        from alfred import sources

        self.assertEqual({name: source.default_mode for name, source in sources.load_all().items()},
                         {"slack": "watched", "gmail": "watched", "linear": "watched", "jira": "watched",
                          "drive": "off", "notion": "off", "attio": "off"})
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder) / "example"
            directory.mkdir()
            spec = {"name": "example", "servers": [{"match": "example", "read": ["a"]}]}
            for default, lookup_md, ok, lists in (("watched", False, True, {"ignore": "a thing"}),
                                                  ("off", True, True, {}), ("lookup", True, False, {}),
                                                  ("watched", False, False, {"mute": "a thing"})):
                with self.subTest(default=default, lookup_md=lookup_md, lists=lists):
                    (directory / "source.json").write_text(json.dumps(dict(spec, default_mode=default,
                                                                           lists=lists)))
                    if lookup_md:
                        (directory / "lookup.md").write_text("# Synthetic\n")
                    elif (directory / "lookup.md").exists():
                        (directory / "lookup.md").unlink()
                    if ok:
                        sources.Source(directory)
                    else:
                        with self.assertRaises(sources.SourceError):
                            sources.Source(directory)


class DeliveryTest(unittest.TestCase):
    def test_a_new_mail_or_chat_source_needs_only_its_source_files(self):
        """A synthetic mail service and chat service, added as source files alone, draft and
        send the way Gmail and Slack do."""
        from unittest import mock

        from alfred import merge, render, research, sources

        with tempfile.TemporaryDirectory() as folder:
            for name, title, delivery in (("examplemail", "ExampleMail", "mailbox-draft"),
                                          ("examplechat", "ExampleChat", "ask-then-send")):
                directory = Path(folder) / "sources" / name
                directory.mkdir(parents=True)
                (directory / "source.json").write_text(json.dumps({
                    "name": name, "title": title, "drafts_to": delivery,
                    "servers": [{"match": name, "read": ["search"]}]}))
                (directory / "source.md").write_text("# Synthetic\n")
            with mock.patch.object(sources, "_known", lambda: sources.load_all(folder)):
                chat = {"key": "examplechat:c0000:1", "source": "examplechat", "status": "open",
                        "draft": {"to": "examplechat", "text": "Synthetic reply."}}
                mail = {"key": "examplemail:t0000", "source": "examplemail", "status": "open", "kind": "reply",
                        "draft": {"to": "examplemail", "text": "Synthetic.", "gmail_draft_id": "d0000",
                                  "recipients": ["pat@example.com"]}}
                self.assertEqual((merge.open_status(chat), merge.open_status(mail)), ("awaiting_choice", "open"))
                self.assertEqual(merge.waiting_on(mail), "gmail_draft")
                self.assertEqual(render.note(mail), "draft in ExampleMail")
                self.assertEqual(render.mail_draft(mail), "ExampleMail draft to pat@example.com")
                self.assertTrue(research.for_outsiders(mail["draft"], {"example.org"}))
                self.assertFalse(research.for_outsiders(mail["draft"], {"example.com"}))
        with self.assertRaises(sources.SourceError):
            with tempfile.TemporaryDirectory() as folder:
                (Path(folder) / "x").mkdir()
                (Path(folder) / "x" / "source.json").write_text(json.dumps({
                    "name": "x", "drafts_to": "sometimes", "servers": [{"match": "x"}]}))
                sources.Source(Path(folder) / "x")


class SchemaTest(unittest.TestCase):
    def test_result_schema(self):
        schema = load_schema("result.v1.json")
        good = {"schema": "alfred.result.v1", "sources": [{"name": "slack", "ok": True}],
                "upsert": [{"key": "slack:T0000:C0000:1.0", "source": "slack", "kind": "reply",
                            "urgency": "today", "title": "t", "why": "w", "last_activity": "1.0",
                            "draft": {"text": "hi", "to": "slack"}}],
                "close": [], "skip": []}
        self.assertEqual(validate(good, schema), [])
        bad = dict(good, upsert=[dict(good["upsert"][0], kind="gossip", extra=1)])
        errors = validate(bad, schema)
        self.assertTrue(any("kind" in e for e in errors))
        self.assertTrue(any("extra" in e for e in errors))
        self.assertTrue(validate({"schema": "alfred.result.v1"}, schema))


class StateTest(unittest.TestCase):
    def test_write_json_is_private(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "x.json"
            write_json(path, {"a": 1})
            self.assertEqual(read_json(path, None), {"a": 1})
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            self.assertEqual(sorted(os.listdir(root)), ["x.json"])

    def test_lock_busy_then_released(self):
        with tempfile.TemporaryDirectory() as root:
            first = DirLock(Path(root) / "l.lock").acquire()
            with self.assertRaises(Busy):
                DirLock(Path(root) / "l.lock").acquire()
            first.release()
            DirLock(Path(root) / "l.lock").acquire().release()

    def test_lock_left_by_dead_process_is_broken(self):
        with tempfile.TemporaryDirectory() as root:
            lock_dir = Path(root) / "l.lock"
            lock_dir.mkdir()
            dead = subprocess.Popen([sys.executable, "-c", "pass"])
            dead.wait()
            import socket
            write_json(lock_dir / "owner.json", {"pid": dead.pid, "host": socket.gethostname(),
                                                 "epoch": 0, "started_at": "00:00"})
            DirLock(lock_dir, stale_after=10 ** 9).acquire().release()

    def test_store_update(self):
        with TempHome() as home:
            paths = home.paths()
            paths.ensure()
            store = Store(paths)
            store.update_items(lambda doc: doc["items"].append({"id": "abc"}))
            self.assertEqual(store.load_items()["items"], [{"id": "abc"}])
            store.event("test", note="synthetic")
            line = paths.events_file.read_text().strip()
            self.assertEqual(json.loads(line)["event"], "test")


class GuardTest(unittest.TestCase):
    GUARD = REPO / "alfred" / "guard.py"

    def call(self, rules, tool, tool_input):
        with tempfile.TemporaryDirectory() as root:
            rules = dict(rules, counter_file=str(Path(root) / "counts.json"))
            path = Path(root) / "rules.json"
            path.write_text(json.dumps(rules))
            event = json.dumps({"tool_name": tool, "tool_input": tool_input})
            codes = []
            for _ in range(2):
                proc = subprocess.run([sys.executable, "-I", str(self.GUARD), str(path)],
                                      input=event.encode(), stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE)
                codes.append(proc.returncode)
            return codes

    def test_unlisted_tool_blocked(self):
        self.assertEqual(self.call({"allow": {}}, "mcp__x__send", {}), [2, 2])

    def test_path_prefix(self):
        rules = {"allow": {"Read": {"path_prefix": "/tmp/run"}}}
        self.assertEqual(self.call(rules, "Read", {"file_path": "/etc/hosts"})[0], 2)
        self.assertEqual(self.call(rules, "Read", {"file_path": "/tmp/run/../etc"})[0], 2)

    def test_equals_keys_and_max_calls(self):
        rules = {"allow": {"send": {"equals": {"channel_id": "C0000000001", "message": "hi",
                                               "thread_ts": None},
                                    "allowed_keys": ["channel_id", "message", "thread_ts"],
                                    "max_calls": 1}}}
        self.assertEqual(self.call(rules, "send", {"channel_id": "C0000000001", "message": "hi"}), [0, 2])
        self.assertEqual(self.call(rules, "send", {"channel_id": "C0000000001", "message": "hi!"})[0], 2)
        self.assertEqual(self.call(rules, "send", {"channel_id": "C0000000001", "message": "hi",
                                                   "thread_ts": "1.0"})[0], 2)
        self.assertEqual(self.call(rules, "send", {"channel_id": "C0000000001", "message": "hi",
                                                   "reply_broadcast": True})[0], 2)

    def test_a_call_the_guard_cannot_check_is_refused(self):
        # Each of these makes the check itself fail; the harness would let any exit but 2 through.
        self.assertEqual(self.call({"allow": {"Read": {"max_calls": "many"}}}, "Read", {})[0], 2)
        self.assertEqual(self.call({"allow": {"Read": {"equals": ["file_path"]}}}, "Read", {})[0], 2)
        self.assertEqual(self.call({"allow": {"Read": {"path_prefix": 7}}}, "Read", {"file_path": "/x"})[0], 2)

    def test_nonempty(self):
        rules = {"allow": {"create": {"nonempty": ["replyToMessageId"]}}}
        self.assertEqual(self.call(rules, "create", {"to": ["a@example.com"]})[0], 2)
        self.assertEqual(self.call(rules, "create", {"replyToMessageId": "m1"})[0], 0)


class PublicSafetyTest(unittest.TestCase):
    SCRIPT = REPO / "scripts" / "public-safety-check"

    def load(self):
        import importlib.machinery
        import importlib.util

        loader = importlib.machinery.SourceFileLoader("public_safety_check", str(self.SCRIPT))
        spec = importlib.util.spec_from_loader("public_safety_check", loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        return module

    def test_flags_personal_data(self):
        check = self.load()
        token = "xox" + "b-" + "1" * 12
        email = "someone" + "@" + "realcompany.io"
        slack_id = "U" + "7K3PQ9ZX2"
        problems = check.check_file("alfred/x.py", ("a = '%s'\nb = '%s'\nc = '%s'\n"
                                                    % (token, email, slack_id)).encode(), [])
        self.assertEqual(len(problems), 3, problems)
        self.assertTrue(check.check_file("notes.txt", b"hello", []))
        self.assertTrue(check.check_file("tests/fixtures/a.json", b"{}", []))
        state = b'{"schema": "alfred.items.v1", "items": []}'
        self.assertTrue(check.check_file("alfred/items.json", state, []))
        self.assertTrue(check.check_file("README.md", b"we met Acme Widgets", ["acme widgets"]))
        clean = b"user@example.com C0000000001 synthetic"
        self.assertEqual(check.check_file("tests/fixtures/ok.txt", clean, []), [])

    def test_repository_is_clean(self):
        check = self.load()
        problems = []
        for path in check.tracked_files(False):
            full = REPO / path
            if full.is_file():
                problems.extend(check.check_file(path, full.read_bytes(), []))
        self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
