"""Spare copies of Windows' own files, from the store every Windows keeps on its drive.

Windows/WinSxS holds each system file once more. Usually that is the same file under a second name (a
hard link), so damage inside the file hits both. For the files needed to start there is a real second,
compressed copy in WinSxS/Backup. A spare is only used if it is a complete, undamaged program.
"""
from __future__ import annotations

import base64
import ctypes
import ctypes.util
import hashlib
import os
import re
import struct
from dataclasses import dataclass
from typing import Dict, Iterator, List, Optional, Set, Tuple

from revive import winfiles
from revive.storage import Root

STORE = "Windows/WinSxS"
# <processor>_<name>_<key>_<version>_<language>_<hash>
COMPONENT = re.compile(r"^(amd64|arm64|wow64|x86)_(.+)_([0-9a-f]{16})_(\d+(?:\.\d+){3})_([^_]+)_([0-9a-f]{16})", re.I)
DRIVERS = "Windows/System32/DriverStore/FileRepository"
PROGRAMS = (".exe", ".dll", ".sys", ".efi", ".drv", ".ocx", ".cpl")
LZMS = 3                                       # number of this method in wimlib
MAX_CHUNK = 64 << 20


@dataclass
class Spare:
    path: str                                  # inside the Windows drive
    version: Tuple[int, ...]
    packed: bool
    component: str


def unpack(data: bytes) -> Optional[bytes]:
    """Contents of a file the way WinSxS/Backup keeps it; None if it can't be read."""
    if data[:4] != b"DCS\x01":
        return data if data[:2] == b"MZ" else None
    if len(data) < 12:
        return None
    try:
        lib = ctypes.CDLL("libwim.so.15")
    except OSError:
        return None
    count, total = struct.unpack_from("<II", data, 4)
    if total > winfiles.MAX_FILE:
        return None
    out, at = [], 12
    for _ in range(count):
        if at + 8 > len(data):
            return None
        packed, size = struct.unpack_from("<II", data, at)     # `packed` counts the size field behind it
        chunk = data[at + 8:at + 4 + packed]
        if packed < 4 or len(chunk) != packed - 4 or not 0 < size <= MAX_CHUNK:
            return None
        if len(chunk) == size:
            out.append(chunk)
        else:
            tool = ctypes.c_void_p()
            if lib.wimlib_create_decompressor(LZMS, ctypes.c_size_t(size), ctypes.byref(tool)):
                return None
            try:
                plain = ctypes.create_string_buffer(size)
                if lib.wimlib_decompress(chunk, ctypes.c_size_t(len(chunk)), plain, ctypes.c_size_t(size), tool):
                    return None
            finally:
                lib.wimlib_free_decompressor.argtypes = [ctypes.c_void_p]
                lib.wimlib_free_decompressor(tool)
            out.append(plain.raw)
        at += 4 + packed
    data = b"".join(out)
    return data if len(data) == total else None


