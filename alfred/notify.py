"""Telling the person something new is on the list. Counts by default, never message text unless
they turn titles on: notifications can appear on screen during a screen share."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

from alfred import herdr, merge, sources
from alfred.render import age, clean, source_label
from alfred.state import now_utc


def _counts(items) -> str:
    counts = {}
    for item in items:
        label = source_label(item.get("source"))
        counts[label] = counts.get(label, 0) + 1
    return ", ".join("%d %s" % (n, label) for label, n in sorted(counts.items()))


def summary_text(new_items, show_titles=False, reminded=(), waiting=None, now=None) -> str:
    """What one check tells the person: what is new, what it reminds them of, and what still
    needs them. A reminder says only what Alfred knows: for mail, that no reply from them has
    shown up in the thread, since a check never reads Alfred's own drafts."""
    parts = []
    if new_items:
        parts.append("%d new: %s" % (len(new_items), _counts(new_items)))
    by_wait = {}
    for item in reminded:
        by_wait.setdefault((item.get("asked") or {}).get("waiting_on"), []).append(item)
    if by_wait.get("choice"):
        parts.append("Waiting for your choice: %s" % _counts(by_wait.pop("choice")))
    if by_wait.get("your_reply"):
        parts.append("You said you'd send it, no reply seen yet: %s" % _counts(by_wait.pop("your_reply")))
    rest = [item for items in by_wait.values() for item in items]
    if rest:
        parts.append("No reply from you seen yet: %s" % _counts(rest))
    if waiting is not None:
        count, oldest = waiting
        if count:
            since = age(oldest, now) if oldest and now is not None else ""
            parts.append("%d need%s you%s" % (count, "s" if count == 1 else "",
                                                ", oldest %s" % since if since else ""))
        else:
            parts.append("Nothing needs you")
    text = ". ".join(parts)
    if show_titles:
        titles = "; ".join(clean(item.get("title"), 60) for item in (list(new_items) + list(reminded))[:3])
        if titles:
            text += ". " + titles
    return text


def check_done(report, cfg, notifier=None) -> str:
    """The line a finished check or session turn leaves on screen, which always says what still
    needs the person, then each warning on an item an action of the person's just took off the
    list, which they would otherwise not see. A notification goes out only when something is new
    or due a reminder."""
    new = report.summary.new if report.summary else []
    now = now_utc()
    tell_new(report, cfg, notifier, now)
    head = "%d new" % len(new) if new else "nothing new"
    if report.reminded:
        head += ", %d reminder%s" % (len(report.reminded), "" if len(report.reminded) == 1 else "s")
    tail = summary_text([], False, report.reminded, report.waiting, now)
    warned = ['"%s": %s' % (item.get("title") or item.get("id"), warning)
              for item, _ in report.actions if item.get("status") in merge.CLOSED
              for warning in (item.get("research") or {}).get("warnings") or []]
    return " ".join(["Check done: %s. %s." % (head, tail) if tail else "Check done: %s." % head]
                    + warned)


def refresh_done(report, cfg, notifier=None) -> str:
    """The line a finished refresh leaves on screen: what it changed on the list, and each source
    it could not read. It notifies as a check does."""
    tell_new(report, cfg, notifier, now_utc())
    summary = report.summary
    line = "Refreshed: %d new, %d closed, %d updated." % (
        len(summary.new) + len(summary.reopened), len(summary.closed), len(summary.updated))
    unread = [sources.title(entry.get("name")) for entry in report.sources if not entry.get("ok")]
    return line + (" Could not read %s." % ", ".join(unread) if unread else "")


def tell_new(report, cfg, notifier, now) -> None:
    """Notify the person when a check found something new or due a reminder."""
    new = report.summary.new if report.summary else []
    if notifier is not None and (new or report.reminded):
        notifier("Alfred", summary_text(new, cfg.notify_titles, report.reminded, report.waiting, now))


def _applescript_string(text) -> str:
    return '"%s"' % text.replace("\\", "\\\\").replace('"', '\\"')


def command_for(title, body, env=None, platform=None, which=shutil.which):
    env = os.environ if env is None else env
    platform = platform or sys.platform
    title, body = clean(title, 80), clean(body, 200)
    toast = herdr.notification_command(title, body, env)
    if toast:
        return toast
    if platform == "darwin" and which("osascript"):
        return ["osascript", "-e", "display notification %s with title %s"
                % (_applescript_string(body), _applescript_string(title))]
    if which("notify-send"):
        return ["notify-send", title, body]
    return None


def notify(title, body, run=subprocess.run) -> None:
    command = command_for(title, body)
    if command is not None:
        try:
            run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, check=False)
            return
        except (OSError, subprocess.SubprocessError):
            pass
    # With no notifier, the terminal's bell. On stderr: in a hook, stdout is the JSON the agent
    # CLI reads.
    sys.stderr.write("\a")
    sys.stderr.flush()
