"""Hand a repair over to Windows' own tools (PLAN.md §8.1).

chkdsk, DISM and sfc only run in Windows. Nearly every Windows keeps a small recovery system (WinRE) that has them.
SystemRevive adds a script to it, and tells Windows' boot manager to start it once:

    prepare()   script, one-time entry in the boot configuration, "start the internal disk next"
    (restart)   the script runs the tools, writes what happened to the stick, and restarts the PC
    finish()    reads that, removes the entry if it's still there, and takes the script out again

The recovery system stays where it is on the PC: adding a file to such an image only appends to it, so the old one can be put
back exactly. If it lies on the very drive that is damaged, a copy on the stick is used. That isn't the first choice, because
many PCs don't switch on USB sticks when they start from the internal disk, and then the boot manager can't find it.

Nothing of Microsoft's comes with SystemRevive; the recovery system is the PC's own.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import struct
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterator, List, Optional, Set, Tuple

from revive import bcd, repair as engine, undo, winmedia, winstore
from revive.overlay import Overlay, OverlayError, memory_free
from revive.playbooks import winboot
from revive.repair import Cannot, Context, Playbook, Step, Trial, Unclean, bitlocker
from revive.runner import NotAllowed
from revive.scan import Scan
from revive.storage import Root, Storage, Volume

MIB = 1 << 20
FOLDER = "winre"
SPARE_ROOM = 1024 * MIB                          # left free on the Windows drive
WIM, SDI = f"\\{FOLDER}\\winre.wim", f"\\{FOLDER}\\boot.sdi"
NAME = "SystemRevive: repair with Windows' own tools"
SEQUENCE, WAKE_UP = "24000002", "26000005"          # of the boot manager: start these once; a saved session waits
FILES = ("win.system_files.missing", "win.system_files.damaged", "win.component_store.damaged", "win.driver.file_missing",
         "win.startup_repair_failed", "fs.mount_failed", "fs.superblock_damaged", "fs.corrupt")
BROKEN_DRIVE = ("fs.mount_failed", "fs.superblock_damaged", "fs.corrupt", "fs.ntfs_dirty")

TASKS = {
    "chkdsk": "Check the drive and correct its file system (chkdsk)",
    "revert": "Take back the unfinished Windows update (DISM)",
    "store": "Check Windows' own store of its files, and repair it if possible (DISM)",
    "sfc": "Check all Windows files, and replace damaged ones from that store (sfc)",
}
COMMANDS = {
    "chkdsk": 'chkdsk %W% /f /x >"%S%\\chkdsk.txt" 2>&1',
    "revert": 'dism /english /image:%W%\\ /scratchdir:"%S%" /logpath:"%S%\\dism-revert.log" /cleanup-image /revertpendingactions '
              '>"%S%\\revert.txt" 2>&1',
    "store": 'dism /english /image:%W%\\ /scratchdir:"%S%" /logpath:"%S%\\dism-store.log" /cleanup-image /restorehealth /limitaccess '
             '>"%S%\\store.txt" 2>&1',
    "sfc": 'sfc /scannow /offbootdir=%W%\\ /offwindir=%W%\\Windows /offlogfile="%S%\\sfc.log" >"%S%\\sfc.txt" 2>&1',
}

# Redirections come first in "echo" lines: "echo chkdsk 1>>file" would lose the number.
SCRIPT = r"""@echo off
title SystemRevive
set S=
set W=
echo.
echo   SystemRevive started a Windows recovery system to repair {name}.
echo   Don't turn off the PC, and leave the stick in. The PC restarts by itself when this is done.
echo.
wpeinit >nul 2>&1
for /l %%n in (1,1,30) do call :look %%n
if not defined S goto usual
if not defined W mountvol W: {volume} >nul 2>&1 && set W=W:
>>"%S%\status.txt" echo started %W%
if not defined W goto end
{unlock}{steps}
>>"%S%\status.txt" echo finished
:end
bcdedit /delete {entry} >nul 2>&1
bcdedit /delete {options} /f >nul 2>&1
wpeutil reboot
exit

{unlocking}:usual
rem No stick with this job: behave like the recovery system always does.
if exist %SYSTEMDRIVE%\sources\recovery\recenv.exe start /wait %SYSTEMDRIVE%\sources\recovery\recenv.exe
goto end

:look
if defined S if defined W exit /b
if not %1==1 ping -n 2 127.0.0.1 >nul 2>&1
if %1==5 wpeutil waitforremovablestorage >nul 2>&1
for %%d in (C D E F G H I J K L M N O P Q R S T U V W Y Z) do call :drive %%d:
exit /b

:drive
if exist %1\{folder}\{id}\job.json set S=%1\{folder}\{id}
for /f %%v in ('mountvol %1 /L 2^>nul') do if /i "%%v"=="{volume}" set W=%1
exit /b
"""
# The recovery key comes in two halves, or the user types it. "set /a" takes a leading zero for an octal number, so there are none.
UNLOCK = r"""call :unlock
if errorlevel 1 >>"%S%\status.txt" echo locked& goto end
"""
UNLOCKING = r""":unlock
set K=
set HERE=%SYSTEMDRIVE%\revive\key.txt
if exist "%S%\key.txt" if exist "%HERE%" for /l %%n in (1,1,8) do call :block %%n
if exist "%S%\key.txt" >"%S%\key.txt" echo 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0& del "%S%\key.txt"
if defined K manage-bde -unlock %W% -recoverypassword %K:~1% >nul 2>&1 && goto open
for /l %%n in (1,1,5) do call :ask && goto open
set K=
exit /b 1
:open
set K=
exit /b 0

