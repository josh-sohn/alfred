"""The `alfred` command."""

from __future__ import annotations

import argparse
import sys

from alfred import __version__
from alfred import config as config_mod
from alfred.paths import Paths


def _load(paths):
    return config_mod.load(paths.config_file)


def cmd_init(args, paths):
    from alfred.initcmd import run_init

    return run_init(paths)


def cmd_doctor(args, paths):
    from alfred.doctor import run_doctor

    return run_doctor(paths, _load(paths), probe=args.probe)


def cmd_where(args, paths):
    print("config  %s" % paths.config_dir)
    print("state   %s" % paths.state_dir)
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="alfred",
        description="Reads your messages through your agent's connections and tells you what needs you.")
    parser.add_argument("--version", action="version", version="alfred %s" % __version__)
    sub = parser.add_subparsers(dest="command", metavar="command")

    p = sub.add_parser("init", help="create private config, preferences and state folders")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("doctor", help="check the harness, connections and private folders")
    p.add_argument("--probe", action="store_true",
                   help="also run content-free probes that the harness enforces tool rules")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("where", help="print the config and state folders")
    p.set_defaults(func=cmd_where)
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    paths = Paths.from_env()
    try:
        return args.func(args, paths)
    except config_mod.ConfigError as exc:
        print("config error: %s" % exc, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
