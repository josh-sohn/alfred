"""The `alfred` command."""

from __future__ import annotations

import argparse
import json
import shutil
import signal
import sys

from alfred import __version__
from alfred import config as config_mod
from alfred.paths import Paths, UnsafeLocation
from alfred.state import Busy, Hangup

EX_TEMPFAIL = 75


def _load(paths):
    return config_mod.load(paths.config_file)


def _need_init(paths) -> bool:
    if paths.config_file.exists():
        return False
    print("Alfred is not set up yet: run `alfred init`.", file=sys.stderr)
    return True


def cmd_init(args, paths):
    from alfred.initcmd import run_init

    return run_init(paths)


def cmd_doctor(args, paths):
    from alfred import harness as harness_mod
    from alfred import setup
    from alfred.check import resolve_lookups, resolve_watched
    from alfred.doctor import run_doctor

    cfg = _load(paths)

    def source_checks(tools, report):
        adapter = harness_mod.get(cfg.harness)
        resolved, problems = resolve_watched(cfg, tools, adapter)
        lookups, lookup_problems = resolve_lookups(cfg, tools, adapter)
        problems.update(lookup_problems)
        for name in sorted(resolved):
            found = resolved[name]
            report.line(True, name, "watched: %d read, %d draft, %d send tool(s) found" % (
                len(found.tools("read")), len(found.tools("draft")), len(found.tools("send"))))
        for name in sorted(lookups):
            command = cfg.sources[name].command
            if command:
                found = shutil.which(command[0])
                report.line(bool(found), name, "looked up in, through a command: %s" % (
                    ", ".join(cfg.sources[name].subcommands) if found else
                    "%s was not found" % command[0]))
            else:
                report.line(True, name, "looked up in: %d lookup tool(s) found"
                            % len(lookups[name].tools("lookup")))
        for name, issues in sorted(problems.items()):
            report.line(False, name, "; ".join(issues))
        for missing in setup.status(paths, cfg)["missing"]:
            report.todo("setup", "%s: `alfred start` walks you through it" % missing)

    return run_doctor(paths, cfg, probe=args.probe, source_checks=source_checks)


def cmd_where(args, paths):
    print("config  %s" % paths.config_dir)
    print("state   %s" % paths.state_dir)
    return 0


def cmd_check(args, paths):
    from alfred.check import run_check
    from alfred.render import render_dry_run
    from alfred.state import now_utc

    if _need_init(paths):
        return 1
    try:
        report = run_check(paths, _load(paths), dry_run=args.dry_run)
    except Busy as exc:
        print("A check is already running (%s)." % exc, file=sys.stderr)
        return EX_TEMPFAIL
    for source in report.sources:
        if not source.get("ok"):
            print("%s: %s" % (source.get("name"), source.get("note") or "not ok"))
    if not report.ok:
        print("Check failed: %s" % report.error, file=sys.stderr)
        return 1
    if args.dry_run:
        print(render_dry_run(report.dry_items, report.dry_closes))
        print("Dry run: nothing was saved.")
        return 0
    from alfred import notify

    summary = report.summary
    print("Check done: %d new, %d updated, %d reopened, %d closed." % (
        len(summary.new), len(summary.updated), len(summary.reopened), len(summary.closed)))
    print(notify.summary_text([], False, report.reminded, report.waiting, now_utc()) + ".")
    return 0


def cmd_start(args, paths):
    if args.chat:
        from alfred.session import start

        return start(paths)
    from alfred.app.main import run

    return run(paths, popup=args.popup)


def _folded(name):
    """`alfred watch` and `alfred review`: the app does both now."""
    def run(args, paths):
        from alfred.app.main import run as run_app

        print("`alfred %s` is part of Alfred's app now; opening it (next time: alfred start)." % name)
        return run_app(paths)
    return run


def cmd_status(args, paths):
    """One line for a status bar, such as herdr's tab bar: how many things are open."""
    from alfred import merge
    from alfred.state import Store

    count = len(merge.checklist(Store(paths).load_items()))
    print("◉ %d fire%s" % (count, "" if count == 1 else "s") if count else "◉ quiet")
    return 0


def cmd_setup(args, paths):
    from alfred.setup import run

    return run(paths, args)


def cmd_hook(args, paths):
    """One of the session's hooks, run by the agent CLI with the event as JSON on stdin. Exit 2
    has a meaning to the CLI, so a failure here exits 1."""
    from alfred import notify, session

    try:
        event = json.load(sys.stdin)
        cfg = _load(paths)
        handler = session.HOOKS[args.event]
        if args.event in ("stop", "end"):
            code, message = handler(paths, cfg, event, notify.notify)
        else:
            code, message = handler(paths, cfg, event)
    except Exception as exc:  # the hook must not fail as exit 2, which the CLI acts on
        print("alfred hook %s failed: %s" % (args.event, exc), file=sys.stderr)
        return 1
    if code == 2:
        print(message, file=sys.stderr)
    elif message:
        print(json.dumps({"systemMessage": message}))
    return code


def cmd_send(args, paths):
    from alfred.send import send_approved

    if _need_init(paths):
        return 1
    result = send_approved(paths, _load(paths), args.item, args.text)
    print(result.message + ("  %s" % result.permalink if result.permalink else ""))
    return 0 if result.outcome == "sent" else 1


