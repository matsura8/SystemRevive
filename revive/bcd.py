"""Windows' boot configuration (BCD): make a new one, or correct the places an existing one names.

A BCD is a registry file. A new one is made from the template every Windows keeps for this purpose
(Windows/System32/config/BCD-Template), so nothing of Microsoft's has to be included with SystemRevive.
Elements are numbered; the first digit says who reads them (1 all, 2 the program that is started,
3 options for a RAM disk, 4 only the tool that makes the BCD), the second what they hold.
"""
from __future__ import annotations

import re
import struct
import uuid
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

MANAGER = "{9dea862c-5cdd-4e70-acc1-f32b344d4795}"
MEMTEST = "{b2721d73-1db4-4c62-bf78-c548a880142d}"
LOADERS = "{6efb52bf-1766-41db-a6b3-0ee5eff72bd7}"           # settings all Windows entries share
IS_MANAGER, IS_LOADER, IS_RESUME, IS_MEMTEST, IS_RAMDISK = 0x10100002, 0x10200003, 0x10200004, 0x10200005, 0x30000000
IS_SETTINGS = 0x20000000
DEVICE, PATH, NAME, LOCALE, INHERIT, RECOVERY, RECOVERY_ON = \
    "11000001", "12000002", "12000004", "12000005", "14000006", "14000008", "16000009"
OSDEVICE, SYSTEMROOT, RESUME, DEFAULT, ORDER, TOOLS = "21000001", "22000002", "23000003", "23000003", "24000001", "24000010"
SZ, BINARY, DWORD, MULTI = 1, 3, 4, 7


@dataclass(frozen=True)
class Place:
    """A partition, the way a BCD names it."""
    part: str                      # GPT: partition GUID; MBR: "" (then start and signature count)
    disk: str
    start: int = 0
    signature: int = 0

    def ids(self) -> Tuple[bytes, bytes]:
        if self.part:
            return uuid.UUID(self.part).bytes_le, uuid.UUID(self.disk).bytes_le
        return struct.pack("<QQ", self.start, 0), struct.pack("<I", self.signature).ljust(16, b"\0")

    def element(self) -> bytes:
        part, disk = self.ids()
        return b"\0" * 16 + struct.pack("<IIII", 6, 0, 0x48, 0) + part + struct.pack("<II", 0, 0 if self.part else 1) + disk + b"\0" * 16


def place_of(v) -> Optional[Place]:
    if not v.part or not v.disk:
        return None
    if v.disk.table.kind == "gpt":
        return Place(v.partuuid, v.disk.table.disk_id.lower())
    if v.disk.table.kind == "mbr":
        return Place("", "", v.part.start, int(v.disk.table.disk_id, 16))
    return None


def in_ramdisk(where: Place, path: str, options: str) -> bytes:
    """Device element for "the RAM disk made from this file"."""
    inner = where.element()[16:] + path.encode("utf-16-le") + b"\0\0"
    inner = struct.pack("<III", 1, len(inner) + 12, 5) + inner
    rest = struct.pack("<I", 3) + b"\0" * 20 + inner
    return uuid.UUID(options).bytes_le + struct.pack("<IIII", 0, 1, len(rest) + 16, 0) + rest


@dataclass
class Entry:
    """A Windows to start."""
    where: Place
    name: str
    locale: str = "en-US"
    folder: str = "\\Windows"
    recovery: Optional[Place] = None           # partition that holds \Recovery\WindowsRE\Winre.wim
    recovery_id: str = ""


RECOVERY_WIM, RECOVERY_SDI = "\\Recovery\\WindowsRE\\Winre.wim", "\\Recovery\\WindowsRE\\boot.sdi"


