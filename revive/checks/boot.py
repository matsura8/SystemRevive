"""Partition tables, boot sectors, and how the firmware finds the system."""
from __future__ import annotations

import re
from typing import Optional

from revive import fsprobe, ptable
from revive.storage import human


def _disk(d) -> str:
    return f"{d.name} ({d.model + ', ' if d.model else ''}{human(d.size)})"


def _read(d, off: int, n: int) -> bytes:
    try:
        with open(d.dev, "rb", buffering=0) as f:
            f.seek(off)
            return f.read(n)
    except OSError:
        return b""


def check_tables(scan) -> None:
    for d in scan.storage.disks:
        t = d.table
        if t.kind == "gpt":
            if not t.gpt_primary_ok and not t.gpt_backup_ok:
                scan.add("disk.gpt.destroyed", _disk(d), "", [(f"{d.name} first and last sectors", "no valid GPT")],
                         0.95, disk=d)
            elif not t.gpt_primary_ok:
                scan.add("disk.gpt.primary_damaged", _disk(d), f"{len(t.parts)} partitions are listed in the backup.",
                         [(f"{d.name} sector 1", "invalid GPT header or entries"),
                          (f"{d.name} last sector", "valid backup GPT")], 0.98, disk=d)
            elif not t.gpt_backup_ok:
                scan.add("disk.gpt.backup_damaged", _disk(d), "", [(f"{d.name} last sector", "no valid backup GPT")],
                         disk=d)
        elif t.entries_without_signature:
            scan.add("disk.mbr.signature_missing", _disk(d), f"{len(t.parts)} partitions are listed.",
                     [(f"{d.name} sector 0", "entries present, bytes 510-511 are not 55 AA")], 0.95, disk=d)
        elif t.kind == "none" and not d.volumes:
            _no_table(scan, d)
        if t.parts:
            _find_lost(scan, d)


def _find_lost(scan, d) -> None:
    """File systems in the gaps between partitions."""
    end = 1 << 20
    for p in sorted(d.table.parts, key=lambda p: p.start) + [None]:
        stop = p.start if p else d.size
        if stop - end >= 8 << 20:
            for off in dict.fromkeys((end, (end + (1 << 20) - 1) >> 20 << 20)):
                fs = _probe_at(d, off)
                if fs:
                    scan.lost.append((d, off, fs))
                    break
        end = max(end, p.start + p.size) if p else end


def _judge_lost(scan) -> None:
    """Leftovers of partitions someone deleted on purpose are common, so only
    speak up when something is missing."""
    wanted = " ".join(t for f in scan.findings if f.id == "linux.fstab.missing_device" for _, t in f.evidence[:1]).lower()
    for d, off, fs in scan.lost:
        place = f"{fs.type} file system at {human(off)}"
        esp = next((f for f in scan.findings if f.id == "uefi.esp.missing"), None)
        if fs.type == "vfat" and esp:
            esp.evidence.append((d.name, f"{place}, not in the partition list: probably the missing partition"))
        elif not any(s.disk is d for s in scan.systems) or (fs.uuid and fs.uuid.lower() in wanted):
            scan.add("disk.partition.lost", _disk(d), f"Found: {place}, {fs.label or 'no label'}.",
                     [(f"{d.name} at byte {off}", f"{fs.type} {fs.uuid}, outside every partition")], 0.96, disk=d)


