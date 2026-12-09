"""`alfred watch`: the pane. Shows the list, runs checks on schedule, tells the person what is new.

It compares wall-clock time with the schedule every second, so after the laptop sleeps through
one or more check times it runs one catch-up check. Checks run in a background thread, so the
list stays usable while a check is running.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime

from alfred import desktop, merge, notify, review, schedule
from alfred.check import run_check
from alfred.render import render_list
from alfred.state import Busy, DirLock, Store, iso, now_utc

COOLDOWN_SECONDS = 60


class CheckRunner(threading.Thread):
    def __init__(self, paths, cfg):
        super().__init__(daemon=True)
        self.paths = paths
        self.cfg = cfg
        self.cancel = threading.Event()
        self.started_hhmm = datetime.now().strftime("%H:%M")
        self.report = None
        self.error = None

    def run(self):
        try:
            self.report = run_check(self.paths, self.cfg, cancel=self.cancel)
        except Busy as exc:
            self.error = "another check is running (%s)" % exc
        except Exception as exc:  # keep the pane alive; the error is shown and recorded
            self.error = "check crashed: %s" % exc


def finished_message(runner, cfg, store, notifier) -> str:
    if runner.error:
        return runner.error
    report = runner.report
    if report.ok:
        new = report.summary.new if report.summary else []
        if new:
            notifier("Alfred", notify.summary_text(new, cfg.notify_titles))
            return "Check done: %d new." % len(new)
        return "Check done: nothing new."
    status = store.load_status()
    if int(status.get("consecutive_failures") or 0) >= 2:
        notifier("Alfred", "Checks are failing. Open the Alfred pane for details.")
    return "Check failed: %s" % report.error


class Watch:
    def __init__(self, paths, cfg, term, notifier=notify.notify):
        self.paths = paths
        self.cfg = cfg
        self.term = term
        self.notifier = notifier
        self.store = Store(paths)
        self.runner = None
        self.cooldown_until = 0.0
        self.message = ""

    def start_check(self):
        self.runner = CheckRunner(self.paths, self.cfg)
        self.runner.start()

    def tick(self):
        """One pass: collect a finished check, start a due one, tidy snoozes."""
        if self.runner is not None and not self.runner.is_alive():
            self.message = finished_message(self.runner, self.cfg, self.store, self.notifier)
            self.runner = None
            self.cooldown_until = time.monotonic() + COOLDOWN_SECONDS
        if self.runner is None and time.monotonic() >= self.cooldown_until:
            due, _ = schedule.is_due(datetime.now(), self.store.load_status(),
                                     self.cfg.times, self.cfg.days)
            if due:
                self.start_check()
        doc = self.store.load_items()
        if merge.housekeeping(doc, now_utc()):
            self.store.update_items(lambda d: merge.housekeeping(d, now_utc()))

    def screen(self) -> str:
        return render_list(
            self.store.load_items(), self.store.load_status(), now_utc(), self.term.width(),
            next_check=schedule.next_slot(datetime.now(), self.cfg.times, self.cfg.days),
            checking=self.runner.started_hhmm if self.runner else None, message=self.message)

    def act(self, key) -> bool:
        """Handle one key. Returns False to quit."""
        if key == "q":
            return False
        if key == "c":
            if self.runner is None:
                self.start_check()
                self.message = "Checking now."
            else:
                self.message = "A check is already running."
        elif key == "r":
            self.term.draw("")
            handled = review.run_review(self.paths, self.cfg, self.term)
            self.message = "Reviewed %d repl%s." % (handled, "y" if handled == 1 else "ies") if handled \
                else "No Slack replies are waiting for your choice."
        elif key == "p":
            with self.term.lines():
                desktop.edit_file(self.paths.preferences_file)
        elif key in ("o", "d", "x", "z"):
            self.message = self.item_action(key)
        return True

    def item_action(self, key) -> str:
        ref = self.term.ask("Item: ").strip()
        if not ref:
            return ""
        item = merge.find(self.store.load_items(), ref)
        if item is None:
            return "No item %s." % ref
        if key == "o":
            return "Opened." if desktop.open_link(item.get("link", "")) else "No link to open."
        if key == "d":
            self.store.update_items(lambda doc: merge.set_status(doc, ref, "done", iso(now_utc())))
            self.store.event("done", item=item["id"])
            return "Done: %s." % item["id"]
        if key == "x":
            return review.dismiss(self.paths, self.store, item, self.term)
        when = self.term.ask("Snooze until (2h, 16:00, tomorrow, fri) [tomorrow]: ")
        try:
            local = schedule.parse_snooze(when, datetime.now(), self.cfg.times)
        except ValueError as exc:
            return str(exc)
        until = iso(schedule.local_naive_to_utc(local))
        self.store.update_items(
            lambda doc: merge.set_status(doc, ref, "snoozed", iso(now_utc()), snooze_until=until))
        return "Snoozed %s until %s." % (item["id"], local.strftime("%a %H:%M"))

    def stop(self):
        if self.runner is not None:
            self.runner.cancel.set()
            self.runner.join(timeout=20)


def run_watch(paths, cfg, term, notifier=notify.notify) -> int:
    paths.ensure()
    try:
        lock = DirLock(paths.watch_lock, stale_after=10 ** 9).acquire()
    except Busy as exc:
        term.say("Alfred is already watching in another pane (%s)." % exc)
        return 1
    watch = Watch(paths, cfg, term, notifier)
    drawn = None
    try:
        with term.keys():
            while True:
                watch.tick()
                screen = watch.screen()
                if screen != drawn:
                    term.draw(screen)
                    drawn = screen
                key = term.read_key(timeout=1.0)
                if key is None:
                    if not term.is_tty():
                        time.sleep(1.0)
                    continue
                if not watch.act(key.lower()):
                    break
                drawn = None
    except KeyboardInterrupt:
        pass
    finally:
        watch.stop()
        lock.release()
    return 0