:block
for /f "usebackq tokens=%1" %%a in ("%S%\key.txt") do for /f "usebackq tokens=%1" %%b in ("%HERE%") do set /a N=(1000000+%%a-%%b) %% 1000000
set N=000000%N%
set K=%K%-%N:~-6%
exit /b

:ask
rem Already open, because protection is paused?
vol %W% >nul 2>&1 && exit /b 0
echo.
echo   This drive is protected with BitLocker. Type its 48-digit recovery key and press Enter.
echo   It's the key that you typed in SystemRevive. The dashes don't matter.
set T=
set /p T="  "
if not defined T exit /b 1
set T=%T: =%
set T=%T:-=%
manage-bde -unlock %W% -recoverypassword %T:~0,6%-%T:~6,6%-%T:~12,6%-%T:~18,6%-%T:~24,6%-%T:~30,6%-%T:~36,6%-%T:~42,6% >nul 2>&1 && exit /b 0
echo   That key doesn't open the drive.
exit /b 1

"""
STARTER = "[LaunchApps]\n%SYSTEMDRIVE%\\Windows\\System32\\cmd.exe, /c %SYSTEMDRIVE%\\revive\\repair.cmd\n"


@dataclass
class Job:
    """What Windows' tools should do, and to which drive."""
    volume: Volume
    name: str
    boot: Volume
    tasks: List[str]
    media: bool = False                                          # is there a Windows installation medium?
    recovery: Optional[Tuple[str, str]] = None                   # partition and folder with Winre.wim
    warnings: List[str] = field(default_factory=list)
    hibernated: bool = False
    damaged: bool = False                                        # the drive's own structures
    reason: bool = False                                         # a fault was found that these tools can repair
    key: str = field(default="", repr=False)                     # BitLocker: the drive's recovery key
    paused: bool = False                                         # BitLocker: needs no key at the moment
    in_place: bool = True                                        # the PC's own recovery system is started where it is

    @property
    def locked(self) -> bool:
        """Must Windows' recovery system open the drive with a key? (The TPM opens it only for an unchanged recovery system.)"""
        return bool(self.volume.behind) and not self.paused


# --- what can be handed over -----------------------------------------------------------

def look(scan: Scan) -> None:
    """Part of the diagnosis, while the drives are open: where recovery systems and boot configurations are."""
    for x in scan.storage.volumes:
        if not x.root or not x.disk:
            continue
        for folder in ("Recovery/WindowsRE", "Windows/System32/Recovery") if x.fs.type == "ntfs" else ():
            if x.root.size(f"{folder}/Winre.wim"):
                scan.places.append(("recovery", x.name, folder))
        for rel in winmedia.INSTALL:
            if x.root.size(rel):
                scan.places.append(("media", x.name, rel))
        if x.part and not x.behind and x.root.size(winboot.store_path(x.disk.table.kind == "gpt")):
            scan.places.append(("store", x.name, ""))


@contextlib.contextmanager
def _opened(scan: Scan) -> Iterator[Storage]:
    """The PC's drives once more, read-only: a diagnosis closes them when it's done."""
    storage = Scan(scan.images, scan.firmware, keys=scan.keys).storage
    try:
        storage.discover()
        storage.mount_all()
        yield storage
    finally:
        storage.close()


def _recovery_system(scan: Scan, v: Volume) -> Optional[Tuple[str, str]]:
    """This PC's recovery system: first the one on the same disk, outside the drive that is to be repaired."""
    volumes, found = {x.name: x for x in scan.storage.volumes}, []
    for kind, name, folder in scan.places:
        x = volumes.get(name)
        if kind == "recovery" and x:
            found.append((x is v, x.disk is not v.disk, bool(x.behind), name, folder))
    return min(found)[3:] if found else None


def _media(scan: Scan, v: Volume) -> List[str]:
    """Windows installation media that could lend their recovery system."""
    return [m["name"] for m in scan.media if m["arch"] == "amd64"] + [name for kind, name, _ in scan.places if kind == "media" and name != v.name]


def _sdi(root: Root) -> Optional[str]:
    """The empty RAM disk that a recovery system needs to start."""
    for path in ("Recovery/WindowsRE/boot.sdi", "Windows/Boot/DVD/EFI/boot.sdi", "Windows/Boot/DVD/PCAT/boot.sdi", "Boot/boot.sdi"):
        if root.read(path, 8) == b"$SDI0001":
            return path
    return None


def _boot_volume(scan: Scan, v: Volume) -> Optional[Volume]:
    """The partition with the boot manager that starts the Windows on `v`."""
    s = next((s for s in scan.systems if s.kind == "windows" and s.volume.name == v.name), None)
    name = s and s.facts.get("boot_volume")
    stores = [n for kind, n, _ in scan.places if kind == "store"]
    here = [x for x in scan.storage.volumes if x.name in stores and x.disk is v.disk]
    return next((x for x in here if x.name == name), here[0] if len(here) == 1 else None)


