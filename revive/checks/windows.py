"""Installed Windows systems: boot configuration, core files, registry,
storage drivers, updates and crash records."""
from __future__ import annotations

import re
import struct
import time
import uuid
from typing import Dict, List, Optional, Tuple

from revive import ptable
from revive.causes import STOP_CODES
from revive.checks.filesystems import check_space
from revive.scan import System
from revive.storage import Root

SYS32 = "Windows/System32"
CORE_FILES = ("ntoskrnl.exe", "hal.dll", "ntdll.dll", "kernel32.dll", "smss.exe", "csrss.exe", "wininit.exe",
              "winlogon.exe", "services.exe", "lsass.exe")
CORE_DRIVERS = ("disk", "partmgr", "volmgr", "mountmgr", "volume", "pci", "ACPI", "fltmgr")
# Linux driver of the disk controller -> Windows services that can drive it
CONTROLLERS = {"nvme": ("stornvme",), "ahci": ("storahci", "iaStorAC", "iaStorA", "iaStorV", "amd_sata"),
               "vmd": ("iaStorVD", "iaStorAC", "vmd"), "hv_storvsc": ("storvsc",), "virtio_blk": ("viostor",),
               "virtio_scsi": ("vioscsi",), "ata_piix": ("intelide", "atapi")}
EVENT_SECONDS = 12


# --- registry files --------------------------------------------------------------

class Hive:
    """Small read-only wrapper around hivex."""

    def __init__(self, path: str):
        import hivex
        self.h = hivex.Hivex(path)

    def node(self, *keys: str) -> Optional[int]:
        n = self.h.root()
        for k in keys:
            n = self.h.node_get_child(n, k)
            if not n:
                return None
        return n

    def children(self, node: int) -> Dict[str, int]:
        return {self.h.node_name(c): c for c in self.h.node_children(node)}

    def get(self, node: Optional[int], name: str):
        """dword -> int, strings -> str, binary -> bytes, missing -> None"""
        for v in self.h.node_values(node) if node else []:
            if self.h.value_key(v).lower() == name.lower():
                kind, data = self.h.value_value(v)
                if kind == 4 and len(data) >= 4:
                    return struct.unpack_from("<I", data)[0]
                if kind in (1, 2):
                    return data.decode("utf-16-le", "replace").split("\0")[0]
                if kind == 7:
                    return [s for s in data.decode("utf-16-le", "replace").split("\0") if s]
                return data
        return None


def open_hive(root: Root, rel: str) -> Tuple[Optional[Hive], str]:
    """(hive, problem). problem is "" when fine."""
    if not root.exists(rel):
        return None, "is missing"
    head = root.read(rel, 512)
    if head is None:
        return None, "can't be read"
    if len(head) < 512:
        return None, "is empty"
    if head[:4] != b"regf":
        return None, "has no valid header"
    want = 0
    for (word,) in struct.iter_unpack("<I", head[:508]):
        want ^= word
    want = {0: 1, 0xFFFFFFFF: 0xFFFFFFFE}.get(want, want)
    if struct.unpack_from("<I", head, 508)[0] != want:
        return None, "has a damaged header"
    try:
        hive = Hive(root.resolve(rel))
        hive.children(hive.h.root())
        return hive, ""
    except (RuntimeError, OSError) as exc:
        return None, f"can't be opened ({exc})"


# --- boot configuration -----------------------------------------------------------

def parse_device(blob: bytes) -> Optional[Tuple[str, str]]:
    """(partition id, disk id) of a BCD device element, or None when it isn't
    a plain partition. GPT ids are GUIDs; MBR ids are "start in bytes" and
    "disk signature"."""
    if len(blob) < 0x48 or struct.unpack_from("<I", blob, 0x10)[0] != 6:
        return None
    if struct.unpack_from("<I", blob, 0x34)[0] == 0:
        return str(uuid.UUID(bytes_le=blob[0x20:0x30])), str(uuid.UUID(bytes_le=blob[0x38:0x48]))
    return str(struct.unpack_from("<Q", blob, 0x20)[0]), "%08x" % struct.unpack_from("<I", blob, 0x38)[0]


