"""The tty1 console started at boot: status, diagnosis, results, shell."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from typing import Dict, Optional, Sequence, TextIO

from revive.report import repaired
from revive.sysinfo import Status, collect

RUN_DIR = "/run/revive"

MODE_TEXT = {
    "auto": "Automatic repair",
    "assist": "Guided (asks before every change)",
    "diagnose": "Diagnose only (no changes to disks)",
    "shell": "Shell only",
}


def _onoff(v: Optional[bool]) -> str:
    return "not applicable" if v is None else ("ON" if v else "off")


def render(status: Status) -> str:
    cpu = status.cpu
    ram = f"{status.mem_mib} MiB" if status.mem_mib is not None else "unknown"
    fw = status.firmware.upper()
    if status.uefi_bitness:
        fw += f" ({status.uefi_bitness}-bit)"
    machine = " ".join(
        v for v in (status.dmi.get("sys_vendor"), status.dmi.get("product_name")) if v
    ) or "unknown"
    lines = [
        "",
        f"  SystemRevive {status.version} ({status.edition} edition)",
        "  " + "=" * 60,
        f"  Mode           : {MODE_TEXT.get(status.mode, status.mode)}",
        f"  Machine        : {machine}",
        f"  Firmware       : {fw}",
        f"  Secure Boot    : {_onoff(status.secure_boot)}",
        f"  Memory         : {ram}  (AI tier: {status.ai_tier})",
        f"  CPU            : {cpu.get('model') or 'unknown'}"
        f"  [{cpu.get('threads', '?')} threads, {cpu.get('isa', '?')}]",
        "",
        *(["  Nothing will be written to this PC's disks."] if status.mode == "diagnose" else
          ["  Repairs are tried on a copy first. The old contents are saved on this",
           "  stick before anything is written to a disk, and can be put back."]),
        "",
        "  Commands: revive scan, revive repair, revive undo, poweroff, reboot",
        "",
    ]
    return "\n".join(lines)


def write_status_file(status: Status, run_dir: str = RUN_DIR) -> None:
    try:
        os.makedirs(run_dir, exist_ok=True)
        with open(os.path.join(run_dir, "status.json"), "w", encoding="utf-8") as f:
            json.dump(status.to_dict(), f, indent=2)
    except OSError as exc:
        print(f"warning: could not write status file: {exc}", file=sys.stderr)


def mirror_to_serial(status: Status, dev_root: str = "/dev", lines: Sequence[str] = ()) -> None:
    """Write status lines to serial consoles named on the cmdline.

    Only consoles the boot entry asked for are used, so machines without a
    serial port aren't affected.
    """
    for dev in status.serial_consoles:
        path = os.path.join(dev_root, dev)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_NOCTTY | os.O_NONBLOCK)
        except OSError:
            continue
        try:
            os.write(fd, ("\r\n" + "\r\n".join(lines or [status.marker()]) + "\r\n").encode())
        except OSError:
            pass
        finally:
            os.close(fd)


def _progress(out: TextIO):
    return lambda text: print(f"  {text} ...", file=out, flush=True)


def _cmdline() -> str:
    with open("/proc/cmdline", encoding="utf-8") as f:
        return f.read()


def diagnose(status: Status, out: TextIO, repairs: Optional[Dict] = None):
    """Examine the PC and save the report: (scan, report data)."""
    from revive.scan import Scan

    scan = Scan(progress=_progress(out)).run()
    data = scan.to_dict()
    if repairs:
        data["repairs"] = repairs
    save_report(status, data, out)
    return scan, data


def save_report(status: Status, data: Dict, out: TextIO) -> None:
    from revive import report
    try:
        report.save(data, RUN_DIR)
    except OSError as exc:
        data["notes"].append(f"The report couldn't be saved: {exc}")
    print("  Saving the report ...", file=out, flush=True)
    try:
        from revive import stick
        data["saved_to"] = "Report saved on this stick: " + stick.save(data, _cmdline())
    except (stick.NoStick, OSError, subprocess.SubprocessError) as exc:
        data["saved_to"] = f"Report only in memory ({RUN_DIR}/report.html): {exc}"
    try:                                    # so it's still shown after leaving the shell
        report.save(data, RUN_DIR)
    except OSError:
        pass
    mirror_to_serial(status, lines=["REVIVE-SAVE: " + data["saved_to"]] + report.serial_lines(data))


def _report_error(status: Status) -> None:
    import traceback
    text = traceback.format_exc()
    mirror_to_serial(status, lines=["REVIVE-ERROR: " + text.strip().splitlines()[-1][:300]])
    try:
        with open(os.path.join(RUN_DIR, "errors.txt"), "a", encoding="utf-8") as f:
            f.write(text + "\n")
    except OSError:
        pass


def consult(status: Status, out: TextIO, helper, data: Dict, said: str = "") -> Dict:
    """Ask the AI about what the checks couldn't settle. Never changes a disk."""
    from revive import ai

    case = ai.from_scan(data, said)
    if ai.needs_model(case):
        if helper.model:
            print("  Weighing the evidence. This can take a minute or two on an older PC ...", file=out, flush=True)
        data["ai"] = ai.to_dict(helper.judge(case), case)
        if not said and data["ai"]["by"] == "rules":
            data.pop("ai")                       # it would only repeat the findings
            if helper.problem:
                data["notes"].append(f"The AI wasn't used: {helper.problem}")
        save_report(status, data, out)
    return data