class Store:
    def __init__(self, root: Root):
        self.root = root
        self.folders = [d for d in root.list(STORE) if COMPONENT.match(d)]
        self.backup = [n for n in root.list(f"{STORE}/Backup") if COMPONENT.match(n) and not n.endswith(".manifest")]
        self._names: Optional[Dict[str, List[str]]] = None

    def _where(self, name: str) -> List[str]:
        """Components with a file of this name. Listing them all takes seconds, so it's done once."""
        if self._names is None:
            self._names = {}
            for d in self.folders:
                for n in self.root.list(f"{STORE}/{d}"):
                    self._names.setdefault(n.lower(), []).append(d)
        return self._names.get(name.lower(), [])

    def spares(self, rel: str) -> List[Spare]:
        """Copies of a file, newest version first; of the same version the packed one last."""
        name, small = rel.rsplit("/", 1)[-1], "/syswow64/" in rel.lower()      # that folder is for 32-bit programs

        def fits(text: str) -> bool:
            return (COMPONENT.match(text).group(1).lower() in ("wow64", "x86")) == small

        def version(text: str) -> Tuple[int, ...]:
            return tuple(int(x) for x in COMPONENT.match(text).group(4).split("."))
        out = [Spare(f"{STORE}/{d}/{name}", version(d), False, d) for d in self._where(name) if fits(d)]
        for n in filter(fits, self.backup):
            m = COMPONENT.match(n)
            if re.fullmatch(rf"_{re.escape(name)}_[0-9a-f]{{8}}", n[m.end():], re.I):
                out.append(Spare(f"{STORE}/Backup/{n}", version(n), True, n[:m.end()]))
        if not out and rel.lower().endswith(".sys"):         # drivers from other makers have a store of their own
            out = [Spare(f"{DRIVERS}/{d}/{name}", (0,), False, d) for d in self.root.list(DRIVERS)
                   if self.root.exists(f"{DRIVERS}/{d}/{name}")]
        return sorted(out, key=lambda s: (s.version, not s.packed), reverse=True)

    def good(self, rel: str) -> Iterator[Tuple[Spare, bytes]]:
        """Undamaged copies of the newest version only: mixing versions could stop Windows too."""
        spares = self.spares(rel)
        for s in spares:
            if s.version != spares[0].version:
                break
            size = self.root.size(s.path)
            data = self.root.read(s.path, size + 1) if size and size <= winfiles.MAX_FILE else None
            data = unpack(data) if data and s.packed else data
            if data and data[:2] == b"MZ" and not winfiles.damage(data):
                yield s, data


    def home(self, rel: str) -> Tuple[Optional[str], List[str]]:
        """Where in the store a file belongs: (component, components it could be). The component is known if the file is one of the
        store's under a second name, or if only one kind of component has such a file."""
        name, small = rel.rsplit("/", 1)[-1], "/syswow64/" in rel.lower()
        some = [d for d in self._where(name) if (COMPONENT.match(d).group(1).lower() in ("wow64", "x86")) == small]
        linked = [d for d in some if same_file(self.root, f"{STORE}/{d}/{name}", rel)]
        return (linked[0] if linked else newest(some)), some


def newest(components: List[str]) -> Optional[str]:
    """The newest version, if these are all versions of one component."""
    if len({(m.group(1).lower(), m.group(2).lower()) for m in map(COMPONENT.match, components)}) != 1:
        return None
    return max(components, key=lambda d: [int(x) for x in COMPONENT.match(d).group(4).split(".")])


def lost_files(text: str) -> Dict[str, Set[str]]:
    """Files of the store that Windows' own check (DISM, sfc) found damaged and couldn't replace, from its log:
    {component/file: SHA-256 checksums it should have}. These lines are the same in every language."""
    wanted: Dict[Tuple[str, str], Set[str]] = {}
    lost: Dict[str, Set[str]] = {}
    name, sums = "", set()
    for line in text.splitlines():
        m = re.search(r"Hashes for file member \[l:[^\]]*\][\"']([^\"']+)[\"'] do not match", line)
        if m:
            name, sums = m.group(1).lower(), set()
            continue
        m = re.match(r"\s*Expected: \{l:32[^}]*?b:([0-9A-Za-z+/=]+)\}", line)
        if m and name:
            sums = {m.group(1).lower()} if re.fullmatch(r"[0-9a-fA-F]{64}", m.group(1)) else _base64(m.group(1))
            continue
        m = re.search(r"Unable to repair payload file \(\[l:[^\]]*\][\"']([^\"']+)[\"']\) for component \(\[l:[^\]]*\][\"']([^\"']+)[\"']", line)
        if m and m.group(1).lower() == name:
            wanted.setdefault((m.group(2).lower(), name), set()).update(sums)
            continue
        m = re.search(r"CSI Payload Corrupt\s+(\S+)\s+(\S+\\.+?)\s*$", line)
        if m:
            path = m.group(2).replace("\\", "/")
            if COMPONENT.match(path) and ".." not in path.split("/"):
                if m.group(1) == "(n)":                      # not repaired
                    lost.setdefault(path, set())
                else:
                    lost.pop(path, None)
    for path, sums in lost.items():
        component, _, file = path.lower().partition("/")
        sums |= wanted.get((component, file), set())
    return lost


def _base64(text: str) -> Set[str]:
    try:
        data = base64.b64decode(text, validate=True)
    except ValueError:
        return set()
    return {data.hex()} if len(data) == 32 else set()


def still_lost(root: Root, path: str, sums: Set[str]) -> bool:
    data = root.read(f"{STORE}/{path}", winfiles.MAX_FILE)
    if data is None:
        return True
    return hashlib.sha256(data).hexdigest() not in sums if sums else bool(winfiles.damage(data)) and path.lower().endswith(PROGRAMS)


def same_file(root: Root, a: str, b: str) -> bool:
    try:
        return os.path.samefile(root.resolve(a) or "", root.resolve(b) or "")
    except OSError:
        return False
