"""Creates registry hives from scratch, so tests need no Microsoft files."""
import struct


def _cell(body: bytes) -> bytes:
    size = (len(body) + 4 + 7) // 8 * 8
    return struct.pack("<i", -size) + body.ljust(size - 4, b"\0")


def empty_hive(path: str) -> None:
    """The smallest valid hive: a root key without values."""
    root_off, name = 32, b"ROOT"
    nk_size = len(_cell(b"\0" * (76 + len(name))))
    sk_off = root_off + nk_size
    nk = (
        b"nk" + struct.pack("<H", 0x2C) + b"\0" * 8 + struct.pack("<I", 0) + struct.pack("<I", 0xFFFFFFFF)
        + struct.pack("<II", 0, 0) + struct.pack("<II", 0xFFFFFFFF, 0xFFFFFFFF)
        + struct.pack("<II", 0, 0xFFFFFFFF) + struct.pack("<II", sk_off, 0xFFFFFFFF)
        + b"\0" * 20 + struct.pack("<HH", len(name), 0))
    assert len(nk) == 76
    sd = b"\x01\x00\x04\x80" + b"\0" * 16          # empty self-relative security descriptor
    sk = b"sk\0\0" + struct.pack("<IIII", sk_off, sk_off, 1, len(sd)) + sd
    cells = _cell(nk + name) + _cell(sk)
    free = 4096 - 32 - len(cells)
    hbin = b"hbin" + struct.pack("<II", 0, 4096) + b"\0" * 20 + cells + struct.pack("<i", free) + b"\0" * (free - 4)
    head = bytearray(4096)
    head[0:4] = b"regf"
    struct.pack_into("<II", head, 4, 1, 1)
    struct.pack_into("<IIIIIII", head, 20, 1, 3, 0, 1, root_off, 4096, 1)
    x = 0
    for (w,) in struct.iter_unpack("<I", bytes(head[:508])):
        x ^= w
    struct.pack_into("<I", head, 508, x)
    with open(path, "wb") as f:
        f.write(bytes(head) + hbin)


def build(path: str, tree: dict) -> None:
    """tree: {"Key": {...subkeys...}, "@Name": int | str | bytes | [str, ...]}"""
    import hivex
    empty_hive(path)
    h = hivex.Hivex(path, write=True)

    def fill(node, items):
        values = []
        for k, v in items.items():
            if not k.startswith("@"):
                fill(h.node_add_child(node, k), v)
            elif isinstance(v, int):
                values.append({"key": k[1:], "t": 4, "value": struct.pack("<I", v)})
            elif isinstance(v, str):
                values.append({"key": k[1:], "t": 1, "value": (v + "\0").encode("utf-16-le")})
            elif isinstance(v, bytes):
                values.append({"key": k[1:], "t": 3, "value": v})
            else:
                values.append({"key": k[1:], "t": 7, "value": ("\0".join(v) + "\0\0").encode("utf-16-le")})
        if values:
            h.node_set_values(node, values)

    fill(h.root(), tree)
    h.commit(None)