def _tell(status: Status, out: TextIO, helper, data: Dict) -> str:
    from revive import tui
    question = (data.get("ai") or {}).get("question")
    said = tui.tell("What did you see?", [
        *([f"Question: {question}", ""] if question else []),
        "Type the message or code on the screen, or say in your own words what happens and what you did just before it started.",
        "It stays on this stick; nothing is sent anywhere."])
    if said:
        out.write("\033[2J\033[H\n")
        before = (data.get("ai") or {}).get("said", "")
        consult(status, out, helper, data, f"{before} {said}".strip())
    return ""


AUTO_WAIT = 20         # seconds to stop an automatic repair before it's written


def repair(status: Status, out: TextIO, scan, data: Dict, auto: bool):
    """Try repairs, ask, write them: (scan, report data) afterwards."""
    from revive import repair as engine, stick, tui, undo

    def finish(note: str, applied: int = 0):
        mirror_to_serial(status, lines=[f"REVIVE-REPAIR: done applied={applied}" + (f" note={note}" if note else "")])
        return scan, data

    trial = engine.try_repairs(scan, max_risk=2 if auto else 3, warnings=not auto, progress=_progress(out))
    try:
        data["repairs"] = trial.to_dict()
        if not trial.steps:
            save_report(status, data, out)
            return finish("nothing could be repaired")
        lines = ["These repairs worked on a trial copy. Nothing has been written yet.", ""] + engine.describe(trial)
        for f in trial.failed:
            lines += ["", f"Not repaired: {f['title']} ({f['target']}). {f['why']}"]
        try:
            with stick.opened(_cmdline()):       # is there a place for the backup?
                pass
        except stick.NoStick as exc:
            data["repairs"]["problem"] = (f"Nothing was written, because the old contents can't be saved on this stick ({exc}). "
                                          "Name another drive's folder with: revive repair --backup FOLDER")
            save_report(status, data, out)
            return finish("no place for the backup")
        if not tui.ask("Automatic repair" if auto else "Repair", lines, word="YES" if trial.risk == 3 else "",
                       seconds=AUTO_WAIT if auto else 0):
            data["repairs"]["problem"] = "Stopped before anything was written." + (" Press F to go on." if auto else "")
            return finish("stopped by the user")
        print("\n  Saving the old contents and writing the repairs. Don't turn off the PC ...", file=out, flush=True)
        try:
            with stick.opened(_cmdline()) as base:
                engine.commit(trial, os.path.join(base, "undo"))
        except (stick.NoStick, undo.CannotWrite, OSError) as exc:
            data["repairs"] = {**trial.to_dict(), "problem": f"The repairs weren't written: {exc}"}
            save_report(status, data, out)
            return finish("writing failed")
        done = trial.to_dict()
        if done["undo"]:
            done["undo"] = "undo/" + os.path.basename(done["undo"]) + " on this stick"
    finally:
        trial.close()
    # What counts is what is on the disk now, not what the copy looked like.
    scan, data = diagnose(status, out, done)
    return finish("", len(done["steps"]))