def read_bcd(hive: Hive) -> Tuple[Optional[dict], str]:
    """(the entry Windows starts with, problem)"""
    objects = hive.node("Objects")
    if not objects:
        return None, "has no entries"
    table = {}
    for guid, node in hive.children(objects).items():
        kids = {k.lower(): n for k, n in hive.children(node).items()}
        kind = hive.get(kids.get("description"), "Type")
        elements = {e.lower(): hive.get(n, "Element") for e, n in hive.children(kids["elements"]).items()} \
            if "elements" in kids else {}
        table[guid.lower()] = (kind, elements)
    manager = next((e for k, e in table.values() if k == 0x10100002), None)
    if manager is None:
        return None, "has no boot manager entry"
    order = manager.get("24000001") or []
    for guid in [manager.get("23000003")] + (order if isinstance(order, list) else [order]):
        kind, elements = table.get(str(guid).lower(), (None, {}))
        if kind == 0x10200003:
            return {"osdevice": elements.get("21000001"), "path": elements.get("12000002"),
                    "name": elements.get("12000004") or "Windows"}, ""
    return None, "has no entry for Windows"


# --- checks ------------------------------------------------------------------------

def check(scan) -> None:
    for v in scan.storage.volumes:
        if v.root and v.fs.type == "ntfs" and v.root.exists(SYS32) and v.root.exists("Windows/System32/config"):
            s = System("windows", "Windows", v, v.root)
            if s.disk and s.disk.table.kind != "none":
                s.needs_uefi = s.disk.table.kind == "gpt"
            scan.systems.append(s)
            _check_registry(scan, s)
            _check_files(scan, s)
            _check_state(scan, s)
            _check_crashes(scan, s)
            _check_events(scan, s)
            check_space(scan, s, "The main drive", v, 1 << 30)
    systems = [s for s in scan.systems if s.kind == "windows"]
    for s in systems:
        _check_boot(scan, s, s.disk, s.needs_uefi, len(systems) > 1)
    if not systems and (not scan.systems or any(fs.type == "ntfs" for _, _, fs in scan.lost)):
        # Windows' own partition may be gone while its boot files still point to it.
        for v in scan.storage.esps():
            if v.root and v.root.exists("EFI/Microsoft/Boot/BCD") \
                    and not any(x.fs.type == "bitlocker" for x in scan.storage.volumes):
                _check_boot(scan, None, v.disk, True, False)
                break
    if not systems:                      # BitLocker hides Windows, but not its boot files
        for v in scan.storage.volumes:
            if v.fs.type == "bitlocker" and v.disk and v.disk.table.kind == "gpt" and (
                    not scan.systems or any(e.root and e.root.exists("EFI/Microsoft") for e in scan.storage.esps())):
                _check_boot(scan, None, v.disk, True, False)
                break


def _check_registry(scan, s) -> None:
    root, v = s.root, s.volume
    soft, problem = open_hive(root, f"{SYS32}/config/SOFTWARE")
    if problem:
        scan.add("win.registry.damaged", s.name, f"The SOFTWARE registry file {problem}.",
                 [(f"\\{SYS32}\\config\\SOFTWARE".replace("/", "\\"), problem)], 0.95, volume=v)
    else:
        cv = soft.node("Microsoft", "Windows NT", "CurrentVersion")
        name, build = soft.get(cv, "ProductName"), soft.get(cv, "CurrentBuild")
        if name:
            if str(build).isdigit() and int(build) >= 22000:
                name = name.replace("Windows 10", "Windows 11")   # Microsoft never updated this value
            s.name = " ".join(x for x in (name, soft.get(cv, "DisplayVersion")) if x)
        s.facts["build"] = build

    system, problem = open_hive(root, f"{SYS32}/config/SYSTEM")
    if problem:
        scan.add("win.registry.damaged", s.name, f"The SYSTEM registry file {problem}.",
                 [(f"\\{SYS32}\\config\\SYSTEM".replace("/", "\\"), problem)], 0.95, volume=v)
        return
    current = system.get(system.node("Select"), "Current")
    services = system.node(f"ControlSet{current or 1:03d}", "Services")
    if not services:
        scan.add("win.registry.damaged", s.name, "The SYSTEM registry file has no list of drivers.",
                 [("SYSTEM hive", f"ControlSet{current or 1:03d}\\Services missing")], 0.95, volume=v)
        return
    _check_drivers(scan, s, system, services)


