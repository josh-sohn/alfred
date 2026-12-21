"""What the person's keypress does to an item. Each action runs in Alfred's own code, with the
item exactly as the screen showed it, and the item leaves the checklist once the person chose:

  acknowledge          dismissed: nothing to do, or they will ignore it
  send for you         a chat reply, sent through the guarded send session (alfred/send.py)
  create the draft     a mail reply, created in the mailbox of the source it came from, by a
                       one-call write session (redraft.create); Alfred never sends mail
  keep the draft       a mail reply already in the mailbox: done
  myself               copies the draft, opens the conversation, writes nothing: done
  fresh draft          a draft already in the mailbox, or with no session to ask, rewritten
                       through redraft.redraft; nothing goes anywhere

A long action runs in a Worker thread so the screen stays live; quitting cancels it the way
closing the pane always has: the session it started is stopped and its outcome settled.
"""

from __future__ import annotations

import threading

from alfred import desktop, merge, notify, redraft, send, sources
from alfred.check import run_check
from alfred.state import Busy, Store, iso, now_utc

CLOSED_NOTE = "It's off the list."


class Done:
    """An action's outcome: the line the app shows, whether it did what was asked (ok), and
    whether the item left the list (closed), or the draft moved on and the person must see it
    again (changed). offer, when set, is a further action the app offers with a yes or no:
    (question, label, action)."""

    def __init__(self, message, ok=False, closed=False, changed=False, offer=None):
        self.message = message
        self.ok = ok
        self.closed = closed
        self.changed = changed
        self.offer = offer


def acknowledge(store, item) -> Done:
    store.update_items(lambda doc: merge.set_status(doc, item["id"], "dismissed", iso(now_utc()),
                                                    reason="acknowledged"))
    store.event("dismissed", item=item["id"], source=item.get("source"))
    return Done("Acknowledged. " + CLOSED_NOTE, ok=True, closed=True)


def myself(store, item, copy=desktop.copy_to_clipboard, open_link=desktop.open_link) -> Done:
    """Send it yourself (chat) or create and send it yourself (mail): the drafted text on the
    clipboard and the conversation open, nothing written anywhere."""
    text = (item.get("draft") or {}).get("text", "")
    parts = []
    if text:
        parts.append("Copied the draft." if copy(text) else "Could not copy the draft.")
    parts.append("Opened the conversation." if open_link(item.get("link", ""))
                 else "No link to open; it's %s." % (item.get("where") or "in %s" % sources.title(item.get("source"))))
    store.update_items(lambda doc: merge.set_status(doc, item["id"], "done", iso(now_utc()),
                                                    reason="you send it yourself"))
    store.event("manual", item=item["id"], source=item.get("source"))
    return Done(" ".join(parts) + " " + CLOSED_NOTE, ok=True, closed=True)


def keep_mail_draft(store, item) -> Done:
    """A mail reply already in the mailbox: the person will send it from there."""
    store.update_items(lambda doc: merge.set_status(doc, item["id"], "done", iso(now_utc()),
                                                    reason="responded"))
    store.event("done", item=item["id"])
    return Done("Your draft is in %s to send. %s" % (sources.title(item.get("source")), CLOSED_NOTE),
                ok=True, closed=True)


def send_for_you(paths, cfg, shown, cancel=None) -> Done:
    result = send.send_item(paths, cfg, shown, cancel=cancel)
    if result.outcome == "sent":
        where = shown.get("where") or "the conversation"
        as_approved = result.message == "Sent."
        line = "Sent to %s." % where if as_approved else result.message
        return Done("%s %s" % (line, CLOSED_NOTE), ok=as_approved, closed=True)
    return Done(result.message, closed=result.outcome == "already_answered",
                changed=result.outcome == "changed")


def create_mail_draft(paths, cfg, shown, cancel=None) -> Done:
    result = redraft.create(paths, cfg, shown, cancel=cancel)
    created = result.outcome == "new"
    return Done(result.message, ok=created, closed=created, changed=result.outcome == "changed")


def fresh_draft(paths, cfg, item, note, cancel=None, new=False) -> Done:
    """Rewrite the draft through Alfred's own two sessions, without the session the person talks
    to: for a draft already in the mailbox, and in a popup with no session behind it. When a
    mail draft could not be read, nothing changes, and a new draft beside it is offered."""
    result = redraft.redraft(paths, cfg, item["id"], note, new=new, cancel=cancel)
    if result.offer_new:
        return Done(result.message, offer=(
            "Write a new draft beside it?", "writing a new draft",
            lambda cancel_new: fresh_draft(paths, cfg, item, note, cancel_new, new=True)))
    return Done(result.message, ok=result.ok, changed=result.ok)


def refresh(paths, cfg, cancel=None, notifier=notify.notify) -> Done:
    """Bring the list up to date: every watched source over the whole lookback window, and
    every open item read again (see check.run_check)."""
    try:
        report = run_check(paths, cfg, cancel=cancel, refresh=True)
    except Busy as exc:
        return Done("A check is running (%s); refresh again once it ends." % exc)
    if report.ok:
        return Done(notify.refresh_done(report, cfg, notifier), ok=True)
    status = Store(paths).load_status()
    if int(status.get("consecutive_failures") or 0) >= 2:
        notifier("Alfred", "Checks are failing. Open Alfred for details.")
    return Done("Refresh failed: %s" % report.error)


class Worker(threading.Thread):
    """One action in the background: what it is (label, shown on screen while it runs), the
    item it is about, and its Done when finished. cancel stops it."""

    def __init__(self, label, item_id, action, post):
        super().__init__(daemon=True)
        self.label = label
        self.item_id = item_id
        self.action = action
        self.post = post
        self.cancel = threading.Event()

    def run(self) -> None:
        try:
            done = self.action(self.cancel)
        except Exception as exc:  # keep the app alive; the line says what failed
            done = Done("%s failed: %s" % (self.label, exc))
        self.post(("action_done", (self, done)))

    def stop(self, wait=30) -> None:
        self.cancel.set()
        self.join(timeout=wait)
