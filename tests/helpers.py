"""Shared test setup. Everything here is synthetic; no test touches a real account or network."""

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

FIXTURES = REPO / "tests" / "fixtures"
FAKE_CLAUDE = REPO / "tests" / "fakes" / "fake_claude.py"


def fixture(name):
    with open(FIXTURES / name, encoding="utf-8") as handle:
        return json.load(handle)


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
