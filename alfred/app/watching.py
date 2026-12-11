"""The watcher's looks, in a thread of the app: each watched source at its own interval, within
the days and hours set, as alfred/watcher.py does for the chat's hook. News goes to the app as
("watch_news", message); the app hands it to the session when the session is idle. A turn
held while a check ran is merged here as soon as the check is done, and orchestrator answers
are collected here."""

from __future__ import annotations

import threading

from alfred import notify, orchestrator, session, watcher
from alfred.state import Busy, DirLock


class WatchThread(threading.Thread):
    def __init__(self, paths, cfg, post, look=watcher.probe, clock=None, notifier=notify.notify,
                 tick=watcher.TICK_SECONDS):
        super().__init__(daemon=True)
        self.paths = paths
        self.cfg = cfg
        self.post = post
        self.look = look
        self.clock = clock or watcher.Clock()
        self.notifier = notifier
        self.tick = tick
        self.stopping = threading.Event()

    def run(self) -> None:
        try:
            lock = DirLock(self.paths.watcher_lock, stale_after=watcher.HOOK_TIMEOUT_SECONDS + 60).acquire(
                wait=watcher.LOCK_WAIT_SECONDS)
        except Busy:
            self.post(("watch_error", "Another watcher is running; this app does not watch."))
            return
        with lock:
            looks = watcher.Watcher(self.paths, self.cfg, session.load_state(self.paths), self.clock,
                                    self.notifier, self.look, stop=self.stopping)
            while not looks.is_set():
                try:
                    self.round(looks)
                except Exception as exc:  # keep watching; the app shows what went wrong
                    self.post(("watch_error", "The watcher hit an error: %s" % exc))
                self.stopping.wait(self.tick)

    def round(self, looks) -> None:
        looks.merge_held()
        news = looks.look_round()
        answered = orchestrator.collect(self.paths, looks.cfg, self.clock.now())
        if news or answered:
            self.post(("watch_news", watcher.wake_message(news, answered, self.clock.now())))
        self.post(("watched", None))  # the table of looks, and maybe the list, changed

    def stop(self) -> None:
        self.stopping.set()
