"""Helpers to change disk images. Needs root (loop devices, mounts)."""
import contextlib
import os
import subprocess
import tempfile


def sh(*cmd, **kw):
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, **kw)
    if r.returncode:
        raise RuntimeError(f"{' '.join(map(str, cmd))}: {r.stdout[-300:]}{r.stderr[-500:]}")
    return r.stdout


def loop_nodes(n=128):
    for i in range(n):
        with contextlib.suppress(FileExistsError):
            os.mknod(f"/dev/loop{i}", 0o600 | 0o060000, os.makedev(7, i))


class Image:
    def __init__(self, path):
        self.path = str(path)
        self.size = os.path.getsize(self.path)

    def parts(self):
        from revive import ptable
        return {p.number: p for p in ptable.read(self.path, self.size).parts}

    def write(self, off, data):
        with open(self.path, "r+b") as f:
            f.seek(off if off >= 0 else self.size + off)
            f.write(data)

    def read(self, off, n):
        with open(self.path, "rb") as f:
            f.seek(off if off >= 0 else self.size + off)
            return f.read(n)

    @contextlib.contextmanager
    def dev(self, num=None):
        extra = []
        if num:
            p = self.parts()[num]
            extra = ["-o", p.start, "--sizelimit", p.size]
        dev = sh("losetup", "-f", "--show", *extra, self.path).strip()
        try:
            yield dev
        finally:
            sh("blockdev", "--flushbufs", dev)
            sh("losetup", "-d", dev)

    @contextlib.contextmanager
    def whole(self):
        """The disk with kernel partition devices; yields (disk, {number: partition})."""
        dev = sh("losetup", "-P", "-f", "--show", self.path).strip()
        name, made = os.path.basename(dev), {}
        try:
            for num in self.parts():
                with open(f"/sys/block/{name}/{name}p{num}/dev") as f:
                    major, minor = map(int, f.read().split(":"))
                made[num] = f"{dev}p{num}"
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(made[num])
                os.mknod(made[num], 0o600 | 0o060000, os.makedev(major, minor))
            yield dev, made
        finally:
            for node in [*made.values(), dev]:
                sh("blockdev", "--flushbufs", node)
            for node in made.values():
                os.unlink(node)
            sh("losetup", "-d", dev)

    @contextlib.contextmanager
    def mounted(self, num):
        """Partition mounted read-write; yields its directory."""
        with self.dev(num) as dev, tempfile.TemporaryDirectory() as d:
            if self.read(self.parts()[num].start + 3, 8) == b"NTFS    ":
                sh("ntfs-3g", dev, d)
            else:
                sh("mount", dev, d)
            try:
                yield d
            finally:
                sh("umount", d)