class Store:
    """An open BCD file. Changes are written by save()."""

    def __init__(self, path: str):
        from revive.checks.windows import Hive, hivex_open
        self.h = hivex_open(path, write=True)
        self.view = Hive.__new__(Hive)
        self.view.h = self.h
        objects = self.h.node_get_child(self.h.root(), "Objects")
        if not objects:
            raise ValueError("the boot configuration has no entries")
        self.objects = objects

    def save(self) -> None:
        self.h.commit(None)

    # -- objects --

    def all(self) -> Dict[str, int]:
        return {k.lower(): n for k, n in self.view.children(self.objects).items()}

    def kind(self, node: int) -> int:
        return self.view.get(self.h.node_get_child(node, "Description"), "Type") or 0

    def elements(self, node: int) -> Dict[str, object]:
        kids = self.h.node_get_child(node, "Elements")
        return {k.lower(): self.view.get(n, "Element") for k, n in self.view.children(kids).items()} if kids else {}

    def raw(self, node: int) -> Dict[str, Tuple[int, bytes]]:
        kids = self.h.node_get_child(node, "Elements")
        out = {}
        for k, n in (self.view.children(kids).items() if kids else ()):
            for v in self.h.node_values(n):
                if self.h.value_key(v) == "Element":
                    out[k.lower()] = self.h.value_value(v)
        return out

    def new(self, guid: str, kind: int) -> int:
        old = self.all().get(guid.lower())
        if old:
            self.h.node_delete_child(old)
        node = self.h.node_add_child(self.objects, guid)
        self.h.node_set_value(self.h.node_add_child(node, "Description"), {"key": "Type", "t": DWORD, "value": struct.pack("<I", kind)})
        self.h.node_add_child(node, "Elements")
        return node

    def put(self, node: int, element: str, value) -> None:
        """str, [str, ...], bool, int, bytes (as it is) or (type, bytes)"""
        if isinstance(value, tuple):
            t, data = value
        elif isinstance(value, bool):
            t, data = BINARY, bytes([value])
        elif isinstance(value, int):
            t, data = BINARY, struct.pack("<Q", value)
        elif isinstance(value, bytes):
            t, data = BINARY, value
        elif isinstance(value, str):
            t, data = SZ, (value + "\0").encode("utf-16-le")
        else:
            t, data = MULTI, ("\0".join(value) + "\0\0").encode("utf-16-le")
        kids = self.h.node_get_child(node, "Elements") or self.h.node_add_child(node, "Elements")
        at = self.h.node_get_child(kids, element) or self.h.node_add_child(kids, element)
        self.h.node_set_value(at, {"key": "Element", "t": t, "value": data})

    def drop(self, node: int, element: str) -> None:
        kids = self.h.node_get_child(node, "Elements")
        at = kids and self.h.node_get_child(kids, element)
        if at:
            self.h.node_delete_child(at)

    def remove(self, guid: str) -> None:
        node = self.all().get(guid.lower())
        if node:
            self.h.node_delete_child(node)


def _setting(element: str, t: int, data: bytes) -> Tuple[int, bytes]:
    """The template holds some numbers in fewer bytes than Windows writes."""
    if element[1] == "5" and t == BINARY and len(data) < 8:
        return t, data.ljust(8, b"\0")
    return t, data


def _windows_template(store: Store, uefi: bool, kind: int, program: str) -> Dict[str, Tuple[int, bytes]]:
    """Settings of the template's entry for an installed Windows (not the ones for setup)."""
    want = (program + (".efi" if uefi else ".exe")).lower()
    for node in store.all().values():
        if store.kind(node) != kind:
            continue
        e = store.elements(node)
        if str(e.get("42000002", "")).lower().endswith(want) and "42000003" not in e:
            return {k: _setting(k, *v) for k, v in store.raw(node).items() if k[0] in "12" and k != RESUME}
    raise ValueError("Windows' template for the boot configuration has no entry for this kind of PC")


