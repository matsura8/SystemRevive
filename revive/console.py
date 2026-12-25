"""The tty1 console started at boot: status, diagnosis, results, shell."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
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
            _write_all(fd, ("\r\n" + "\r\n".join(lines or [status.marker()]) + "\r\n").encode())
        except OSError:
            pass
        finally:
            os.close(fd)


def _write_all(fd: int, data: bytes, seconds: float = 5) -> None:
    """Write everything to a serial port, but never wait for it forever.

    The port refuses a write while the login prompt is writing to it, and takes
    only part of a long one.
    """
    end = time.monotonic() + seconds
    while data:
        try:
            data = data[os.write(fd, data):]
        except BlockingIOError:
            if time.monotonic() > end:
                return
            time.sleep(0.02)


def _progress(out: TextIO):
    return lambda text: print(f"  {text} ...", file=out, flush=True)


def _cmdline() -> str:
    with open("/proc/cmdline", encoding="utf-8") as f:
        return f.read()


def diagnose(status: Status, out: TextIO, repairs: Optional[Dict] = None, everything: bool = False,
             keys: Optional[Dict[str, str]] = None):
    """Examine the PC and save the report: (scan, report data). everything = also all program files and malware."""
    import contextlib

    from revive import handoff, stick, winmedia
    from revive.scan import Scan

    with contextlib.ExitStack() as stack:
        folder, media, reported = "", [], {}
        try:
            with contextlib.ExitStack() as first:
                base = (stack if everything else first).enter_context(stick.opened(_cmdline()))
                folder, media, reported = os.path.join(base, "clamav"), winmedia.look(base), handoff.lost_files(base)
        except (stick.NoStick, OSError, subprocess.SubprocessError):
            pass
        scan = Scan(progress=_progress(out), thorough=everything, malware=folder if everything else None,
                    keys=keys or {}, reported=reported)
        scan.media = media
        scan.run()
    data = scan.to_dict()
    if repairs:
        data["repairs"] = repairs
    data["windows_tools"] = any(not handoff.refusal(scan, j) for j in handoff.jobs(scan))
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


def unlock(status: Status, out: TextIO, scan, keys: Dict[str, str]) -> str:
    """Ask for the keys of the encrypted drives and add those that fit to `keys`. Returns what to tell the user."""
    from revive import tui, unlock as crypt
    todo, new = scan.locked(), 0
    for v in todo:
        c, wrong = v.crypt, ""
        same = next((k for k in keys.values() if not scan.storage.try_key(v, k)), "")       # one key can fit several drives
        if same:
            keys[c.id], new = same, new + 1
            continue
        if c.kind == "bitlocker":
            lines = [f"Drive: {v.describe()}" + (f", made as {c.label}" if c.label else ""),
                     *[f"Recovery key ID: {k}" for k in c.key_ids[:3]], "",
                     "Type the 48-digit recovery key" + (", or the drive's password." if c.password else ". The dashes don't matter."),
                     "It's often in the Microsoft account of the PC's owner (aka.ms/recoverykey), or with the company's IT department. "
                     "The first characters of the ID tell you which key it is. A PIN or Windows password doesn't work here."]
            if c.tpm:
                lines.append("Windows opens this drive with the PC's security chip (TPM). The chip gives the key only to Windows, so SystemRevive has to ask.")
        else:
            lines = [f"Drive: {v.describe()}", "", "Type the passphrase that Linux asks for when it starts.",
                     "The keyboard layout here is US English."]
        lines += ["", "The drive is opened for reading only; a repair (F) writes to it only after you agree. "
                  "The key stays in memory until the PC is turned off or you open the shell; only W may pass it on, and says so first. "
                  "The report on this stick isn't encrypted, and will name what is found on the drive."]
        while True:
            typed = tui.tell("Unlock an encrypted drive", ([f"Not opened: {wrong}", ""] if wrong else []) + lines, secret=True)
            if not typed:
                break
            key, wrong = crypt.tidy(c.kind, typed)
            if not wrong:
                out.write("\033[2J\033[H\n  Trying the key. This can take a few seconds ...\n")
                out.flush()
                wrong = scan.storage.try_key(v, key)
            if not wrong:
                keys[c.id], new = key, new + 1
                break
            wrong = wrong[0].upper() + wrong[1:] + ("" if wrong.endswith(".") else ".")
    mirror_to_serial(status, lines=[f"REVIVE-UNLOCK: locked={len(todo)} keys={new}"])
    return "" if new else "No drive was unlocked."


def repair(status: Status, out: TextIO, scan, data: Dict, auto: bool, keys: Optional[Dict[str, str]] = None):
    """Try repairs, ask, write them: (scan, report data) afterwards."""
    import contextlib
    from revive import repair as engine, stick, tui, undo

    def finish(note: str, applied: int = 0):
        mirror_to_serial(status, lines=[f"REVIVE-REPAIR: done applied={applied}" + (f" note={note}" if note else "")])
        return scan, data

    with contextlib.ExitStack() as stack:
        try:                                     # there may be a Windows ISO on the stick
            media = stack.enter_context(stick.opened(_cmdline()))
        except (stick.NoStick, OSError, subprocess.SubprocessError):
            media = ""
        trial = engine.try_repairs(scan, max_risk=2 if auto else 3, warnings=not auto, progress=_progress(out), media=media)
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
    scan, data = diagnose(status, out, done, keys=keys)
    return finish("", len(done["steps"]))


def windows_tools(status: Status, out: TextIO, scan) -> str:
    """Prepare a restart into Windows' own recovery system, which repairs what only Windows can. Returns what to tell the user."""
    from revive import bcd, handoff, stick, tui
    from revive.repair import Cannot
    jobs, why = [], ""
    for job in handoff.jobs(scan):
        reason = handoff.refusal(scan, job)
        if reason:
            why = why or reason
        else:
            jobs.append(job)
    if not jobs:
        return why or "No Windows was found that its own tools could repair."
    job = next((j for j in jobs if tui.ask("Repair with Windows' own tools", handoff.describe(j), word="YES", yes="start")), None)
    if not job:
        return "Nothing was changed."
    out.write("\033[2J\033[H\n")
    try:
        signature, start = stick.position()
        with stick.opened(_cmdline()) as base:
            todo = handoff.prepare(scan, job, base, bcd.Place("", "", start, signature), _progress(out))
    except (Cannot, stick.NoStick, OSError, subprocess.SubprocessError) as exc:
        mirror_to_serial(status, lines=[f"REVIVE-HANDOFF: refused why={' '.join(str(exc).split())[:200]}"])
        return f"Windows' own tools can't be started: {exc}"
    mirror_to_serial(status, lines=[f"REVIVE-HANDOFF: ready tasks={','.join(job.tasks)} by_hand={int(bool(todo))}"])
    lines = ["Everything is ready. The PC restarts into its own Windows recovery system and works there by itself. Leave the stick in.", "",
             *([todo, ""] if todo else []),
             "When it's done, start from this stick again to see what was repaired" + ("." if todo else ", if the PC doesn't do that by itself.")]
    if tui.ask("Restart", lines, seconds=0 if todo else AUTO_WAIT, what="The PC restarts", yes="restart now"):
        subprocess.run(["systemctl", "reboot"], check=False)
        signal.pause()
    return "Windows' own tools will run at the next start from the internal disk. Leave the stick in for that."


