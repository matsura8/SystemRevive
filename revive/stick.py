"""Keeps reports and repair backups on the SystemRevive stick itself (the
REVIVE-DATA partition).

This is the only module that writes to a disk during diagnosis. It writes
solely to the stick we were started from, and only if that disk is, byte for
byte in the places that matter, our own image. Any doubt: no write, and the
report stays in memory.
"""
from __future__ import annotations

import contextlib
import os
import struct
import subprocess
import time
from typing import Dict, Iterator, List, Optional, Tuple

from revive import fsprobe, report
from revive.storage import LABEL, _sys, boot_disk

DATA_LABEL = "REVIVE-DATA"
MIB = 1 << 20
MIN_SIZE = 64 * MIB
MOUNT = "/run/revive/data"


class NoStick(Exception):
    """Why reports can't be saved to the stick, in words for the user."""


def plan(f, size: int) -> Tuple[str, int, int]:
    """Look at a disk and decide: ("use" | "create", start, length) in bytes.

    Raises NoStick unless the disk is our unmodified image, optionally with
    the data partition this module added.
    """
    f.seek(0)
    mbr = f.read(512)
    if len(mbr) < 512 or mbr[510:512] != b"\x55\xaa":
        raise NoStick("the stick has no valid boot sector")
    f.seek(32768)
    pvd = f.read(2048)
    if pvd[1:6] != b"CD001" or pvd[40:72].decode("ascii", "replace").strip() != LABEL:
        raise NoStick("this isn't a stick written from the SystemRevive image")
    image_end = struct.unpack_from("<I", pvd, 80)[0] * 2048
    entries = []
    for i in range(4):
        e = mbr[446 + 16 * i:462 + 16 * i]
        entries.append((e, e[4], *struct.unpack_from("<II", e, 8)))
    for _, _, start, count in entries[:2]:
        image_end = max(image_end, (start + count) * 512)
    if entries[1][1] != 0xEF or any(entries[3][0]):
        raise NoStick("the stick's partition list was changed")

    raw, kind, start, count = entries[2]
    if any(raw):
        if kind == 0x07 and start * 512 >= image_end and (start + count) * 512 <= size:
            return "use", start * 512, count * 512
        raise NoStick("the stick has another partition on it")
    begin = (image_end + 16 * MIB) // (4 * MIB) * (4 * MIB)
    length = min((size - begin) // MIB * MIB, (1 << 32) * 512 - begin - MIB)
    if length < MIN_SIZE:
        raise NoStick("the stick has no free space")
    return "create", begin, length


def add_entry(path: str, start: int, length: int) -> None:
    """Write our partition into the empty third slot of the partition list."""
    entry = struct.pack("<BBBBBBBBII", 0, 0xFE, 0xFF, 0xFF, 0x07, 0xFE, 0xFF, 0xFF, start // 512, length // 512)
    fd = os.open(path, os.O_RDWR)
    try:
        sector = bytearray(os.pread(fd, 512, 0))
        if any(sector[478:494]):
            raise NoStick("the stick's partition list was changed")
        sector[478:494] = entry
        os.pwrite(fd, bytes(sector), 0)
        os.fsync(fd)
    finally:
        os.close(fd)


def _run(*cmd: str) -> None:
    r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
    if r.returncode:
        raise NoStick(f"{cmd[0]} failed: {(r.stderr or r.stdout).strip()[:200]}")


def _partition(name: str, start: int, length: int) -> str:
    """Device node of our partition; checked by position, not by name."""
    sep = "p" if name[-1].isdigit() else ""
    node = f"{name}{sep}3"
    if not os.path.exists(f"/sys/class/block/{node}"):
        _run("partx", "-a", "--nr", "3", f"/dev/{name}")
        subprocess.run(["udevadm", "settle", "--timeout=10"], check=False)
    if (_sys(f"/sys/class/block/{node}/start"), _sys(f"/sys/class/block/{node}/size")) != (str(start // 512), str(length // 512)):
        raise NoStick("the new partition didn't appear")
    return f"/dev/{node}"


def _mounted() -> List[str]:
    """Kernel names of everything that is mounted."""
    with open("/proc/mounts") as f:
        return [os.path.basename(os.path.realpath(line.split()[0])) for line in f if line.startswith("/dev/")]


@contextlib.contextmanager
def _usable(name: str, part: str) -> Iterator[str]:
    """The device to mount for `part`. If a slow stick's partitions weren't there yet, the live system was started from the
    stick as a whole. Linux then refuses to mount any of its partitions, but not a loop device on one."""
    mounted = _mounted()
    if name not in mounted:
        yield part
        return
    if os.path.basename(part) in mounted or subprocess.run(["losetup", "-j", part], capture_output=True, text=True).stdout.strip():
        raise NoStick("the stick's data partition is in use")
    r = subprocess.run(["losetup", "-f", "--show", part], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise NoStick(f"losetup failed: {r.stderr.strip()[:200]}")
    loop = r.stdout.strip()
    try:
        yield loop
    finally:
        os.sync()
        _run("losetup", "-d", loop)
        # The kernel may let go a moment after losetup is done. Until then the next save would find the partition in use.
        end = time.monotonic() + 10
        while os.path.exists(f"/sys/block/{os.path.basename(loop)}/loop/backing_file") and time.monotonic() < end:
            time.sleep(0.01)


@contextlib.contextmanager
def opened(cmdline: str = "") -> Iterator[str]:
    """The data partition's folder, for as long as it's needed. It's closed
    again right after, so the stick can be pulled out at any other time.
    Raises NoStick when there is none."""
    if "revive.nodata" in cmdline.split():
        raise NoStick("saving to the stick is turned off")
    name = boot_disk()
    if not name or name.startswith("sr"):
        raise NoStick("SystemRevive wasn't started from a USB stick")
    if _sys(f"/sys/block/{name}/ro") != "0":
        raise NoStick("the stick is write-protected")
    dev = f"/dev/{name}"
    size = int(_sys(f"/sys/block/{name}/size") or 0) * 512
    if _sys(f"/sys/block/{name}/queue/logical_block_size") != "512":
        raise NoStick("the stick has an unusual sector size")
    with open(dev, "rb", buffering=0) as f:
        action, start, length = plan(f, size)
    if action == "create":
        add_entry(dev, start, length)
    part = _partition(name, start, length)
    fs: Optional[fsprobe.FsInfo] = fsprobe.probe(part)
    if action == "create":
        # Whatever is at this place is left over from before the image was written.
        _run("mkfs.ntfs", "-Q", "-F", "-L", DATA_LABEL, part)
    elif fs.type != "ntfs":
        raise NoStick("the stick's data partition isn't readable")
    os.makedirs(MOUNT, exist_ok=True)
    with _usable(name, part) as dev:
        _run("ntfs-3g", "-o", "rw,nosuid,nodev,noexec", dev, MOUNT)
        try:
            yield MOUNT
        finally:
            os.sync()
            _run("umount", MOUNT)


def position() -> Tuple[int, int]:
    """(disk signature, start of the data partition in bytes): how Windows' boot manager finds the stick."""
    with open(f"/dev/{boot_disk()}", "rb", buffering=0) as f:
        mbr = f.read(512)
    signature, start = struct.unpack_from("<I", mbr, 440)[0], struct.unpack_from("<I", mbr, 446 + 2 * 16 + 8)[0] * 512
    if not signature or not start:
        raise NoStick("Windows' boot manager couldn't find this stick")
    return signature, start


def save(data: Dict, cmdline: str = "") -> str:
    """Save the report; returns where it is. Raises NoStick when it can't."""
    folder = f"reports/{time.strftime('%Y-%m-%d_%H%M%S', time.gmtime(data['started']))}"
    with opened(cmdline) as base:
        try:
            report.save(data, os.path.join(base, folder))
        except OSError as exc:
            raise NoStick(f"writing failed: {exc}") from exc
    return f"{DATA_LABEL}/{folder}/report.html"
