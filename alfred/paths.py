"""Where Alfred keeps things. Personal data never lives inside a git work tree."""

from __future__ import annotations

import os
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent


class UnsafeLocation(Exception):
    """A private directory would sit inside a git work tree, where it could be committed."""


def git_work_tree_root(path) -> Path | None:
    """Return the work tree containing path (or its nearest existing parent), if any."""
    current = Path(path).expanduser().resolve()
    for candidate in [current] + list(current.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


class Paths:
    def __init__(self, config_dir, state_dir):
        self.config_dir = Path(config_dir).expanduser()
        self.state_dir = Path(state_dir).expanduser()

    @classmethod
    def from_env(cls, env=None) -> "Paths":
        env = os.environ if env is None else env
        home = Path(env.get("HOME") or str(Path.home()))
        config_root = env.get("XDG_CONFIG_HOME") or str(home / ".config")
        state_root = env.get("XDG_STATE_HOME") or str(home / ".local" / "state")
        config_dir = env.get("ALFRED_CONFIG_DIR") or os.path.join(config_root, "alfred")
        state_dir = env.get("ALFRED_STATE_DIR") or os.path.join(state_root, "alfred")
        return cls(config_dir, state_dir)

    # Configuration he edits by hand.
    @property
    def config_file(self) -> Path:
        return self.config_dir / "config.ini"

    @property
    def preferences_file(self) -> Path:
        return self.config_dir / "preferences.md"

    @property
    def checklist_file(self) -> Path:
        return self.config_dir / "checklist.md"

    @property
    def style_dir(self) -> Path:
        return self.config_dir / "style"

    @property
    def private_words_file(self) -> Path:
        return self.config_dir / "private-words.txt"

    # State Alfred writes.
    @property
    def items_file(self) -> Path:
        return self.state_dir / "items.json"

    @property
    def seen_file(self) -> Path:
        return self.state_dir / "seen.json"

    @property
    def status_file(self) -> Path:
        return self.state_dir / "status.json"

    @property
    def events_file(self) -> Path:
        return self.state_dir / "events.jsonl"

    @property
    def tools_cache(self) -> Path:
        return self.state_dir / "tools.json"

    @property
    def runs_dir(self) -> Path:
        return self.state_dir / "runs"

    @property
    def check_lock(self) -> Path:
        return self.state_dir / "check.lock"

    @property
    def state_lock(self) -> Path:
        return self.state_dir / "state.lock"

    @property
    def app_lock(self) -> Path:
        """Held by the app while it runs, so one app watches and acts at a time."""
        return self.state_dir / "app.lock"

    # The session the person starts with `alfred start`. Only work/ is the model's folder.
    @property
    def session_dir(self) -> Path:
        return self.state_dir / "session"

    @property
    def session_work(self) -> Path:
        return self.session_dir / "work"

    @property
    def session_file(self) -> Path:
        return self.session_dir / "session.json"

    @property
    def session_calls(self) -> Path:
        return self.session_dir / "calls.jsonl"

    @property
    def session_held(self) -> Path:
        return self.session_dir / "held"

    @property
    def asks_file(self) -> Path:
        return self.session_dir / "asks.json"

    @property
    def watcher_lock(self) -> Path:
        return self.session_dir / "watcher.lock"

    @property
    def probes_file(self) -> Path:
        return self.state_dir / "probes.json"

    def assert_safe(self) -> None:
        """Refuse to use any private directory that sits inside a git work tree."""
        for label, directory in (("config", self.config_dir), ("state", self.state_dir)):
            root = git_work_tree_root(directory)
            if root is not None:
                raise UnsafeLocation(
                    "%s directory %s is inside the git work tree %s; Alfred keeps personal data out "
                    "of git. Set ALFRED_%s_DIR to a folder outside any repository."
                    % (label, directory, root, label.upper())
                )

    def ensure(self) -> None:
        """Create the private directories (mode 0700) after checking where they are."""
        self.assert_safe()
        for directory in (self.config_dir, self.state_dir, self.runs_dir, self.style_dir,
                          self.session_dir):
            directory.mkdir(parents=True, exist_ok=True)
            os.chmod(directory, 0o700)
