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


def _assistant(model: str = ""):
    from revive.ai import Assistant
    from revive.sysinfo import ai_tier, mem_total_mib

    helper = Assistant(ai_tier(mem_total_mib()))
    if model:
        helper.model, helper.problem = model, ""
    return helper


def _ask_keys(args: argparse.Namespace) -> dict:
    """The keys of encrypted drives, asked for on the terminal or read from standard input, one line for each drive."""
    import getpass

    from revive.runner import Runner
    from revive.storage import Storage
    from revive.unlock import tidy

    keys, st = {}, Storage(Runner(), args.image, keys={})
    try:
        st.discover()
        for v in [v for v in st.volumes if v.crypt and not v.crypt.opened]:
            c = v.crypt
            what = f"{c.name} key for {v.describe()}" + (f", recovery key ID {c.key_ids[0]}" if c.key_ids else "")
            typed = getpass.getpass(f"{what}: ") if sys.stdin.isatty() else sys.stdin.readline().rstrip("\n")
            if not typed:
                continue
            key, wrong = tidy(c.kind, typed)
            wrong = wrong or st.try_key(v, key)
            if wrong:
                print(f"{v.name} stays locked: {wrong}", file=sys.stderr)
            else:
                keys[c.id] = key
    finally:
        st.close()
    return keys


def _scan(args: argparse.Namespace, say):
    from revive.scan import Scan
    malware = args.signatures if args.malware or args.signatures else None
    return Scan(images=args.image, firmware=args.firmware, progress=say, thorough=args.thorough, malware=malware,
                keys=_ask_keys(args) if args.unlock else {})


def _cmd_scan(args: argparse.Namespace) -> int:
    import os

    from revive import report

    if os.geteuid() != 0:
        print("revive scan needs root (it opens disks read-only).", file=sys.stderr)
        return 2
    say = (lambda t: None) if args.quiet else (lambda t: print(f"{t} ...", file=sys.stderr, flush=True))
    data = _scan(args, say).run().to_dict()
    if args.ai or args.said:
        from revive import ai
        case = ai.from_scan(data, args.said)
        helper = _assistant(args.model)
        try:
            data["ai"] = ai.to_dict(helper.judge(case), case)
        finally:
            helper.close()
        if helper.problem:
            data["notes"].append(helper.problem)
    if args.save:
        for path in report.save(data, args.save):
            print(f"Saved {path}", file=sys.stderr)
    print(json.dumps(data, indent=1, default=str) if args.json else report.text(data))
    return 0


def _root_only(what: str) -> bool:
    import os
    if os.geteuid() != 0:
        print(f"revive {what} needs root.", file=sys.stderr)
        return False
    return True


def _cmd_repair(args: argparse.Namespace) -> int:
    import contextlib
    import os

    from revive import repair, report, stick, undo
    from revive.scan import Scan

    if not _root_only("repair"):
        return 2
    def say(text: str) -> None:
        print(f"{text} ...", file=sys.stderr, flush=True)
    scan = Scan(images=args.image, firmware=args.firmware, progress=say, keys=_ask_keys(args) if args.unlock else None).run()
    with contextlib.ExitStack() as stack:
        media = args.windows or ""
        if not media and not args.image:                 # there may be a Windows ISO on the stick
            with contextlib.suppress(stick.NoStick, OSError):
                media = stack.enter_context(stick.opened(open("/proc/cmdline").read()))
        trial = repair.try_repairs(scan, max_risk=2 if args.yes and not args.allow_risky else 3, warnings=not args.critical_only,
                                   progress=say, media=media)
    try:
        after = trial.after or scan
        if args.trial or not trial.steps:
            print(report.text({**scan.to_dict(), "repairs": trial.to_dict()}))
            return 0 if trial.steps else 1
        print("\n".join(["", "These repairs worked on a trial copy. Nothing has been written yet.", ""] + repair.describe(trial) + [""]))
        if not args.yes:
            word = "YES" if trial.risk == 3 else "y"
            if input(f"Write them to the disk? Type {word} to agree: ").strip() not in ((word,) if word == "YES" else ("y", "Y", "yes")):
                print("Nothing was written.")
                return 1
        with contextlib.ExitStack() as stack:
            if args.backup:
                base = args.backup
            elif args.image:
                base = os.path.join(os.path.dirname(os.path.abspath(args.image[0])), "revive-undo")
            else:
                base = os.path.join(stack.enter_context(stick.opened(open("/proc/cmdline").read())), "undo")
            say("Saving the old contents and writing the repairs")
            session = repair.commit(trial, base)
        data = {**after.to_dict(), "repairs": trial.to_dict()}
        print(report.text(data))
        print(f"Backup: {session.folder}")
        return 0
    except (stick.NoStick, undo.CannotWrite) as exc:
        print(f"The repairs weren't written: {exc}." + (
            " Name a folder on another drive with --backup." if isinstance(exc, stick.NoStick) else ""), file=sys.stderr)
        return 2
    finally:
        trial.close()