def _no_table(scan, d) -> None:
    proof = []
    for off in (1 << 20, 63 * 512, 100 << 20, 101 << 20, 260 << 20):   # usual first partitions
        fs = _probe_at(d, off)
        if fs:
            proof.append((f"{d.name} at {human(off)}", f"{fs.type} file system found"))
    data = any(any(_read(d, (d.size - 65536) * i // 16, 65536)) for i in range(17))
    if proof or data:
        scan.add("disk.table.missing", _disk(d),
                 "Remains of at least one partition were found." if proof else "",
                 proof or [(d.name, "has data but no partition table")], 0.9 if proof else 0.6, disk=d)
    else:
        scan.notes.append(f"{_disk(d)} is empty.")


def _probe_at(d, off: int) -> Optional[fsprobe.FsInfo]:
    head, ext, bt = _read(d, off, 4096), _read(d, off + 1024, 1024), _read(d, off + 65536, 4096)
    for fs in (fsprobe._ext(ext), fsprobe._ntfs(head), fsprobe._fat(head), fsprobe._xfs(head), fsprobe._btrfs(bt)):
        if fs:
            return fs
    return None


def check_boot(scan) -> None:
    disks_with_systems = {id(s.disk): s.disk for s in scan.systems if s.disk}
    for d in disks_with_systems.values():
        systems = [s for s in scan.systems if s.disk is d]
        if not any(s.needs_uefi for s in systems):
            _check_bios(scan, d, systems)
    _check_uefi(scan)
    _judge_lost(scan)
    if not scan.systems and scan.storage.disks and not any(f.severity == "critical" for f in scan.findings):
        scan.notes.append("No Windows or Linux system was found on the disks.")


def _check_bios(scan, d, systems) -> None:
    t, windows = d.table, any(s.kind == "windows" for s in systems)
    others = len(scan.storage.disks) > 1          # the PC might start from another disk
    if t.kind not in ("mbr", "gpt"):
        return
    if t.boot_code == "empty":
        scan.add("disk.mbr.boot_code_missing", _disk(d), "", [(f"{d.name} sector 0", "the first 440 bytes are zero")],
                 0.7 if others else 0.97, disk=d)
    elif t.boot_code == "grub":
        if t.kind == "gpt":
            bb = next((p for p in t.parts if p.type == ptable.BIOS_BOOT), None)
            core = _read(d, bb.start, 512) if bb else b""
        else:
            core = _read(d, d.sector, 512)
        if not any(core):
            scan.add("disk.grub_core_missing", _disk(d), "", [(f"{d.name}", "GRUB's second stage is empty")], 0.95, disk=d)
    if windows and t.kind == "mbr" and t.boot_code != "grub" and not any(p.active for p in t.parts):
        scan.add("disk.mbr.no_active", _disk(d), "", [(f"{d.name} partition list", "no active flag")], 0.95, disk=d)


ENTRY = re.compile(r"^Boot([0-9A-F]{4})(\*?) (.*?)\s+HD\((\d+),GPT,([0-9a-fA-F-]{36}),[^)]*\)/?(?:File\()?(\\[^)\r\n]*?\.efi)",
                   re.M | re.I)


def _check_uefi(scan) -> None:
    uefi = [s for s in scan.systems if s.needs_uefi]
    bios = [s for s in scan.systems if s.needs_uefi is False]
    broken_table = scan.has("disk.gpt.primary_damaged", "disk.gpt.destroyed")
    esps = list(scan.storage.esps())
    if uefi and not esps and not broken_table:
        d = uefi[0].disk
        scan.add("uefi.esp.missing", _disk(d), f"{uefi[0].name} needs it.",
                 [(f"{d.name} partitions", ", ".join(p.name or p.type for p in d.table.parts))], 0.95, disk=d)
    if scan.firmware == "bios" and uefi and not bios:
        scan.add("fw.mode_mismatch", "Boot mode", f"SystemRevive was started in BIOS mode, but {uefi[0].name} uses UEFI.",
                 [("firmware", "started in BIOS/legacy mode")], 0.5)
    if scan.firmware == "uefi" and bios and not uefi:
        scan.add("fw.mode_mismatch", "Boot mode", f"SystemRevive was started in UEFI mode, but {bios[0].name} uses BIOS mode.",
                 [("firmware", "started in UEFI mode")], 0.5)
    if not (scan.live and scan.firmware == "uefi" and uefi):
        return

    r = scan.runner.run("efibootmgr", "-v")
    if not r.ok:
        scan.notes.append("The firmware's boot entries couldn't be read.")
        return
    entries = [(m.group(1), m.group(3), m.group(5).lower(), m.group(6)) for m in ENTRY.finditer(r.out)]
    usable = False
    for esp in esps:
        if not esp.root:
            continue
        if any(esp.root.exists(f"EFI/BOOT/{n}") for n in ("BOOTX64.EFI", "BOOTIA32.EFI")):
            usable = True
        for num, label, partuuid, path in entries:
            if partuuid != esp.partuuid:
                continue
            if esp.root.exists(path):
                usable = True
            else:
                scan.add("uefi.stale_entry", f"Boot{num} ({label})", f"{path} doesn't exist on {esp.name}.",
                         [("efibootmgr", f"Boot{num} {label} -> {path}")], 0.9, disk=esp.disk)
    loaders = [f"{e.name}:/EFI/{d}" for e in esps if e.root for d in e.root.list("EFI")]
    if not usable and loaders and not scan.has("linux.bootloader.missing", "win.bootmgr.missing", "uefi.esp.damaged"):
        scan.add("uefi.no_boot_entry", _disk(uefi[0].disk), f"The boot loader for {uefi[0].name} is there, but nothing starts it.",
                 [("efibootmgr", ", ".join(f"Boot{n} {l}" for n, l, _, _ in entries) or "no entry for any disk"),
                  ("EFI partition", ", ".join(loaders))], 0.9, disk=uefi[0].disk)
