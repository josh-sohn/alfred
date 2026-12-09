"""Telling the person something new is on the list. Counts by default, never message text unless
they turn titles on: notifications can appear on screen during a screen share."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

from alfred.render import SOURCE_LABEL, age, clean


def _counts(items) -> str:
    counts = {}
    for item in items:
        label = SOURCE_LABEL.get(item.get("source"), item.get("source", "other"))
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


def _applescript_string(text) -> str:
    return '"%s"' % text.replace("\\", "\\\\").replace('"', '\\"')


def command_for(title, body, env=None, platform=None, which=shutil.which):
    env = os.environ if env is None else env
    platform = platform or sys.platform
    title, body = clean(title, 80), clean(body, 200)
    if env.get("HERDR_PANE_ID") and which("herdr"):
        return ["herdr", "notification", "show", title, "--body", body, "--sound", "request"]
    if platform == "darwin" and which("osascript"):
        return ["osascript", "-e", "display notification %s with title %s"
                % (_applescript_string(body), _applescript_string(title))]
    if which("notify-send"):
        return ["notify-send", title, body]
    return None


def notify(title, body, run=subprocess.run) -> None:
    command = command_for(title, body)
    if command is None:
        sys.stdout.write("\a")
        sys.stdout.flush()
        return
    try:
        run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        sys.stdout.write("\a")
        sys.stdout.flush()
