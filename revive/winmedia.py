"""Windows installation media that the user has: an ISO on the stick, or a Windows installation stick.

They hold every file of one Windows version, and a recovery system. Nothing of Microsoft's comes with SystemRevive.
A file is only taken in exactly the version this PC has, and only if this PC's own Windows knows its checksum. So an
ISO of the wrong version can't do harm, and neither can a file that somebody tampered with. The recovery system is another
matter: nothing here knows its checksum, so the user is told to use only what comes from Microsoft.
"""
from __future__ import annotations

import contextlib
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Dict, Iterable, Iterator, List, Optional, Set

from revive import winfiles, winstore
from revive.storage import Root

INSTALL = ("sources/install.wim", "sources/install.esd", "sources/install.swm")
RECOVERY = "Windows/System32/Recovery/Winre.wim"
ARCH = {"0": "x86", "9": "amd64", "12": "arm64"}
MAX_ISOS = 6
CATALOGUES = "Windows/System32/CatRoot"
HOW = ("Put a Windows ISO from Microsoft (microsoft.com/software-download) on this stick, in the drive REVIVE-DATA, or plug in a Windows "
       "installation stick. Then try again.")


class Unusable(Exception):
    """This isn't a Windows installation medium, or it's damaged."""


def _wimlib(*argv: str, text: str = "") -> bytes:
    env = {**os.environ, "WIMLIB_IMAGEX_IGNORE_CASE": "1", "LC_ALL": "C.UTF-8"}
    r = subprocess.run(["wimlib-imagex", *argv], input=text.encode(), capture_output=True, timeout=3600, env=env)
    if r.returncode:
        raise Unusable((r.stderr or r.stdout).decode("utf-8", "replace").strip()[-200:])
    return r.stdout


@dataclass
class Medium:
    """One installation medium, while it's open."""
    name: str                                  # for the user
    folder: str                                # where its files are
    wim: str
    images: List[Dict[str, str]] = field(default_factory=list)
    _files: Optional[Dict[str, str]] = None    # path in the store, in small letters -> as written

    def __post_init__(self):
        with tempfile.TemporaryDirectory() as d:
            _wimlib("info", self.wim, f"--extract-xml={d}/xml")
            with open(f"{d}/xml", "rb") as f:
                text = f.read(8 << 20).decode("utf-16", "replace")
        try:
            top = ET.fromstring(text)
        except ET.ParseError as exc:
            raise Unusable(str(exc)) from exc
        for image in top.iter("IMAGE"):
            get = lambda path: (image.findtext(path) or "").strip()[:60]                       # noqa: E731
            if get("WINDOWS/VERSION/BUILD"):
                self.images.append({
                    "index": str(int(image.get("INDEX", "1"))), "name": get("NAME"), "edition": get("WINDOWS/EDITIONID"),
                    "arch": ARCH.get(get("WINDOWS/ARCH"), "?"), "build": get("WINDOWS/VERSION/BUILD"),
                    "update": get("WINDOWS/VERSION/SPBUILD"), "languages": " ".join(x.text or "" for x in image.iter("LANGUAGE"))[:60]})
        if not self.images:
            raise Unusable("there's no Windows in it")

    def _call(self, *argv: str, text: str = "") -> bytes:
        parts = ["--ref=" + self.wim[:-4] + "*.swm"] if self.wim.endswith(".swm") else []
        return _wimlib(*argv, *parts, text=text)

    def about(self) -> Dict[str, str]:
        """For the report."""
        i = self.images[0]
        return {"name": self.name, "windows": re.sub(r"^(Windows \d+).*", r"\1", i["name"]), "build": f"{i['build']}.{i['update']}",
                "arch": i["arch"], "languages": i["languages"]}

    def choose(self, edition: str = "") -> str:
        """Number of the image for this edition. Most files are in all of them."""
        return next((i["index"] for i in self.images if edition and i["edition"].lower() == edition.lower()), self.images[-1]["index"])

    # -- Windows' files --

    def files(self, index: str) -> Dict[str, str]:
        """All files of the store of Windows' files, by path in it."""
        if self._files is None:
            self._files = {}
            for line in self._call("dir", self.wim, index, f"--path=/{winstore.STORE}").decode("utf-8", "replace").split("\n"):
                path = line[len(winstore.STORE) + 2:]
                if "/" in path:
                    self._files[path.lower()] = path
        return self._files

    def holders(self, index: str, name: str) -> List[str]:
        """Components that contain a file of this name directly."""
        end = "/" + name.lower()
        return [p.split("/")[0] for p in self.files(index).values() if p.lower().endswith(end) and p.count("/") == 1]

    def fetch(self, index: str, paths: Iterable[str]) -> Dict[str, bytes]:
        """Contents of files in the store; those that aren't there are left out."""
        there = [self.files(index)[p.lower()] for p in paths if p.lower() in self.files(index)]
        out: Dict[str, bytes] = {}
        for i in range(0, len(there), 40):
            some = there[i:i + 40]
            with tempfile.TemporaryDirectory() as d:
                with open(f"{d}/list", "w", encoding="utf-8") as f:
                    f.writelines(f'"/{winstore.STORE}/{p}"\n' for p in some)
                self._call("extract", self.wim, index, f"@{d}/list", "--no-globs", "--no-acls", "--no-attributes",
                           "--preserve-dir-structure", f"--dest-dir={d}/out")
                for p in some:
                    with open(f"{d}/out/{winstore.STORE}/{p}", "rb") as f:
                        out[p.lower()] = f.read(winfiles.MAX_FILE)
        return out

    # -- a recovery system --

    def recovery(self) -> str:
        """Number of an image whose recovery system can run on this PC, "" if there's none."""
        return next((i["index"] for i in self.images if i["arch"] == "amd64"), "")

    def recovery_size(self, index: str) -> int:
        text = self._call("dir", self.wim, index, f"--path=/{RECOVERY}", "--detailed").decode("utf-8", "replace")
        m = re.search(r"^Uncompressed size\s*=\s*(\d+)", text, re.M)
        return int(m.group(1)) if m else 0

    def copy_recovery(self, index: str, target: str) -> bytes:
        """Put the recovery system into the file `target`. Returns the contents of the RAM disk it needs (boot.sdi)."""
        folder = tempfile.mkdtemp(prefix="new-", dir=os.path.dirname(target))
        try:
            self._call("extract", self.wim, index, f"/{RECOVERY}", "--no-globs", "--no-acls", "--no-attributes", f"--dest-dir={folder}")
            os.replace(os.path.join(folder, "Winre.wim"), target)
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        return Root(self.folder, ignore_case=True).read("boot/boot.sdi", 16 << 20) or b""


