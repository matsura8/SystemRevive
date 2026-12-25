"""Runs an installed Linux system's own tools on the trial copy of its disk.

An initramfs or a GRUB menu has to be made by the target's own tools, so they
fit its version. They run with everything they don't need taken away: private
process, mount and network spaces, few privileges, and a /dev that holds only
the devices of the trial copy. The PC's real disks don't exist for them.
"""
from __future__ import annotations

import os
import re
import stat
import tempfile
from contextlib import contextmanager
from typing import Dict, Iterator, List, Optional

from revive.repair import Cannot, Context
from revive.runner import Result
from revive.scan import System
from revive.storage import Root, Volume

CAPS = "chown,dac_override,dac_read_search,fowner,fsetid,setuid,setgid,setfcap,sys_chroot,kill"
PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
CHAR = {"null": (1, 3), "zero": (1, 5), "full": (1, 7), "random": (1, 8), "urandom": (1, 9), "tty": (5, 0)}
LINKS = {"fd": "/proc/self/fd", "stdin": "/proc/self/fd/0", "stdout": "/proc/self/fd/1", "stderr": "/proc/self/fd/2"}


class Guest:
    """Use as a context manager: the system's drives are mounted inside."""

    def __init__(self, ctx: Context, system: System):
        self.ctx, self.system, self.family = ctx, system, system.family
        self.volume = ctx.volume(system.volume.name)
        self.dir = tempfile.mkdtemp(prefix="linux-", dir=ctx.tmp)
        self.root = Root(self.dir)
        self.esp: Optional[Volume] = None
        self.esp_at = ""
        self._mounts: List[str] = []
        self._prepared = False

    # -- mounting --

    def __enter__(self) -> "Guest":
        try:
            sub = ""
            if self.volume.fs.type == "btrfs" and self.system.root.path != self.system.btrfs_top:
                sub = os.path.basename(self.system.root.path)
            self._mount(self.volume, "/", sub)
            from revive.checks.linux import _fstab
            for _, f in _fstab(self.root):
                spec, where, opts = f[0], f[1].rstrip("/"), f[3]
                if where not in ("/boot", "/boot/efi", "/efi", "/usr", "/var"):
                    continue
                vol = self.ctx.storage.find(spec)
                if vol and vol.fs.type and not vol.fs.damaged:
                    m = re.search(r"subvol=/?([^,]+)", opts)
                    self._mount(vol, where, m.group(1) if m and vol.fs.type == "btrfs" else "")
                    if vol.fs.type == "vfat":
                        self.esp, self.esp_at = vol, where
            if not self.esp and self.system.needs_uefi:
                vol = next((v for v in self.ctx.storage.esps() if v.disk.name == self.system.disk.name
                            and v.fs.type == "vfat" and not v.fs.damaged), None)
                if vol:
                    self.esp, self.esp_at = vol, "/efi" if self.root.exists("efi") else "/boot/efi"
                    self._mount(vol, self.esp_at)
            return self
        except BaseException:
            self._unmount()
            raise

    def _mount(self, v: Volume, where: str, subvol: str = "") -> None:
        path = self.dir if where == "/" else self.root.resolve(where)
        if not path:
            parent = self.root.resolve(os.path.dirname(where))
            if not parent:
                raise Cannot(f"The folder {where} doesn't exist.")
            path = os.path.join(parent, os.path.basename(where))
            os.mkdir(path)
        extra = {"xfs": ",nouuid", "vfat": ",umask=0077"}.get(v.fs.type, "") + (f",subvol={subvol}" if subvol else "")
        self.ctx.changing(v.dev)
        self.ctx.mount(v.fs.type, "rw,nodev,nosuid" + extra, v.dev, path, f"Opening {v.name}")
        self._mounts.append(path)

    def _unmount(self) -> None:
        for m in reversed(self._mounts):
            if not self.ctx.run_tool.run("umount", m).ok:
                self.ctx.run_tool.run("umount", "-l", m)
        self._mounts = []

    def __exit__(self, *exc) -> None:
        self._unmount()

    def _prepare(self) -> None:
        """/dev, /sys, /run and scratch space for the system's programs."""
        if self._prepared:
            return
        self._prepared = True
        for where, kind, opts in (("dev", "tmpfs", "mode=755,nosuid,size=4m"), ("sys", "sysfs", "ro,nosuid,nodev,noexec"),
                                  ("run", "tmpfs", "mode=755,nosuid,nodev"), ("tmp", "tmpfs", "mode=1777,nosuid,nodev"),
                                  ("var/tmp", "tmpfs", "mode=1777,nosuid,nodev")):
            path = self.root.resolve(where)
            if not path:
                path = os.path.join(self.root.resolve(os.path.dirname(where)) or self.dir, os.path.basename(where))
                os.mkdir(path)
            self.ctx.run("mount", "-t", kind, "-o", opts, "revive", path)
            self._mounts.append(path)
        proc = os.path.join(self.dir, "proc")
        os.makedirs(proc, exist_ok=True)
        dev = self.root.resolve("dev")
        for name, (major, minor) in CHAR.items():
            os.mknod(f"{dev}/{name}", 0o666 | stat.S_IFCHR, os.makedev(major, minor))
            os.chmod(f"{dev}/{name}", 0o666)
        for name, target in LINKS.items():
            os.symlink(target, f"{dev}/{name}")
        for d in ("shm", "pts", "mapper", "disk/by-uuid", "disk/by-partuuid", "disk/by-label"):
            os.makedirs(f"{dev}/{d}")
        st = self.ctx.storage
        for d in st.disks:
            self._block(dev, d.dev)
        for v in st.volumes:
            name = self._block(dev, v.dev)
            for alias in v.aliases:
                path = dev + alias[len("/dev"):]
                os.makedirs(os.path.dirname(path), exist_ok=True)
                if not os.path.lexists(path):
                    os.symlink("/dev/" + name, path)
            for kind, value in (("uuid", v.fs.uuid if not v.fs.damaged else ""), ("partuuid", v.partuuid), ("label", v.fs.label)):
                link = f"{dev}/disk/by-{kind}/{value}"
                if value and "/" not in value and not os.path.lexists(link):
                    os.symlink("/dev/" + name, link)

    @staticmethod
    def _block(dev: str, node: str) -> str:
        """The same device under the same name, in the private /dev."""
        name = os.path.realpath(node)[len("/dev/"):] if not node.startswith("/dev/mapper/") else node[len("/dev/"):]
        path = f"{dev}/{name}"
        if not os.path.lexists(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            os.mknod(path, 0o600 | stat.S_IFBLK, os.stat(node).st_rdev)
        return name

    # -- running programs --

    def has(self, *programs: str) -> str:
        """The first of these programs the system has."""
        for p in programs:
            if any(self.root.exists(f"{d}/{p}") for d in ("usr/sbin", "usr/bin", "sbin", "bin")):
                return p
        return ""

    def run(self, *argv: str, timeout: float = 900, ok=(0,), what: str = "", env: Optional[Dict[str, str]] = None) -> Result:
        self._prepare()
        # btrfs and LVM need this one for looking up where files are.
        caps = CAPS + (",sys_admin" if self.volume.fs.type == "btrfs" or self.volume.aliases else "")
        extra = [f"{k}={v}" for k, v in (env or {}).items()]
        return self.ctx.run(
            "unshare", "--mount", "--pid", "--fork", "--net", "--ipc", "--uts", "--kill-child",
            f"--mount-proc={self.dir}/proc", "setpriv", f"--bounding-set=-all,+{caps.replace(',', ',+')}", "--inh-caps=-all",
            "--no-new-privs", "chroot", self.dir, "/usr/bin/env", "-i", f"PATH={PATH}", "HOME=/root", "LC_ALL=C",
            "TERM=dumb", "DEBIAN_FRONTEND=noninteractive", *extra, *argv, timeout=timeout, ok=ok, what=what or argv[0])

    @contextmanager
    def shown(self, rel: str, data: bytes) -> Iterator[None]:
        """The system's programs see `data` in this file. The file itself stays as it is."""
        path = self.root.resolve(rel)
        if not path:
            raise Cannot(f"/{rel} doesn't exist.")
        fd, copy = tempfile.mkstemp(dir=self.ctx.tmp)
        with open(fd, "wb") as f:
            f.write(data)
        self.ctx.run("mount", "--bind", copy, path)
        self._mounts.append(path)
        try:
            yield
        finally:
            if self.ctx.run_tool.run("umount", path).ok:       # otherwise it's tried again at the end
                self._mounts.remove(path)

    # -- files --

    def text(self, rel: str) -> str:
        return self.root.text(rel) or ""

    def write(self, rel: str, data: bytes, mode: int = 0o644) -> None:
        """Replace a file, keeping its owner and mode, and a copy of the old one."""
        path = self.root.resolve(rel)
        if path:
            self.ctx.keep(rel.strip("/"), self.root.read(rel, 256 << 20))
            st = os.stat(path)
            uid, gid, mode = st.st_uid, st.st_gid, stat.S_IMODE(st.st_mode)
        else:
            parent = self.root.resolve(os.path.dirname("/" + rel.strip("/")))
            if not parent:
                raise Cannot(f"The folder for {rel} doesn't exist.")
            path, uid, gid = os.path.join(parent, os.path.basename(rel)), 0, 0
        tmp = path + ".revive"
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chown(tmp, uid, gid)
        os.chmod(tmp, mode)
        os.replace(tmp, path)

    def remove(self, rel: str) -> None:
        path = self.root.resolve(rel)
        if path and os.path.isfile(path):
            os.unlink(path)

    def free(self, rel: str = "/") -> int:
        s = os.statvfs(self.root.resolve(rel) or self.dir)
        return s.f_bavail * s.f_frsize

    def relabel(self) -> None:
        """SELinux: files made here lack labels, so have them set at the next start."""
        if re.search(r"^SELINUX=(enforcing|permissive)", self.text("etc/selinux/config"), re.M) and not self.root.exists(".autorelabel"):
            self.write(".autorelabel", b"")
            self.ctx.did("The first start takes longer: SELinux labels are set again.")
