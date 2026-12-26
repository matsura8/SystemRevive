"""The stick's data partition, on a stand-in for the stick: a loop disk with our image's marks on it."""
import os
import struct
import subprocess

import pytest

from disk import loop_nodes, sh
from revive import stick
from revive.storage import LABEL

loop_nodes()


@pytest.fixture
def name(tmp_path, monkeypatch):
    path = tmp_path / "stick.img"
    with open(path, "wb") as f:
        f.truncate(200 << 20)
        entry = lambda kind, start, count: struct.pack("<BBBBBBBBII", 0, 0, 0, 0, kind, 0, 0, 0, start, count)   # noqa: E731
        f.seek(446)
        f.write(entry(0, 64, 20000) + entry(0xEF, 20100, 1000) + bytes(32) + b"\x55\xaa")
        f.seek(32768)
        f.write(b"\x01CD001\x01".ljust(40, b"\0") + LABEL.encode().ljust(32) + bytes(8) + struct.pack("<I", 5000))
    dev = sh("losetup", "-f", "--show", str(path)).strip()
    n = os.path.basename(dev)
    monkeypatch.setattr(stick, "boot_disk", lambda: n)
    monkeypatch.setattr(stick, "MOUNT", str(tmp_path / "data"))
    real = stick._partition

    def partition(*a):
        try:
            return real(*a)
        finally:                                       # no udev in a container
            for p in os.listdir(f"/sys/block/{n}"):
                if p.startswith(n) and not os.path.exists(f"/dev/{p}"):
                    with open(f"/sys/block/{n}/{p}/dev") as f:
                        os.mknod(f"/dev/{p}", 0o60600, os.makedev(*map(int, f.read().split(":"))))
    monkeypatch.setattr(stick, "_partition", partition)
    yield n
    subprocess.run(["partx", "-d", dev], capture_output=True)
    sh("losetup", "-d", dev)
    for p in (f"/dev/{n}p1", f"/dev/{n}p2", f"/dev/{n}p3"):
        if os.path.exists(p):
            os.unlink(p)


@pytest.mark.parametrize("whole", [False, True], ids=["started from a partition", "started from the whole stick"])
def test_what_is_saved_stays(name, whole, monkeypatch):
    if whole:                                          # holds the disk as a mount would
        held = os.open(f"/dev/{name}", os.O_RDONLY | os.O_EXCL)
        mounted = stick._mounted
        monkeypatch.setattr(stick, "_mounted", lambda: mounted() + [name])
    for i in range(3):
        with stick.opened() as base:
            assert sorted(os.listdir(base)) == [f"{k}.txt" for k in range(i)]
            with open(f"{base}/{i}.txt", "w") as f:
                f.write("x" * 100000)
    assert not subprocess.run(["losetup", "-j", f"/dev/{name}p3"], capture_output=True, text=True).stdout
    if whole:
        with pytest.raises(stick.NoStick, match="busy"):          # without the detour
            stick._run("ntfs-3g", f"/dev/{name}p3", stick.MOUNT)
        os.close(held)
    with stick.opened() as base:
        assert len(os.listdir(base)) == 3 and os.path.getsize(f"{base}/2.txt") == 100000


def test_stick_let_go_late(name, monkeypatch):
    """Something still has the loop device open when it's detached. The next save right after must wait for that."""
    held = os.open(f"/dev/{name}", os.O_RDONLY | os.O_EXCL)
    mounted, run, slow = stick._mounted, stick._run, []
    monkeypatch.setattr(stick, "_mounted", lambda: mounted() + [name])

    def late(*cmd):
        if cmd[:2] == ("losetup", "-d"):
            with open(cmd[2], "rb") as f:
                slow.append(subprocess.Popen(["sleep", "0.5"], stdin=f))
        run(*cmd)
    monkeypatch.setattr(stick, "_run", late)
    for _ in range(3):
        with stick.opened():
            pass
    assert len(slow) == 3 and [p.wait() for p in slow] == [0, 0, 0]
    os.close(held)


def test_never_opened_twice(name, monkeypatch):
    held = os.open(f"/dev/{name}", os.O_RDONLY | os.O_EXCL)
    mounted = stick._mounted
    monkeypatch.setattr(stick, "_mounted", lambda: mounted() + [name])
    with stick.opened():
        with pytest.raises(stick.NoStick, match="in use"):
            with stick.opened():
                pass
    os.close(held)
