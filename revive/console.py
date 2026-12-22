"""The tty1 console started at boot: status, diagnosis, results, shell."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from typing import Dict, Optional, Sequence, TextIO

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
        "  This version finds faults but doesn't repair them yet. It never writes",
        "  to the disks it examines.",
        "",
        "  Commands: revive scan, revive explain \"error text\", poweroff, reboot",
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


def diagnose(status: Status, out: TextIO) -> Dict:
    from revive import report
    from revive.scan import Scan

    data = Scan(progress=lambda text: print(f"  {text} ...", file=out, flush=True)).run().to_dict()
    try:
        report.save(data, RUN_DIR)
    except OSError as exc:
        data["notes"].append(f"The report couldn't be saved: {exc}")
    print("  Saving the report ...", file=out, flush=True)
    try:
        from revive import stick
        data["saved_to"] = "Report saved on this stick: " + stick.save(data, open("/proc/cmdline").read())
    except (stick.NoStick, OSError, subprocess.SubprocessError) as exc:
        data["saved_to"] = f"Report only in memory ({RUN_DIR}/report.html): {exc}"
    try:                                    # so it's still shown after leaving the shell
        report.save(data, RUN_DIR)
    except OSError:
        pass
    mirror_to_serial(status, lines=["REVIVE-SAVE: " + data["saved_to"]] + report.serial_lines(data))
    return data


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
        data = None
        while True:
            try:
                if data is None and not first:
                    with open(os.path.join(RUN_DIR, "report.json"), encoding="utf-8") as f:
                        data = json.load(f)
                data = data or diagnose(status, out)
                open(marker, "w").close()
                from revive import tui
                choice = tui.show(data, data.get("saved_to", ""))
                out.write("\033[2J\033[H  Type 'exit' to go back to the results.\n\n")
                out.flush()
            except Exception as exc:       # never leave the user without a shell
                print(f"\n  The diagnosis stopped unexpectedly: {type(exc).__name__}: {exc}", file=sys.stderr)
                choice = "shell"
            if choice == "rescan":
                data, first = None, True
                continue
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
