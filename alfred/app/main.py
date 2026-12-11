"""Starting and stopping the app: one app at a time, the session behind it, the watcher, herdr.

`alfred start` runs the full app. A popup (`alfred start --popup`, for herdr's popup key) shows
the same list and its actions without a session or a watcher of its own, so it can open over
any pane while the app runs in another: talking to Alfred stays in that one.
"""

from __future__ import annotations

import sys

from alfred import config as config_mod
from alfred import harness as harness_mod
from alfred import herdr, session, setup
from alfred.app import terminal, theme
from alfred.app.app import App
from alfred.app.conversation import STOP_WAIT_SECONDS, Conversation
from alfred.app.watching import WatchThread
from alfred.state import Busy, DirLock

BUSY_STOP_SECONDS = 10  # a turn still running when the person quits is not waited for


def say(text) -> None:
    try:
        print(text, flush=True)
    except OSError:
        pass  # the terminal is gone


def run(paths, popup=False) -> int:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        say("Alfred's app needs a terminal. `alfred start --chat` runs Alfred in your agent CLI "
            "instead, and `alfred list` prints the list.")
        return 1
    paths.ensure()
    reporter = herdr.Herdr()
    base_bg = None if reporter.active else theme.CHARCOAL
    if popup:
        app = App(paths, config_mod.load(paths.config_file), reporter=herdr.Herdr(env={}), popup=True)
        try:
            terminal.run(app, base_bg)
        except KeyboardInterrupt:
            pass
        finally:
            app.shutdown()
        return 0
    try:
        lock = DirLock(paths.app_lock, stale_after=10 ** 9).acquire()
    except Busy:
        say("Alfred is already open in another pane. Use it there, or quit it (q) first.")
        return 1
    with lock:
        return _run_full(paths, reporter, base_bg)


def _run_full(paths, reporter, base_bg) -> int:
    say("Alfred is getting ready: checking your connections...")
    notes = []
    try:
        plan = session.plan_start(paths, session.APP, out=notes.append)
    except session.Unready as exc:
        say(str(exc))
        return 1
    cfg = config_mod.load(paths.config_file)
    adapter = harness_mod.get(cfg.harness)
    app = App(paths, cfg, reporter=reporter)
    conversation = Conversation(plan, adapter, app.events.put, paths.session_dir / "app-stderr.txt")
    app.conversation = conversation
    app.watching = True
    for note in notes:
        app.add("note", note)
    if not setup.status(paths, cfg)["complete"]:
        app.open_talk()  # first use: Alfred walks the person through the setup there
    watching = WatchThread(paths, cfg, app.events.put)
    conversation.start()
    watching.start()
    try:
        terminal.run(app, base_bg)
    except KeyboardInterrupt:
        pass  # Ctrl-C, or the pane closed (SIGHUP) or a kill (SIGTERM): stop as on q
    finally:
        say("Closing Alfred...")
        app.shutdown()
        watching.stop()
        conversation.close(BUSY_STOP_SECONDS if conversation.busy else STOP_WAIT_SECONDS)
        watching.join(timeout=30)
        reporter.release()
    return 0