def cmd_list(args, paths):
    from alfred import merge
    from alfred.render import render_list
    from alfred.state import Store, now_utc

    store = Store(paths)
    doc = store.load_items()
    if args.json:
        if not args.all:
            doc = dict(doc, items=merge.visible(doc))
        json.dump(doc, sys.stdout, indent=2, sort_keys=True, ensure_ascii=False)
        sys.stdout.write("\n")
        return 0
    print(render_list(doc, store.load_status(), now_utc()))
    return 0


def _set(paths, ref, status):
    from alfred import merge
    from alfred.state import Store, iso, now_utc

    store = Store(paths)
    try:
        item = store.update_items(lambda doc: merge.set_status(doc, ref, status, iso(now_utc())))
    except KeyError:
        print("No item %s." % ref, file=sys.stderr)
        return None
    store.event(status, item=item["id"])
    return item


def cmd_done(args, paths):
    return 0 if _set(paths, args.item, "done") else 1


def cmd_dismiss(args, paths):
    return 0 if _set(paths, args.item, "dismissed") else 1


def cmd_redraft(args, paths):
    from alfred.redraft import redraft

    if _need_init(paths):
        return 1
    result = redraft(paths, _load(paths), args.item, args.note or "", new=args.new)
    print(result.message)
    if result.text:
        print("\n%s" % result.text)
    if result.offer_new:
        print("To write a new draft beside it: alfred redraft %s --new" % args.item)
    return 0 if result.ok else 1


def cmd_open(args, paths):
    from alfred import desktop, merge
    from alfred.state import Store

    item = merge.find(Store(paths).load_items(), args.item)
    if item is None:
        print("No item %s." % args.item, file=sys.stderr)
        return 1
    if not desktop.open_link(item.get("link", "")):
        print(item.get("link") or "This item has no link.")
    return 0


def cmd_prefs(args, paths):
    from alfred import desktop

    if _need_init(paths):
        return 1
    desktop.edit_file(paths.preferences_file)
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="alfred",
        description="Reads your messages through your agent's connections and tells you what needs you.")
    parser.add_argument("--version", action="version", version="alfred %s" % __version__)
    sub = parser.add_subparsers(dest="command", metavar="command")

    def add(name, func, text):
        p = sub.add_parser(name, help=text, description=text)
        p.set_defaults(func=func)
        return p

    add("init", cmd_init, "create private config, preferences and state folders")
    p = add("doctor", cmd_doctor, "check the harness, connections and private folders")
    p.add_argument("--probe", action="store_true",
                   help="also run content-free probes that the harness enforces tool rules")
    add("where", cmd_where, "print the config and state folders")
    p = add("check", cmd_check, "run one check now")
    p.add_argument("--dry-run", action="store_true",
                   help="show what the check would list; save nothing")
    p = add("start", cmd_start, "open Alfred: your checklist, each item and its draft, and Alfred to talk to")
    how = p.add_mutually_exclusive_group()
    how.add_argument("--chat", action="store_true",
                     help="run Alfred in your agent CLI's own screen instead of Alfred's app")
    how.add_argument("--popup", action="store_true",
                     help="the list and its actions only, for a popup over another pane")
    from alfred.setup import add_parser as add_setup

    add_setup(sub, cmd_setup)
    p = add("hook", cmd_hook, "used by the session's agent CLI, not by hand")
    p.add_argument("event", choices=["stop", "record", "end", "wake"])
    add("watch", _folded("watch"), "opens Alfred's app (alfred start)")
    add("review", _folded("review"), "opens Alfred's app (alfred start)")
    add("status", cmd_status, "print how many things are open, in one line for a status bar")
    p = add("send", cmd_send, "send one chat reply exactly as stored, after your yes in the chat (--chat)")
    p.add_argument("item", help="item id from the list")
    p.add_argument("--text", required=True, help="the reply, which must equal the stored draft")
    p = add("list", cmd_list, "print the list")
    p.add_argument("--json", action="store_true", help="print alfred.items.v1 JSON")
    p.add_argument("--all", action="store_true", help="with --json, include closed items")
    for name, func, text in (("done", cmd_done, "mark an item done"),
                             ("dismiss", cmd_dismiss, "dismiss an item"),
                             ("open", cmd_open, "open an item's conversation")):
        add(name, func, text).add_argument("item", help="item id from the list")
    p = add("redraft", cmd_redraft, "write a fresh draft of an item's reply; sends nothing")
    p.add_argument("item", help="item id from the list")
    p.add_argument("--note", metavar="TEXT", help="what to change, in your own words (kept private)")
    p.add_argument("--new", action="store_true",
                   help="for mail, write a new draft beside the one in your mailbox without reading it")
    add("prefs", cmd_prefs, "edit your preferences")
    return parser


def _interrupt(signum, frame):
    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, signal.SIG_IGN)
    raise Hangup


def stop_on_hangup() -> None:
    """Closing the pane or terminal (SIGHUP) or a plain kill (SIGTERM) stops Alfred the way Ctrl-C
    does, so a running session is killed and a send is settled, never left running unsupervised.
    Once stopping, further hangups and kills are ignored so the stop always finishes."""
    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, _interrupt)


def main(argv=None) -> int:
    stop_on_hangup()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    paths = Paths.from_env()
    usage_error = 1 if args.command == "hook" else 2  # to the agent CLI, a hook's 2 means "act"
    try:
        paths.assert_safe()
        return args.func(args, paths)
    except config_mod.ConfigError as exc:
        print("config error: %s" % exc, file=sys.stderr)
        return usage_error
    except UnsafeLocation as exc:
        print(exc, file=sys.stderr)
        return usage_error
    except KeyboardInterrupt:
        return 130