def fill(path: str, uefi: bool, boot: Place, windows: List[Entry]) -> None:
    """Turn a copy of Windows' template at `path` into a working boot configuration. The first of `windows` is the default."""
    s = Store(path)
    loader = _windows_template(s, uefi, IS_LOADER, "winload")
    resume = _windows_template(s, uefi, IS_RESUME, "winresume")
    keep: Dict[str, Tuple[int, Dict[str, Tuple[int, bytes]]]] = {}
    for guid, node in s.all().items():
        kind = s.kind(node)
        if kind & 0xF0000000 == IS_SETTINGS or guid in (MANAGER, MEMTEST):
            keep[guid] = kind, {k: _setting(k, *v) for k, v in s.raw(node).items() if k[0] in "12"}
    if MANAGER not in keep or LOADERS not in keep:
        raise ValueError("Windows' template for the boot configuration is incomplete")
    for node in s.all().values():
        s.h.node_delete_child(node)

    description = s.h.node_get_child(s.h.root(), "Description") or s.h.node_add_child(s.h.root(), "Description")
    s.h.node_set_values(description, [
        {"key": "KeyName", "t": SZ, "value": "BCD00000000\0".encode("utf-16-le")},
        {"key": "System", "t": DWORD, "value": struct.pack("<I", 1)},
        {"key": "TreatAsSystem", "t": DWORD, "value": struct.pack("<I", 1)}])

    for guid, (kind, items) in keep.items():
        if kind in (IS_MANAGER, IS_MEMTEST):
            continue
        node = s.new(guid, kind)
        for k, v in items.items():
            s.put(node, k, v)
    entries = [_add_windows(s, uefi, w, loader, resume) for w in windows]

    node = s.new(MANAGER, IS_MANAGER)
    for k, v in keep[MANAGER][1].items():
        if k not in (DEFAULT, ORDER, PATH):
            s.put(node, k, v)
    s.put(node, DEVICE, boot.element())
    if uefi:
        s.put(node, PATH, "\\EFI\\Microsoft\\Boot\\bootmgfw.efi")
    s.put(node, LOCALE, windows[0].locale)
    s.put(node, DEFAULT, entries[0][0])
    s.put(node, "23000006", entries[0][1])
    s.put(node, ORDER, [e for e, _ in entries])
    if MEMTEST in keep:
        s.put(node, TOOLS, [MEMTEST])
        test = s.new(MEMTEST, IS_MEMTEST)
        for k, v in keep[MEMTEST][1].items():
            s.put(test, k, v)
        s.put(test, DEVICE, boot.element())
        s.put(test, PATH, "\\EFI\\Microsoft\\Boot\\memtest.efi" if uefi else "\\boot\\memtest.exe")
        s.put(test, NAME, "Windows Memory Diagnostic")
        s.put(test, LOCALE, windows[0].locale)
    s.save()


def _guid() -> str:
    return "{%s}" % uuid.uuid4()


def _add_windows(s: Store, uefi: bool, w: Entry, loader, resume) -> Tuple[str, str]:
    """Returns (id of the entry, id of its entry for waking up)."""
    end, me, waking = (".efi" if uefi else ".exe"), _guid(), _guid()
    system32 = w.folder + "\\system32\\"
    recovery = w.recovery and _add_recovery(s, uefi, w)
    node = s.new(waking, IS_RESUME)
    for k, v in resume.items():
        s.put(node, k, v)
    s.put(node, DEVICE, w.where.element())
    s.put(node, OSDEVICE, w.where.element())
    s.put(node, PATH, system32 + "winresume" + end)
    s.put(node, LOCALE, w.locale)
    if recovery:
        s.put(node, RECOVERY, [recovery])
        s.put(node, RECOVERY_ON, True)

    node = s.new(me, IS_LOADER)
    for k, v in loader.items():
        s.put(node, k, v)
    s.put(node, DEVICE, w.where.element())
    s.put(node, OSDEVICE, w.where.element())
    s.put(node, PATH, system32 + "winload" + end)
    s.put(node, SYSTEMROOT, w.folder)
    s.put(node, NAME, w.name)
    s.put(node, LOCALE, w.locale)
    s.put(node, RESUME, waking)
    if recovery:
        s.put(node, RECOVERY, [recovery])
        s.put(node, RECOVERY_ON, True)
    return me, waking


