"""Clipboard, opening links, and editing text in $EDITOR."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path


def copy_to_clipboard(text, run=subprocess.run, which=shutil.which, platform=None) -> bool:
    platform = platform or sys.platform
    if platform == "darwin" and which("pbcopy"):
        command = ["pbcopy"]
    elif which("wl-copy"):
        command = ["wl-copy"]
    elif which("xclip"):
        command = ["xclip", "-selection", "clipboard"]
    else:
        return False
    try:
        run(command, input=text.encode("utf-8"), check=True, timeout=10)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def open_link(url, run=subprocess.run, which=shutil.which, platform=None) -> bool:
    if not url or not url.startswith(("https://", "http://")):
        return False
    platform = platform or sys.platform
    opener = "open" if platform == "darwin" else "xdg-open"
    if not which(opener):
        return False
    try:
        run([opener, url], check=False, timeout=10,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def editor_command():
    return shlex.split(os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi")


def edit_text(text, private_dir, run=subprocess.run) -> str:
    """Let the person edit text in their editor, using a private temporary file."""
    path = Path(private_dir) / (".edit-%d.txt" % os.getpid())
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    try:
        run(editor_command() + [str(path)], check=False)
        return path.read_text(encoding="utf-8").rstrip("\n")
    finally:
        path.unlink()


def edit_file(path, run=subprocess.run) -> None:
    run(editor_command() + [str(path)], check=False)
