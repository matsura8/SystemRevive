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


def _cmd_scan(args: argparse.Namespace) -> int:
    import os

    from revive import report
    from revive.scan import Scan

    if os.geteuid() != 0:
        print("revive scan needs root (it opens disks read-only).", file=sys.stderr)
        return 2
    say = (lambda t: None) if args.quiet else (lambda t: print(f"{t} ...", file=sys.stderr, flush=True))
    data = Scan(images=args.image, firmware=args.firmware, progress=say).run().to_dict()
    if args.save:
        for path in report.save(data, args.save):
            print(f"Saved {path}", file=sys.stderr)
    print(json.dumps(data, indent=1, default=str) if args.json else report.text(data))
    return 0


def _cmd_hwtest(args: argparse.Namespace) -> int:
    from revive.checks.hardware import stress

    return stress(args.minutes)


def _cmd_explain(args: argparse.Namespace) -> int:
    from revive.causes import explain

    hits = explain(" ".join(args.text))
    if not hits:
        print("No known fault matches that text. Try the error code or the exact wording on the screen.")
        return 1
    for cause, shown in hits:
        print(f"{cause.title}\n    Matches: {shown}\n    {cause.why}\n    What to do: {cause.advice}\n")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="revive", description="SystemRevive recovery tool")
    p.add_argument("--version", action="version", version=f"SystemRevive {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("status", help="show what SystemRevive detected about this machine")
    s.add_argument("--json", action="store_true", help="machine-readable output")
    s.add_argument("--marker", action="store_true", help="one-line serial marker")
    s.add_argument("--root", default="/", help=argparse.SUPPRESS)
    s.set_defaults(func=_cmd_status)

    c = sub.add_parser("scan", help="diagnose this PC without changing anything")
    c.add_argument("--image", action="append", metavar="FILE", help="examine a disk image instead of this PC's disks")
    c.add_argument("--firmware", choices=("bios", "uefi"), help="how the PC starts (for --image)")
    c.add_argument("--save", metavar="DIR", help="also write report.html and report.json there")
    c.add_argument("--json", action="store_true", help="machine-readable output")
    c.add_argument("--quiet", action="store_true", help="don't show progress")
    c.set_defaults(func=_cmd_scan)

    h = sub.add_parser("hwtest", help="test memory and processor under load (disks aren't used)")
    h.add_argument("--minutes", type=int, default=10)
    h.set_defaults(func=_cmd_hwtest)

    x = sub.add_parser("explain", help="explain an error message or code from the screen")
    x.add_argument("text", nargs="+")
    x.set_defaults(func=_cmd_explain)

    i = sub.add_parser("init", help="boot console (started by revive.service)")
    i.set_defaults(func=_cmd_init)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
