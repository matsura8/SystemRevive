"""Boot an ISO in QEMU as a USB stick and watch the serial console."""
from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from firmware import Variant, prepare_vars

MARKER = re.compile(r"REVIVE-STATUS: (boot=ok[^\r\n]*)[\r\n]")     # the whole line, not a part of it
# Messages firmware or shim print when Secure Boot rejects an image.
SB_REJECT = re.compile(
    r"Access Denied|Security Violation|Verification failed|verification failed|"
    r"bad shim signature|Could not create MokListRT|Failed to load image",
)


def copy_patiently(source: str, target: str) -> None:
    """Docker Desktop's shared folders say "Cannot allocate memory" now and then in large files. Go on where that happened."""
    size, pos, left = os.path.getsize(source), 0, 60
    with open(target, "wb") as out:
        while pos < size:
            try:
                with open(source, "rb", buffering=0) as f:
                    f.seek(pos)
                    while data := f.read(1 << 20):
                        out.write(data)
                        pos += len(data)
                if pos < size:
                    raise OSError(f"{source} ended early")
            except OSError:
                left -= 1
                if not left:
                    raise
                out.seek(pos)
                time.sleep(2)


def kvm_available() -> bool:
    return os.access("/dev/kvm", os.R_OK | os.W_OK)


@dataclass
class BootResult:
    booted: bool
    fields: Dict[str, str] = field(default_factory=dict)
    text: str = ""
    rejected: bool = False
    seconds: float = 0.0
    serial_log: str = ""
    accel: str = ""
    hypervisor_failure: bool = False
    kvm_fallback: bool = False

    def tail(self, n: int = 40) -> str:
        try:
            with open(self.serial_log, errors="replace") as f:
                return "".join(f.readlines()[-n:])
        except OSError:
            return "(no serial log)"


def build_command(variant: Variant, iso: str, vars_file: Optional[str], serial_log: str,
                  accel: str = "kvm", mem_mib: int = 3072,
                  internal_disk: Optional[str] = None,
                  keep_stick: bool = False, monitor: str = "none", restart: bool = False) -> List[str]:
    machine = "q35,smm=on" if variant.secure_boot else "q35"
    cmd = [
        "qemu-system-x86_64",
        "-machine", machine,
        "-accel", accel,
        "-cpu", "host" if accel == "kvm" else "max",
        "-smp", "2",
        "-m", str(mem_mib),
        "-display", "none",
        "-monitor", monitor,
        "-serial", f"file:{serial_log}",
        "-nic", "none",
        "-no-reboot",
        # The ISO as a USB stick on an xHCI controller, like real use.
        "-drive", f"if=none,id=stick,format=raw,file={iso},snapshot={'off' if keep_stick else 'on'}",
        "-device", "qemu-xhci,id=xhci",
        "-device", "usb-storage,bus=xhci.0,drive=stick,bootindex=1",
    ]
    if internal_disk:
        # SATA, so the guest sees it before the USB stick, as on most real PCs.
        cmd += [
            "-drive", f"if=none,id=internal,format={'qcow2' if internal_disk.endswith('.qcow2') else 'raw'},file={internal_disk}",
            "-device", "ide-hd,drive=internal,bus=ide.0,bootindex=2",
        ]
    if variant.firmware == "uefi":
        if variant.secure_boot:
            cmd += [
                "-global", "driver=cfi.pflash01,property=secure,value=on",
                "-global", "ICH9-LPC.disable_s3=1",
            ]
        cmd += [
            "-drive", f"if=pflash,format=raw,unit=0,readonly=on,file={variant.code}",
            "-drive", f"if=pflash,format=raw,unit=1,file={vars_file}",
        ]
    return [c for c in cmd if not (restart and c == "-no-reboot")]


def parse_marker(line: str) -> Dict[str, str]:
    out = {}
    for token in line.split():
        k, sep, v = token.partition("=")
        if sep:
            out[k] = v
    return out


# KVM under nested virtualization (e.g. Docker Desktop on WSL 2 / Hyper-V)
# often can't emulate System Management Mode, which OVMF's Secure Boot build
# needs. QEMU then stops with this message and the guest hangs.
KVM_FAILURE = re.compile(r"KVM: entry failed|KVM internal error")


# In `keys`: choose this entry of the boot menu, by its hotkey.
MENU = "menu"
Keys = Sequence[Tuple[str, float, str]]      # (pattern to wait for, seconds after it, key)


