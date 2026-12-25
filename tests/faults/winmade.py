"""Makes Windows program files, event logs and crash dumps from scratch, so tests need no Microsoft files."""
import os
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
EPOCH = 116444736000000000


def program(text: str = "placeholder", company: str = "Microsoft Corporation", size: int = 8192) -> bytes:
    """A 64-bit program that does nothing, with a correct checksum."""
    from revive import winfiles
    body = (text.encode().ljust(64, b"\0") + ("CompanyName\0\0" + company + "\0").encode("utf-16-le")).ljust(size, b"\x90")
    dos = b"MZ" + b"\0" * 58 + struct.pack("<I", 64)
    coff = b"PE\0\0" + struct.pack("<HHIIIHH", 0x8664, 1, 0, 0, 0, 240, 0x22)
    opt = bytearray(240)
    struct.pack_into("<H", opt, 0, 0x20B)
    struct.pack_into("<I", opt, 108, 16)
    section = b".text\0\0\0" + struct.pack("<IIIIIIHHI", size, 4096, size, 512, 0, 0, 0, 0, 0x60000020)
    data = bytearray((dos + coff + bytes(opt) + section).ljust(512, b"\0") + body)
    lay = winfiles.layout(bytes(data))
    struct.pack_into("<I", data, lay.checksum_at, winfiles.pe_checksum(bytes(data), lay))
    return bytes(data)


# --- event logs --------------------------------------------------------------------

class _Xml:
    """Binary XML. A number as text means: put the value with this number here."""

    def __init__(self, at: int):
        self.at, self.out = at, bytearray()

    def name(self, text: str) -> None:
        off = self.at + len(self.out) + 4
        self.out += struct.pack("<IIHH", off, 0, 0, len(text)) + text.encode("utf-16-le") + b"\0\0"

    def open(self, name: str, attrs=()) -> None:
        self.out += bytes([0x41 if attrs else 0x01]) + struct.pack("<HI", 0xFFFF, 0)
        self.name(name)
        if attrs:
            self.out += struct.pack("<I", 0)
        for i, (k, v) in enumerate(attrs):
            self.out += bytes([0x46 if i + 1 < len(attrs) else 0x06])
            self.name(k)
            self.text(v)

    def text(self, v) -> None:
        if isinstance(v, int):
            self.out += struct.pack("<BHB", 0x0D, v, 1)
        else:
            self.out += struct.pack("<BBH", 0x05, 1, len(v)) + v.encode("utf-16-le")

    def leaf(self, name: str, v, attrs=()) -> None:
        self.open(name, attrs)
        self.out += b"\x02"
        self.text(v)
        self.out += b"\x04"


def _record(number: int, at: int, provider: str, event: int, level: int, when: float, data: dict) -> bytes:
    define = at + 24 + 4 + 10
    x = _Xml(define + 24)
    x.out += b"\x0f\x01\x01\0"
    x.open("Event")
    x.out += b"\x02"
    x.open("System")
    x.out += b"\x02"
    x.open("Provider", [("Name", provider)])
    x.out += b"\x03"
    x.leaf("EventID", 0)
    x.leaf("Level", 1)
    x.out += b"\x04"
    x.open("EventData")
    x.out += b"\x02"
    for i, k in enumerate(data):
        x.leaf("Data", i + 2, [] if k.isdigit() else [("Name", k)])
    x.out += b"\x04\x04\0"
    values = [(6, struct.pack("<H", event)), (4, bytes([level]))] + [(1, str(v).encode("utf-16-le")) for v in data.values()]
    body = b"\x0f\x01\x01\0" + struct.pack("<BBII", 0x0C, 1, 1, define) + struct.pack("<I16sI", 0, b"\1" * 16, len(x.out)) + x.out
    body += struct.pack("<I", len(values)) + b"".join(struct.pack("<HBB", len(v), t, 0) for t, v in values) + b"".join(v for _, v in values)
    size = (24 + len(body) + 4 + 7) // 8 * 8
    return (struct.pack("<4sIQQ", b"**\0\0", size, number, int(when * 1e7) + EPOCH) + body).ljust(size - 4, b"\0") + struct.pack("<I", size)


def event_log(events) -> bytes:
    """events, oldest first: (provider, id, level, time, {name or number: value})"""
    chunks, records, n, first = [], bytearray(), 0, 1

    def close():
        head = bytearray(512)
        head[:8] = b"ElfChnk\0"
        struct.pack_into("<QQQQIIII", head, 8, first, n, first, n, 128, 0, 512 + len(records), 0)
        chunks.append((bytes(head) + bytes(records)).ljust(65536, b"\0"))
    for e in events:
        r = _record(n + 1, 512 + len(records), *e)
        if 512 + len(records) + len(r) > 65536:
            close()
            records.clear()
            first = n + 1
            r = _record(n + 1, 512, *e)
        records += r
        n += 1
    close()
    head = bytearray(4096)
    head[:8] = b"ElfFile\0"
    struct.pack_into("<QQQIHHHH", head, 8, 0, len(chunks) - 1, n + 1, 128, 1, 3, 4096, len(chunks))
    return bytes(head) + b"".join(chunks)


# --- crash dumps -------------------------------------------------------------------

def crash_dump(code: int, values=(0, 0, 0, 0), drivers=(), stack=(), broken: str = "") -> bytes:
    """drivers: [(name, base, size)]"""
    b = bytearray(0x2000 + 0x80)
    b[:8] = b"PAGEDU64"
    struct.pack_into("<I", b, 0x38, code)
    struct.pack_into("<4Q", b, 0x40, *values)
    struct.pack_into("<I", b, 0xF98, 4)
    stack_at = len(b)
    b += b"".join(struct.pack("<Q", a) for a in stack)
    list_at = len(b)
    b += b"\0" * 0x90 * len(drivers)
    pool = len(b)

    def string(text):
        at = len(b)
        b.extend(struct.pack("<I", len(text)) + text.encode("utf-16-le") + b"\0\0")
        b.extend(b"\0" * (-len(b) % 8))
        return at
    for i, (name, base, size) in enumerate(drivers):
        here, at = list_at + 0x90 * i, string(name)
        struct.pack_into("<I", b, here, at)
        struct.pack_into("<Q", b, here + 0x38, base)
        struct.pack_into("<I", b, here + 0x48, size)
    wrong = string(broken) if broken else 0
    struct.pack_into("<18I", b, 0x2000, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, stack_at, 8 * len(stack), list_at, len(drivers), pool,
                     len(b) - pool, wrong, 0)
    return bytes(b)
