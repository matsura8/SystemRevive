"""The tty1 console started at boot (Phase 0: status screen, then a shell)."""
from __future__ import annotations

import json
import os
import sys
from typing import Optional, TextIO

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
        "  This is a Phase 0 build: it boots and reports, but diagnosis and",
        "  repair are not implemented yet. No disk has been touched.",
        "",
        "  Type 'revive status' to show this again. 'poweroff' or 'reboot' to exit.",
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


def mirror_to_serial(status: Status, dev_root: str = "/dev") -> None:
    """Write the one-line marker to serial consoles named on the cmdline.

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
            os.write(fd, ("\r\n" + status.marker() + "\r\n").encode())
        except OSError:
            pass
        finally:
            os.close(fd)


def run(out: TextIO = sys.stdout) -> int:
    status = collect()
    write_status_file(status)
    mirror_to_serial(status)
    if status.mode != "shell":
        out.write(render(status))
        out.flush()
    # Hand the terminal to a root login shell. revive.service restarts us
    # (and shows the status again) if the shell exits.
    os.environ.setdefault("HOME", "/root")
    os.chdir(os.environ["HOME"])
    os.execv("/bin/bash", ["-bash"])
    return 0  # not reached