class _Keyboard:
    """Presses keys when the serial console shows something."""

    def __init__(self, path: str, keys: Keys):
        self.path, self.todo, self.at = path, list(keys), None

    def _press(self, key: str) -> None:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(2)
            try:
                s.connect(self.path)
                s.recv(4096)
                s.sendall(f"sendkey {key}\n".encode())
                s.recv(4096)
            except OSError:
                pass                          # not listening yet

    def poll(self, text: str) -> None:
        if not self.todo:
            return
        pattern, delay, key = self.todo[0]
        if pattern == MENU:                   # the menu itself can't be seen, so try until Linux starts
            if "Linux version" in text or MARKER.search(text):
                self.todo.pop(0)
            else:
                self._press(key)
        elif re.search(pattern, text):
            self.at = self.at or time.monotonic()
            if time.monotonic() - self.at >= delay:
                self._press(key)
                self.todo.pop(0)
                self.at = None


def _read(path: str) -> str:
    try:
        with open(path, errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _run_once(variant: Variant, iso: str, workdir: str, accel: str, timeout: float,
              stop_on_reject: bool, reject_grace: float,
              internal_disk: Optional[str] = None, until: Optional[str] = None,
              keep_stick: bool = False, keys: Keys = (), vars_from: Optional[str] = None,
              mem_mib: int = 3072, restart: bool = False) -> BootResult:
    serial_log = os.path.join(workdir, "serial.log")
    stderr_log = os.path.join(workdir, "qemu-stderr.txt")
    for path in (serial_log, stderr_log):
        if os.path.exists(path):
            os.remove(path)
    vars_file = prepare_vars(variant, workdir)
    if vars_from:
        shutil.copy(os.path.join(vars_from, os.path.basename(vars_file)), vars_file)
    mon = f"/tmp/mon-{os.getpid()}-{os.path.basename(workdir)[:40]}"
    if os.path.exists(mon):
        os.remove(mon)
    cmd = build_command(variant, iso, vars_file, serial_log, accel=accel, mem_mib=mem_mib,
                        internal_disk=internal_disk, keep_stick=keep_stick, restart=restart,
                        monitor=f"unix:{mon},server=on,wait=off" if keys else "none")
    keyboard = _Keyboard(mon, keys)
    with open(os.path.join(workdir, "qemu-cmd.txt"), "w") as f:
        f.write(" ".join(cmd) + "\n")

    start = time.monotonic()
    result = BootResult(booted=False, serial_log=serial_log, accel=accel)
    with open(stderr_log, "w") as err:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=err)
    rejected_at = None
    try:
        while True:
            elapsed = time.monotonic() - start
            text = _read(serial_log)
            keyboard.poll(text)
            m = MARKER.search(text)
            if m:
                result.booted = True
                result.fields = parse_marker(m.group(1))
                result.text = text
                if until is None or re.search(until, text):
                    break
            if SB_REJECT.search(text) and rejected_at is None:
                rejected_at = elapsed
                result.rejected = True
            if stop_on_reject and rejected_at is not None and elapsed - rejected_at > reject_grace:
                break
            if accel == "kvm" and KVM_FAILURE.search(_read(stderr_log)):
                result.hypervisor_failure = True
                break
            if proc.poll() is not None or elapsed > timeout:
                break
            time.sleep(1 if keyboard.todo else 2)
    finally:
        result.seconds = time.monotonic() - start
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
    return result


def boot(variant: Variant, iso: str, workdir: str, timeout: Optional[float] = None,
         stop_on_reject: bool = False, reject_grace: float = 45.0,
         internal_disk: Optional[str] = None, until: Optional[str] = None,
         keep_stick: bool = False, keys: Keys = (), vars_from: Optional[str] = None,
         mem_mib: int = 3072, restart: bool = False) -> BootResult:
    """Boot until the REVIVE-STATUS marker appears or the timeout passes.

    With `until` (a pattern), keep running until the serial console shows it.
    mem_mib: the PC's memory, which decides which AI model is used.
    vars_from: another run's folder, to start with the firmware settings it left.
    restart: a restart of the guest is followed; otherwise it ends the run.
    keep_stick lets the guest change the image file it boots from.

    With stop_on_reject, also stop `reject_grace` seconds after a Secure Boot
    rejection message (used when the firmware is expected to refuse us).
    If KVM fails inside the guest (see KVM_FAILURE), the variant is rerun
    with software emulation (TCG), which is slower but exact.
    """
    os.makedirs(workdir, exist_ok=True)
    forced = os.environ.get("REVIVE_ACCEL")
    accel = forced or ("kvm" if kvm_available() else "tcg")
    result = _run_once(variant, iso, workdir, accel,
                       timeout or (300.0 if accel == "kvm" else 1800.0),
                       stop_on_reject, reject_grace, internal_disk, until, keep_stick, keys, vars_from, mem_mib, restart)
    if result.hypervisor_failure and not forced:
        os.replace(os.path.join(workdir, "qemu-stderr.txt"),
                   os.path.join(workdir, "qemu-stderr.kvm-failure.txt"))
        result = _run_once(variant, iso, workdir, "tcg", timeout or 1800.0,
                           stop_on_reject, reject_grace, internal_disk, until, keep_stick, keys, vars_from, mem_mib, restart)
        result.kvm_fallback = True
    return result
