"""Recognise file systems from their on-disk structures, and tell a damaged
one (main superblock gone, backup still there) from an empty partition.

Reads only; no mount and no external tool involved.
"""
from __future__ import annotations

import os
import struct
import uuid
from dataclasses import dataclass, field
from typing import BinaryIO, Dict, Optional


@dataclass
class FsInfo:
    type: str = ""                 # ext4, ntfs, vfat, xfs, btrfs, swap, luks, bitlocker, ...
    uuid: str = ""
    label: str = ""
    damaged: str = ""              # what is broken, "" when the superblock is fine
    flags: Dict[str, object] = field(default_factory=dict)


def _at(f: BinaryIO, off: int, n: int) -> bytes:
    if off < 0:
        return b""
    try:
        f.seek(off)
        return f.read(n)
    except (OSError, ValueError):
        return b""


def _ext(sb: bytes) -> Optional[FsInfo]:
    if len(sb) < 1024 or sb[56:58] != b"\x53\xef":
        return None
    compat, incompat = struct.unpack_from("<II", sb, 92)
    state = struct.unpack_from("<H", sb, 58)[0]
    kind = "ext4" if incompat & 0x2C0 else ("ext3" if compat & 4 else "ext2")
    return FsInfo(kind, str(uuid.UUID(bytes=sb[104:120])),
                  sb[120:136].split(b"\0")[0].decode("utf-8", "replace"),
                  flags={"needs_recovery": bool(incompat & 4), "errors": bool(state & 2),
                         "clean": bool(state & 1),
                         "error_count": struct.unpack_from("<I", sb, 0x194)[0],
                         "last_write": struct.unpack_from("<I", sb, 48)[0]})


def _ntfs(bs: bytes) -> Optional[FsInfo]:
    if len(bs) < 512 or bs[3:11] != b"NTFS    ":
        return None
    return FsInfo("ntfs", "%016X" % struct.unpack_from("<Q", bs, 0x48)[0])


def _fat(bs: bytes) -> Optional[FsInfo]:
    if len(bs) < 512 or bs[510:512] != b"\x55\xaa":
        return None
    for off, magic in ((82, b"FAT32   "), (54, b"FAT16   "), (54, b"FAT12   "), (54, b"FAT     ")):
        if bs[off:off + 8] == magic:
            vid = struct.unpack_from("<I", bs, off - 15)[0]
            label = bs[off - 11:off].decode("ascii", "replace").strip()
            return FsInfo("vfat", "%04X-%04X" % (vid >> 16, vid & 0xFFFF),
                          "" if label == "NO NAME" else label)
    return None


def _xfs(sb: bytes) -> Optional[FsInfo]:
    if len(sb) < 120 or sb[:4] != b"XFSB":
        return None
    return FsInfo("xfs", str(uuid.UUID(bytes=sb[32:48])), sb[108:120].split(b"\0")[0].decode("utf-8", "replace"))


def _btrfs(sb: bytes) -> Optional[FsInfo]:
    if len(sb) < 0x22B or sb[0x40:0x48] != b"_BHRfS_M":
        return None
    return FsInfo("btrfs", str(uuid.UUID(bytes=sb[32:48])), sb[0x12B:0x22B].split(b"\0")[0].decode("utf-8", "replace"))


def ntfs_volume_flags(f: BinaryIO) -> Optional[int]:
    """Flags from $Volume (bit 0: dirty), read from MFT record 3."""
    bs = _at(f, 0, 512)
    if _ntfs(bs) is None:
        return None
    bps = struct.unpack_from("<H", bs, 11)[0]
    spc = bs[13] if bs[13] <= 128 else 1 << (256 - bs[13])
    c = struct.unpack_from("<b", bs, 64)[0]
    rec = c * bps * spc if c > 0 else 1 << -c
    if bps not in (512, 1024, 2048, 4096) or not 512 <= rec <= 65536:
        return None
    mft = struct.unpack_from("<Q", bs, 48)[0] * bps * spc
    r = bytearray(_at(f, mft + 3 * rec, rec))
    if len(r) < rec or r[:4] != b"FILE":
        return None
    usa, n = struct.unpack_from("<HH", r, 4)      # undo the sector fixups
    for i in range(1, n):
        r[i * 512 - 2:i * 512] = r[usa + 2 * i:usa + 2 * i + 2]
    off = struct.unpack_from("<H", r, 20)[0]
    while off + 24 < rec:
        kind, length = struct.unpack_from("<II", r, off)
        if kind == 0xFFFFFFFF or length == 0:
            return None
        if kind == 0x70:                          # $VOLUME_INFORMATION
            body = off + struct.unpack_from("<H", r, off + 20)[0]
            return struct.unpack_from("<H", r, body + 10)[0]
        off += length
    return None


