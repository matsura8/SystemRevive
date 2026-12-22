"""Tries repairs without touching the disk (PLAN.md §9).

Every disk gets a copy-on-write layer in memory (a kernel dm-snapshot). Repairs
run on that layer, where any tool can write freely, while the disk itself stays
locked read-only. When the result is good, `finish` says which parts differ, and
undo.py writes just those to the disk. When it isn't, the layer is thrown away.

    disk (read-only) + changes in RAM -> /dev/mapper/revive-N -> /dev/loopN[pM]

The loop device on top gives partitions the kernel names grub-install expects.
"""
from __future__ import annotations

import glob
import os
import shutil
import stat
import struct
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from typing import Dict, Iterator, List, Tuple

from revive.storage import Disk, _sys

CHUNK = 4096                       # smallest unit of change
MIB = 1 << 20
ENV = dict(os.environ, DM_DISABLE_UDEV="1", LC_ALL="C")


class OverlayError(RuntimeError):
    pass


def _sh(*cmd: str) -> str:
    r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60, env=ENV)
    if r.returncode:
        raise OverlayError(f"{cmd[0]}: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout.strip()


def _remove(dm: str) -> None:
    for wait in (0.1,) * 200 + (0,):
        try:
            _sh("dmsetup", "remove", dm)
            return
        except OverlayError:
            if not wait:
                raise
            time.sleep(wait)


def _backing(loop: str) -> str:
    """What a loop device shows, "" if it's free."""
    path = _sys(f"/sys/block/{os.path.basename(loop)}/loop/backing_file")
    return os.path.realpath(path) if path else ""


def make_node(sysdir: str) -> str:
    """/dev node for a block device in sysfs (containers have no udev)."""
    node = f"/dev/{os.path.basename(sysdir)}"
    major, minor = map(int, _sys(f"{sysdir}/dev").split(":"))
    want = os.makedev(major, minor)
    try:
        if os.stat(node).st_rdev == want:
            return node
        os.unlink(node)
    except FileNotFoundError:
        pass
    try:
        os.mknod(node, 0o600 | stat.S_IFBLK, want)
    except FileExistsError:            # udev was faster
        pass
    return node


@dataclass
class Layer:
    disk: Disk
    origin: str                    # read-only device below
    cow: str                       # file holding the changes
    dm: str
    loops: List[str] = field(default_factory=list)
    dev: str = ""                  # writable whole-disk device on top
    nodes: List[str] = field(default_factory=list)


@dataclass
class Change:
    """What a repair changed on one disk."""
    disk: Disk
    runs: List[Tuple[int, int]]            # (offset, length), ascending
    _where: Dict[int, int]                 # chunk on disk -> chunk in the cow file
    _cow: str

    @property
    def bytes(self) -> int:
        return sum(n for _, n in self.runs)

    def new(self, off: int, length: int) -> bytes:
        with open(self._cow, "rb") as f:
            out = []
            for c in range(off // CHUNK, (off + length + CHUNK - 1) // CHUNK):
                f.seek(self._where[c] * CHUNK)
                out.append(f.read(CHUNK))
        return b"".join(out)[:length]


def memory_free() -> int:
    for line in _sys("/proc/meminfo").splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) * 1024
    return 0


class Overlay:
    def __init__(self, disks: List[Disk]):
        self.layers: Dict[str, Layer] = {}
        os.makedirs("/run/revive", exist_ok=True)
        self.dir = tempfile.mkdtemp(prefix="trial-", dir="/run/revive")
        self._mounted = False
        try:
            limit = memory_free() * 6 // 10
            _sh("mount", "-t", "tmpfs", "-o", f"mode=700,size={limit}", "revive", self.dir)
            self._mounted = True
            for i, d in enumerate(disks):
                self._add(d, i, limit)
        except Exception:
            self.close()
            raise

    def _add(self, d: Disk, i: int, limit: int) -> None:
        loops = []
        origin = d.dev
        if d.path:                                   # an image file
            origin = _sh("losetup", "-r", "-f", "--show", d.path)
            loops.append(origin)
        cow = os.path.join(self.dir, f"changes-{i}")
        with open(cow, "wb") as f:
            f.truncate(limit // MIB * MIB)
        layer = Layer(d, origin, cow, f"revive-{os.path.basename(self.dir)[6:]}-{i}", loops)
        self.layers[d.name] = layer
        cowdev = _sh("losetup", "-f", "--show", cow)
        loops.append(cowdev)
        sectors = _sh("blockdev", "--getsz", origin)
        _sh("dmsetup", "create", layer.dm, "--table", f"0 {sectors} snapshot {origin} {cowdev} P {CHUNK // 512}")
        self._attach(layer)

    def _attach(self, layer: Layer) -> None:
        layer.dev = _sh("losetup", "-P", "-b", str(layer.disk.sector), "-f", "--show", f"/dev/mapper/{layer.dm}")
        name = os.path.basename(layer.dev)
        if os.path.exists("/run/udev/control"):
            subprocess.run(["udevadm", "settle", "--timeout=10"], capture_output=True, check=False)
        for wait in (0.2,) * 25 + (0,):
            try:
                layer.nodes = [layer.dev] + [make_node(s) for s in sorted(glob.glob(f"/sys/block/{name}/{name}p*"))]
                return
            except (OSError, ValueError) as exc:         # a partition went away while we looked
                if not wait:
                    raise OverlayError(f"the partitions of the trial copy don't stay ({exc})") from exc
                time.sleep(wait)

    def _detach(self, layer: Layer) -> None:
        if layer.dev:
            self._flush(layer)
            _sh("losetup", "-d", layer.dev)
            # The kernel lets go later if another program is just looking at the device.
            for _ in range(200):
                if not os.path.exists(f"/sys/block/{os.path.basename(layer.dev)}/loop/backing_file"):
                    break
                time.sleep(0.1)
            layer.dev = ""
            for node in layer.nodes[1:]:             # in a container nobody else removes them
                if not os.path.exists(f"/sys/class/block/{os.path.basename(node)}") and os.path.exists(node):
                    os.unlink(node)

    @staticmethod
    def _flush(layer: Layer) -> None:
        """Send everything written so far down to the layer, top to bottom."""
        for node in layer.nodes[1:] + [layer.dev, f"/dev/mapper/{layer.dm}"]:
            if not node or not os.path.exists(node):
                continue
            try:
                _sh("blockdev", "--flushbufs", node)
            except OverlayError:
                # A partition that a new partition table dropped: the kernel has flushed it already.
                if os.path.exists(f"/sys/class/block/{os.path.basename(os.path.realpath(node))}"):
                    raise

    def refresh(self) -> None:
        """Make the kernel read all partition tables again and drop caches."""
        for layer in self.layers.values():
            self._detach(layer)
            self._attach(layer)

    @property
    def devices(self) -> List[str]:
        return [n for l in self.layers.values() for n in l.nodes]

    def used(self) -> int:
        """Bytes of changes so far. Raises when the memory for them ran out."""
        total = 0
        for l in self.layers.values():
            self._flush(l)
            words = _sh("dmsetup", "status", l.dm).split()
            if "/" not in words[3]:
                raise OverlayError("there isn't enough free memory to try this repair")
            total += int(words[3].split("/")[0]) * 512
        return total

    def finish(self) -> List[Change]:
        """Close the layers and list what differs from the disks. The change
        data stays readable until close()."""
        self.used()
        out = []
        for l in self.layers.values():
            self._detach(l)
            _remove(l.dm)
            l.dm = ""
            change = _changes(l)
            if change.runs:
                out.append(change)
        return out

    def close(self) -> None:
        for l in self.layers.values():
            if l.dev and _backing(l.dev) != os.path.realpath(f"/dev/mapper/{l.dm}"):
                l.dev = ""                           # let go already; the number may be another program's by now
            for step in (lambda: self._detach(l),
                         lambda: l.dm and _remove(l.dm)):
                try:
                    step()
                except (OverlayError, OSError):
                    pass
            for loop in l.loops:
                subprocess.run(["losetup", "-d", loop], capture_output=True)
        self.layers = {}
        if self._mounted:
            if subprocess.run(["umount", self.dir], capture_output=True).returncode:
                subprocess.run(["umount", "-l", self.dir], capture_output=True)
            self._mounted = False
        shutil.rmtree(self.dir, ignore_errors=True)


def exceptions(f) -> Iterator[Tuple[int, int]]:
    """(chunk on the disk, chunk in the file) pairs of a dm-snapshot store."""
    f.seek(0)
    magic, valid, version, chunk = struct.unpack("<IIII", f.read(16))
    if magic != 0x70416E53 or version != 1 or chunk * 512 != CHUNK:
        raise OverlayError("the list of changes can't be read")
    if not valid:
        raise OverlayError("there wasn't enough free memory for this repair")
    per_area, area = CHUNK // 16, 0
    while True:
        f.seek((1 + area * (per_area + 1)) * CHUNK)
        block = f.read(CHUNK)
        for old, new in struct.iter_unpack("<QQ", block):
            if not new:
                return
            yield old, new
        if len(block) < CHUNK:
            return
        area += 1


def _changes(l: Layer) -> Change:
    where, runs = {}, []
    with open(l.cow, "rb") as f, open(l.origin, "rb") as disk:
        for old, new in sorted(exceptions(f)):
            off, n = old * CHUNK, min(CHUNK, l.disk.size - old * CHUNK)
            f.seek(new * CHUNK)
            disk.seek(off)
            if n <= 0 or f.read(n) == disk.read(n):
                continue                          # rewritten with the same contents
            where[old] = new
            if runs and runs[-1][0] + runs[-1][1] == off and runs[-1][1] < 4 * MIB:
                runs[-1] = (runs[-1][0], runs[-1][1] + n)
            else:
                runs.append((off, n))
    return Change(l.disk, runs, where, l.cow)
