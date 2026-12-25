"""Parts of the diagnosis that need no disks or root."""
import gzip
import io
import json
import struct

import pytest

from revive import causes, initrd, report, stick
from revive.checks import hardware, windows
from revive.runner import NotAllowed, check_allowed
from revive.scan import Scan, clean
from revive.storage import LABEL, Disk, Root


# --- the allow-list ---------------------------------------------------------------
@pytest.mark.parametrize("argv", [
    ("dd", "if=/dev/zero", "of=/dev/sda"), ("mkfs.ext4", "/dev/sda1"), ("e2fsck", "-y", "/dev/sda1"),
    ("e2fsck", "-f", "/dev/sda1"), ("xfs_repair", "/dev/sda1"), ("mount", "/dev/sda1", "/mnt"),
    ("mount", "-o", "rw", "/dev/sda1", "/mnt"), ("ntfs-3g", "/dev/sda1", "/mnt"),
    ("mount", "-o", "ro,remount,rw", "/dev/sda1", "/mnt"), ("efibootmgr", "-B", "-b", "0001"),
    ("blockdev", "--setrw", "/dev/sda"), ("bash", "-c", "true"),
])
def test_writing_commands_are_refused(argv):
    with pytest.raises(NotAllowed):
        check_allowed(argv)


def test_diagnosis_commands_are_allowed():
    for argv in (("e2fsck", "-n", "-f", "/dev/sda1"), ("mount", "-t", "ext4", "-o", "ro,noload", "/dev/sda1", "/m"),
                 ("blockdev", "--setro", "/dev/sda"), ("efibootmgr", "-v")):
        check_allowed(argv)


# --- untrusted disks ----------------------------------------------------------------
def test_links_cannot_leave_the_disk(tmp_path):
    root = tmp_path / "disk"
    (root / "etc").mkdir(parents=True)
    (tmp_path / "secret").write_text("host")
    (root / "etc" / "real").write_text("inside")
    for name, target in (("abs", "/etc/real"), ("up", "../../../secret"), ("loop", "loop")):
        try:
            (root / "etc" / name).symlink_to(target)
        except OSError:
            pytest.skip("no symlinks here")
    r = Root(str(root))
    assert r.text("etc/abs") == "inside"
    assert r.text("etc/up") is None and r.text("etc/loop") is None
    assert r.text("../secret") is None


def test_windows_paths_ignore_case(tmp_path):
    (tmp_path / "WINDOWS" / "system32").mkdir(parents=True)
    (tmp_path / "WINDOWS" / "system32" / "A.dll").write_text("x")
    assert Root(str(tmp_path), ignore_case=True).exists("\\Windows\\System32\\a.DLL")


def test_report_escapes_text_from_the_disk():
    s = Scan(images=["x"])
    s.add("fs.full", "<script>alert(1)</script>", "\x1b[2Jbad", [("<b>", "</pre><img src=x>")])
    page = report.to_html(s.to_dict())
    assert "<script" not in page and "<img" not in page and "\x1b" not in report.text(s.to_dict())
    assert clean("a\x1b]0;x\x07b\n") == "a ]0;x b"


# --- catalogue ------------------------------------------------------------------------
@pytest.mark.parametrize("text,expected", [
    ("0xc000000e", "win.bcd.wrong_device"), ("Error code: 0xC000000F", "win.bcd.missing"),
    ("BOOTMGR is missing Press Ctrl+Alt+Del to restart", "win.bootmgr.missing"),
    ("grub rescue>", "linux.grub.files_missing"), ("INACCESSIBLE_BOOT_DEVICE", "win.driver.boot_disabled"),
    ("stop 0x0000007b", "win.driver.boot_disabled"),
    ("You are in emergency mode. After logging in, type journalctl", "linux.fstab.missing_device"),
    ("Kernel panic - not syncing: VFS: Unable to mount root fs on unknown-block(0,0)", "linux.initramfs.missing"),
])
def test_explain(text, expected):
    assert expected in [c.id for c, _ in causes.explain(text)]


def test_explain_admits_ignorance():
    assert causes.explain("my cat sat on the keyboard") == []


# --- hardware rules -----------------------------------------------------------------------
def smart(**kw):
    s = Scan(images=["x"])
    hardware.judge_smart(s, Disk("sda", "/dev/sda", 10 ** 12, model="Test"), kw)
    return [(f.id, f.severity) for f in s.findings]


def attr(i, value):
    return {"ata_smart_attributes": {"table": [{"id": i, "raw": {"value": value}}]}, "smart_status": {"passed": True}}


def test_smart_rules():
    assert smart(**attr(5, 3)) == []
    assert smart(**attr(197, 8)) == [("hw.disk.failing", "critical")]
    assert smart(**attr(5, 900)) == [("hw.disk.failing", "warning")]
    assert smart(**attr(199, 4000)) == [("hw.disk.cable", "warning")]
    assert smart(smart_status={"passed": False}) == [("hw.disk.failing", "critical")]
    nv = "nvme_smart_health_information_log"
    assert smart(**{nv: {"percentage_used": 104}}) == [("hw.disk.worn", "warning")]
    assert smart(**{nv: {"critical_warning": 0, "media_errors": 0, "percentage_used": 3}}) == []


