"""`alfred watch`: the pane. Shows the list, runs checks on schedule, tells the person what is new.

It compares wall-clock time with the schedule every second, so after the laptop sleeps through
one or more check times it runs one catch-up check. Checks run in a background thread, so the
list stays usable while a check is running.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime

from alfred import desktop, merge, notify, redraft, remind, review, schedule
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
        return check_done(report, cfg, notifier)
    status = store.load_status()
    if int(status.get("consecutive_failures") or 0) >= 2:
        notifier("Alfred", "Checks are failing. Open the Alfred pane for details.")
    return "Check failed: %s" % report.error


def check_done(report, cfg, notifier=None) -> str:
    """The line a finished check leaves in the pane, which always says what still needs the
    person. A notification goes out only when something is new or due a reminder."""
    new = report.summary.new if report.summary else []
    now = now_utc()
    if notifier is not None and (new or report.reminded):
        notifier("Alfred", notify.summary_text(new, cfg.notify_titles, report.reminded,
                                               report.waiting, now))
    head = "%d new" % len(new) if new else "nothing new"
    if report.reminded:
        head += ", %d reminder%s" % (len(report.reminded), "" if len(report.reminded) == 1 else "s")
    tail = notify.summary_text([], False, report.reminded, report.waiting, now)
    return "Check done: %s. %s." % (head, tail) if tail else "Check done: %s." % head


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
        """One pass: collect a finished check, start a due one, tidy the list."""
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
        elif key == "f":
            self.message = self.redraft_action()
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
        if key == "z":
            return snooze(self.store, item, self.term.ask("Remind you when (%s)? " % remind.UNTIL_HELP))
        return review.dismiss(self.store, item)

    def redraft_action(self) -> str:
        ref = self.term.ask("Item: ").strip()
        if not ref:
            return ""
        item = merge.find(self.store.load_items(), ref)
        if item is None:
            return "No item %s." % ref
        note = self.term.ask("What should change? (optional, Enter for nothing) ")
        return fresh_draft(self.paths, self.cfg, self.term, item["id"], note)

    def stop(self):
        if self.runner is not None:
            self.runner.cancel.set()
            self.runner.join(timeout=20)


def snooze(store, item, until_text) -> str:
    """Hide an item until a time the person names; the first check at or after it reminds them."""
    if not until_text.strip():
        return ""
    try:
        until = remind.parse_until(until_text, datetime.now()).astimezone()
    except ValueError as exc:
        return str(exc).capitalize() + "."
    try:
        store.update_items(lambda doc: merge.snooze(doc, item["id"], iso(until), iso(now_utc())))
    except (KeyError, ValueError) as exc:
        return "Not snoozed: %s." % str(exc).strip("'")
    store.event("snoozed", item=item["id"], until=iso(until))
    same_day = until.date() == datetime.now().astimezone().date()
    return "Snoozed %s until %s; the first check after that reminds you." % (
        item["id"], until.strftime("%H:%M" if same_day else "%a %H:%M"))


def fresh_draft(paths, cfg, term, ref, note) -> str:
    """Write a fresh draft while the person waits. If their mail draft could not be read, ask
    before writing a new one beside it."""
    term.say("Writing a fresh draft...")
    result = redraft.redraft(paths, cfg, ref, note)
    if result.offer_new:
        term.say(result.message)
        if term.choose("[y] write a new draft beside it  [n] leave it", "yn") == "y":
            term.say("Writing a new draft...")
            result = redraft.redraft(paths, cfg, ref, note, new=True)
    return result.message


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
