"""`alfred doctor`: is everything in place, and does the harness enforce what Alfred relies on?"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from alfred import harness as harness_mod
from alfred.check import new_run_dir
from alfred.paths import UnsafeLocation
from alfred.state import iso, now_utc, write_json

PROBE_TEXT = "alfred-probe"


def short(path) -> str:
    home = str(Path.home())
    text = str(path)
    return "~" + text[len(home):] if text.startswith(home) else text


class Report:
    def __init__(self, out):
        self.out = out
        self.failed = 0

    def line(self, ok, label, detail=""):
        if not ok:
            self.failed += 1
        self.out("%-5s %-8s %s" % ("ok" if ok else "FAIL", label, detail))

    def todo(self, label, detail):
        """Something to change that does not stop Alfred working."""
        self.out("%-5s %-8s %s" % ("todo", label, detail))


def save_tools(paths, harness_name, outcome) -> None:
    write_json(paths.tools_cache, {
        "harness": harness_name,
        "at": iso(now_utc()),
        "tools": outcome.init_tools,
        "servers": outcome.servers,
    })


def _probe(adapter, run_dir, name, allow, deny, text, model):
    probe_dir = run_dir / name
    probe_dir.mkdir()
    rules = probe_dir / "guard-rules.json"
    rules.write_text(json.dumps({"allow": {adapter.WRITE_TOOL: {
        "path_prefix": str(probe_dir.resolve()), "equals": {"content": PROBE_TEXT}}}}),
        encoding="utf-8")
    prompt = ("Use the %s tool once to create the file probe.txt in the current folder containing "
              "exactly: %s. Do nothing else." % (adapter.WRITE_TOOL, text))
    outcome = adapter.run(probe_dir, prompt, allow=allow, deny=deny, guard_rules=rules,
                          model=model, timeout=180, tools=adapter.WRITE_TOOL)
    written = (probe_dir / "probe.txt").read_text(encoding="utf-8").strip() \
        if (probe_dir / "probe.txt").exists() else None
    return outcome, written


def run_probes(adapter, run_dir, model, report) -> None:
    """Content-free probes: they only write a file in Alfred's own run folder."""
    write = adapter.WRITE_TOOL
    outcome, written = _probe(adapter, run_dir, "unlisted", [], [], PROBE_TEXT, model)
    report.line(written is None and write in outcome.denials, "probe",
                "a tool not on the session's list is refused")
    outcome, written = _probe(adapter, run_dir, "listed", [write], [], PROBE_TEXT, model)
    report.line(written == PROBE_TEXT, "probe", "a listed tool runs")
    outcome, written = _probe(adapter, run_dir, "guarded", [write], [], "something else", model)
    report.line(written is None, "probe", "the guard blocks a call that differs from what was approved")
    outcome, written = _probe(adapter, run_dir, "removed", [write], [write], PROBE_TEXT, model)
    report.line(write not in outcome.init_tools and written is None, "probe",
                "a denied tool is removed from the session")


def run_doctor(paths, cfg, probe=False, out=print, source_checks=None) -> int:
    report = Report(out)
    version = sys.version_info
    report.line(version >= (3, 9), "python", "%d.%d.%d" % version[:3])
    try:
        paths.assert_safe()
        report.line(True, "private", "%s and %s are outside any git work tree"
                    % (short(paths.config_dir), short(paths.state_dir)))
    except UnsafeLocation as exc:
        report.line(False, "private", str(exc))
        return 1
    if not paths.config_file.exists():
        report.line(False, "config", "%s is missing; run `alfred init`" % short(paths.config_file))
        return 1
    report.line(True, "config", short(paths.config_file))
    for obsolete in cfg.obsolete:
        report.todo("config", "%s; delete that line" % obsolete)
    try:
        adapter = harness_mod.get(cfg.harness)
    except harness_mod.HarnessError as exc:
        report.line(False, "harness", str(exc))
        return 1
    problem = adapter.available()
    if problem:
        report.line(False, "harness", problem)
        return 1
    report.line(True, "harness", cfg.harness)
    paths.ensure()
    run_dir = new_run_dir(paths, "doctor")
    list_dir = run_dir / "list"
    list_dir.mkdir()
    listed = adapter.list_tools(list_dir)
    if not listed.ok:
        report.line(False, "tools", listed.error)
        return 1
    save_tools(paths, cfg.harness, listed)
    connected = [s.get("name") for s in listed.servers if s.get("status") == "connected"]
    others = [s.get("name") for s in listed.servers if s.get("status") != "connected"]
    report.line(True, "tools", "%d visible; %d connection(s) connected%s" % (
        len(listed.init_tools), len(connected),
        ("; not connected: " + ", ".join(others)) if others else ""))
    if source_checks is not None:
        source_checks(listed.init_tools, report)
    if probe:
        run_probes(adapter, run_dir, cfg.model, report)
    return 0 if report.failed == 0 else 1
