"""Private state on disk: atomic JSON files, an append-only event log, and directory locks."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

ITEMS_SCHEMA = "alfred.items.v1"


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(text):
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def parse_moment(text):
    """A time as a service reports it: ISO 8601, epoch seconds or milliseconds, or a mail date
    (RFC 2822). None if none of these."""
    text = str(text or "").strip()
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        try:
            moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            try:
                moment = parsedate_to_datetime(text)
            except (TypeError, ValueError, IndexError):
                return None
        return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    try:
        return datetime.fromtimestamp(number / 1000 if number > 1e11 else number, timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        return default


def write_private(path, text) -> None:
    """Write a private file atomically: readers see the old or the new file, never half of one."""
    path = Path(path)
    tmp = path.with_name(".%s.%d.tmp" % (path.name, os.getpid()))
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(str(tmp), str(path))
    finally:
        if tmp.exists():
            tmp.unlink()


def write_json(path, data) -> None:
    write_private(path, json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def append_jsonl(path, entry) -> None:
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, sort_keys=True, ensure_ascii=False) + "\n")


def pid_alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (TypeError, ValueError):
        return False
    return True


def process_started(pid):
    """When the process with this pid started, as ps prints it, or None when ps cannot say."""
    try:
        proc = subprocess.run(["ps", "-o", "lstart=", "-p", str(int(pid))], stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=5,
                              env=dict(os.environ, LC_ALL="C", TZ="UTC"))
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return None
    return proc.stdout.decode("utf-8", errors="replace").strip() or None


CONFIRMED_SECONDS = 30
_confirmed = {}  # (pid, start) -> when ps last confirmed it, on the monotonic clock


def same_process(pid, started) -> bool:
    """Is pid alive and still the process that started at `started` (process_started's answer
    then)? A reused pid is not. Without a recorded start, or when ps cannot say, alive is enough.
    A confirmed identity is trusted for CONFIRMED_SECONDS, so ps runs at most that often."""
    if not pid_alive(pid):
        return False
    if not started:
        return True
    key = (pid, started)
    if time.monotonic() - _confirmed.get(key, float("-inf")) < CONFIRMED_SECONDS:
        return True
    now = process_started(pid)
    if now == started:
        _confirmed[key] = time.monotonic()
    return now is None or now == started


class Hangup(KeyboardInterrupt):
    """Alfred is stopping because its pane or terminal closed (SIGHUP) or it was killed (SIGTERM)."""


class Busy(Exception):
    def __init__(self, path, owner):
        self.path = path
        self.owner = owner or {}
        since = self.owner.get("started_at", "an unknown time")
        super().__init__("%s is held by pid %s since %s" % (Path(path).name, self.owner.get("pid"), since))


class DirLock:
    """A lock made with mkdir, which is atomic. A lock whose holder is gone, or older than
    stale_after seconds, is broken so a crash never wedges Alfred."""

    def __init__(self, path, stale_after=3600.0):
        self.path = Path(path)
        self.stale_after = stale_after
        self.held = False

    def _owner(self):
        return read_json(self.path / "owner.json", None)

    def _is_stale(self, owner) -> bool:
        if not owner:
            try:
                age = time.time() - self.path.stat().st_mtime
            except FileNotFoundError:
                return True
            return age > 5.0  # a lock dir with no owner after 5 s was left by a crash
        if owner.get("host") == socket.gethostname() and not pid_alive(owner.get("pid")):
            return True
        return time.time() - float(owner.get("epoch", 0)) > self.stale_after

    def acquire(self, wait=0.0) -> "DirLock":
        deadline = time.monotonic() + wait
        while True:
            try:
                self.path.mkdir()
            except FileExistsError:
                owner = self._owner()
                if self._is_stale(owner):
                    self._break()
                    continue
                if time.monotonic() >= deadline:
                    raise Busy(self.path, owner)
                time.sleep(0.05)
                continue
            write_json(self.path / "owner.json", {
                "pid": os.getpid(),
                "host": socket.gethostname(),
                "epoch": time.time(),
                "started_at": datetime.now().strftime("%H:%M"),
            })
            self.held = True
            return self

    def _break(self) -> None:
        for child in self.path.glob("*"):
            try:
                child.unlink()
            except FileNotFoundError:
                pass
        try:
            self.path.rmdir()
        except (FileNotFoundError, OSError):
            pass

    def release(self) -> None:
        if self.held:
            self._break()
            self.held = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.release()


class Store:
    """The list, the seen record, the status and the event log, all under one state directory."""

    def __init__(self, paths):
        self.paths = paths

    def state_lock(self) -> DirLock:
        return DirLock(self.paths.state_lock, stale_after=60.0)

    def load_items(self) -> dict:
        doc = read_json(self.paths.items_file, None)
        if not doc:
            doc = {"schema": ITEMS_SCHEMA, "updated_at": None, "items": []}
        return doc

    def save_items(self, doc) -> None:
        doc["schema"] = ITEMS_SCHEMA
        doc["updated_at"] = iso(now_utc())
        write_json(self.paths.items_file, doc)

    def update_items(self, change):
        """Run change(doc) under the state lock and save; returns what change returned."""
        with self.state_lock().acquire(wait=10.0):
            doc = self.load_items()
            result = change(doc)
            self.save_items(doc)
            return result

    def load_seen(self) -> dict:
        return read_json(self.paths.seen_file, {"schema": "alfred.seen.v1", "sources": {}, "keys": {}})

    def save_seen(self, seen) -> None:
        write_json(self.paths.seen_file, seen)

    def load_status(self) -> dict:
        return read_json(self.paths.status_file, {})

    def save_status(self, status) -> None:
        write_json(self.paths.status_file, status)

    def event(self, kind, **fields) -> None:
        entry = {"at": iso(now_utc()), "event": kind}
        entry.update(fields)
        append_jsonl(self.paths.events_file, entry)
