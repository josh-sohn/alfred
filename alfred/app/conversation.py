"""The session behind the app, as a child process in the agent CLI's streaming mode.

The app writes a message to the session's stdin, one turn at a time: a message sent while a
turn runs waits its turn, so the watcher's news never interrupts the person's question. A
thread reads the session's stdout and posts what it means to the app's event queue:
  ("text", (kind, str))        reply text as it is written
  ("said", str)                what Alfred's Stop hook said, such as a merged check's line
  ("tool", (kind, name))       a tool call starting, so the app can say Alfred is working
  ("turn_end", (kind, ok, text))   a turn ended; its result is merged by then
  ("exited", str)              the session ended, with the end of what it wrote on stderr
kind is who the turn answers: "start", "person", "watcher", "change" or "setup".
"""

from __future__ import annotations

import os
import signal
import subprocess
import threading

STOP_WAIT_SECONDS = 150  # the session's end hook merges what is held, waiting up to 120 s


class Conversation:
    def __init__(self, plan, adapter, post, stderr_path, popen=subprocess.Popen):
        self.plan = plan
        self.adapter = adapter
        self.post = post
        self.stderr_path = stderr_path
        self.popen = popen
        self.process = None
        self._lock = threading.Lock()
        self._waiting = []  # (kind, text) not yet written
        self.turn = None  # the kind of the turn running now, or None when idle
        self._reader = None

    @property
    def busy(self) -> bool:
        return self.turn is not None

    @property
    def alive(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def start(self) -> None:
        """Start the session and give it its opening message."""
        with open(self.stderr_path, "w", encoding="utf-8") as err:
            self.process = self.popen(self.plan.command, cwd=str(self.plan.cwd), stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=err, start_new_session=True)
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()
        self.send("start", self.plan.prompt)

    def send(self, kind, text) -> None:
        """Write a message now if the session is idle, else after the turns before it."""
        with self._lock:
            self._waiting.append((kind, text))
            if self.turn is None:
                self._next()

    def waiting(self, kind) -> bool:
        """Is a message of this kind waiting or running?"""
        with self._lock:
            return self.turn == kind or any(waiting == kind for waiting, _ in self._waiting)

    def _next(self) -> None:
        """Under the lock: write the next waiting message, if any."""
        while self._waiting and self.alive:
            kind, text = self._waiting.pop(0)
            try:
                self.process.stdin.write(self.adapter.user_message(text).encode("utf-8"))
                self.process.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                continue  # the reader reports the exit
            self.turn = kind
            return

    def _read(self) -> None:
        for raw in self.process.stdout:
            for name, value in self.adapter.app_events(raw.decode("utf-8", errors="replace")):
                if name == "turn_end":
                    with self._lock:
                        kind, self.turn = self.turn, None
                        self._next()
                    self.post(("turn_end", (kind,) + tuple(value)))
                elif name in ("text", "tool"):
                    self.post((name, (self.turn, value)))
                else:
                    self.post((name, value))
        self.process.stdout.close()
        self.process.wait()
        with self._lock:
            self.turn = None
            self._waiting = []
        self.post(("exited", self._stderr_tail()))

    def _stderr_tail(self) -> str:
        try:
            with open(self.stderr_path, encoding="utf-8", errors="replace") as handle:
                return handle.read().strip()[-300:]
        except OSError:
            return ""

    def close(self, wait=STOP_WAIT_SECONDS) -> None:
        """End the session the way it ends by itself: no more input, so the CLI finishes its turn,
        runs its end hook and exits. A session still running after wait seconds is killed."""
        if self.process is None:
            return
        try:
            self.process.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        try:
            self.process.wait(timeout=wait)
        except subprocess.TimeoutExpired:
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(self.process.pid, sig)
                except (ProcessLookupError, PermissionError):
                    break
                try:
                    self.process.wait(timeout=10)
                    break
                except subprocess.TimeoutExpired:
                    continue
        if self._reader is not None:
            self._reader.join(timeout=5)
