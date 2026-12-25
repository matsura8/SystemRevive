"""Reads Windows event logs (.evtx) quickly, newest first.

A log can hold 40,000 events, most of them noise. So each record's number is looked up first, and
only the events somebody asks for are decoded. The text of a message isn't in the log (it's in the
programs that wrote it), only its number and its data.
"""
from __future__ import annotations

import struct
import uuid
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterator, List, Optional, Tuple

CHUNK = 65536
EPOCH = 116444736000000000             # 1601 -> 1970, in 100 ns


@dataclass
class Event:
    provider: str
    id: int
    level: int                         # 1 critical, 2 error, 3 warning, 4 information
    time: float
    record: int
    data: Dict[str, str] = field(default_factory=dict)      # unnamed values are "0", "1", ...

    def text(self, limit: int = 160) -> str:
        """One line for a report."""
        import time
        values = "; ".join(v if k.isdigit() else f"{k}={v}" for k, v in self.data.items() if v)
        when = time.strftime("%Y-%m-%d %H:%M", time.gmtime(self.time))
        return " ".join(f"{when} {self.provider} event {self.id}: {values}".split())[:limit].rstrip(": ")


class Bad(ValueError):
    """The record doesn't follow the format."""


# A template is a list of (path, what): what is a text, or the number of the value to put there.
Template = List[Tuple[str, object]]


