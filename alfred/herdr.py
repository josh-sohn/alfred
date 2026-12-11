"""Alfred inside herdr, the terminal workspace: Alfred's row in herdr's agents list and herdr's
own toasts.

Herdr gives every pane HERDR_ENV=1, HERDR_BIN_PATH (the herdr binary that owns the pane) and
HERDR_PANE_ID. With all three set, Alfred reports on its own pane only, through that binary:
its state (blocked when something needs the person, working while it reads, idle when
quiet), a label such as "Alfred · 4 fires", a toast for news, and a release when the person
quits. Alfred never changes herdr's settings, theme, keys or plugins, and never touches another
pane or tab. Each call runs in the background with a short timeout and its failure is ignored,
as herdr advises, so herdr never slows Alfred down; only the latest state is sent.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time

from alfred.paths import REPO_DIR
from alfred.text import clean

SOURCE = "alfred"
AGENT = "Alfred"
TIMEOUT_SECONDS = 2
STATES = ("idle", "working", "blocked")


def where(env=None):
    """(herdr binary, pane id) when Alfred runs in a herdr pane, else None."""
    env = os.environ if env is None else env
    binary, pane = env.get("HERDR_BIN_PATH"), env.get("HERDR_PANE_ID")
    if env.get("HERDR_ENV") == "1" and binary and pane:
        return binary, pane
    return None


def notification_command(title, body, env=None):
    """herdr's own toast for this pane's session, or None outside herdr. Toasts follow the
    person's own [ui.toast] setting; Alfred asks for no sound."""
    found = where(env)
    if found is None:
        return None
    return [found[0], "notification", "show", clean(title, 80), "--body", clean(body, 200),
            "--sound", "none"]


def label(count) -> str:
    """Alfred's label in herdr's agents list."""
    if not count:
        return "Alfred · quiet"
    return "Alfred · %d fire%s" % (count, "" if count == 1 else "s")


def state(count, busy) -> str:
    """Alfred's state for herdr: blocked while something needs the person, working while it
    reads or acts, else idle."""
    if count:
        return "blocked"
    return "working" if busy else "idle"


def resume_command(which=shutil.which):
    """How herdr may start Alfred again after a herdr restart, if the person's own
    resume_agents_on_restore allows: `alfred start`, when `alfred` on PATH is this checkout's
    (herdr takes only a plain command name), else nothing."""
    found = which("alfred")
    if found and os.path.realpath(found) == os.path.realpath(str(REPO_DIR / "bin" / "alfred")):
        return ["alfred", "start"]
    return []


class Herdr:
    """Reports on the pane Alfred runs in. report() and notify() return at once; a thread sends
    the newest state and each toast. Inert outside herdr."""

    def __init__(self, env=None, run=subprocess.run, resume=None):
        found = where(env)
        self.binary, self.pane = found if found else (None, None)
        self.run = run
        self.resume = resume_command() if resume is None else resume
        self._seq = int(time.time() * 1000)
        self._lock = threading.Condition()
        self._latest = None  # (state, label) not yet sent
        self._sent = None
        self._toasts = []
        self._stopping = False
        self._thread = None
        if self.binary:
            self._thread = threading.Thread(target=self._send_loop, daemon=True)
            self._thread.start()

    @property
    def active(self) -> bool:
        return self.binary is not None

    def report(self, state_name, text) -> None:
        if not self.active or (state_name, text) == self._sent:
            return
        with self._lock:
            self._latest = (state_name, text)
            self._lock.notify()

    def notify(self, title, body) -> None:
        if not self.active:
            return
        with self._lock:
            self._toasts.append(notification_command(title, body, {
                "HERDR_ENV": "1", "HERDR_BIN_PATH": self.binary, "HERDR_PANE_ID": self.pane}))
            self._lock.notify()

    def release(self) -> None:
        """When the person quits: send what is queued, then give up the pane's agent row."""
        if not self.active:
            return
        with self._lock:
            self._stopping = True
            self._lock.notify()
        self._thread.join(timeout=TIMEOUT_SECONDS * 3)
        self._call(["pane", "release-agent", self.pane, "--source", SOURCE, "--agent", AGENT,
                    "--seq", str(self._next())])

    def _next(self) -> int:
        self._seq += 1
        return self._seq

    def _call(self, words) -> None:
        try:
            self.run([self.binary] + words, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     stdin=subprocess.DEVNULL, timeout=TIMEOUT_SECONDS, check=False)
        except (OSError, subprocess.SubprocessError):
            pass  # herdr is a nicety: Alfred works the same without it

    def _send_loop(self) -> None:
        while True:
            with self._lock:
                while self._latest is None and not self._toasts and not self._stopping:
                    self._lock.wait()
                latest, self._latest = self._latest, None
                toasts, self._toasts = self._toasts, []
                stopping = self._stopping
            if latest is not None:
                state_name, text = latest
                self._call(["pane", "report-agent", self.pane, "--source", SOURCE, "--agent", AGENT,
                            "--state", state_name, "--seq", str(self._next())]
                           + (["--"] + self.resume if self.resume else []))
                self._call(["pane", "report-metadata", self.pane, "--source", SOURCE, "--agent", AGENT,
                            "--display-agent", text, "--seq", str(self._next())])
                self._sent = latest
            for command in toasts:
                self._call(command[1:])
            if stopping:
                return
