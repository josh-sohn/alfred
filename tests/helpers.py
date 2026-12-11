"""Shared test setup. Everything here is synthetic; no test touches a real account or network."""

import json
import os
import shutil
import signal
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

FIXTURES = REPO / "tests" / "fixtures"
FAKE_CLAUDE = REPO / "tests" / "fakes" / "fake_claude.py"


def item_view(item, width=115):
    """The app's view of one item, as text: what the person reads before choosing."""
    from alfred.app import views
    from alfred.state import now_utc

    return views.detail(item, width - 34, now_utc()).text()


def settle(app, wait=60.0):
    """Let the app's background action finish and handle what it posted."""
    deadline = time.monotonic() + wait
    while app.worker is not None and time.monotonic() < deadline:
        app.pump(0.2)
    app.pump()


def press(app, *keys):
    """Press keys in the app, each one's background action finished before the next."""
    for key in keys:
        app.key(key)
        settle(app)


def fixture(name):
    with open(FIXTURES / name, encoding="utf-8") as handle:
        return json.load(handle)


@contextmanager
def alfred_signals():
    """Alfred's own SIGHUP and SIGTERM handling, as `alfred` installs it, for one test."""
    from alfred import cli

    saved = {sig: signal.getsignal(sig) for sig in (signal.SIGHUP, signal.SIGTERM)}
    cli.stop_on_hangup()
    try:
        yield
    finally:
        for sig, handler in saved.items():
            signal.signal(sig, handler)


def signal_when(ready, signum, times=1, timeout=30.0):
    """Send signum to this process as soon as ready() is true, `times` times a few ms apart, as a
    closing terminal does (the shell and the kernel each send a hangup)."""
    def watch():
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if ready():
                for _ in range(times):
                    os.kill(os.getpid(), signum)
                    time.sleep(0.005)
                return
            time.sleep(0.02)
    thread = threading.Thread(target=watch, daemon=True)
    thread.start()
    return thread


def process_gone(pid) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


class TempHome:
    """A throwaway config and state directory pair, outside any git work tree."""

    def __init__(self):
        self.root = Path(tempfile.mkdtemp(prefix="alfred-test-")).resolve()
        self.config = self.root / "config"
        self.state = self.root / "state"
        self._env = {}

    def env(self, **extra):
        values = {
            "ALFRED_CONFIG_DIR": str(self.config),
            "ALFRED_STATE_DIR": str(self.state),
            "ALFRED_CLAUDE_BIN": "%s %s" % (sys.executable, FAKE_CLAUDE),
            "FAKE_CLAUDE_TOOLS": str(FIXTURES / "claude-tools.json"),
        }
        values.update(extra)
        return values

    def __enter__(self):
        for key, value in self.env().items():
            self._env[key] = os.environ.get(key)
            os.environ[key] = value
        return self

    def set(self, **values):
        for key, value in values.items():
            if key not in self._env:
                self._env[key] = os.environ.get(key)
            os.environ[key] = value

    def __exit__(self, *exc):
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(self.root, ignore_errors=True)

    def paths(self):
        from alfred.paths import Paths

        return Paths(self.config, self.state)
