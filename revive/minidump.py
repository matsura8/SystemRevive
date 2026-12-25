"""Which driver crashed Windows? Reads the small dumps in Windows\\Minidump.

A small dump holds the stop code with its four values, the kernel's stack and the list of loaded
drivers. The format isn't documented by Microsoft, so nothing is assumed: the driver list is used
only if every name in it is readable and every address makes sense.
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

TRIAGE = 0x2000
ENTRY_SIZES = (0x90, 0x98, 0xA0)
# Stop code -> which of its values (1-4) is the address of the code that failed
CODE_AT = {0x0A: 4, 0xD1: 4, 0x1E: 2, 0x3B: 2, 0x7E: 2, 0x8E: 2, 0x50: 3, 0xBE: 0, 0xC5: 4, 0xD5: 3, 0xCE: 3, 0x116: 2, 0x117: 2,
           0x10D: 0, 0xFC: 1}
WINDOWS_OWN = {"ntoskrnl.exe", "ntkrnlmp.exe", "hal.dll", "win32k.sys", "win32kbase.sys", "win32kfull.sys", "ndis.sys", "tcpip.sys",
               "fltmgr.sys", "wdf01000.sys", "storport.sys", "ntfs.sys", "dxgkrnl.sys", "dxgmms1.sys", "dxgmms2.sys", "ci.dll",
               "watchdog.sys", "ksecdd.sys", "cng.sys", "classpnp.sys", "usbport.sys", "usbhub3.sys", "usbxhci.sys", "portcls.sys",
               "kdcom.dll", "kd.dll", "mcupdate_genuineintel.dll", "mcupdate_authenticamd.dll", "clfs.sys", "tm.sys", "pshed.dll",
               "bootvid.dll", "acpi.sys", "wmilib.sys", "pci.sys", "netio.sys", "fwpkclnt.sys", "partmgr.sys", "volmgr.sys",
               "volsnap.sys", "disk.sys", "ks.sys", "hidclass.sys", "afd.sys", "nt", "verifierext.sys", "werkernel.sys", "ucx01000.sys"}
# Hardware checks and power failures carry no faulty driver in them
NOT_A_DRIVER = {0x124, 0x1A, 0x7A, 0x77, 0x7B, 0xED, 0x24, 0xEF, 0xF4, 0x101, 0x154, 0xC000021A, 0xC0000218}


@dataclass
class Dump:
    code: int
    values: Tuple[int, ...]
    drivers: List[Tuple[str, int, int]] = field(default_factory=list)     # (name, base, size)
    stack: List[int] = field(default_factory=list)
    broken: str = ""                          # Windows' own opinion

    def driver_at(self, address: int) -> str:
        return next((n for n, base, size in self.drivers if base <= address < base + size), "")

    def suspect(self) -> Tuple[str, str, float]:
        """(driver, why, confidence), or empty."""
        if self.code in NOT_A_DRIVER:
            return "", "", 0
        if self.broken and self.broken.lower() not in WINDOWS_OWN:
            return self.broken, "Windows named this driver in the crash record", 0.85
        place = CODE_AT.get(self.code, 0)
        name = self.driver_at(self.values[place - 1]) if place else ""
        if name and name.lower() not in WINDOWS_OWN:
            return name, "the failing instruction was in this driver", 0.85
        for address in self.stack:
            name = self.driver_at(address)
            if name and name.lower() not in WINDOWS_OWN:
                return name, "this driver was at work when Windows crashed", 0.6
        return "", "", 0


def _string(data: bytes, at: int) -> str:
    """A length, then UTF-16 text. The length counts characters."""
    if not 0 < at < len(data) - 6:
        return ""
    n = struct.unpack_from("<I", data, at)[0]
    if not 0 < n < 300 or at + 4 + 2 * n > len(data):
        return ""
    return data[at + 4:at + 4 + 2 * n].decode("utf-16-le", "replace").split("\0")[0].replace("/", "\\").rsplit("\\", 1)[-1]


def _drivers(data: bytes, at: int, count: int) -> List[Tuple[str, int, int]]:
    if not 0 < count < 2000:
        return []
    for size in ENTRY_SIZES:
        out = []
        for i in range(count):
            here = at + i * size
            if here + 0x4C > len(data):
                break
            name = _string(data, struct.unpack_from("<I", data, here)[0])
            base, length = struct.unpack_from("<Q", data, here + 0x38)[0], struct.unpack_from("<I", data, here + 0x48)[0]
            if not re.fullmatch(r"[\w.+\-$@ ()\[\]{}~!&]{1,120}", name) or base < 1 << 47 or base & 0xFFF or not 0 < length < 1 << 30:
                break
            out.append((name, base, length))
        else:
            return out
    return []


def parse(data: bytes) -> Optional[Dump]:
    """None if it's no 64-bit kernel dump. The driver list may be empty."""
    if data[:8] != b"PAGEDU64" or len(data) < 0x60:
        return None
    dump = Dump(struct.unpack_from("<I", data, 0x38)[0], struct.unpack_from("<4Q", data, 0x40))
    if len(data) < TRIAGE + 0x50 or struct.unpack_from("<I", data, 0xF98)[0] != 4:
        return dump
    t = struct.unpack_from("<18I", data, TRIAGE)
    dump.drivers = _drivers(data, t[12], t[13])
    if dump.drivers:
        dump.broken = _string(data, t[16])
        at, size = t[10], min(t[11], 1 << 20)
        if 0 < at < len(data):
            raw = data[at:at + size]
            dump.stack = list(struct.unpack(f"<{len(raw) // 8}Q", raw[:len(raw) // 8 * 8]))
    return dump
