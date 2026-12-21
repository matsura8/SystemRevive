"""`revive` command line."""
from __future__ import annotations

import argparse
import json
import sys
from typing import List, Optional

from revive import __version__


def _cmd_status(args: argparse.Namespace) -> int:
    from revive.console import render
    from revive.sysinfo import collect

    status = collect(args.root)
    if args.json:
        print(json.dumps(status.to_dict(), indent=2))
    elif args.marker:
        print(status.marker())
    else:
        print(render(status))
    return 0


def _cmd_init(args: argparse.Namespace) -> int:
    from revive.console import run

    return run()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="revive", description="SystemRevive recovery tool")
    p.add_argument("--version", action="version", version=f"SystemRevive {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("status", help="show what SystemRevive detected about this machine")
    s.add_argument("--json", action="store_true", help="machine-readable output")
    s.add_argument("--marker", action="store_true", help="one-line serial marker")
    s.add_argument("--root", default="/", help=argparse.SUPPRESS)
    s.set_defaults(func=_cmd_status)

    i = sub.add_parser("init", help="boot console (started by revive.service)")
    i.set_defaults(func=_cmd_init)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