def windows_tools_done(status: Status, out: TextIO, scan, data: Dict) -> bool:
    """Read what Windows' tools did since the last start, and tidy up. True if there was anything."""
    from revive import handoff, stick
    if not handoff_possible():
        return False
    with stick.opened(_cmdline()) as base:
        found = handoff.finish(scan, base, _progress(out))
    if found:
        data["handoff"] = found
        save_report(status, data, out)
    return bool(found)


def handoff_possible() -> bool:
    from revive import stick
    try:
        stick.position()
        return True
    except (stick.NoStick, OSError):
        return False


def undo_last(status: Status, out: TextIO, interrupted: bool = False, auto: bool = False) -> str:
    """Take the latest repair back. Returns what happened, for the user."""
    from revive import stick, tui, undo
    try:
        with stick.opened(_cmdline()) as base:
            disks = undo.disk_list()
            found = undo.sessions(os.path.join(base, "undo"))
            if interrupted:
                from revive import handoff
                found += [s for f in handoff.folders(base) for s in undo.sessions(os.path.join(f, "undo"))]
            for s in found:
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
        keys: Dict[str, str] = {}            # of encrypted drives; never written anywhere
        from revive.ai import Assistant
        helper = Assistant(status.ai_tier)
        handed = False                       # were Windows' own tools at work since the last start?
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
                    scan, data = diagnose(status, out, keys=keys)
                    fresh = True
                    if first and repairs:
                        try:
                            handed = windows_tools_done(status, out, scan, data)
                        except Exception:            # the findings stand without it
                            _report_error(status)
                open(marker, "w").close()
                from revive import tui
                if auto and not handed and any(f["severity"] == "critical" for f in data["findings"]):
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
            if choice == "everything":
                out.write("\033[2J\033[H\n  Checking everything. This changes nothing and can take an hour or more.\n\n")
                helper.close()               # the malware scanner needs the memory
                try:
                    scan, data = diagnose(status, out, everything=True, keys=keys)
                except Exception as exc:
                    _report_error(status)
                    note = f"This stopped unexpectedly: {type(exc).__name__}: {exc}"
                continue
            if choice == "unlock":
                helper.close()               # checking a LUKS passphrase can take 1 GB of memory
                try:
                    if scan is None:         # the results are from before the shell was opened
                        out.write("\033[2J\033[H\n")
                        scan, data = diagnose(status, out, keys=keys)
                    note = unlock(status, out, scan, keys)
                    if not note:
                        out.write("\033[2J\033[H\n")
                        helper.start()
                        scan, data = diagnose(status, out, keys=keys)
                        fresh = True
                except Exception as exc:
                    _report_error(status)
                    note = f"This stopped unexpectedly: {type(exc).__name__}: {exc}"
                continue
            if choice == "tell":
                try:
                    note = _tell(status, out, helper, data)
                except Exception as exc:
                    _report_error(status)
                    note = f"This stopped unexpectedly: {type(exc).__name__}: {exc}"
                continue
            if choice == "windows":
                helper.close()
                out.write("\033[2J\033[H\n")
                try:
                    if scan is None:             # the results are from before the shell was opened
                        scan, data = diagnose(status, out, keys=keys)
                    note = windows_tools(status, out, scan)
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
                        scan, data = diagnose(status, out, keys=keys)
                    else:
                        if scan is None:         # the results are from before the shell was opened
                            scan, data = diagnose(status, out, keys=keys)
                        scan, data = repair(status, out, scan, data, auto=False, keys=keys)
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
