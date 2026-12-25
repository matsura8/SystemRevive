"""File system health, from structures and the tools' read-only modes."""
from __future__ import annotations

import os
import re

from revive.storage import MOUNT_OPTS, human

FSCK_SECONDS = 240


def check_unmounted(scan) -> None:
    for v in scan.storage.volumes:
        fs, name = v.fs, v.describe()
        is_esp = bool(v.part and v.part.is_esp)
        if v.crypt and v.crypt.opened:
            scan.notes.append(f"{v.name} is encrypted with {v.crypt.name} and was opened for reading only"
                              + (": its protection is paused, so no key was needed." if v.crypt.free else " with your key."))
        if fs.damaged:
            cause = "uefi.esp.damaged" if is_esp else "fs.superblock_damaged"
            where = f", backup found at byte {fs.flags['backup_at']}" if "backup_at" in fs.flags else ""
            scan.add(cause, name, f"{fs.type or 'This partition'}: {fs.damaged} is damaged{where}.",
                     [(f"{v.name} on disk", f"no valid {fs.damaged}{where}")], 0.95, volume=v)
        elif not fs.type and v.part and v.part.expects_fs:
            blank = bool(fs.flags.get("blank"))
            if is_esp:
                scan.add("uefi.esp.damaged", name, "The partition holds no readable file system.",
                         [(f"{v.name} on disk", "no FAT boot sector")], 0.9, volume=v)
            else:
                scan.add("fs.unrecognized", name,
                         "The start of the partition is empty; it may never have been formatted." if blank else
                         "The partition has data but no known structure.",
                         [(f"{v.name} on disk", f"partition type {v.part.type}, no known file system")],
                         0.5 if blank else 0.8, volume=v)
        elif fs.type in ("luks", "bitlocker"):
            c = v.crypt
            proof = [("Recovery key ID", k) for k in c.key_ids[:3]] if c else []       # which key to look for
            scan.add("fs.locked", name, "Encrypted with " + ("BitLocker." if fs.type == "bitlocker" else "LUKS."), proof,
                     volume=v, confidence=1.0)
            if c and c.problem:
                scan.notes.append(f"{v.name} wasn't unlocked: {c.problem}.")
        elif fs.type.startswith("ext"):
            _ext(scan, v)
        elif fs.type == "xfs":
            _xfs(scan, v)
        elif fs.type == "vfat":
            _fat(scan, v)
        elif fs.type == "ntfs" and fs.flags.get("dirty"):
            scan.add("fs.ntfs_dirty", name, "The volume's dirty flag is set.",
                     [(f"{v.name} $Volume", "flags: dirty")], volume=v)


def _ext(scan, v) -> None:
    flags = v.fs.flags
    if flags.get("errors"):
        scan.add("fs.corrupt", v.describe(), "Linux recorded errors on this file system"
                 + (f" ({flags['error_count']} so far)." if flags.get("error_count") else "."),
                 [(f"{v.name} superblock", f"state: errors, count {flags.get('error_count')}")], 0.95, volume=v)
    if flags.get("needs_recovery"):
        # e2fsck -n can't replay the journal, so it would report false errors.
        scan.add("fs.dirty", v.describe(), "Its journal still has unfinished changes.",
                 [(f"{v.name} superblock", "needs_recovery")], volume=v)
        return
    r = scan.runner.run("e2fsck", "-n", "-f", v.dev, timeout=FSCK_SECONDS)
    if r.timed_out:
        scan.notes.append(f"{v.name}: the file system check took too long and was stopped.")
    elif r.rc & 4 or r.rc & 8:
        lines = [l for l in r.out.splitlines() if l.strip() and not l.startswith(("Pass", "e2fsck"))]
        scan.add("fs.corrupt", v.describe(), "A read-only check (e2fsck) found damage.",
                 [("e2fsck -n -f", "\n".join(lines[:6]) or r.err)], 0.95, volume=v)


def _xfs(scan, v) -> None:
    r = scan.runner.run("xfs_repair", "-n", v.dev, timeout=FSCK_SECONDS)
    text = r.out + r.err
    if "valuable metadata changes in a log" in text:
        scan.add("fs.dirty", v.describe(), "Its log still has unfinished changes.",
                 [("xfs_repair -n", "log is dirty")], volume=v)
    elif r.rc == 1:
        bad = [l for l in text.splitlines() if re.search(r"bad|would|corrupt|mismatch", l)
               and "would write modified" not in l]
        scan.add("fs.corrupt", v.describe(), "A read-only check (xfs_repair) found damage.",
                 [("xfs_repair -n", "\n".join(bad[:6]))], 0.95, volume=v)


def _fat(scan, v) -> None:
    r = scan.runner.run("fsck.fat", "-n", v.dev, timeout=60)
    lines = [l.strip() for l in r.out.splitlines()[1:] if l.strip()]
    # A set dirty bit alone is normal after pulling a stick or a power cut.
    serious = [l for l in lines if not re.search(
        r"[Dd]irty bit|not properly unmounted|Automatically removing|Leaving filesystem|files, .* clusters|"
        r"boot sector and its backup|differences: |Not automatically fixing|^\d+:|^\(offset", l)]
    if r.rc == 1 and serious:
        scan.add("fs.corrupt", v.describe(), "A read-only check (fsck.fat) found problems.",
                 [("fsck.fat -n", "\n".join(serious[:6]))], 0.8, severity="warning", volume=v)


WINDOWS_FOLDERS = ("", "Windows", "Windows/System32", "Windows/System32/config", "Windows/System32/drivers", "Windows/WinSxS", "Users")


def _ntfs(scan, v) -> None:
    """There is no read-only check for NTFS outside Windows, but these folders must at least be readable."""
    for folder in WINDOWS_FOLDERS:
        path = v.root.resolve(folder) if folder else v.root.path
        try:
            if path and os.path.isdir(path):
                os.listdir(path)
        except OSError as exc:
            where = "\\" + folder.replace("/", "\\")
            scan.add("fs.corrupt", v.describe(), f"The list of files in {where} is damaged.",
                     [(f"{v.name}:{where}", f"can't be listed: {exc.strerror}")], 0.95, volume=v)
            return


def check_mounted(scan) -> None:
    for v in scan.storage.volumes:
        if v.fs.type == "ntfs" and v.root:
            _ntfs(scan, v)
        if v.fs.type in MOUNT_OPTS and not v.fs.damaged and v.root is None and v.disk and v.disk.locked:
            known = next((f for f in scan.findings if f.volume == v.name and f.id == "fs.corrupt"), None)
            if known:
                known.severity = "critical"
                known.evidence.append(("mount", v.mount_error))
                continue
            cause = "uefi.esp.damaged" if v.part and v.part.is_esp else "fs.mount_failed"
            scan.add(cause, v.describe(), f"Opening it failed: {v.mount_error}",
                     [("mount", v.mount_error)], 0.85, volume=v)


def check_space(scan, system, path_name: str, v, need: int) -> None:
    """Called by the system checks for the drives that matter for starting."""
    if not v or not v.root:
        return
    free, total = v.root.free()
    if total and free < min(need, total * 0.02):
        scan.add("fs.full", v.describe(), f"{path_name} of {system.name} has {human(free)} free of {human(total)}.",
                 [("free space", f"{free} of {total} bytes")], 0.9, volume=v)
