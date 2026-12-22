"""Is an initramfs file complete? Follows the archive's own structure, so a
file cut short during an update is noticed without unpacking it."""
from __future__ import annotations

import bz2
import lzma
import struct
import zlib
from typing import BinaryIO

CHUNK = 1 << 20


def problem(f: BinaryIO, size: int) -> str:
    """"" when fine, else what is wrong. Unknown formats are given the benefit
    of the doubt only when the kernel supports them."""
    if size == 0:
        return "is empty"
    pos, segments = 0, 0
    while True:
        f.seek(pos)
        # Zero padding is allowed between archives.
        block = f.read(CHUNK)
        while block and not block.strip(b"\0"):
            pos += len(block)
            block = f.read(CHUNK)
        if not block:
            return "" if segments else "contains only zeros"
        pos += len(block) - len(block.lstrip(b"\0"))
        f.seek(pos)
        magic = f.read(6)
        if magic in (b"070701", b"070702"):
            pos = _cpio(f, pos, size)
            if pos < 0:
                return "is cut short"
            segments += 1
            continue
        return _compressed(f, pos, size, magic) if len(magic) == 6 else "is cut short"


def _cpio(f: BinaryIO, pos: int, size: int) -> int:
    while pos + 110 <= size:
        f.seek(pos)
        head = f.read(110)
        try:
            length, name_len = int(head[54:62], 16), int(head[94:102], 16)
        except ValueError:
            return -1
        name = f.read(min(name_len, 4096))
        pos = (pos + 110 + name_len + 3) // 4 * 4
        pos = (pos + length + 3) // 4 * 4
        if name.rstrip(b"\0") == b"TRAILER!!!":
            return pos
    return -1


def _compressed(f: BinaryIO, pos: int, size: int, magic: bytes) -> str:
    f.seek(pos)
    if magic[:4] == b"\x28\xb5\x2f\xfd":
        return _zstd(f, pos, size)
    if magic[:4] == b"\x02\x21\x4c\x18":                # lz4 "legacy": sized blocks
        pos += 4
        while pos + 4 <= size:
            f.seek(pos)
            n = struct.unpack("<I", f.read(4))[0]
            if n == 0 or n == 0x184C2102:
                pos += 4
                continue
            pos += 4 + n
        return "" if pos == size else "is cut short"
    if magic[:2] == b"\x1f\x8b":
        d = zlib.decompressobj(31)
    elif magic == b"\xfd7zXZ\0":
        d = lzma.LZMADecompressor()
    elif magic[:3] == b"BZh":
        d = bz2.BZ2Decompressor()
    elif magic[:3] == b"\x5d\0\0" or magic[:4] in (b"\x89LZO", b"\x04\x22\x4d\x18"):
        return ""
    else:
        return "doesn't start like a startup image"
    try:
        while not d.eof:
            data = f.read(CHUNK)
            if not data:
                return "is cut short"
            d.decompress(data)
    except (zlib.error, lzma.LZMAError, OSError, ValueError):
        return "is damaged"
    return ""


def _zstd(f: BinaryIO, pos: int, size: int) -> str:
    while pos < size:
        f.seek(pos)
        head = f.read(18)
        if head[:4] != b"\x28\xb5\x2f\xfd":
            return "" if not any(head) else "is damaged"
        d = head[4]
        single = d >> 5 & 1
        pos += 5 + (not single) + (0, 1, 2, 4)[d & 3] + ((1 if single else 0), 2, 4, 8)[d >> 6]
        while True:
            f.seek(pos)
            raw = f.read(3)
            if len(raw) < 3:
                return "is cut short"
            b = int.from_bytes(raw, "little")
            kind = b >> 1 & 3
            if kind == 3:
                return "is damaged"
            pos += 3 + (1 if kind == 1 else b >> 3)
            if b & 1:
                break
        pos += 4 if d & 4 else 0
        if pos > size:
            return "is cut short"
    return ""
