"""The terminal: single keys without Enter, line prompts, and full redraws."""

from __future__ import annotations

import contextlib
import os
import select
import shutil
import sys

try:
    import termios
    import tty
except ImportError:  # not a POSIX terminal
    termios = None
    tty = None


class Terminal:
    def __init__(self, stdin=None, stdout=None):
        self.stdin = stdin or sys.stdin
        self.stdout = stdout or sys.stdout
        self._saved = None

    def is_tty(self) -> bool:
        return self.stdin.isatty() and self.stdout.isatty() and termios is not None

    def width(self) -> int:
        return max(60, shutil.get_terminal_size((100, 30)).columns)

    @contextlib.contextmanager
    def keys(self):
        """Read single keys until the block ends; the terminal is restored even on errors."""
        if not self.is_tty():
            yield self
            return
        fd = self.stdin.fileno()
        self._saved = termios.tcgetattr(fd)
        try:
            tty.setcbreak(fd)
            yield self
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, self._saved)
            self._saved = None

    @contextlib.contextmanager
    def lines(self):
        """Temporarily give the terminal back its normal line editing (for prompts, editors)."""
        if self._saved is None:
            yield self
            return
        fd = self.stdin.fileno()
        current = termios.tcgetattr(fd)
        termios.tcsetattr(fd, termios.TCSADRAIN, self._saved)
        try:
            yield self
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, current)

    def read_key(self, timeout=None):
        if not self.is_tty():
            return None
        ready, _, _ = select.select([self.stdin], [], [], timeout)
        if not ready:
            return None
        return os.read(self.stdin.fileno(), 1).decode("utf-8", errors="ignore")

    def choose(self, prompt, choices) -> str:
        self.say(prompt)
        while True:
            key = self.read_key(None)
            if key is None:
                return "q"
            if key.lower() in choices:
                return key.lower()

    def ask(self, prompt) -> str:
        with self.lines():
            self.stdout.write(prompt)
            self.stdout.flush()
            answer = self.stdin.readline()
        return answer.strip()

    def draw(self, text) -> None:
        self.stdout.write("\x1b[H\x1b[2J" + text + "\n")
        self.stdout.flush()

    def say(self, text) -> None:
        self.stdout.write(text + "\n")
        self.stdout.flush()