def probe(path: str) -> FsInfo:
    try:
        f = open(path, "rb", buffering=0)
    except OSError as exc:
        return FsInfo(damaged=f"cannot be read ({exc.strerror})")
    with f:
        try:
            size = f.seek(0, os.SEEK_END)
        except OSError:
            size = 0
        head = _at(f, 0, 4096)
        if not head:
            return FsInfo(damaged="cannot be read")

        if head[:6] == b"LUKS\xba\xbe":
            return FsInfo("luks", head[168:208].split(b"\0")[0].decode("ascii", "replace"))
        if head[3:11] == b"-FVE-FS-":
            return FsInfo("bitlocker")
        if head[512:520] == b"LABELONE":
            return FsInfo("lvm")
        if head[4086:4096] in (b"SWAPSPACE2", b"SWAP-SPACE"):
            return FsInfo("swap", str(uuid.UUID(bytes=head[1036:1052])),
                          head[1052:1068].split(b"\0")[0].decode("utf-8", "replace"))
        # md 1.2 (4 KiB in) / 1.1 (start); 1.0 and 0.90 live at the end
        for off in (4096, 0, (size // 512 - 16) // 8 * 8 * 512, (size & ~0xFFFF) - 65536):
            sb = _at(f, off, 256)
            if sb[:4] == b"\xfc\x4e\x2b\xa9":
                return FsInfo("raid", str(uuid.UUID(bytes=sb[16:32])))

        ext = _ext(_at(f, 1024, 1024))
        if ext:
            return ext
        ntfs = _ntfs(head)
        if ntfs:
            ntfs.flags["dirty"] = bool((ntfs_volume_flags(f) or 0) & 1)
            return ntfs
        for fs in (_xfs(head), _btrfs(_at(f, 65536, 4096)), _fat(head)):
            if fs:
                return fs
        if _at(f, 32769, 5) == b"CD001":
            return FsInfo("iso9660", label=_at(f, 32808, 32).decode("ascii", "replace").strip())
        if head[3:11] == b"EXFAT   ":
            return FsInfo("exfat", "%08X" % struct.unpack_from("<I", head, 100)[0])

        # No main superblock. Look for the backup copies.
        for off in (32768 * 4096, 8193 * 1024, 16384 * 2048):
            ext = _ext(_at(f, off, 1024))
            # The backup records its own block group; a stray copy doesn't.
            if ext:
                ext.damaged = "main superblock"
                ext.flags["backup_at"] = off
                return ext
        ntfs = _ntfs(_at(f, size - 512, 512))
        if ntfs:
            ntfs.damaged = "boot sector"
            ntfs.flags["backup_at"] = size - 512
            return ntfs
        fat = _fat(_at(f, 6 * 512, 512))
        if fat:
            fat.damaged = "boot sector"
            fat.flags["backup_at"] = 6 * 512
            return fat
        bt = _btrfs(_at(f, 64 << 20, 4096))
        if bt:
            bt.damaged = "main superblock"
            return bt
        if size:      # XFS: a copy starts every allocation group (4 by default)
            ag = (size // 4096 + 3) // 4
            for cand in range(ag, max(ag - 64, 0), -1):
                x = _xfs(_at(f, cand * 4096, 512))
                if x:
                    x.damaged = "main superblock"
                    return x
        return FsInfo(flags={"blank": not any(head)})
