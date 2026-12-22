"""Partition tables, read straight from the disk.

The kernel hides exactly what matters here (a damaged table simply yields no
partitions), so MBR and both GPT copies are parsed directly.
"""
from __future__ import annotations

import struct
import uuid
import zlib
from dataclasses import dataclass, field
from typing import BinaryIO, List, Optional

ESP = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"
MS_RESERVED = "e3c9e316-0b5c-4db8-817d-f92df00215ae"
MS_BASIC = "ebd0a0a2-b9e5-4433-87c0-68b6b72699c7"
MS_RECOVERY = "de94bba4-06d1-4d40-a16a-bfd50179d6ac"
BIOS_BOOT = "21686148-6449-6e6f-744e-656564454649"
LINUX_SWAP = "0657fd6d-a4ab-43c4-84e5-0933c84b4f4f"
LINUX_FS = "0fc63daf-8483-4772-8e79-3d69d8477de4"
LINUX_ROOT_X64 = "4f68bce3-e8cd-4db1-96e7-fbcaf984b709"
LINUX_TYPES = {LINUX_FS, LINUX_ROOT_X64, "bc13c2ff-59e6-4262-a352-b275fd6f7172",  # /boot
               "933ac7e1-2eb4-4f13-b844-0e14e2aef915"}  # /home

EXTENDED = (0x05, 0x0F, 0x85)


@dataclass
class PartEntry:
    number: int
    start: int            # bytes
    size: int             # bytes
    type: str             # GPT type GUID, or "0x83" for MBR
    uuid: str = ""        # PARTUUID as Linux prints it
    name: str = ""
    active: bool = False

    @property
    def is_esp(self) -> bool:
        return self.type in (ESP, "0xef")

    @property
    def expects_fs(self) -> bool:
        """Should this partition hold a file system or volume we can recognise?"""
        return self.type in LINUX_TYPES or self.type in (
            ESP, MS_BASIC, "0x83", "0x07", "0x0b", "0x0c", "0x06", "0x0e", "0xef")


@dataclass
class PartTable:
    kind: str = "none"                      # none | mbr | gpt
    parts: List[PartEntry] = field(default_factory=list)
    disk_id: str = ""                       # GPT disk GUID or 8-digit MBR signature
    gpt_primary_ok: Optional[bool] = None
    gpt_backup_ok: Optional[bool] = None
    mbr_signature_ok: bool = False
    protective_mbr: bool = False
    boot_code: str = "empty"                # empty | grub | windows | other
    entries_without_signature: bool = False


def _read(f: BinaryIO, off: int, n: int) -> bytes:
    try:
        f.seek(off)
        return f.read(n)
    except (OSError, ValueError):
        return b""


def _guid(b: bytes) -> str:
    return str(uuid.UUID(bytes_le=b))


def _gpt_header(f: BinaryIO, lba: int, ss: int, size: int):
    """Return (disk_guid, entries) when header and entry array check out."""
    raw = _read(f, lba * ss, ss)
    if len(raw) < 92 or raw[:8] != b"EFI PART":
        return None
    hsize, crc = struct.unpack_from("<II", raw, 12)
    if not 92 <= hsize <= ss:
        return None
    if zlib.crc32(raw[:16] + b"\0\0\0\0" + raw[20:hsize]) != crc:
        return None
    my_lba = struct.unpack_from("<Q", raw, 24)[0]
    ent_lba, count, esize, ecrc = struct.unpack_from("<QIII", raw, 72)
    if my_lba != lba or not 128 <= esize <= 4096 or count > 4096:
        return None
    table = _read(f, ent_lba * ss, count * esize)
    if len(table) != count * esize or zlib.crc32(table) != ecrc:
        return None
    parts = []
    for i in range(count):
        e = table[i * esize:(i + 1) * esize]
        if e[:16] == b"\0" * 16:
            continue
        first, last = struct.unpack_from("<QQ", e, 32)
        if last < first or first * ss >= size:
            continue
        parts.append(PartEntry(i + 1, first * ss, (last - first + 1) * ss, _guid(e[:16]),
                               _guid(e[16:32]),
                               e[56:128].decode("utf-16-le", "replace").split("\0")[0]))
    return _guid(raw[56:72]), parts


def _mbr_entries(sector: bytes):
    for i in range(4):
        e = sector[446 + 16 * i:462 + 16 * i]
        start, count = struct.unpack_from("<II", e, 8)
        yield i + 1, e[0], e[4], start, count


def _boot_code(sector: bytes) -> str:
    code = sector[:440]
    if not any(code):
        return "empty"
    if b"GRUB" in code:
        return "grub"
    if b"Invalid partition table" in code or b"Missing operating system" in code:
        return "windows"
    return "other"


def read(path: str, size: int, sector: int = 512) -> PartTable:
    t = PartTable()
    try:
        f = open(path, "rb", buffering=0)
    except OSError:
        return t
    with f:
        mbr = _read(f, 0, 512)
        if len(mbr) < 512:
            return t
        t.mbr_signature_ok = mbr[510:512] == b"\x55\xaa"
        t.boot_code = _boot_code(mbr)
        entries = [e for e in _mbr_entries(mbr) if e[2] and e[4]]
        t.protective_mbr = any(e[2] == 0xEE for e in entries)

        primary = _gpt_header(f, 1, sector, size)
        backup = _gpt_header(f, size // sector - 1, sector, size)
        if primary or backup:
            t.kind = "gpt"
            t.gpt_primary_ok, t.gpt_backup_ok = bool(primary), bool(backup)
            t.disk_id, t.parts = primary or backup
            return t
        if t.protective_mbr:   # a GPT disk with both copies gone
            t.kind = "gpt"
            t.gpt_primary_ok = t.gpt_backup_ok = False
            return t

        # A file system written to the whole disk also ends in 55AA and can
        # look like an MBR: demand sane entries.
        total = size // sector
        sane = [e for e in entries if e[1] in (0, 0x80) and e[3] > 0 and e[3] + e[4] <= total * 1.01]
        if not sane or len(sane) != len(entries):
            return t
        if not t.mbr_signature_ok:
            t.entries_without_signature = True
        t.kind = "mbr"
        t.disk_id = "%08x" % struct.unpack_from("<I", mbr, 440)[0]
        for num, flag, ptype, start, count in sane:
            if ptype in EXTENDED:
                _logical(f, t, start, sector)
                continue
            t.parts.append(PartEntry(num, start * sector, count * sector, "0x%02x" % ptype,
                                     f"{t.disk_id}-{num:02x}", active=flag == 0x80))
        t.parts.sort(key=lambda p: p.number)
    return t


def _logical(f: BinaryIO, t: PartTable, base: int, ss: int) -> None:
    ebr, num = base, 5
    for _ in range(60):
        s = _read(f, ebr * ss, 512)
        if len(s) < 512 or s[510:512] != b"\x55\xaa":
            return
        e = list(_mbr_entries(s))
        if e[0][2] and e[0][4]:
            t.parts.append(PartEntry(num, (ebr + e[0][3]) * ss, e[0][4] * ss, "0x%02x" % e[0][2],
                                     f"{t.disk_id}-{num:02x}"))
            num += 1
        if not e[1][2] or not e[1][3]:
            return
        ebr = base + e[1][3]