def jobs(scan: Scan) -> List[Job]:
    """What could be done for each Windows on this PC. Those with a fault such tools can repair come first."""
    out = []
    homes = {s.volume.name: s.name for s in scan.systems if s.kind == "windows"}
    for v in scan.storage.volumes:
        about = {f.id for f in scan.findings if f.volume == v.name}
        if not v.part or not v.disk or v.behind and not bitlocker(v) or v.fs.type != "ntfs":
            continue
        if v.name not in homes and not (about & {"fs.mount_failed", "fs.corrupt"} and v.size > 10 << 30):
            continue                                             # not a Windows, nor a drive that could hold a damaged one
        boot = _boot_volume(scan, v)
        if not boot:
            continue
        tasks = ["chkdsk"]
        if "win.update.pending" in about:
            tasks.append("revert")                               # DISM and sfc refuse to work while an update is unfinished
        elif about & set(FILES) or not about & set(BROKEN_DRIVE):
            tasks += ["store", "sfc"]
        job = Job(v, homes.get(v.name, "the damaged Windows drive"), boot, tasks, bool(_media(scan, v)), _recovery_system(scan, v))
        job.hibernated = "win.hibernated" in about
        job.damaged = bool(about & set(BROKEN_DRIVE))
        job.in_place = bool(_in_place(scan, job))
        if v.behind:
            job.key, job.paused = (scan.keys or {}).get(v.crypt.id, ""), v.crypt.free
        job.reason = bool(about & {*FILES, *BROKEN_DRIVE, "win.update.pending"})
        out.append(job)
    return sorted(out, key=lambda j: not j.reason)


def refusal(scan: Scan, job: Job) -> str:
    """Why this can't be done here, "" if it can."""
    if job.locked and not RECOVERY_KEY.fullmatch(job.key):
        return "Windows' recovery system can open this BitLocker drive only with its 48-digit recovery key, not with a password."
    if not job.recovery and not job.media:
        return "This PC has no Windows recovery system (Winre.wim) that could be used. " + winmedia.HOW
    if (job.volume.disk.table.kind == "gpt") != (scan.firmware == "uefi"):
        return "Start SystemRevive in the same mode (UEFI or BIOS) that this Windows uses."
    # Nothing is written into a BitLocker drive from here, so only the disk as a whole matters then.
    return engine.unsafe(scan, job.volume.disk, None if job.volume.behind else job.volume)


def _in_place(scan: Scan, job: Job) -> Optional[Volume]:
    """The partition with the recovery system, if that can be started where it is: Windows' boot manager must be able to read it,
    and SystemRevive to write to the drive it's on."""
    v = next((v for v in scan.storage.volumes if job.recovery and v.name == job.recovery[0]), None)
    if v and v.part and not v.behind and v.disk.table.kind in ("gpt", "mbr") and not (v.name == job.volume.name and job.damaged):
        return v
    return None


def describe(job: Job) -> List[str]:
    """What the user has to know before agreeing."""
    lines = [f"Windows' own repair tools can work on {job.name} ({job.volume.name}). They do this:", ""]
    lines += [f"{i}. {TASKS[t]}" for i, t in enumerate(job.tasks, 1)]
    whose = "its own Windows recovery system, which gets a script for this until it's done. " if job.recovery else \
        "the recovery system from your Windows installation medium, because it has none of its own. A copy of it is made for this and removed later. "
    lines += ["", f"The PC restarts into {whose}"
              "It works by itself, usually for 5 minutes to an hour, longer on a large or slow disk. Leave the stick in, and don't turn off the PC.",
              "", "! What these tools change can't be taken back with U. If there are files you can't lose, copy them first."]
    if job.media:
        lines.append(("! If that system turns out to be damaged, the one on your Windows installation medium is used. " if job.recovery else "! ")
                     + "SystemRevive can't check whether that medium is genuine. Only go on if it comes from Microsoft.")
    if job.locked and job.in_place:
        lines.append("! The drive is protected with BitLocker. Its recovery key is passed on in two halves: one lies on this stick, the other in the PC's "
                     "recovery system. Alone they are worthless, and both are deleted when it's done. Until then, whoever has the stick and the PC "
                     "could open the drive.")
    elif job.locked:
        lines.append("! The drive is protected with BitLocker. Windows' recovery system may ask for its 48-digit recovery key once more, so have it ready."
                     + (" If it doesn't have to, the key is passed on in two halves, one on this stick and one on the PC. Both are deleted when it's done."
                        if job.media else ""))
    if "chkdsk" in job.tasks:
        lines.append("! On a badly damaged drive, chkdsk can cut off or remove files it can't make sense of.")
    if "revert" in job.tasks:
        lines.append("! Only do this if Windows is stuck on an update or keeps restarting. Otherwise start Windows and let it finish the update.")
    if job.hibernated:
        lines.append("! Windows is hibernated or used Fast Startup. Its saved session will be discarded: "
                     "unsaved work in programs that were open is lost.")
    return lines


# --- before the restart ---------------------------------------------------------------------

def volume_id(v: Volume) -> str:
    """The name Windows gives a partition, whatever drive letter it gets."""
    if v.disk.table.kind == "gpt":
        return f"\\\\?\\Volume{{{v.partuuid.lower()}}}\\"
    start = struct.pack("<Q", v.part.start).hex()
    return f"\\\\?\\Volume{{{int(v.disk.table.disk_id, 16):08x}-0000-0000-{start[:4]}-{start[4:]}}}\\"


def script(job: Job, number: str, entry: str, options: str) -> str:
    steps = []
    if job.hibernated:
        steps.append("del /a /f %W%\\hiberfil.sys >nul 2>&1")
    for i, t in enumerate(job.tasks, 1):
        steps += [f"echo   Step {i} of {len(job.tasks)}: {TASKS[t]} ..."]
        if t in ("store", "sfc"):          # they refuse to work then; chkdsk may just have brought it to light
            steps += [rf'if exist %W%\Windows\WinSxS\pending.xml >>"%S%\status.txt" echo skip {t}& goto after_{t}']
        steps += [f'>>"%S%\\status.txt" echo begin {t}', COMMANDS[t], f'>>"%S%\\status.txt" echo end {t} %errorlevel%']
        steps += [f":after_{t}"] if t in ("store", "sfc") else []
    name = re.sub(r"[^\w .,()-]", "", job.name, flags=re.A)
    text = SCRIPT
    for k, v in {"unlock": UNLOCK if job.locked else "", "unlocking": UNLOCKING if job.locked else "", "name": name,
                 "volume": volume_id(job.volume), "steps": "\n".join(steps), "entry": entry, "options": options,
                 "folder": FOLDER, "id": number}.items():
        text = text.replace("{" + k + "}", v)
    return text