class _Chunk:
    def __init__(self, buf: bytes):
        self.buf = buf
        self.names: Dict[int, Tuple[str, int]] = {}
        self.templates: Dict[int, Template] = {}
        self.where: Dict[int, Tuple[object, object]] = {}    # template -> (provider, event id)

    def u16(self, at: int) -> int:
        return struct.unpack_from("<H", self.buf, at)[0]

    def u32(self, at: int) -> int:
        return struct.unpack_from("<I", self.buf, at)[0]

    def name(self, off: int, at: int) -> Tuple[str, int]:
        """(name, where reading goes on): names are stored where they're first used."""
        if off not in self.names:
            n = self.u16(off + 6)
            if off + 8 + 2 * n > CHUNK:
                raise Bad("name")
            self.names[off] = (self.buf[off + 8:off + 8 + 2 * n].decode("utf-16-le", "replace"), 10 + 2 * n)
        text, size = self.names[off]
        return text, at + size if off == at else at

    def parse(self, at: int, end: int, dependency: bool) -> Template:
        """The structure of a piece of binary XML."""
        out: Template = []
        path: List[str] = []
        attr = ""
        while at < end:
            token = self.buf[at]
            kind = token & 0x3F
            if kind == 0:
                break
            if kind == 0x0F:
                at += 4
            elif kind == 0x01:
                at += 3 if dependency else 1
                name, at = self.name(self.u32(at + 4), at + 8)
                if token & 0x40:
                    at += 4
                path.append(name)
                out.append(("/".join(path), ""))
                attr = ""
                if len(path) > 40:
                    raise Bad("depth")
            elif kind == 0x02:
                attr, at = "", at + 1
            elif kind in (0x03, 0x04):
                if path:
                    path.pop()
                attr, at = "", at + 1
            elif kind == 0x05:
                n = self.u16(at + 2)
                out.append(("/".join(path) + attr, self.buf[at + 4:at + 4 + 2 * n].decode("utf-16-le", "replace")))
                at += 4 + 2 * n
            elif kind == 0x06:
                name, at = self.name(self.u32(at + 1), at + 5)
                attr = "@" + name
            elif kind == 0x07:
                n = self.u16(at + 1)
                out.append(("/".join(path), self.buf[at + 3:at + 3 + 2 * n].decode("utf-16-le", "replace")))
                at += 3 + 2 * n
            elif kind == 0x08:
                out.append(("/".join(path) + attr, chr(self.u16(at + 1))))
                at += 3
            elif kind == 0x09:
                name, at = self.name(self.u32(at + 1), at + 5)
                out.append(("/".join(path) + attr, {"amp": "&", "lt": "<", "gt": ">", "quot": '"', "apos": "'"}.get(name, "")))
            elif kind in (0x0D, 0x0E):
                out.append(("/".join(path) + attr, self.u16(at + 1)))
                at += 4
            else:
                raise Bad(f"token {token:#x}")
        return out

    def instance(self, at: int) -> Tuple[int, List[Tuple[int, int, int]]]:
        """(template, [(type, offset, size)]) of the template use at `at`."""
        if self.buf[at] == 0x0F:
            at += 4
        if self.buf[at] != 0x0C:
            raise Bad("no template")
        define = self.u32(at + 6)
        at += 10
        if define not in self.templates:
            size = self.u32(define + 20)
            if define + 24 + size > CHUNK:
                raise Bad("template")
            self.templates[define] = self.parse(define + 24, define + 24 + size, True)
        if define == at:
            at += 24 + self.u32(define + 20)
        count = self.u32(at)
        if count > 1000:
            raise Bad("values")
        head, at, values = at + 4, at + 4 + 4 * count, []
        for i in range(count):
            size, kind = self.u16(head + 4 * i), self.buf[head + 4 * i + 2]
            values.append((kind, at, size))
            at += size
        if at > CHUNK:
            raise Bad("values")
        return define, values

    def value(self, kind: int, at: int, size: int) -> str:
        raw = self.buf[at:at + size]
        if kind == 0 or not raw:
            return ""
        if kind == 1:
            return raw.decode("utf-16-le", "replace").rstrip("\0")
        if kind == 2:
            return raw.decode("latin-1").rstrip("\0")
        if kind in (3, 4, 5, 6, 7, 8, 9, 10):
            return str(int.from_bytes(raw, "little", signed=kind in (3, 5, 7, 9)))
        if kind == 13:
            return "true" if any(raw) else "false"
        if kind == 15 and size == 16:
            return "{" + str(uuid.UUID(bytes_le=raw)).upper() + "}"
        if kind in (16, 20, 21):
            return hex(int.from_bytes(raw, "little"))
        if kind == 17 and size == 8:
            return str((int.from_bytes(raw, "little") - EPOCH) // 10**7)
        if kind == 0x81:
            return ", ".join(x for x in raw.decode("utf-16-le", "replace").split("\0") if x)
        return raw[:64].hex()

    def head(self, define: int, values) -> Tuple[str, int, int]:
        """(provider, event id, level) without decoding the rest."""
        if define not in self.where:
            found: Dict[str, object] = {}
            for path, what in self.templates[define]:
                if what != "":
                    found.setdefault(path, what)
            self.where[define] = tuple(found.get("Event/System/" + k, "") for k in ("Provider@Name", "EventID", "Level"))
        def get(what) -> str:
            return what if isinstance(what, str) else self.value(*values[what]) if what < len(values) else ""
        provider, number, level = (get(w) for w in self.where[define])
        return provider, int(number or 0), int(level or 0)

    def data(self, define: int, values, depth: int = 0) -> Dict[str, str]:
        """Everything outside <System>."""
        return self._data(self.templates[define], values, depth)

    def _data(self, template: Template, values, depth: int) -> Dict[str, str]:
        out: Dict[str, str] = {}
        name, plain = "", 0
        for path, what in template:
            if path.startswith("Event/System"):
                continue
            leaf = path.rsplit("/", 1)[-1]
            if "@xmlns" in leaf:
                continue
            if isinstance(what, int):
                if what >= len(values):
                    continue
                kind, at, size = values[what]
                if kind == 0x21:                              # more binary XML inside
                    if size and depth < 4:
                        out.update(self.nested(at, size, depth + 1))
                    continue
                what = self.value(kind, at, size)
            if leaf == "Data":
                if what == "":
                    name = ""                                 # a new element starts, or an empty value
                    continue
            elif leaf == "Data@Name":
                name = what
                continue
            elif what == "":
                continue
            key = (name or str(plain)) if leaf == "Data" else leaf
            if leaf == "Data" and not name:
                plain += 1
            out[key] = out.get(key, "") + what
        return out

    def nested(self, at: int, size: int, depth: int) -> Dict[str, str]:
        start = at + 4 if self.buf[at] == 0x0F else at
        if self.buf[start] == 0x0C:
            define, values = self.instance(at)
            return self.data(define, values, depth)
        return self._data(self.parse(at, at + size, False), [], depth)


def events(path: str, want: Callable[[str, int, int], bool], stop: Callable[[], bool] = lambda: False) -> Iterator[Event]:
    """Events for which want(provider, id, level) is true, newest first. Damaged parts are skipped."""
    with open(path, "rb") as f:
        if f.read(8) != b"ElfFile\0":
            return
        f.seek(0, 2)
        chunks = []
        for off in range(4096, f.tell() - CHUNK + 1, CHUNK):
            f.seek(off)
            head = f.read(128)
            if head[:8] == b"ElfChnk\0":
                chunks.append((struct.unpack_from("<Q", head, 32)[0], off))
        for _, off in sorted(chunks, reverse=True):
            if stop():
                return
            f.seek(off)
            buf = f.read(CHUNK)
            if len(buf) == CHUNK:
                yield from _chunk_events(_Chunk(buf), want)


def _chunk_events(c: _Chunk, want) -> List[Event]:
    out, at, end = [], 512, min(c.u32(48), CHUNK)
    while at + 24 < end:
        if c.buf[at:at + 4] != b"**\0\0":
            break
        size, record, when = struct.unpack_from("<IQQ", c.buf, at + 4)
        if size < 28 or at + size > CHUNK:
            break
        try:
            define, values = c.instance(at + 24)
            provider, number, level = c.head(define, values)
            if want(provider, number, level):
                out.append(Event(provider, number, level, (when - EPOCH) / 1e7, record, c.data(define, values)))
        except (Bad, struct.error, IndexError, ValueError):
            pass
        at += size
    return out[::-1]
