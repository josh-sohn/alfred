"""Telling the person something new is on the list. Counts by default, never message text unless
they turn titles on: notifications can appear on screen during a screen share."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

from alfred.render import SOURCE_LABEL, clean


def summary_text(new_items, show_titles=False) -> str:
    counts = {}
    for item in new_items:
        label = SOURCE_LABEL.get(item.get("source"), item.get("source", "other"))
        counts[label] = counts.get(label, 0) + 1
    parts = ["%d %s" % (n, label) for label, n in sorted(counts.items())]
    text = "%d new: %s" % (len(new_items), ", ".join(parts))
    if show_titles:
        titles = "; ".join(clean(item.get("title"), 60) for item in new_items[:3])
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