def _cmd_undo(args: argparse.Namespace) -> int:
    import contextlib
    import os

    from revive import stick, undo

    if not _root_only("undo"):
        return 2
    try:
        with contextlib.ExitStack() as stack:
            base = args.backup or os.path.join(stack.enter_context(stick.opened(open("/proc/cmdline").read())), "undo")
            found = undo.sessions(base)
            if args.list or not found:
                for s in found:
                    print(f"{os.path.basename(s.folder)}  {s.info['state']:8}  " + "; ".join(x["title"] for x in s.info["steps"]))
                print("" if found else "No repairs are recorded.")
                return 0
            s = next((s for s in found if os.path.basename(s.folder) == args.session), None) if args.session else \
                next((s for s in found if s.info["state"] in ("done", "writing", "undoing")), None)
            if not s:
                print("There is no repair to take back.")
                return 1
            s.undo(undo.disk_list(args.image))
            print("The repair was taken back. The disk is exactly as it was before.")
            return 0
    except (stick.NoStick, undo.CannotWrite) as exc:
        print(f"Not undone: {exc}.", file=sys.stderr)
        return 2


def _cmd_hwtest(args: argparse.Namespace) -> int:
    from revive.checks.hardware import stress

    return stress(args.minutes)


def _cmd_explain(args: argparse.Namespace) -> int:
    from revive import kb
    from revive.causes import CAUSES, explain

    text = " ".join(args.text)
    if args.ai:
        from revive import ai
        case, helper = ai.make_case(text, [], []), _assistant(args.model)
        try:
            answer = helper.judge(case)
        finally:
            helper.close()
        if answer.by == "ai":
            print("The AI's guess (it can be wrong):\n")
            for h in answer.hypotheses:
                c = CAUSES[h["cause_id"]]
                print(f"{c.title}\n    {h['explanation']}\n    What to do: {c.advice}\n")
            if not answer.hypotheses:
                print("This doesn't point to a known fault.")
            if answer.question:
                print(f"It would help to know: {answer.question}")
            return 0 if answer.hypotheses else 1
        print(f"The AI wasn't used: {answer.why_rules}\n", file=sys.stderr)
    hits = explain(text)
    articles = [a for a in kb.search(text, 3) if a.score >= 0.6 and a.title not in {c.title for c, _ in hits}]
    if not hits and not articles:
        print("No known fault matches that text. Try the error code or the exact wording on the screen.")
        return 1
    for a in articles[:2]:
        print(f"{a.title}\n    {a.body}\n")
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
    c.add_argument("--ai", action="store_true", help="also ask the AI on this stick what the evidence points to")
    c.add_argument("--said", default="", metavar="TEXT", help="what you saw or did, for the AI")
    c.add_argument("--model", default="", metavar="FILE", help="use this .gguf model instead (at your own risk)")
    c.add_argument("--thorough", action="store_true", help="check every Windows program file, however long it takes")
    c.add_argument("--unlock", action="store_true", help="ask for the keys of encrypted drives; they're opened for reading only")
    c.add_argument("--malware", action="store_true", help="also look for known malware (needs signatures on the stick; only reports)")
    c.add_argument("--signatures", default="", metavar="DIR", help="folder with ClamAV signatures, for --malware")
    c.add_argument("--quiet", action="store_true", help="don't show progress")
    c.set_defaults(func=_cmd_scan)

    r = sub.add_parser("repair", help="repair what the diagnosis finds; tried on a copy first, and can be undone")
    r.add_argument("--image", action="append", metavar="FILE", help="repair a disk image instead of this PC's disks")
    r.add_argument("--firmware", choices=("bios", "uefi"), help="how the PC starts (for --image)")
    r.add_argument("--unlock", action="store_true", help="ask for the keys of encrypted drives and repair inside them too")
    r.add_argument("--trial", action="store_true", help="only try the repairs on a copy and show the result")
    r.add_argument("--yes", action="store_true", help="write without asking (never the risky ones)")
    r.add_argument("--allow-risky", action="store_true", help="with --yes: also those that need an explicit OK")
    r.add_argument("--critical-only", action="store_true", help="leave problems alone that don't stop the PC from starting")
    r.add_argument("--windows", metavar="PATH", help="take missing Windows files from this ISO or folder (default: an ISO on the stick)")
    r.add_argument("--backup", metavar="DIR", help="where to save the old contents (default: the SystemRevive stick)")
    r.set_defaults(func=_cmd_repair)

    u = sub.add_parser("undo", help="take the last repair back")
    u.add_argument("session", nargs="?", help="name from --list (default: the latest)")
    u.add_argument("--list", action="store_true", help="show recorded repairs")
    u.add_argument("--backup", metavar="DIR", help="folder with the backups (default: on the stick)")
    u.add_argument("--image", action="append", metavar="FILE", help="the repaired disk image")
    u.set_defaults(func=_cmd_undo)

    h = sub.add_parser("hwtest", help="test memory and processor under load (disks aren't used)")
    h.add_argument("--minutes", type=int, default=10)
    h.set_defaults(func=_cmd_hwtest)

    x = sub.add_parser("explain", help="explain an error message or code from the screen")
    x.add_argument("text", nargs="+")
    x.add_argument("--ai", action="store_true", help="ask the AI on this stick")
    x.add_argument("--model", default="", metavar="FILE", help=argparse.SUPPRESS)
    x.set_defaults(func=_cmd_explain)

    i = sub.add_parser("init", help="boot console (started by revive.service)")
    i.set_defaults(func=_cmd_init)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
