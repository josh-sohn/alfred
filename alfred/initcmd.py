"""`alfred init`: create the private config, preferences and style folder from templates."""

from __future__ import annotations

import os
import shutil

from alfred.paths import REPO_DIR, UnsafeLocation


def run_init(paths, out=print) -> int:
    try:
        paths.ensure()
    except UnsafeLocation as exc:
        out("Refusing: %s" % exc)
        return 1
    templates = REPO_DIR / "templates"
    for name, target in (("config.ini", paths.config_file),
                         ("preferences.md", paths.preferences_file)):
        if target.exists():
            out("kept     %s" % target)
            continue
        shutil.copyfile(templates / name, target)
        os.chmod(target, 0o600)
        out("created  %s" % target)
    out("ready    %s (put Markdown style guides here; every draft applies them last)" % paths.style_dir)
    out("ready    %s (private state)" % paths.state_dir)
    out("")
    out("Next: fill in %s, then run `alfred doctor`." % paths.preferences_file)
    return 0