def _add_recovery(s: Store, uefi: bool, w: Entry) -> str:
    me = w.recovery_id or _guid()
    node = add_ramdisk(s, uefi, w.recovery, RECOVERY_WIM, RECOVERY_SDI, "Windows Recovery Environment", me, _guid(), w.locale)
    s.put(node, "15000065", 3)
    s.put(node, "46000010", True)
    return me


def add_ramdisk(s: Store, uefi: bool, where: Place, wim: str, sdi: str, name: str, me: str, options: str, locale: str = "en-US") -> int:
    """An entry that starts the small Windows in the file `wim`; `sdi` holds the empty RAM disk for it."""
    node = s.new(options, IS_RAMDISK)
    s.put(node, NAME, "Windows Recovery")
    s.put(node, "31000003", where.element())
    s.put(node, "32000004", sdi)
    device = in_ramdisk(where, wim, options.strip("{}"))
    node = s.new(me, IS_LOADER)
    for k, v in ((DEVICE, device), (OSDEVICE, device), (PATH, "\\windows\\system32\\winload" + (".efi" if uefi else ".exe")),
                 (NAME, name), (LOCALE, locale), (INHERIT, [LOADERS]), (SYSTEMROOT, "\\windows"), ("25000020", 0),
                 ("250000c2", 1), ("26000022", True)):
        s.put(node, k, v)
    return node


# --- correcting an existing one ------------------------------------------------------

@dataclass
class Fix:
    """What to change in a BCD that is fine otherwise."""
    windows: Place
    boot: Place
    recovery: Optional[Place] = None
    path: str = ""                             # program of the default entry, when that is wrong too
    done: List[str] = field(default_factory=list)


def default_entry(s: Store) -> Optional[str]:
    table = s.all()
    e = s.elements(table[MANAGER]) if MANAGER in table else {}
    order = e.get(ORDER) or []
    for guid in [e.get(DEFAULT)] + (order if isinstance(order, list) else [order]):
        if str(guid).lower() in table and s.kind(table[str(guid).lower()]) == IS_LOADER:
            return str(guid).lower()
    return None


def _ids_in(blob: bytes) -> Optional[Tuple[int, bytes]]:
    """(position, partition and disk) of the partition named in a device element, also inside a RAM disk's."""
    m = re.search(rb"\x06\0\0\0\0\0\0\0\x48\0\0\0\0\0\0\0", blob, re.S)
    at = m.end() if m else 0
    return (at, blob[at:at + 40]) if m and len(blob) >= at + 40 else None


def _moved(blob: bytes, to: Place) -> bytes:
    at, _ = _ids_in(blob)
    return blob[:at] + to.element()[32:72] + blob[at + 40:]


def correct(path: str, fix: Fix) -> List[str]:
    """Point the default entry, and what belongs to it, to the right partitions. Every other entry stays as it is."""
    s = Store(path)
    table, me = s.all(), default_entry(s)
    if not me:
        raise ValueError("the boot configuration has no entry for Windows")
    entry = s.elements(table[me])
    family = [(me, fix.windows), (MANAGER, fix.boot), (MEMTEST, fix.boot), (str(entry.get(RESUME)).lower(), fix.windows)]
    for guid in entry.get(RECOVERY) or []:
        family.append((guid.lower(), fix.recovery))
        blob = s.elements(table[guid.lower()]).get(DEVICE) if guid.lower() in table else None
        if isinstance(blob, bytes) and len(blob) > 16:
            family.append(("{%s}" % uuid.UUID(bytes_le=blob[:16]), fix.recovery))
    changed = False
    for guid, to in family:
        if guid not in table or not to:
            continue
        for k, v in s.elements(table[guid]).items():
            if k[1] != "1" or not isinstance(v, bytes) or not _ids_in(v):
                continue
            new = _moved(v, to)
            if new != v:
                s.put(table[guid], k, new)
                changed = True
    if fix.path and str(entry.get(PATH, "")).lower() != fix.path.lower():
        s.put(table[me], PATH, fix.path)
        changed = True
        fix.done.append(f"The entry for Windows starts {fix.path} again.")
    if not changed:
        raise ValueError("the boot configuration already names the right partitions")
    s.save()
    return fix.done
