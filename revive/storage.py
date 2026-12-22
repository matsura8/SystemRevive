"""Disks, partitions and read-only access to what is on them (PLAN.md §9).

Order matters: every internal disk is locked read-only in the kernel before
anything on it is mounted, because "mount -o ro" alone still replays journals.
"""
from __future__ import annotations

import glob
import os
import re
import stat
import tempfile
from dataclasses import dataclass, field, replace
from typing import Dict, Iterator, List, Optional, Tuple

from revive import fsprobe, ptable
from revive.runner import Runner

SAFE = "ro,nosuid,nodev,noexec"
MOUNT_OPTS = {
    "ext4": SAFE + ",noload", "ext3": SAFE + ",noload", "ext2": SAFE,
    "xfs": SAFE + ",norecovery,nouuid",
    "btrfs": SAFE + ",rescue=nologreplay",
    "f2fs": SAFE + ",norecovery",
    "vfat": SAFE, "exfat": SAFE, "ntfs": SAFE,
}
LABEL = "SYSTEMREVIVE"


# --- reading files on a rescued disk ------------------------------------------

class Root:
    """A directory tree from another system. Paths never escape it: absolute
    symlinks are resolved against this root, not against the rescue system."""

    def __init__(self, path: str, ignore_case: bool = False):
        self.path = path
        self.ignore_case = ignore_case
        self.overlays: Dict[str, "Root"] = {}   # "/boot" -> separate volume

    def _pick(self, directory: str, name: str) -> str:
        full = os.path.join(directory, name)
        if not self.ignore_case or os.path.lexists(full):
            return full
        try:
            for entry in os.listdir(directory):
                if entry.lower() == name.lower():
                    return os.path.join(directory, entry)
        except OSError:
            pass
        return full

    def resolve(self, rel: str) -> Optional[str]:
        """Real path of `rel` inside this root, or None if it doesn't exist."""
        rel = "/" + rel.replace("\\", "/").strip("/")
        for prefix, other in sorted(self.overlays.items(), key=lambda kv: -len(kv[0])):
            if rel == prefix or rel.startswith(prefix + "/"):
                return other.resolve(rel[len(prefix):])
        todo, cur, hops = [p for p in rel.split("/") if p], self.path, 0
        while todo:
            part = todo.pop(0)
            if part == ".":
                continue
            if part == "..":
                cur = self.path if cur == self.path else os.path.dirname(cur)
                continue
            nxt = self._pick(cur, part)
            try:
                st = os.lstat(nxt)
            except (OSError, ValueError):
                return None
            if stat.S_ISLNK(st.st_mode):
                hops += 1
                if hops > 40:
                    return None
                try:
                    target = os.readlink(nxt)
                except OSError:
                    return None
                if target.startswith("unsupported reparse"):
                    return nxt        # ntfs-3g can't read it (e.g. CompactOS), but it's there
                if target.startswith("/"):
                    cur = self.path
                todo = [p for p in target.split("/") if p] + todo
                continue
            cur = nxt
        return cur

    def exists(self, rel: str) -> bool:
        return self.resolve(rel) is not None

    def is_link(self, rel: str) -> bool:
        parent = self.resolve(os.path.dirname(rel.rstrip("/")))
        return bool(parent) and os.path.islink(self._pick(parent, os.path.basename(rel)))

    def size(self, rel: str) -> Optional[int]:
        p = self.resolve(rel)
        try:
            return os.stat(p).st_size if p and os.path.isfile(p) else None
        except OSError:
            return None

    def read(self, rel: str, limit: int = 4 << 20, offset: int = 0) -> Optional[bytes]:
        """Contents of a regular file; None when missing or unreadable."""
        p = self.resolve(rel)
        if not p:
            return None
        try:
            fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            return None
        with os.fdopen(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return None
            try:
                f.seek(offset)
                return f.read(limit)
            except OSError:
                return None

    def text(self, rel: str, limit: int = 4 << 20) -> Optional[str]:
        data = self.read(rel, limit)
        if data is None:
            return None
        if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
            return data.decode("utf-16", "replace")
        return data.decode("utf-8", "replace")

    def list(self, rel: str) -> List[str]:
        p = self.resolve(rel)
        try:
            return sorted(os.listdir(p)) if p and os.path.isdir(p) else []
        except OSError:
            return []

    def free(self) -> Tuple[int, int]:
        """(free bytes, total bytes)"""
        try:
            s = os.statvfs(self.path)
            return s.f_bfree * s.f_frsize, s.f_blocks * s.f_frsize
        except OSError:
            return 0, 0


# --- model --------------------------------------------------------------------

@dataclass
class Volume:
    """A partition, whole disk, LVM volume or RAID array."""
    name: str                        # what we call it in reports: "sda2"
    dev: str                         # device node to read
    size: int
    fs: fsprobe.FsInfo
    disk: Optional["Disk"] = None
    part: Optional[ptable.PartEntry] = None
    root: Optional[Root] = None
    mount_error: str = ""
    aliases: List[str] = field(default_factory=list)   # /dev/mapper names
    was_open: bool = False           # could be mounted (stays true after unmounting)

    @property
    def partuuid(self) -> str:
        return self.part.uuid.lower() if self.part else ""

    def describe(self) -> str:
        label = f' "{self.fs.label}"' if self.fs.label else ""
        return f"{self.name}{label} ({self.fs.type or 'unknown'}, {human(self.size)})"


@dataclass
class Disk:
    name: str
    dev: str
    size: int
    sector: int = 512
    model: str = ""
    bus: str = ""                    # nvme | sata | usb | mmc | virtio | image | ...
    driver: str = ""                 # Linux driver of the controller
    table: ptable.PartTable = field(default_factory=ptable.PartTable)
    volumes: List[Volume] = field(default_factory=list)
    locked: bool = False             # the kernel refuses writes to it
    path: str = ""                   # image file, "" for a real disk
    serial: str = ""
    smart: Dict[str, object] = field(default_factory=dict)


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            return f"{n:.0f} {unit}" if n >= 10 or unit == "B" else f"{n:.1f} {unit}"
        n /= 1000
    return ""


def _sys(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


BUS_DRIVERS = ("nvme", "ahci", "vmd", "ata_piix", "virtio_blk", "virtio_scsi", "hv_storvsc",
               "megaraid_sas", "mpt3sas", "smartpqi", "hpsa", "vmw_pvscsi", "sdhci-pci",
               "sdhci-acpi", "ufshcd", "uas", "usb-storage", "xhci_hcd")


def _controller(name: str) -> Tuple[str, str]:
    """(bus, driver) by walking up from the block device in sysfs."""
    path, drivers = os.path.realpath(f"/sys/block/{name}/device"), []
    while path.startswith("/sys/devices/"):
        link = os.path.join(path, "driver")
        if os.path.islink(link):
            drivers.append(os.path.basename(os.readlink(link)))
        path = os.path.dirname(path)
    driver = next((d for d in drivers if d in BUS_DRIVERS), drivers[-1] if drivers else "")
    if any("usb" in d or d == "uas" for d in drivers):
        bus = "usb"
    elif name.startswith("nvme"):
        bus = "nvme"
    elif name.startswith("mmcblk"):
        bus = "mmc"
    elif driver in ("ahci", "ata_piix"):
        bus = "sata"
    else:
        bus = driver
    if "vmd" in drivers:
        driver = "vmd"
    return bus, driver


class Storage:
    """Finds and opens what is on the disks. With `overlay` it looks at the
    trial copy of the disks instead; `writable` is for repairs on that copy."""

    def __init__(self, runner: Runner, images: Optional[List[str]] = None, overlay=None, writable: bool = False):
        assert overlay or not writable
        self.run = runner
        self.overlay = overlay
        self.writable = writable
        self.images = images or []
        self.disks: List[Disk] = []
        self.volumes: List[Volume] = []
        self.boot_medium: str = ""        # disk SystemRevive runs from, "" if unknown
        self.notes: List[str] = []
        self._loops: List[str] = []
        self._mounts: List[str] = []
        self._vgs: List[tuple] = []
        self._mds: List[str] = []
        self._dir = ""

    # -- discovery --

    def discover(self) -> None:
        if self.overlay:
            self.disks = [replace(l.disk, dev=l.dev, table=ptable.PartTable(), volumes=[], locked=True)
                          for l in self.overlay.layers.values()]
        elif self.images:
            for path in self.images:
                r = self.run.run("losetup", "-r", "-f", "--show", path)
                if not r.ok:
                    raise RuntimeError(f"cannot open image {path}: {r.err.strip()}")
                dev = r.out.strip()
                self._loops.append(dev)
                self.disks.append(Disk(os.path.basename(path), dev, os.path.getsize(path),
                                       bus="image", locked=True, path=os.path.abspath(path)))
        else:
            self._live_disks()
        for disk in self.disks:
            disk.table = ptable.read(disk.dev, disk.size, disk.sector)
            self._partitions(disk)
        self.volumes = [v for d in self.disks for v in d.volumes]
        self._raid()
        self._lvm()

    def mount_all(self) -> None:
        for v in self.volumes:
            self._mount(v)

    def _live_disks(self) -> None:
        self.boot_medium = boot_disk()
        for name in sorted(os.listdir("/sys/block")):
            if re.match(r"(loop|ram|zram|sr|fd|dm-|md|nbd)\d|mmcblk\d+(boot|rpmb)", name):
                continue
            size = int(_sys(f"/sys/block/{name}/size") or 0) * 512
            if not size or name == self.boot_medium:
                continue
            dev = f"/dev/{name}"
            probe = fsprobe.probe(dev)
            if probe.type == "iso9660" and probe.label == LABEL:
                continue                     # a SystemRevive stick (e.g. after toram)
            bus, driver = _controller(name)
            d = Disk(name, dev, size, int(_sys(f"/sys/block/{name}/queue/logical_block_size") or 512),
                     " ".join((_sys(f"/sys/block/{name}/device/vendor") + " " +
                               _sys(f"/sys/block/{name}/device/model")).split()), bus, driver,
                     serial=_sys(f"/sys/block/{name}/wwid") or _sys(f"/sys/block/{name}/device/wwid")
                     or _sys(f"/sys/block/{name}/device/serial"))
            self._lock(d)
            self.disks.append(d)

    def _lock(self, d: Disk) -> None:
        nodes = [d.dev] + [f"/dev/{os.path.basename(p)}" for p in glob.glob(f"/sys/block/{d.name}/{d.name}*")]
        for node in nodes:
            self.run.run("blockdev", "--setro", node)
        d.locked = all(_sys(f"/sys/class/block/{os.path.basename(n)}/ro") == "1" for n in nodes)
        if not d.locked:
            self.notes.append(f"{d.name} could not be locked read-only, so nothing on it was mounted.")

    def _partitions(self, d: Disk) -> None:
        for p in d.table.parts:
            sep = "p" if d.name[-1:].isdigit() else ""
            name = f"{d.name}{sep}{p.number}" if d.bus != "image" else f"{d.name}:{p.number}"
            node = self._node(d, p)
            if node:
                d.volumes.append(Volume(name, node, p.size, fsprobe.probe(node), d, p))
        if not d.table.parts:
            fs = fsprobe.probe(d.dev)
            if fs.type:
                d.volumes.append(Volume(d.name, d.dev, d.size, fs, d))

    def _node(self, d: Disk, p: ptable.PartEntry) -> str:
        """Kernel device for a partition, or a read-only loop over its range
        when the kernel didn't accept the table (or this is an image file)."""
        if p.type in ("0x05", "0x0f", "0x85"):
            return ""
        kernel_name = os.path.basename(d.dev)
        for sysdir in glob.glob(f"/sys/block/{kernel_name}/{kernel_name}*"):
            if _sys(f"{sysdir}/start") == str(p.start // 512) and _sys(f"{sysdir}/size") == str(p.size // 512):
                return f"/dev/{os.path.basename(sysdir)}"
        size = min(p.size, d.size - p.start)
        r = self.run.run("losetup", *(() if self.writable else ("-r",)), "-f", "--show", "-o", str(p.start),
                         "--sizelimit", str(size), d.dev)
        if not r.ok:
            return ""
        self._loops.append(r.out.strip())
        self.run.own(r.out.strip())
        return r.out.strip()

    def _raid(self) -> None:
        if self.writable:                    # writing would start a rebuild; repairs leave RAID alone
            return
        sets: Dict[str, List[Volume]] = {}
        for v in self.volumes:
            if v.fs.type == "raid" and v.disk and v.disk.locked:
                sets.setdefault(v.fs.uuid, []).append(v)
        for i, (_, members) in enumerate(sets.items()):
            md = f"/dev/md{120 + i}"
            r = self.run.run("mdadm", "--assemble", "--readonly", "--run", "--config=/dev/null", md,
                             *[m.dev for m in members])
            node = os.path.realpath(md)
            if not r.ok or not os.path.exists(node):
                continue
            self._mds.append(node)
            self.volumes.append(Volume(os.path.basename(node), node, self._size(node),
                                       fsprobe.probe(node), members[0].disk))

    def _lvm(self) -> None:
        pvs = [v for v in self.volumes if v.fs.type == "lvm"]
        if not pvs or not all(v.disk and v.disk.locked for v in pvs):
            return
        # Only our own disks: never touch volume groups of the running system.
        only = ("--devices", ",".join(v.dev for v in pvs))
        udev = "" if os.path.isdir("/run/udev/data") else " udev_sync=0 udev_rules=0"
        listing = ("--config", "activation{" + udev + "}") if udev else ()
        vgs = self.run.run("lvm", "vgs", *only, *listing, "--noheadings", "-o", "vg_name").out.split()
        for vg in vgs:
            self._vgs.append((vg, only, listing))
            locked = "" if self.writable else f'read_only_volume_list=["{vg}"]'
            self.run.run("lvm", "vgchange", "-ay", *only, "--config", f"activation{{{locked}{udev}}}", vg)
        out = self.run.run("lvm", "lvs", *only, *listing, "--noheadings", "--separator", "|",
                           "-o", "vg_name,lv_name,lv_dm_path,lv_attr").out
        for line in out.splitlines():
            vg, lv, path, attr = (line.strip().split("|") + ["", "", ""])[:4]
            if not os.path.exists(path) or attr[:1] not in ("-", "o", "V", "r", "m", "C"):
                continue
            self.run.own(path)
            self.volumes.append(Volume(f"{vg}/{lv}", path, self._size(path), fsprobe.probe(path),
                                       pvs[0].disk, aliases=[path, f"/dev/{vg}/{lv}"]))

    @staticmethod
    def _size(dev: str) -> int:
        try:
            with open(dev, "rb") as f:
                return f.seek(0, os.SEEK_END)
        except OSError:
            return 0

    # -- mounting --

    def _mount(self, v: Volume) -> None:
        opts = MOUNT_OPTS.get(v.fs.type)
        if not opts or v.fs.damaged or not (v.disk and v.disk.locked):
            return
        if not self._dir:
            os.makedirs("/run/revive", exist_ok=True)
            self._dir = tempfile.mkdtemp(prefix="mnt-", dir="/run/revive")
        where = os.path.join(self._dir, re.sub(r"[^\w.-]", "_", v.name))
        os.makedirs(where, exist_ok=True)
        if v.fs.type == "ntfs":
            r = self.run.run("ntfs-3g", "-o", opts, v.dev, where)
        else:
            r = self.run.run("mount", "-t", v.fs.type, "-o", opts, v.dev, where)
        if r.ok:
            self._mounts.append(where)
            v.was_open = True
            v.root = Root(where, ignore_case=v.fs.type in ("ntfs", "vfat", "exfat"))
        else:
            v.mount_error = (r.err or r.out or "timed out").strip().splitlines()[0][:200]

    def unmount_all(self) -> None:
        for m in reversed(self._mounts):
            if not self.run.run("umount", m).ok:
                self.run.run("umount", "-l", m)
        self._mounts = []
        for v in self.volumes:
            v.root = None

    def close(self) -> None:
        self.unmount_all()
        for vg, only, listing in self._vgs:
            self.run.run("lvm", "vgchange", "-an", *only, *listing, vg)
        for md in self._mds:
            self.run.run("mdadm", "--stop", md)
        for loop in reversed(self._loops):
            self.run.run("losetup", "-d", loop)
        self._vgs, self._mds, self._loops = [], [], []

    # -- lookups --

    def find(self, spec: str) -> Optional[Volume]:
        """Volume for an fstab-style device: UUID=, PARTUUID=, LABEL=, /dev/..."""
        key, _, val = spec.partition("=")
        val = val.strip("\"'")
        for v in self.volumes:
            if key == "UUID" and v.fs.uuid and v.fs.uuid.lower() == val.lower():
                return v
            if key == "PARTUUID" and v.partuuid == val.lower():
                return v
            if key == "LABEL" and v.fs.label == val:
                return v
            if key == "PARTLABEL" and v.part and v.part.name == val:
                return v
            if spec in v.aliases:
                return v
        m = re.match(r"/dev/disk/by-(uuid|partuuid|label|partlabel)/(.+)", spec)
        return self.find(f"{m.group(1).upper()}={m.group(2)}") if m else None

    def esps(self) -> Iterator[Volume]:
        for v in self.volumes:
            if v.part and v.part.is_esp:
                yield v


def boot_disk() -> str:
    """Name of the disk the running SystemRevive was started from."""
    try:
        with open("/proc/mounts") as f:
            for line in f:
                dev, where = line.split()[:2]
                if where == "/run/live/medium" and dev.startswith("/dev/"):
                    name = os.path.basename(os.path.realpath(dev))
                    parent = os.path.basename(os.path.dirname(os.path.realpath(f"/sys/class/block/{name}")))
                    return parent if os.path.isdir(f"/sys/block/{parent}") else name
    except OSError:
        pass
    return ""