RECOVERY_KEY = re.compile(r"(\d{6}-){7}\d{6}")


def _half(ctx: Context, job: Job, folder: str) -> Dict[str, str]:
    """BitLocker: half of the recovery key goes to the stick, half into the PC's recovery system. The half on the PC is random, and the
    other one is the key plus that, block by block, so either alone says nothing about the key. Both are deleted afterwards."""
    if not job.locked:
        return {}
    pad = [secrets.randbelow(10 ** 6) for _ in range(8)]
    path = os.path.join(ctx.tmp, "key.txt")
    for where, numbers in ((path, pad), (os.path.join(folder, "key.txt"), [(int(b) + p) % 10 ** 6 for b, p in zip(job.key.split("-"), pad)])):
        with open(where, "w", newline="\r\n") as f:
            f.write(" ".join(map(str, numbers)) + "\n")
    return {"/revive/key.txt": path}


def _forget(folder: str) -> None:
    """Delete the half of the key on the stick."""
    path = os.path.join(folder, "key.txt")
    if os.path.exists(path):
        with open(path, "r+b") as f:
            f.write(b"0" * os.path.getsize(path))
            f.flush()
            os.fsync(f.fileno())
        os.unlink(path)


def _wimlib(*argv: str, text: str = "") -> None:
    env = {**os.environ, "WIMLIB_IMAGEX_IGNORE_CASE": "1", "LC_ALL": "C.UTF-8"}
    r = subprocess.run(["wimlib-imagex", *argv], input=text, capture_output=True, text=True, timeout=3600, env=env)
    if r.returncode:
        raise Cannot(f"The copy of the Windows recovery system can't be used: {(r.stderr or r.stdout).strip()[-200:]}")


class Damaged(Cannot):
    """The PC's own recovery system can't be used."""


def _boot_index(wim: str) -> str:
    with open(wim, "rb") as f:
        head = f.read(208)
    if head[:5] != b"MSWIM":
        raise Damaged("This PC's Windows recovery system is damaged. " + winmedia.HOW)
    return str(struct.unpack_from("<I", head, 120)[0] or 1)


def _add_files(wim: str, files: Dict[str, str]) -> None:
    index = _boot_index(wim)
    _wimlib("update", wim, index, text="".join(f"add '{path}' '{to}'\n" for to, path in files.items()))


def _digest(path: str, size: int, head: bytes = b"") -> str:
    """Checksum of the first `size` bytes, with `head` in place of what the file begins with."""
    total = hashlib.sha256(head)
    with open(path, "rb") as f:
        f.seek(len(head))
        left = size - len(head)
        while left > 0:
            data = f.read(min(left, 4 * MIB))
            if not data:
                break
            total.update(data)
            left -= len(data)
    return total.hexdigest()


def _intact(wim: str) -> None:
    _boot_index(wim)
    try:
        _wimlib("verify", wim)
    except Cannot as exc:
        raise Damaged("This PC's Windows recovery system is damaged. " + winmedia.HOW) from exc


def _script_in(ctx: Context, job: Job, files: Dict[str, str]) -> Optional[Dict[str, object]]:
    """Add our script to the PC's recovery system, on the trial copy. Returns what is needed to take it out, None if it won't fit."""
    name, folder = job.recovery
    v = ctx.volume(name)
    with ctx.mounted(v) as root:
        sdi, wim = _sdi(root), root.resolve(f"{folder}/Winre.wim")
        if not sdi or not wim or root.free()[0] < 64 * MIB:
            return None
        with open(wim, "rb") as f:
            head = f.read(208)
        old = {"volume": volume_id(v), "path": f"{folder}/Winre.wim", "sdi": sdi, "size": os.path.getsize(wim), "head": head.hex(),
               "sha256": ""}
        old["sha256"] = _digest(wim, old["size"])
        _intact(wim)
        _add_files(wim, files)
        if _digest(wim, old["size"], head) != old["sha256"]:
            raise Cannot("The script can't be added to this Windows recovery system in a way that could be taken back.")
        return old


def _script_out(ctx: Context, old: Dict[str, object]) -> None:
    v = next((v for v in ctx.storage.volumes if v.part and v.disk and volume_id(v) == old["volume"]), None)
    if not v:
        raise Cannot("The drive with the Windows recovery system wasn't found.")
    if old.get("lent"):                                          # from an installation medium: a folder of ours
        with ctx.mounted(v) as root:
            folder = root.resolve(old["lent"])
            if folder:
                for name in ("winre.wim", "boot.sdi"):
                    path = os.path.join(folder, name)
                    if os.path.exists(path):
                        with open(path, "r+b") as f:             # what was added is at the end, maybe with half of a key
                            size = os.path.getsize(path)
                            f.seek(max(0, size - 16 * MIB))
                            f.write(b"\0" * min(size, 16 * MIB))
                            f.flush()
                            os.fsync(f.fileno())
                        os.unlink(path)
                os.rmdir(folder)
        return
    with ctx.mounted(v) as root:
        wim, head, size = root.resolve(old["path"]), bytes.fromhex(old["head"]), old["size"]
        if not wim or os.path.getsize(wim) < size or _digest(wim, size, head) != old["sha256"]:
            raise Cannot("The Windows recovery system was changed since.")
        with open(wim, "r+b") as f:
            f.seek(size)                                         # may hold half of a key
            f.write(b"\0" * (os.path.getsize(wim) - size))
            f.seek(0)
            f.write(head)
            f.truncate(size)
            f.flush()
            os.fsync(f.fileno())
        if os.path.getsize(wim) != size or _digest(wim, size) != old["sha256"]:
            raise Cannot("The Windows recovery system couldn't be put back.")