def _check_drivers(scan, s, hive, services) -> None:
    names = {n.lower(): node for n, node in hive.children(services).items()}

    def start(name: str) -> Tuple[Optional[int], str]:
        """Effective start type at boot (0 = loaded by the boot loader)."""
        node = names.get(name.lower())
        value = hive.get(node, "Start")
        override = hive.children(node).get("StartOverride") if node else None
        # Windows sets StartOverride\0 on storage drivers this PC didn't need at setup.
        over = hive.get(override, "0") if override else None
        return (over, "StartOverride\\0") if over is not None and value == 0 else (value, "Start")

    def report(name: str, value, where: str, confidence: float) -> None:
        scan.add("win.driver.boot_disabled", s.name,
                 f"The driver {name} is {'missing from the registry' if value is None else 'not loaded at startup'}.",
                 [(f"SYSTEM registry, Services\\{name}", "not present" if value is None else f"{where} = {value} (needs 0)")],
                 confidence, volume=s.volume)

    for name in CORE_DRIVERS:
        value, where = start(name)
        if value in (2, 3, 4) or (value is None and name in ("disk", "partmgr", "volmgr")):
            report(name, value, where, 0.95)

    wanted = CONTROLLERS.get(s.disk.driver if s.disk else "", ())
    if wanted:
        states = {n: start(n) for n in wanted}
        if not any(value == 0 for value, _ in states.values()):
            name = next((n for n in wanted if states[n][0] is not None), wanted[0])
            report(name, *states[name], 0.9 if states[name][1] == "Start" else 0.75)
    elif s.disk and s.disk.bus == "image":
        # The PC isn't here to ask, but nothing turns these off in a healthy Windows.
        for name in ("storahci", "stornvme"):
            value, where = start(name)
            if value == 4:
                report(name, value, where, 0.75)


def _check_files(scan, s) -> None:
    root = s.root
    gone = [n for n in CORE_FILES if not root.exists(f"{SYS32}/{n}")]
    empty = [n for n in CORE_FILES if n not in gone and root.size(f"{SYS32}/{n}") == 0]
    if gone or empty:
        text = "; ".join(x for x in (f"missing: {', '.join(gone)}" if gone else "",
                                     f"empty: {', '.join(empty)}" if empty else "") if x)
        scan.add("win.system_files.missing", s.name, text[0].upper() + text[1:] + ".",
                 [("\\Windows\\System32", text)], 0.95, volume=s.volume)


