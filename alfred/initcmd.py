"""`alfred init`: create the private config, preferences, checklist wording and style folder
from templates."""

from __future__ import annotations

import os
import shutil

from alfred.paths import REPO_DIR, UnsafeLocation


def create_missing(paths, out=lambda line: None) -> None:
    """Make the private folders, and config.ini, preferences.md and checklist.md from the
    templates where they do not exist yet. A file that exists is kept as it is."""
    paths.ensure()
    templates = REPO_DIR / "templates"
    for name, target in (("config.ini", paths.config_file),
                         ("preferences.md", paths.preferences_file),
                         ("checklist.md", paths.checklist_file)):
        if target.exists():
            out("kept     %s" % target)
            continue
        shutil.copyfile(templates / name, target)
        os.chmod(target, 0o600)
        out("created  %s" % target)


def run_init(paths, out=print) -> int:
    try:
        create_missing(paths, out)
    except UnsafeLocation as exc:
        out("Refusing: %s" % exc)
        return 1
    out("ready    %s (put Markdown style guides here; every draft applies them last)" % paths.style_dir)
    out("ready    %s (private state)" % paths.state_dir)
    out("")
    out("Next: run `alfred start`; on first use Alfred walks you through the setup.")
    return 0