def _medium(name: str, folder: str) -> Optional[Medium]:
    root = Root(folder, ignore_case=True)
    for rel in INSTALL:
        path = root.resolve(rel)
        if path and os.path.getsize(path):
            try:
                return Medium(name, folder, path)
            except (Unusable, OSError, subprocess.SubprocessError, ValueError):
                return None
    return None


def _places(top: str) -> List[str]:
    """ISO files, and folders an ISO was unpacked to: in `top` and one level below."""
    if os.path.isfile(top):
        return [top]
    out = [top]
    for depth in (0, 1):
        for d in [top] if depth == 0 else [e for e in out[1:] if os.path.isdir(e)]:
            try:
                names = sorted(os.listdir(d))
            except OSError:
                continue
            for n in names:
                path = os.path.join(d, n)
                if n.lower().endswith(".iso") and os.path.isfile(path) or os.path.isdir(path):
                    out.append(path)
    return [p for p in out if os.path.isfile(p)][:MAX_ISOS] + [p for p in out if os.path.isdir(p) and any(
        Root(p, ignore_case=True).resolve(rel) for rel in INSTALL)][:MAX_ISOS]


@contextlib.contextmanager
def opened(top: str) -> Iterator[List[Medium]]:
    """The media in a folder (or one ISO file), newest Windows first. Nothing in them is ever started or changed."""
    out, mounted = [], []
    try:
        for path in _places(top) if top else []:
            name, folder = os.path.basename(path.rstrip("/")) or "Windows files", path
            if os.path.isfile(path):
                folder = tempfile.mkdtemp(prefix="iso-")
                r = subprocess.run(["mount", "-t", "udf,iso9660", "-o", "ro,loop,nosuid,nodev,noexec", path, folder],
                                   stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
                if r.returncode:
                    os.rmdir(folder)
                    continue
                mounted.append(folder)
            m = _medium(name, folder)
            if m:
                out.append(m)
        yield sorted(out, key=lambda m: [int(x) if x.isdigit() else 0 for x in m.about()["build"].split(".")], reverse=True)
    finally:
        for folder in mounted:
            if subprocess.run(["umount", folder], capture_output=True).returncode:
                subprocess.run(["umount", "-l", folder], capture_output=True)
            with contextlib.suppress(OSError):
                os.rmdir(folder)


def look(top: str) -> List[Dict[str, str]]:
    """What is in a folder, for the report."""
    with opened(top) as media:
        return [m.about() for m in media]


@contextlib.contextmanager
def for_repair(ctx, busy: str = "") -> Iterator[List[Medium]]:
    """All media at hand during a repair: in the folder the engine was given, and on other drives. `busy`: a drive already in use."""
    from revive.repair import Cannot
    with contextlib.ExitStack() as stack:
        out = list(stack.enter_context(opened(ctx.media)))
        for kind, name, _ in ctx.scan.places:
            if kind == "media" and name != busy:
                try:
                    root = stack.enter_context(ctx.mounted(ctx.volume(name), write=False))
                except Cannot:
                    continue
                m = _medium(f"the installation files on {name}", root.path)
                out += [m] if m else []
        yield out


class Catalogues:
    """The lists of checksums of everything that was installed in this Windows. Microsoft signed them; that isn't checked here,
    because whoever can change them can change Windows itself."""

    def __init__(self, root: Root):
        self.root, self._data = root, b""

    def know(self, data: bytes) -> bool:
        try:
            lay = winfiles.layout(data)
        except (winfiles.NotProgram, winfiles.OldProgram):
            return False
        if not self._data:
            files = [f"{CATALOGUES}/{d}/{n}" for d in self.root.list(CATALOGUES) for n in self.root.list(f"{CATALOGUES}/{d}")
                     if n.lower().endswith(".cat")]
            self._data = b"".join(self.root.read(p, 32 << 20) or b"" for p in files) or b"\0"
        return any(winfiles.authentihash(data, lay, kind) in self._data for kind in ("sha256", "sha1"))


def genuine(data: bytes, wanted: Set[str], catalogues: Catalogues) -> bool:
    """Is this what Windows expects? `wanted`: SHA-256 checksums from Windows' own log, if it named any."""
    if wanted:
        return hashlib.sha256(data).hexdigest() in wanted
    return not winfiles.damage(data) and catalogues.know(data)