def _check_boot(scan, s, disk, uefi, several: bool) -> None:
    """The way from the firmware to Windows: boot manager, BCD, winload."""
    name = s.name if s else "Windows"
    vols = [v for v in scan.storage.volumes if v.root and v.disk is disk]
    if uefi:
        boot = next((v for v in vols if v.part and v.part.is_esp), None) or \
            next((v for v in scan.storage.esps() if v.root and v.root.exists("EFI/Microsoft")), None)
        manager, store = "EFI/Microsoft/Boot/bootmgfw.efi", "EFI/Microsoft/Boot/BCD"
    else:
        boot = next((v for v in vols if v.part and v.part.active), None) or \
            next((v for v in vols if v.root.exists("bootmgr") or v.root.exists("Boot/BCD")), None) or (s and s.volume)
        manager, store = "bootmgr", "Boot/BCD"
    if not boot:                          # boot.py or the file system checks explain why
        return
    if s:
        s.facts["boot_volume"] = boot.name

    def dos(path: str) -> str:
        return f"{boot.name}:\\" + path.replace("/", "\\")

    if not boot.root.exists(manager) or boot.root.size(manager) == 0:
        scan.add("win.bootmgr.missing", name, f"{dos(manager)} doesn't exist or is empty.",
                 [(dos(manager), "missing or empty")], 0.95, volume=boot)
    hive, problem = open_hive(boot.root, store)
    if problem == "is missing":
        scan.add("win.bcd.missing", name, f"{dos(store)} doesn't exist.", [(dos(store), "missing")], 0.97, volume=boot)
        return
    entry = None
    if not problem:
        try:
            entry, problem = read_bcd(hive)
        except (RuntimeError, OSError) as exc:
            problem = f"can't be read ({exc})"
    if problem:
        scan.add("win.bcd.damaged", name, f"{dos(store)} {problem}.", [(dos(store), problem)], 0.95, volume=boot)
        return

    target = parse_device(entry["osdevice"]) if isinstance(entry["osdevice"], bytes) else None
    home = s.volume if s else None
    if target:
        home = _find_partition(scan, *target)
        if not home and not any(d.table.kind == "gpt" and not d.table.parts for d in scan.storage.disks):
            scan.add("win.bcd.wrong_device", name, f'The entry "{entry["name"]}" names a partition that wasn\'t found.',
                     [(dos(store), f"osdevice: partition {target[0]} on disk {target[1]}"),
                      ("partitions found", ", ".join(v.partuuid for v in scan.storage.volumes if v.partuuid))],
                     0.95, volume=boot)
    path = entry["path"] if isinstance(entry["path"], str) else ""
    if home and home.root and path and (not home.root.exists(path) or home.root.size(path) == 0):
        scan.add("win.loader.missing", name, f"{path} doesn't exist or is empty.",
                 [(dos(store), f"path: {path}"), (home.name + ":" + path, "missing or empty")], 0.95, volume=home)


def _find_partition(scan, part: str, disk: str):
    for v in scan.storage.volumes:
        if not v.part or not v.disk:
            continue
        if v.disk.table.kind == "gpt" and v.partuuid == part:
            return v
        if v.disk.table.kind == "mbr" and v.disk.table.disk_id == disk and str(v.part.start) == part:
            return v
    return None


def _check_state(scan, s) -> None:
    root, v = s.root, s.volume
    if (root.read("hiberfil.sys", 4) or b"").lower() == b"hibr":
        scan.add("win.hibernated", s.name, "", [("\\hiberfil.sys", "holds a saved session")], volume=v)
    if root.exists("Windows/WinSxS/pending.xml"):
        scan.add("win.update.pending", s.name, "", [("\\Windows\\WinSxS\\pending.xml", "present")], 0.8, volume=v)
    text = root.text(f"{SYS32}/LogFiles/Srt/SrtTrail.txt", 1 << 20)
    if text:
        m = re.findall(r"Root cause found:\s*-*\s*(.+)", text)
        scan.add("win.startup_repair_failed", s.name, m[-1].strip() if m else "",
                 [("SrtTrail.txt", m[-1].strip() if m else text[-300:])], 0.8, volume=v)


def bugcheck(head: bytes) -> Optional[int]:
    """Stop code from the start of a Windows kernel dump."""
    if head[:8] == b"PAGEDU64" and len(head) >= 0x3C:
        return struct.unpack_from("<I", head, 0x38)[0]
    if head[:8] == b"PAGEDUMP" and len(head) >= 0x2C:
        return struct.unpack_from("<I", head, 0x28)[0]
    return None