def _room_for(ctx: Context, job: Job) -> List[Tuple[Volume, int]]:
    """(partition, what has to stay free on it) where a borrowed recovery system can go: the Windows drive if it's in order and Windows'
    boot manager can read it, else another partition of that disk, usually the small one that Windows makes for its recovery system."""
    out = []
    for v in ctx.storage.volumes:
        if v.part and v.disk and not v.behind and v.fs.type == "ntfs" and not v.fs.damaged and v.disk.name == job.volume.disk.name:
            if v.name != job.volume.name:
                out.append((v, 32 * MIB))
            elif not job.damaged:
                out.insert(0, (v, SPARE_ROOM))
    return out


def _lend_recovery(ctx: Context, job: Job, base: str, files: Dict[str, str], half: Callable[[], Dict[str, str]], number: str,
                   progress: Callable[[str], None]) -> Dict[str, object]:
    """The PC has no usable recovery system: take the one from the user's installation medium. It goes to the PC's disk if possible,
    because some PCs switch on their USB sticks only when they start from one; else to the stick."""
    progress("Taking a recovery system from the Windows installation medium")
    with winmedia.for_repair(ctx, job.volume.name) as media:
        m, index = next(((m, m.recovery()) for m in media if m.recovery()), (None, ""))
        if not m:
            raise Cannot("There's no Windows recovery system (Winre.wim) that could be used. " + winmedia.HOW)
        try:
            size = m.recovery_size(index)
            folder = f"SystemRevive-{number}"
            for v, spare in _room_for(ctx, job) if size and memory_free() > 2 * size + 512 * MIB else []:
                with contextlib.suppress(Unclean):
                    with ctx.mounted(v) as root:
                        if root.free()[0] > size + spare:
                            os.mkdir(os.path.join(root.path, folder))
                            _lend(m, index, os.path.join(root.path, folder), {**files, **half()})
                            return {"volume": volume_id(v), "path": f"{folder}/winre.wim", "sdi": f"{folder}/boot.sdi", "lent": folder}
            if shutil.disk_usage(base).free < size + 200 * MIB:
                raise Cannot(f"The stick needs {size // MIB + 200} MB of free space for the Windows recovery system.")
            _lend(m, index, os.path.join(base, FOLDER), files)
            return {}
        except winmedia.Unusable as exc:
            raise Cannot(f"The Windows installation medium can't be read: {exc}") from exc


def _lend(m: winmedia.Medium, index: str, folder: str, files: Dict[str, str]) -> None:
    target = os.path.join(folder, "winre.wim")
    sdi = m.copy_recovery(index, target)
    if sdi[:8] != b"$SDI0001":
        raise Cannot("The Windows installation medium has no file boot.sdi.")
    with open(os.path.join(folder, "boot.sdi"), "wb") as f:
        f.write(sdi)
    _add_files(target, files)
    os.sync()
    _wimlib("verify", target)


def _copy_recovery(ctx: Context, job: Job, base: str, files: Dict[str, str], progress: Callable[[str], None]) -> None:
    """The PC's recovery system goes to the stick, with our script in it. Read through the trial copy: that holds the disk."""
    name, folder = job.recovery
    target = os.path.join(base, FOLDER, "winre.wim")
    if os.path.exists(target):
        os.unlink(target)                                        # ours, from an earlier hand-off
    progress("Copying this PC's Windows recovery system to the stick")
    sdi = None
    with ctx.mounted(ctx.volume(name), write=False) as root:
        source = root.resolve(f"{folder}/Winre.wim")
        if not source:
            raise Cannot("This PC's Windows recovery system can't be read.")
        size = os.path.getsize(source)
        _intact(source)
        if shutil.disk_usage(base).free < size + 200 * MIB:
            raise Cannot(f"The stick needs {size // MIB + 200} MB of free space for a copy of the Windows recovery system.")
        shutil.copyfile(source, target)
        sdi = _sdi(root) and root.read(_sdi(root), 16 * MIB)
    for other in {job.volume.name, job.boot.name} - {name}:
        if not sdi:
            try:
                with ctx.mounted(ctx.volume(other), write=False) as root:
                    sdi = _sdi(root) and root.read(_sdi(root), 16 * MIB)
            except Cannot:                                       # perhaps the damaged one
                continue
    if not sdi:
        raise Cannot("A file needed to start the Windows recovery system (boot.sdi) is missing.")
    with open(os.path.join(base, FOLDER, "boot.sdi"), "wb") as f:
        f.write(sdi)
    _add_files(target, files)
    progress("Checking the copy")
    os.sync()
    _wimlib("verify", target)


