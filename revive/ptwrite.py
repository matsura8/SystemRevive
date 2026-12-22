"""Builds partition tables. Returns [(offset, bytes)]; writing is up to the caller."""
from __future__ import annotations

import random
import struct
import uuid
import zlib
from typing import Callable, List, Tuple

Read = Callable[[int, int], bytes]
Pieces = List[Tuple[int, bytes]]


def _valid(read: Read, lba: int, ss: int):
    raw = read(lba * ss, ss)
    if raw[:8] != b"EFI PART":
        return None
    hsize, crc = struct.unpack_from("<II", raw, 12)
    if not 92 <= hsize <= ss or zlib.crc32(raw[:16] + b"\0\0\0\0" + raw[20:hsize]) != crc:
        return None
    ent, count, esize, ecrc = struct.unpack_from("<QIII", raw, 72)
    table = read(ent * ss, count * esize)
    if struct.unpack_from("<Q", raw, 24)[0] != lba or zlib.crc32(table) != ecrc:
        return None
    return bytearray(raw), bytearray(table), esize


def gpt_load(read: Read, size: int, ss: int):
    """(header, entries, entry size) from whichever copy is good, or None."""
    return _valid(read, 1, ss) or _valid(read, size // ss - 1, ss)


def gpt_store(header: bytes, table: bytes, size: int, ss: int) -> Pieces:
    """Both copies of the table."""
    last, sectors = size // ss - 1, (len(table) + ss - 1) // ss
    first_usable, last_usable = struct.unpack_from("<QQ", header, 40)
    if first_usable < 2 + sectors or last_usable >= last - sectors:
        raise ValueError("the partition table doesn't fit this disk")
    out: Pieces = []
    for mine, other, entries in ((1, last, 2), (last, 1, last - sectors)):
        h = bytearray(header)
        hsize = struct.unpack_from("<I", h, 12)[0]
        struct.pack_into("<QQ", h, 24, mine, other)
        struct.pack_into("<Q", h, 72, entries)
        struct.pack_into("<I", h, 88, zlib.crc32(bytes(table)))
        h[16:20] = b"\0\0\0\0"
        struct.pack_into("<I", h, 16, zlib.crc32(bytes(h[:hsize])))
        out += [(entries * ss, bytes(table).ljust(sectors * ss, b"\0")), (mine * ss, bytes(h))]
    return out


def gpt_entry(type_guid: str, start: int, length: int, ss: int, part_guid: str = "", name: str = "") -> bytes:
    guid = uuid.UUID(part_guid) if part_guid else uuid.uuid4()
    return (uuid.UUID(type_guid).bytes_le + guid.bytes_le
            + struct.pack("<QQQ", start // ss, (start + length) // ss - 1, 0) + name.encode("utf-16-le")[:72].ljust(72, b"\0"))


def gpt_new(size: int, ss: int, entries: List[bytes], disk_guid: str = "") -> Pieces:
    table = b"".join(entries).ljust(128 * 128, b"\0")
    sectors = len(table) // ss
    h = bytearray(ss)
    h[:8] = b"EFI PART"
    struct.pack_into("<II", h, 8, 0x10000, 92)
    struct.pack_into("<QQ", h, 40, 2 + sectors, size // ss - 2 - sectors)
    h[56:72] = (uuid.UUID(disk_guid) if disk_guid else uuid.uuid4()).bytes_le
    struct.pack_into("<II", h, 80, 128, 128)
    return gpt_store(h, table, size, ss)


def protective_mbr(old: bytes, size: int, ss: int) -> bytes:
    """Sector 0 for a GPT disk; boot code is kept."""
    s = bytearray(old[:440].ljust(512, b"\0"))
    struct.pack_into("<BBBBBBBBII", s, 446, 0, 0, 2, 0, 0xEE, 0xFF, 0xFF, 0xFF, 1, min(size // ss - 1, 0xFFFFFFFF))
    s[510:512] = b"\x55\xaa"
    return bytes(s)


def mbr_entry(kind: int, start: int, length: int, ss: int, active: bool = False) -> bytes:
    """Cylinder/head fields hold the "too big, use the sector number" values."""
    return struct.pack("<BBBBBBBBII", 0x80 if active else 0, 0xFE, 0xFF, 0xFF, kind, 0xFE, 0xFF, 0xFF,
                       start // ss, length // ss)


def mbr_new(old: bytes, entries: List[bytes], signature: int = 0) -> bytes:
    s = bytearray(old[:440].ljust(512, b"\0"))
    struct.pack_into("<I", s, 440, signature or random.randrange(1, 1 << 32))
    s[446:510] = b"".join(entries).ljust(64, b"\0")
    s[510:512] = b"\x55\xaa"
    return bytes(s)