def _mtime(root: Root, rel: str) -> float:
    import os
    try:
        return os.stat(root.resolve(rel) or "").st_mtime
    except OSError:
        return 0


def _check_crashes(scan, s) -> None:
    root = s.root
    files = [f"Windows/Minidump/{n}" for n in root.list("Windows/Minidump") if n.lower().endswith(".dmp")]
    files = [f for f in files + ["Windows/MEMORY.DMP"] if _mtime(root, f)]
    # "Recent" is measured against when Windows last ran, not against today.
    last_run = max([_mtime(root, f"{SYS32}/config/SYSTEM"), _mtime(root, f"{SYS32}/winevt/Logs/System.evtx")]
                   + [_mtime(root, f) for f in files])
    found: Dict[int, List[str]] = {}
    for f in sorted(files, key=lambda f: -_mtime(root, f))[:20]:
        code = bugcheck(root.read(f, 64) or b"")
        if code is not None and last_run - _mtime(root, f) < 30 * 86400:
            day = time.strftime("%Y-%m-%d", time.gmtime(_mtime(root, f)))
            found.setdefault(code, []).append(f"{day} {f.rsplit('/', 1)[-1]}")
    for code, seen in found.items():
        label, points_to = STOP_CODES.get(code, ("", ""))
        scan.add("win.bugcheck", f"{s.name}, stop code 0x{code:08X}",
                 f"{label or 'Unknown code'}, seen {len(seen)} time{'s' if len(seen) > 1 else ''}."
                 + (f" This usually points to {points_to}." if points_to else ""),
                 [("crash dumps", "\n".join(seen[:5]))], 0.8, volume=s.volume)


def _check_events(scan, s) -> None:
    path = s.root.resolve(f"{SYS32}/winevt/Logs/System.evtx")
    size = s.root.size(f"{SYS32}/winevt/Logs/System.evtx")
    if not path or not size:
        return
    disk, hardware = [], []
    try:
        for provider, event, when in recent_events(path, EVENT_SECONDS):
            line = f"{when} {provider} event {event}"
            if (provider.lower(), event) in (("disk", 7), ("disk", 51), ("disk", 153), ("ntfs", 55),
                                             ("microsoft-windows-ntfs", 55), ("disk", 11)):
                disk.append(line)
            elif provider == "Microsoft-Windows-WHEA-Logger" and event in (1, 18, 20, 46, 47):
                hardware.append(line)
    except Exception as exc:                 # a damaged log must not stop the other checks
        scan.notes.append(f"The Windows event log couldn't be read completely ({type(exc).__name__}).")
    if disk:
        scan.add("hw.windows_disk_errors", s.name, f"{len(disk)} disk errors among the latest events.",
                 [("System event log", "\n".join(disk[:5]))], 0.7, volume=s.volume)
    if hardware:
        scan.add("hw.windows_hw_errors", s.name, f"{len(hardware)} hardware errors among the latest events.",
                 [("System event log", "\n".join(hardware[:5]))], 0.7, volume=s.volume)


def recent_events(path: str, seconds: float):
    """(provider, event id, time) from the newest 64 KB blocks backwards."""
    import mmap

    from Evtx.Evtx import ChunkHeader
    stop = time.monotonic() + seconds
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as buf:
        if buf[:8] != b"ElfFile\0":
            return
        chunks = []
        for off in range(4096, len(buf) - 65535, 65536):
            if buf[off:off + 8] == b"ElfChnk\0":
                chunks.append((struct.unpack_from("<Q", buf, off + 32)[0], off))   # last record number
        for _, off in sorted(chunks, reverse=True):
            for record in ChunkHeader(buf, off).records():
                if time.monotonic() > stop:
                    return
                xml = record.xml()
                p = re.search(r'<Provider Name="([^"]*)"', xml)
                e = re.search(r"<EventID[^>]*>(\d+)<", xml)
                if p and e:
                    yield p.group(1), int(e.group(1)), str(record.timestamp())[:19]