def _change_store(scan: Scan, boot: Volume, step: Step, change: Optional[Callable[[bcd.Store], None]],
                  first: Callable[[Context], None] = lambda ctx: None, media: str = "") -> Trial:
    """Change the boot configuration (after doing `first`) on a trial copy and diagnose the result, like any repair.
    Commit it, or close it."""
    trial, ctx = Trial(scan), None
    try:
        trial.overlay = Overlay([d for d in scan.storage.disks if d.locked])
        ctx = Context(trial.overlay, scan, step, media)
        ctx.open()
        first(ctx)
        if change:
            _edit_store(ctx, boot, change)
        trial.log += ctx.run_tool.log
        ctx, done = None, ctx
        done.close()
        trial.overlay.refresh()
        trial.after = scan.again(trial.overlay)
        worse = engine._worse(scan, trial.after, step.playbook)
        if worse:
            raise Cannot(f"It was tried on a copy, but caused another problem ({worse}).")
        trial.steps.append(step)
        trial.files = done.files
        return trial
    except Exception as exc:
        if ctx:
            ctx.close()
        trial.close()
        if isinstance(exc, (OverlayError, NotAllowed, OSError, ValueError, KeyError, IndexError, RuntimeError)):
            raise Cannot(f"The boot configuration can't be changed: {type(exc).__name__}: {exc}") from exc
        raise


def _edit_store(ctx: Context, boot: Volume, change: Callable[[bcd.Store], None]) -> None:
    path = winboot.store_path(boot.disk.table.kind == "gpt")
    with ctx.mounted(ctx.volume(boot.name)) as root:
        usable, old = winboot._old(ctx, root, path)
        if not usable:
            raise Cannot("Windows' boot configuration is damaged. Repair it with F first.")
        change(usable)
        usable.save()
        ctx.keep(path, old)
        winboot._remove_logs(root, path)
        with open(os.path.join(ctx.tmp, "old-bcd"), "rb") as f:
            winboot._put(root, path, f.read())


def prepare(scan: Scan, job: Job, base: str, stick: bcd.Place, progress: Callable[[str], None] = lambda text: None) -> str:
    """Everything up to the restart. `base` is the stick's data partition, `stick` how the boot manager finds it.
    Returns what the user has to do, "" if a restart is enough. Raises Cannot; then nothing on the PC was changed."""
    why = refusal(scan, job)
    if why:
        raise Cannot(why)
    number = time.strftime("%Y-%m-%d_%H%M%S", time.gmtime())
    folder = os.path.join(base, FOLDER, number)
    os.makedirs(folder)
    entry, options = "{%s}" % uuid.uuid4(), "{%s}" % uuid.uuid4()
    with open(os.path.join(folder, "repair.cmd"), "w", newline="\r\n") as f:
        f.write(script(job, number, entry, options))
    with open(os.path.join(folder, "winpeshl.ini"), "w", newline="\r\n") as f:
        f.write(STARTER)
    files = {"/revive/repair.cmd": os.path.join(folder, "repair.cmd"),
             "/Windows/System32/winpeshl.ini": os.path.join(folder, "winpeshl.ini")}
    uefi, old = job.volume.disk.table.kind == "gpt", {}
    home = _in_place(scan, job)

    def first(ctx: Context) -> None:
        try:
            if home:
                with contextlib.suppress(Unclean):               # raised before anything was changed
                    old.update(_script_in(ctx, job, {**files, **_half(ctx, job, folder)}) or {})
            if not old:
                _forget(folder)                                  # one half without the other: the user types the key
            if not old and job.recovery:
                _copy_recovery(ctx, job, base, files, progress)
            if job.recovery:
                return
        except Damaged:                                          # noticed before anything was changed
            _forget(folder)
            if not job.media:
                raise
        old.update(_lend_recovery(ctx, job, base, files, lambda: _half(ctx, job, folder), number, progress))

    def change(s: bcd.Store) -> None:
        manager = s.all().get(bcd.MANAGER)
        if not manager:
            raise Cannot("Windows' boot configuration is damaged. Repair it with F first.")
        windows = lambda path: "\\" + str(path).replace("/", "\\")                                        # noqa: E731
        there = next(v for v in scan.storage.volumes if v.part and v.disk and volume_id(v) == old["volume"]) if old else None
        where = (bcd.place_of(there), windows(old["path"]), windows(old["sdi"])) if old else (stick, WIM, SDI)
        bcd.add_ramdisk(s, uefi, *where, NAME, entry, options)
        s.put(manager, SEQUENCE, [entry])
        if job.hibernated:
            s.drop(manager, WAKE_UP)

    progress("Preparing this PC's Windows recovery system, on a trial copy")
    step = Step(Playbook("win.handoff", "Start Windows' own repair tools once", 3, None, boot_chain=True), "win.handoff", job.name,
                job.volume.disk.name, 3)
    try:
        trial = _change_store(scan, job.boot, step, change, first, base)
    except BaseException:
        _forget(folder)
        raise
    info = {"format": 1, "state": "waiting", "time": int(time.time()), "windows": job.name, "volume": volume_id(job.volume),
            "boot": volume_id(job.boot), "tasks": job.tasks, "entry": entry, "options": options, "recovery": old, "key": bool(old) and job.locked}
    _save(folder, info)
    try:
        if uefi:
            trial.firmware.append(("start", job.boot.disk.name, str(job.boot.part.number), job.boot.partuuid.lower()))
        progress("Writing it")
        engine.commit(trial, os.path.join(folder, "undo"))
        problem = trial.problem
    except (undo.CannotWrite, OSError) as exc:
        _forget(folder)
        _save(folder, {**info, "state": "not started"})
        raise Cannot(f"The one-time entry wasn't written: {exc}") from exc
    finally:
        trial.close()
    if uefi and not problem:
        return ""
    if uefi:
        return "In the PC's own start menu (often F12, F11, F8 or Esc right after switching on), choose \"Windows Boot Manager\"."
    return "If SystemRevive's start menu comes up next, choose \"Boot the first internal disk\" there."


# --- after the restart ----------------------------------------------------------------------

def _save(folder: str, info: Dict) -> None:
    undo._put(os.path.join(folder, "job.json"), json.dumps(info, indent=1).encode())


