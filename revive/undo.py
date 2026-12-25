"""Writes a repair to the disk, and takes it back (PLAN.md §9).

Before the first write, the old contents of every place that will change are
saved and read back. A session folder holds

    manifest.json      what, when, which disk, how far it got
    disk-N.old         old contents, one run after another
    disk-N.crc         checksums of the new contents, one per 512 bytes
    files/             readable copies of settings files that were changed

With those two, every sector can be recognised as old, new or something else.
That makes undo exact, lets it clean up after a power cut in the middle, and
keeps it from destroying anything a system wrote after the repair.
"""
from __future__ import annotations

import array
import hashlib
import json
import os
import shutil
import subprocess
import time
import zlib
from typing import Callable, Dict, List, Optional, Tuple

from revive import __version__
from revive.overlay import Change
from revive.storage import Disk, _sys

SECTOR = 512
MIB = 1 << 20


class CannotWrite(RuntimeError):
    """The repair or undo was not carried out; the text says why."""


# --- the only code that writes to a rescued disk ----------------------------------

class _Target:
    """A disk opened for writing. The kernel lock is lifted only while open."""

    def __init__(self, disk: Disk):
        self.disk = disk
        self.node = disk.path or disk.dev

    def __enter__(self) -> "_Target":
        if not self.disk.path:
            subprocess.run(["blockdev", "--setrw", self.node], check=True, capture_output=True)
        try:
            self.fd = os.open(self.node, os.O_RDWR | (0 if self.disk.path else os.O_EXCL))
        except OSError as exc:
            self._lock()
            raise CannotWrite(f"{self.disk.name} can't be opened for writing: {exc.strerror}") from exc
        return self

    def __exit__(self, *exc) -> None:
        try:
            os.fsync(self.fd)
        finally:
            os.close(self.fd)
            self._lock()

    def _lock(self) -> None:
        if not self.disk.path:
            import glob
            name = os.path.basename(self.node)
            for node in [self.node] + [f"/dev/{os.path.basename(p)}" for p in glob.glob(f"/sys/block/{name}/{name}*")]:
                subprocess.run(["blockdev", "--flushbufs", node], capture_output=True)
                subprocess.run(["blockdev", "--setro", node], capture_output=True)
            subprocess.run(["blockdev", "--rereadpt", self.node], capture_output=True)
            for p in glob.glob(f"/sys/block/{name}/{name}*"):      # partitions may be new now
                subprocess.run(["blockdev", "--setro", f"/dev/{os.path.basename(p)}"], capture_output=True)

    def write(self, off: int, data: bytes) -> None:
        view = memoryview(data)
        while view:
            n = os.pwrite(self.fd, view, off)
            view, off = view[n:], off + n


def _read(node: str, off: int, n: int) -> bytes:
    fd = os.open(node, os.O_RDONLY)
    try:
        out = b""
        while len(out) < n:
            part = os.pread(fd, n - len(out), off + len(out))
            if not part:
                break
            out += part
        return out
    finally:
        os.close(fd)


def _fresh(disk: Disk) -> None:
    """Forget cached contents, so the next read comes from the disk."""
    if not disk.path:
        subprocess.run(["blockdev", "--flushbufs", disk.dev], capture_output=True)


def _crcs(data: bytes) -> array.array:
    return array.array("I", (zlib.crc32(data[i:i + SECTOR]) for i in range(0, len(data), SECTOR)))