def undo_last(status: Status, out: TextIO, interrupted: bool = False, auto: bool = False) -> str:
    """Take the latest repair back. Returns what happened, for the user."""
    from revive import stick, tui, undo
    try:
        with stick.opened(_cmdline()) as base:
            disks = undo.disk_list()
            for s in undo.sessions(os.path.join(base, "undo")):
                if s.info["state"] not in (("writing", "undoing") if interrupted else ("done", "writing", "undoing")):
                    continue
                try:
                    s.match(disks)
                except undo.CannotWrite:
                    continue                     # another PC's
                lines = ["A repair was interrupted while it was being written. The disk's old contents can be put back."
                         if s.interrupted else "This puts back the disk's contents from before this repair:", ""]
                lines += [f"- {x['title']} ({x['target']})" for x in s.info["steps"]]
                if not tui.ask("Undo", lines, seconds=AUTO_WAIT if auto else 0):
                    return "Nothing was undone."
                s.undo(disks)
                mirror_to_serial(status, lines=["REVIVE-UNDO: done"])
                return "The repair was taken back. The disk is as it was before."
    except (stick.NoStick, undo.CannotWrite, OSError) as exc:
        return "" if interrupted and isinstance(exc, stick.NoStick) else f"Not undone: {exc}."
    return "" if interrupted else "There is no repair of this PC to take back on this stick."


def run(out: TextIO = sys.stdout) -> int:
    status = collect()
    write_status_file(status)
    mirror_to_serial(status)
    marker = os.path.join(RUN_DIR, "console-started")
    first = not os.path.exists(marker)
    if status.mode != "shell":
        out.write(render(status))
        out.flush()
        # After leaving the shell, show the last results instead of scanning again.
        data, scan, fresh = None, None, False
        from revive.ai import Assistant
        helper = Assistant(status.ai_tier)
        repairs, auto, note = status.mode in ("auto", "assist"), status.mode == "auto" and first, ""
        while True:
            try:
                if data is None and not first:
                    with open(os.path.join(RUN_DIR, "report.json"), encoding="utf-8") as f:
                        data = json.load(f)
                if data is None:
                    if first and repairs:
                        note = undo_last(status, out, interrupted=True, auto=auto)
                    helper.start()
                    scan, data = diagnose(status, out)
                    fresh = True
                open(marker, "w").close()
                from revive import tui
                if auto and any(f["severity"] == "critical" for f in data["findings"]):
                    auto = False
                    helper.close()               # repairs need the memory for the trial copy
                    try:
                        scan, data = repair(status, out, scan, data, auto=True)
                    except Exception as exc:     # the results are still worth showing
                        _report_error(status)
                        note = f"The automatic repair stopped unexpectedly: {type(exc).__name__}: {exc}"
                auto = False
                if fresh and not repaired(data):
                    try:
                        consult(status, out, helper, data)
                    except Exception:            # the findings stand without it
                        _report_error(status)
                fresh = False
                choice = tui.show(data, note or data.get("saved_to", ""), repairs)
                note = ""
                out.write("\033[2J\033[H  Type 'exit' to go back to the results.\n\n")
                out.flush()
            except Exception as exc:       # never leave the user without a shell
                print(f"\n  The diagnosis stopped unexpectedly: {type(exc).__name__}: {exc}", file=sys.stderr)
                choice = "shell"
            if choice == "rescan":
                data, first = None, True
                continue
            if choice == "tell":
                try:
                    note = _tell(status, out, helper, data)
                except Exception as exc:
                    _report_error(status)
                    note = f"This stopped unexpectedly: {type(exc).__name__}: {exc}"
                continue
            if choice in ("repair", "undo"):
                out.write("\033[2J\033[H\n")
                helper.close()
                try:
                    if choice == "undo":
                        note = undo_last(status, out)
                        scan, data = diagnose(status, out)
                    else:
                        if scan is None:         # the results are from before the shell was opened
                            scan, data = diagnose(status, out)
                        scan, data = repair(status, out, scan, data, auto=False)
                except Exception as exc:
                    _report_error(status)
                    note = f"This stopped unexpectedly: {type(exc).__name__}: {exc}"
                continue
            helper.close()
            if choice in ("reboot", "poweroff"):
                subprocess.run(["systemctl", choice], check=False)
                signal.pause()
            break
    # Hand the terminal to a root login shell. revive.service restarts us
    # (and shows the results again) if the shell exits.
    os.environ.setdefault("HOME", "/root")
    os.chdir(os.environ["HOME"])
    os.execv("/bin/bash", ["-bash"])
    return 0  # not reached