def folders(base: str) -> List[str]:
    """Hand-offs on this stick, newest first."""
    top = os.path.join(base, FOLDER)
    try:
        return [os.path.join(top, n) for n in sorted(os.listdir(top), reverse=True) if os.path.exists(os.path.join(top, n, "job.json"))]
    except OSError:
        return []


def _text(folder: str, name: str) -> str:
    try:
        with open(os.path.join(folder, name), "rb") as f:
            data = f.read(64 * MIB)
    except OSError:
        return ""
    if data[:2] == b"\xff\xfe" or data[1:2] == b"\0":
        return data.decode("utf-16-le", "replace").lstrip("\ufeff")
    return data.decode("utf-8", "replace")


def results(folder: str, tasks: List[str]) -> List[Dict[str, object]]:
    """What each tool did: {"task", "ok", "code", "text"}. Goes by exit codes and logs, which don't depend on Windows' language."""
    status, out = _text(folder, "status.txt").split("\n"), []
    begun = {l.split()[1] for l in status if l.startswith("begin ") and len(l.split()) > 1}
    skipped = {l.split()[1] for l in status if l.startswith("skip ") and len(l.split()) > 1}
    ended = {l.split()[1]: int(l.split()[2]) for l in status if re.match(r"end \w+ -?\d+\s*$", l)}
    for t in tasks:
        code = ended.get(t)
        if t in skipped:
            out.append({"task": t, "ok": False, "code": None, "text": f"{_tool(t)} didn't run, because Windows has an unfinished update. "
                        "Start Windows to let it finish, or press W again to take the update back."})
            continue
        if code is None:
            text = "was cut off before it was done." if t in begun else "didn't run."
            out.append({"task": t, "ok": False, "code": None, "text": f"{_tool(t)} {text}"})
            continue
        ok, text = _meaning(t, code, folder)
        out.append({"task": t, "ok": ok, "code": code, "text": text})
    return out


def _tool(task: str) -> str:
    return {"chkdsk": "chkdsk", "sfc": "sfc"}.get(task, "DISM")


def _hex(code: int) -> str:
    return f"0x{code & 0xffffffff:08x}" if code < 0 or code > 0xffff else str(code)


def _meaning(task: str, code: int, folder: str) -> Tuple[bool, str]:
    if task == "chkdsk":
        return {0: (True, "chkdsk checked the drive and found no errors."),
                1: (True, "chkdsk found errors in the drive's file system and corrected them."),
                2: (True, "chkdsk checked the drive and tidied it up."),
                }.get(code, (False, "chkdsk couldn't check the drive, or couldn't correct all errors."))
    if task == "revert":
        if code:
            return False, f"DISM couldn't take back the unfinished update (error {_hex(code)})."
        return True, "The unfinished update is marked to be taken back. Windows does that at its next start, which can take a while."
    if task == "store":
        if code:
            return False, f"DISM couldn't repair Windows' store of its own files (error {_hex(code)})." + \
                (" It has no good copy of some files. They can come from a Windows installation medium: see the list of results." if code & 0xffffffff in (0x800f081f, 0x800f0906, 0x800f0907, 0x800f0915) else "")
        return True, "DISM checked Windows' store of its own files. It is in order now."
    log = _text(folder, "sfc.log")
    # These words are English in every Windows: "[SR] Repairing file \??\C:\Windows\System32\\notepad.exe from store"
    back = {re.sub(r"\\+", r"\\", m.group(1)) for m in re.finditer(r"\[SR\] Repairing file (?:\\\?\?\\)?(?:\w:)?(\S.*?) from store", log)}
    lost = {m.group(1) for m in re.finditer(r"\[SR\] Cannot repair member file \[l:[^\]]*\][\"']?([^\"',\r\n]{1,80})", log)}
    back = sorted((p for p in back if p.rsplit("\\", 1)[-1].lower() not in {n.lower() for n in lost}), key=str.lower)
    lost = sorted(lost, key=str.lower)
    few = lambda some: ", ".join(some[:8]) + (f" and {len(some) - 8} more" if len(some) > 8 else "")       # noqa: E731
    if lost:
        return False, f"sfc couldn't repair these Windows files: {few(lost)}."
    if code:
        return False, f"sfc couldn't check the Windows files (error {_hex(code)})."
    return True, f"sfc replaced damaged Windows files: {few(back)}." if back else "sfc checked all Windows files. They are in order now."


def lost_files(base: str) -> Dict[str, Dict[str, Set[str]]]:
    """Files that Windows' tools couldn't repair the last time, by partition (volume_id). The next diagnosis looks whether they still are."""
    out: Dict[str, Dict[str, Set[str]]] = {}
    for folder in folders(base):
        try:
            with open(os.path.join(folder, "job.json"), encoding="utf-8") as f:
                volume = str(json.load(f)["volume"])
        except (OSError, ValueError, KeyError):
            continue
        log = _text(folder, "dism-store.log")
        if log and volume not in out:
            out[volume] = winstore.lost_files(log)
    return out