def _put(path: str, data: bytes) -> None:
    with open(path + ".tmp", "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".tmp", path)


# --- a session ----------------------------------------------------------------------

class Session:
    def __init__(self, folder: str, info: Dict):
        self.folder, self.info = folder, info

    @classmethod
    def load(cls, folder: str) -> "Session":
        with open(os.path.join(folder, "manifest.json"), encoding="utf-8") as f:
            info = json.load(f)
        if info.get("format") != 1:
            raise CannotWrite("this backup was made by a different version")
        return cls(folder, info)

    def _state(self, state: str) -> None:
        self.info["state"] = state
        self._save()

    def _save(self) -> None:
        _put(os.path.join(self.folder, "manifest.json"), json.dumps(self.info, indent=1).encode())
        fd = os.open(self.folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        except OSError:
            pass                                   # not every file system can
        finally:
            os.close(fd)

    # -- making one --

    @classmethod
    def prepare(cls, base: str, changes: List[Change], steps: List[Dict],
                files: Optional[Dict[str, bytes]] = None) -> "Session":
        """Save everything needed to take the changes back. Writes nothing to the disks."""
        need = sum(c.bytes for c in changes) * 102 // 100 + sum(map(len, (files or {}).values())) + 4 * MIB
        os.makedirs(base, exist_ok=True)
        if shutil.disk_usage(base).free < need:
            raise CannotWrite(f"the backup needs {need // MIB} MB, but there's less free space")
        stamp = time.strftime("%Y-%m-%d_%H%M%S", time.gmtime())
        folder = next(p for p in (os.path.join(base, stamp + (f"-{i}" if i else "")) for i in range(1000))
                      if not os.path.exists(p))
        os.makedirs(folder)
        info: Dict = {"format": 1, "version": __version__, "time": int(time.time()), "state": "preparing",
                      "steps": steps, "disks": [], "firmware": {}}
        for i, c in enumerate(changes):
            node, digest = c.disk.path or c.disk.dev, hashlib.sha256()
            crcs = array.array("I")
            with open(os.path.join(folder, f"disk-{i}.old"), "wb") as f:
                for off, n in c.runs:
                    old = _read(node, off, n)
                    if len(old) != n:
                        raise CannotWrite(f"{c.disk.name} can't be read at {off}")
                    f.write(old)
                    digest.update(old)
                    crcs.extend(_crcs(c.new(off, n)))
                f.flush()
                os.fsync(f.fileno())
            _put(os.path.join(folder, f"disk-{i}.crc"), crcs.tobytes())
            info["disks"].append({"name": c.disk.name, "model": c.disk.model, "serial": c.disk.serial,
                                  "size": c.disk.size, "runs": c.runs, "sha256": digest.hexdigest()})
        for name, data in (files or {}).items():
            path = os.path.join(folder, "files", *[p for p in name.replace("\\", "/").split("/") if p not in ("", "..", ".")])
            os.makedirs(os.path.dirname(path), exist_ok=True)
            _put(path, data)
        s = cls(folder, info)
        s._state("prepared")
        for i in range(len(changes)):
            s._old(i)                              # read back: a bad stick must be noticed now
        return s

    def _old(self, i: int) -> bytes:
        with open(os.path.join(self.folder, f"disk-{i}.old"), "rb") as f:
            data = f.read()
        if hashlib.sha256(data).hexdigest() != self.info["disks"][i]["sha256"]:
            raise CannotWrite("the backup of the old contents is damaged")
        return data

    def commit(self, changes: List[Change], guards: Callable[[Disk], List[Tuple[int, int]]]) -> None:
        """Write the repair. On any error the old contents are put back."""
        self._state("writing")
        try:
            for c in changes:
                with _Target(c.disk) as t:
                    # The start of the disk goes last: until then the PC sees the old layout.
                    for off, n in sorted(c.runs, key=lambda r: (r[0] < MIB, r[0])):
                        t.write(off, c.new(off, n))
                _fresh(c.disk)
                for off, n in c.runs:
                    if _read(c.disk.path or c.disk.dev, off, n) != c.new(off, n):
                        raise CannotWrite(f"{c.disk.name} didn't keep what was written")
        except (OSError, CannotWrite, subprocess.SubprocessError) as exc:
            try:
                self._restore({i: c.disk for i, c in enumerate(changes)})
                self._state("undone")
            except (OSError, CannotWrite, subprocess.SubprocessError) as second:
                raise CannotWrite(f"{exc}. Putting the old contents back failed too ({second}). "
                                  f"The backup is in {self.folder}") from exc
            raise CannotWrite(f"{exc}. The old contents were put back") from exc
        for i, c in enumerate(changes):
            node = c.disk.path or c.disk.dev
            self.info["disks"][i]["guards"] = [
                [off, n, hashlib.sha256(_read(node, off, n)).hexdigest()] for off, n in guards(c.disk)]
        self._state("done")

    # -- taking it back --

    def _compare(self, i: int, disk: Disk) -> int:
        """Sectors that hold neither the old nor the new contents."""
        node, old, pos = disk.path or disk.dev, self._old(i), 0
        with open(os.path.join(self.folder, f"disk-{i}.crc"), "rb") as f:
            new = array.array("I", f.read())
        other = 0
        for off, n in self.info["disks"][i]["runs"]:
            now = _read(node, off, n)
            if len(now) != n:
                raise CannotWrite(f"{disk.name} can't be read")
            for k in range(0, n, SECTOR):
                sector = now[k:k + SECTOR]
                if sector != old[pos + k:pos + k + SECTOR] and zlib.crc32(sector) != new[(pos + k) // SECTOR]:
                    other += 1
            pos += n
        return other

    def _restore(self, disks: Dict[int, Disk]) -> None:
        for i, disk in disks.items():
            old, pos = self._old(i), 0
            with _Target(disk) as t:
                for off, n in self.info["disks"][i]["runs"]:
                    t.write(off, old[pos:pos + n])
                    pos += n
            _fresh(disk)
            pos = 0
            for off, n in self.info["disks"][i]["runs"]:
                if _read(disk.path or disk.dev, off, n) != old[pos:pos + n]:
                    raise CannotWrite(f"{disk.name} didn't keep what was written")
                pos += n

    @property
    def interrupted(self) -> bool:
        """Writing or undoing was cut off, for example by a power failure."""
        return self.info["state"] in ("writing", "undoing")

    def match(self, disks: List[Disk]) -> Dict[int, Disk]:
        """Which of the PC's disks this session belongs to."""
        out = {}
        for i, want in enumerate(self.info["disks"]):
            fits = [d for d in disks if d.size == want["size"] and (d.path or (d.serial, d.model) == (want["serial"], want["model"]))
                    and d not in out.values()]
            fits = [d for d in fits if not self._compare(i, d)] if len(fits) > 1 else fits
            if len(fits) != 1:
                raise CannotWrite(f"the disk this belongs to ({want['model'] or want['name']}) wasn't found")
            out[i] = fits[0]
        return out

    def undo(self, disks: List[Disk]) -> None:
        if self.info["state"] not in ("done", "writing", "undoing"):
            raise CannotWrite("this repair was already undone" if self.info["state"] == "undone"
                              else "nothing was written in this session")
        found = self.match(disks)
        used = "The disk was used since the repair. Undoing it now could damage files, so nothing was changed"
        if os.path.isdir(os.path.join(self.folder, "files")):
            used += f". Copies of changed settings files are in {os.path.join(self.folder, 'files')}"
        for i, disk in found.items():
            if self._compare(i, disk):
                raise CannotWrite(used)
            if not self.interrupted:
                for off, n, want in self.info["disks"][i].get("guards", []):
                    if hashlib.sha256(_read(disk.path or disk.dev, off, n)).hexdigest() != want:
                        raise CannotWrite(used)
        self._state("undoing")
        self._restore(found)
        restore_firmware(self.info["firmware"])
        self._state("undone")


def sessions(base: str) -> List[Session]:
    """All readable sessions, newest first."""
    out = []
    try:
        names = sorted(os.listdir(base), reverse=True)
    except OSError:
        return []
    for name in names:
        try:
            out.append(Session.load(os.path.join(base, name)))
        except (OSError, ValueError, CannotWrite):
            continue
    return out


# --- UEFI boot entries ----------------------------------------------------------------

EFIVARS = "/sys/firmware/efi/efivars"
GLOBAL = "8be4df61-93ca-11d2-aa0d-00e098032b8c"


def firmware_vars() -> Dict[str, str]:
    """BootOrder and all Boot#### variables, as hex."""
    import re
    out = {}
    try:
        for name in os.listdir(EFIVARS):
            if re.fullmatch(rf"Boot(Order|[0-9A-F]{{4}})-{GLOBAL}", name):
                with open(os.path.join(EFIVARS, name), "rb") as f:
                    out[name] = f.read().hex()
    except OSError:
        pass
    return out


def firmware_diff(before: Dict[str, str], after: Dict[str, str]) -> Dict[str, List[Optional[str]]]:
    return {k: [before.get(k), after.get(k)] for k in sorted({*before, *after}) if before.get(k) != after.get(k)}


def restore_firmware(diff: Dict[str, List[Optional[str]]]) -> None:
    """Put boot entries back, but only those nobody changed again."""
    now = firmware_vars()
    for name, (old, new) in diff.items():
        if now.get(name) != new:
            continue
        path = os.path.join(EFIVARS, name)
        try:
            subprocess.run(["chattr", "-i", path], capture_output=True)
            if old is None:
                os.unlink(path)
            else:
                with open(path, "wb", buffering=0) as f:
                    f.write(bytes.fromhex(old))
        except OSError as exc:
            raise CannotWrite(f"the disks were restored, but not the firmware's boot entry {name[:8]}: {exc}") from exc


def disk_list(images: Optional[List[str]] = None) -> List[Disk]:
    """This PC's disks (or image files), only to match a session against."""
    from revive.runner import Runner
    from revive.storage import Storage
    if images:
        return [Disk(os.path.basename(p), p, os.path.getsize(p), path=os.path.abspath(p), bus="image") for p in images]
    st = Storage(Runner())
    st._live_disks()
    return [d for d in st.disks if _sys(f"/sys/block/{d.name}/size")]