def test_failing_disk_ranks_above_its_symptoms():
    s = Scan(images=["x"])
    d = Disk("sda", "/dev/sda", 10 ** 12)
    s.add("fs.corrupt", "sda1", confidence=0.99, disk=d)
    s.add("hw.disk.failing", "sda", confidence=0.8, disk=d)
    s._rank()
    assert s.headline.id == "hw.disk.failing" and s.findings[1].because is s.findings[0]


# --- formats ---------------------------------------------------------------------------------
def test_bcd_device_layouts():
    gpt = bytes.fromhex("00" * 16 + "0600000000000000" "4800000000000000" "107f3c2ab4c5d64e8f90a1b2c3d4e5f6"
                        + "00" * 8 + "2143658709badc4efe11223344556677" + "00" * 16)
    assert windows.parse_device(gpt) == ("2a3c7f10-c5b4-4ed6-8f90-a1b2c3d4e5f6", "87654321-ba09-4edc-fe11-223344556677")
    mbr = bytearray(88)
    struct.pack_into("<I", mbr, 0x10, 6)
    struct.pack_into("<QQII", mbr, 0x20, 65536, 0, 0, 1)
    struct.pack_into("<I", mbr, 0x38, 0x77358D26)
    assert windows.parse_device(bytes(mbr)) == ("65536", "77358d26")
    assert windows.parse_device(b"\0" * 88) is None


def test_stop_code_from_dump():
    head = bytearray(64)
    head[:8] = b"PAGEDU64"
    struct.pack_into("<I", head, 0x38, 0x124)
    assert windows.bugcheck(bytes(head)) == 0x124 and windows.bugcheck(b"MDMP" + b"\0" * 60) is None


def cpio(name=b"TRAILER!!!", data=b""):
    f = [0] * 13
    f[6], f[11] = len(data), len(name) + 1
    head = b"070701" + b"".join(b"%08x" % x for x in f) + name + b"\0"
    head += b"\0" * (-len(head) % 4) + data
    return head + b"\0" * (-len(head) % 4)


@pytest.mark.parametrize("blob,expected", [
    (cpio(b"a", b"hello") + cpio(), ""), (cpio(b"a", b"hello"), "is cut short"), (b"", "is empty"),
    (cpio() + b"\0" * 512 + gzip.compress(b"x" * 9999, mtime=0), ""), (cpio() + gzip.compress(b"x" * 9999, mtime=0)[:-9], "is cut short"),
    (b"not an archive", "doesn't start like a startup image"), (b"\0" * 4096, "contains only zeros"),
])
def test_initrd(blob, expected):
    assert initrd.problem(io.BytesIO(blob), len(blob)) == expected


# --- the only code that writes ------------------------------------------------------------------
def fake_stick(size=2 << 30, label=LABEL, image=900 << 20, third=b"\0" * 16, second_type=0xEF):
    mbr = bytearray(512)
    mbr[510:] = b"\x55\xaa"
    struct.pack_into("<BBBBBBBBII", mbr, 446, 0x80, 0, 0, 0, 0, 0, 0, 0, 64, image // 512 - 64)
    struct.pack_into("<BBBBBBBBII", mbr, 462, 0, 0, 0, 0, second_type, 0, 0, 0, 540, 6656)
    mbr[478:494] = third
    pvd = bytearray(2048)
    pvd[1:6], pvd[40:72] = b"CD001", label.encode().ljust(32)
    struct.pack_into("<I", pvd, 80, image // 2048)
    return io.BytesIO(bytes(mbr) + b"\0" * (32768 - 512) + bytes(pvd)), size


def test_stick_plan():
    action, start, length = stick.plan(*fake_stick())
    assert action == "create" and start >= 916 << 20 and start + length <= 2 << 30 and start % (1 << 20) == 0
    ours = struct.pack("<BBBBBBBBII", 0, 0, 0, 0, 7, 0, 0, 0, start // 512, length // 512)
    assert stick.plan(*fake_stick(third=ours)) == ("use", start, length)


@pytest.mark.parametrize("kw", [
    {"label": "UBUNTU 24"}, {"size": 910 << 20}, {"second_type": 0x83},
    {"third": struct.pack("<BBBBBBBBII", 0, 0, 0, 0, 0x83, 0, 0, 0, 2000000, 1000)},      # someone's Linux partition
    {"third": struct.pack("<BBBBBBBBII", 0, 0, 0, 0, 7, 0, 0, 0, 2048, 1000)},            # overlaps the image
])
def test_stick_plan_refuses(kw):
    with pytest.raises(stick.NoStick):
        stick.plan(*fake_stick(**kw))


def test_serial_lines_and_json():
    s = Scan(images=["x"])
    s.add("fs.full", "sda1", confidence=0.9)
    s._rank()
    data = json.loads(json.dumps(s.to_dict()))
    assert report.serial_lines(data)[0] == "REVIVE-FINDING: id=fs.full severity=warning confidence=0.9"