def finish(scan: Scan, base: str, progress: Callable[[str], None] = lambda text: None) -> Optional[Dict]:
    """After the restart: what happened, for the report, or None if nothing was handed over. Cleans up."""
    for folder in folders(base):
        try:
            with open(os.path.join(folder, "job.json"), encoding="utf-8") as f:
                info = json.load(f)
        except (OSError, ValueError):
            continue
        if info.get("format") != 1 or info.get("state") != "waiting":
            continue
        boot = next((v for v in scan.storage.volumes if v.part and v.disk and not v.behind and v.disk.table.kind in ("gpt", "mbr")
                     and (v.partuuid if v.disk.table.kind == "gpt" else v.disk.table.disk_id) and volume_id(v) == info["boot"]), None)
        if not boot:
            continue                                             # another PC's
        ran, notes = "started" in _text(folder, "status.txt"), []
        left, waiting = _left(scan, boot, info)
        if waiting and not ran:
            return {"windows": info["windows"], "waiting": True, "results": [], "notes": [
                "Windows' own tools haven't run yet. Leave the stick in, restart, and choose the internal disk to start from."]}
        if left or info["recovery"]:
            notes += _clean_up(scan, boot, info, folder, progress, left)
        for s in undo.sessions(os.path.join(folder, "undo")):
            order = {k: v for k, v in s.info["firmware"].items() if k.startswith("BootOrder")}
            if s.info["state"] == "done" and order and len(order) == len(s.info["firmware"]):      # else Windows got a new entry
                try:
                    undo.restore_firmware(order)
                except undo.CannotWrite:
                    notes.append("The PC still looks for this stick first when it starts. You can change that in its UEFI settings.")
            if s.info["state"] == "done":
                s._state("finished")
        for name in ("winre.wim", "boot.sdi"):                   # our copy, if there is one; the PC keeps its own
            try:
                os.unlink(os.path.join(base, FOLDER, name))
            except OSError:
                pass
        _forget(folder)
        shut = "locked" in _text(folder, "status.txt").split()
        done = results(folder, info["tasks"]) if ran and not shut else []
        if shut:
            notes.insert(0, "The BitLocker drive couldn't be opened in Windows' recovery system, so Windows' own tools didn't run. Nothing was repaired.")
        if not ran:
            notes.insert(0, "The PC didn't start its Windows recovery system, so Windows' own tools didn't run. Nothing was repaired.")
            if not info["recovery"] and boot.disk.table.kind == "gpt":      # it was on the stick
                notes.append("If the error code was 0xc000000e, this PC doesn't switch on USB sticks when it starts from its own disk. Press W again. "
                             "At the restart, choose this stick in the PC's start menu (often F12, F11, F8 or Esc). Then choose \"Utilities\" and "
                             "\"Boot the first internal disk\" in SystemRevive's menu.")
        info.update(state="done" if ran else "failed", results=done)
        _save(folder, info)
        return {"windows": info["windows"], "waiting": False, "results": done, "notes": notes,
                "logs": f"{FOLDER}/{os.path.basename(folder)} on this stick"}
    return None


def _left(scan: Scan, boot: Volume, info: Dict) -> Tuple[bool, bool]:
    """(our entry is still in the boot configuration, it is still to be started once)"""
    with _opened(scan) as storage:
        v = next((v for v in storage.volumes if v.name == boot.name and v.root), None)
        data = v and v.root.read(winboot.store_path(boot.disk.table.kind == "gpt"), 64 * MIB)
    if not data:
        return False, False
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "bcd")
        with open(path, "wb") as f:
            f.write(data)
        try:
            s = bcd.Store(path)
            table = s.all()
            manager = s.elements(table[bcd.MANAGER]) if bcd.MANAGER in table else {}
        except (ValueError, RuntimeError, OSError):
            return False, False
    return info["entry"] in table or info["options"] in table, \
        info["entry"] in table and info["entry"] in [str(x).lower() for x in manager.get(SEQUENCE) or []]


def _clean_up(scan: Scan, boot: Volume, info: Dict, folder: str, progress, left: bool) -> List[str]:
    """Take out what prepare() put in: the one-time entry, if it's `left`, and the script in the recovery system."""
    def change(s: bcd.Store) -> None:
        for guid in (info["entry"], info["options"]):
            s.remove(guid)
        manager = s.all().get(bcd.MANAGER)
        if manager and s.elements(manager).get(SEQUENCE) == [info["entry"]]:
            s.drop(manager, SEQUENCE)

    def first(ctx: Context) -> None:
        if info["recovery"]:
            _script_out(ctx, info["recovery"])

    progress("Putting this PC's Windows recovery system back as it was")
    step = Step(Playbook("win.handoff.remove", "Take SystemRevive's script out of the recovery system", 1, None), "win.handoff", info["windows"],
                boot.disk.name, 1)
    trial, memory = None, None
    try:
        if info.get("key"):
            # What is taken out holds half of the recovery key. The way back stays in memory, so that half never gets to the stick, where
            # the other one was.
            os.makedirs("/run/revive", exist_ok=True)
            memory = tempfile.mkdtemp(prefix="back-", dir="/run/revive")
            trial = _change_store(scan, boot, step, None, first)
            engine.commit(trial, memory)
            if not left:
                return []
            scan, first = scan.again(), lambda ctx: None
        trial = _change_store(scan, boot, step, change if left else None, first)
        engine.commit(trial, os.path.join(folder, "undo"))
        return []
    except (Cannot, undo.CannotWrite, OSError) as exc:
        if info["recovery"].get("lent"):
            return [f"The folder {info['recovery']['lent']} is still on the Windows drive ({exc}). You can delete it in Windows."]
        return [f"SystemRevive's script is still in this PC's recovery system ({exc}). Without this stick the recovery system "
                "works as it always did."]
    finally:
        if trial:
            trial.close()
        if memory:
            shutil.rmtree(memory, ignore_errors=True)


def report_lines(r: Dict) -> List[str]:
    """For the report and the screen."""
    if not r:
        return []
    out = [f"Windows' own repair tools ({r['windows']}):"]
    out += [f"  {'-' if x['ok'] else '!'} {x['text']}" for x in r["results"]] + [f"  {n}" for n in r["notes"]]
    if r.get("logs") and r["results"]:
        out.append(f"  Their logs: {r['logs']}")
    return out + [""]
