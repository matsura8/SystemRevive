"""Windows' boot configuration and its spare files, without disks."""
import ctypes
import os
import struct
import sys
import uuid

import pytest

pytest.importorskip("hivex")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "faults"))

import winfix                                                    # noqa: E402
from regf import build                                           # noqa: E402
from revive import bcd, winfiles, winstore                       # noqa: E402
from revive.checks.windows import Hive, parse_device, read_bcd   # noqa: E402
from revive.storage import Root                                  # noqa: E402
from winmade import program                                      # noqa: E402

DISK = "5ad2ba7e-3c5b-4ee1-9e35-0f6b1c2d3e4f"
ESP, WIN, RE = (bcd.Place(str(uuid.UUID(int=n)), DISK) for n in (1, 2, 3))
OTHER = bcd.Place(str(uuid.UUID(int=9)), str(uuid.UUID(int=8)))


def made(path, uefi=True, boot=ESP, windows=None, recovery=RE):
    build(path, winfix.template())
    bcd.fill(path, uefi, boot, [bcd.Entry(windows or WIN, "Windows 11", "de-DE", recovery=recovery)])
    return bcd.Store(path)


def test_place_is_written_the_way_windows_reads_it():
    assert parse_device(WIN.element()) == (WIN.part, DISK)
    assert parse_device(bcd.Place("", "", 101 << 20, 0x1BADB007).element()) == (str(101 << 20), "1badb007")
    assert WIN.element() == winfix.device(WIN.part, DISK)


def test_ramdisk_has_the_lengths_windows_writes():
    b = bcd.in_ramdisk(RE, bcd.RECOVERY_WIM, DISK)
    # Taken from a real boot configuration: total, block length, offset and length of the inner part.
    assert len(b) == 200 and struct.unpack_from("<IIII", b, 16) == (0, 1, 0xB8, 0)
    assert struct.unpack_from("<IIIII", b, 56) == (1, 0x90, 5, 6, 0)
    assert b.endswith("\\Winre.wim\0".encode("utf-16-le"))


@pytest.mark.parametrize("uefi", [True, False])
def test_new_configuration(tmp_path, uefi):
    path = str(tmp_path / "BCD")
    s = made(path, uefi)
    entry, problem = read_bcd(Hive(path))
    assert not problem and parse_device(entry["osdevice"]) == (WIN.part, DISK) and entry["name"] == "Windows 11"
    assert entry["path"].lower() == "\\windows\\system32\\winload" + (".efi" if uefi else ".exe")
    table = s.all()
    # Everything an entry refers to exists, and nothing meant for the template's reader is left.
    for node in table.values():
        for k, v in s.elements(node).items():
            assert k[0] in "123" or k == "46000010", k
            if k in (bcd.INHERIT, bcd.RECOVERY, bcd.ORDER, bcd.TOOLS):
                assert all(g.lower() in table for g in v)
            if k == bcd.RESUME:
                assert v.lower() in table
            if k[1] == "5":
                assert len(v) == 8
    me = s.elements(table[bcd.default_entry(s)])
    assert me[bcd.RECOVERY_ON] == b"\1" and me[bcd.LOCALE] == "de-DE"


def test_no_recovery_system_no_recovery_entry(tmp_path):
    s = made(str(tmp_path / "BCD"), recovery=None)
    assert bcd.RECOVERY not in s.elements(s.all()[bcd.default_entry(s)])


def test_correcting_keeps_everything_else(tmp_path):
    path = str(tmp_path / "BCD")
    s = made(path, windows=OTHER, boot=OTHER, recovery=OTHER)
    me, other = bcd.default_entry(s), "{%s}" % uuid.UUID(int=77)
    s.put(s.all()[me], "250000c2", 0)                                    # a setting of the user's
    s.put(s.new(other, bcd.IS_LOADER), bcd.DEVICE, OTHER.element())      # another Windows
    s.save()
    bcd.correct(path, bcd.Fix(WIN, ESP, RE))
    s = bcd.Store(path)
    table = s.all()
    e = s.elements(table[me])
    assert parse_device(e[bcd.DEVICE]) == parse_device(e[bcd.OSDEVICE]) == (WIN.part, DISK) and e["250000c2"] == bytes(8)
    assert parse_device(s.elements(table[bcd.MANAGER])[bcd.DEVICE]) == (ESP.part, DISK)
    assert parse_device(s.elements(table[other])[bcd.DEVICE])[0] == OTHER.part
    rescue = s.elements(table[e[bcd.RECOVERY][0].lower()])[bcd.DEVICE]
    assert rescue == bcd.in_ramdisk(RE, bcd.RECOVERY_WIM, str(uuid.UUID(bytes_le=rescue[:16])))
    with pytest.raises(ValueError):                                      # nothing left to correct
        bcd.correct(path, bcd.Fix(WIN, ESP, RE))


def test_template_without_what_we_need(tmp_path):
    path = str(tmp_path / "BCD")
    build(path, {"Objects": {bcd.MANAGER: {"Description": {"@Type": bcd.IS_MANAGER}, "Elements": {}}}})
    with pytest.raises(ValueError):
        bcd.fill(path, True, ESP, [bcd.Entry(WIN, "Windows")])


# --- spare files -------------------------------------------------------------------

def test_unpacking_never_trusts_the_numbers_in_the_file():
    good = winfix.packed(program("ntdll"))
    assert winstore.unpack(good) == program("ntdll") and winstore.unpack(program("x")) == program("x")
    for bad in (good[:-1], good[:20], b"DCS\1", good[:4] + b"\xff\xff\xff\xff" + good[8:], good[:8] + b"\1\0\0\0" + good[12:],
                good[:12] + b"\0\0\0\0" + good[16:], b"PA30" + good[4:], b"", good[:16] + b"\xff\xff\xff\x7f" + good[20:]):
        assert winstore.unpack(bad) is None


def test_unpacking_real_compression():
    try:
        lib = ctypes.CDLL("libwim.so.15")
    except OSError:
        pytest.skip("no wimlib here")
    data, tool = program("kernel32", size=60000), ctypes.c_void_p()
    assert not lib.wimlib_create_compressor(3, ctypes.c_size_t(len(data)), 50, ctypes.byref(tool))
    out = ctypes.create_string_buffer(len(data))
    lib.wimlib_compress.restype = ctypes.c_size_t
    n = lib.wimlib_compress(data, ctypes.c_size_t(len(data)), out, ctypes.c_size_t(len(data)), tool)
    assert 0 < n < len(data)
    assert winstore.unpack(struct.pack("<4sIIII", b"DCS\1", 1, len(data), n + 4, len(data)) + out.raw[:n]) == data


def spare(root, processor, version, data, name="ntdll.dll", backup=False):
    part = f"{processor}_microsoft-windows-ntdll_31bf3856ad364e35_{version}_none_f4caabb0ac0e0676"
    winfix._put(f"{root}/{winstore.STORE}/Backup/{part}_{name}_ae4ef39c" if backup else f"{root}/{winstore.STORE}/{part}/{name}", data)


def test_only_the_newest_version_for_the_right_processor(tmp_path):
    rel, old, new = "Windows/System32/ntdll.dll", program("old"), program("new")
    spare(tmp_path, "amd64", "10.0.26100.900", old)
    spare(tmp_path, "amd64", "10.0.26100.5074", new)
    spare(tmp_path, "wow64", "10.0.26100.9999", program("small"))
    store = winstore.Store(Root(str(tmp_path), ignore_case=True))
    assert [d for _, d in store.good(rel)] == [new]
    assert [d for _, d in store.good("Windows/SysWOW64/ntdll.dll")] == [program("small")]


def test_damaged_spare_falls_back_to_the_packed_copy_not_to_an_older_version(tmp_path):
    rel, new = "Windows/System32/ntdll.dll", program("new")
    broken = bytearray(new)
    broken[3000] ^= 1
    spare(tmp_path, "amd64", "10.0.26100.900", program("old"))
    spare(tmp_path, "amd64", "10.0.26100.5074", bytes(broken))
    assert not list(winstore.Store(Root(str(tmp_path), ignore_case=True)).good(rel))
    spare(tmp_path, "amd64", "10.0.26100.5074", winfix.packed(new), backup=True)
    got = list(winstore.Store(Root(str(tmp_path), ignore_case=True)).good(rel))
    assert len(got) == 1 and got[0][0].packed and got[0][1] == new and not winfiles.damage(new)


def test_restoring_repairs_the_second_name_too(tmp_path):
    from revive.playbooks.windows import restore_file
    rel, new = "Windows/System32/ntdll.dll", program("new")
    spare(tmp_path, "amd64", "10.0.26100.5074", new)
    spare(tmp_path, "amd64", "10.0.26100.5074", winfix.packed(new), backup=True)
    root = Root(str(tmp_path), ignore_case=True)
    (tmp_path / "Windows/System32").mkdir()
    # gone: comes back as a second name for the store's file
    assert restore_file(root, winstore.Store(root), rel) == "" and os.stat(tmp_path / rel).st_nlink == 2
    # damaged, and so is the store, since it's the same file
    os.truncate(tmp_path / rel, 0)
    assert restore_file(root, winstore.Store(root), rel) == ""
    assert (tmp_path / rel).read_bytes() == new and os.stat(tmp_path / rel).st_nlink == 2
    # gone, and the store's file is damaged
    with open(tmp_path / rel, "r+b") as f:
        f.write(b"\0" * 100)
    os.unlink(tmp_path / rel)
    assert restore_file(root, winstore.Store(root), rel) == "" and (tmp_path / rel).read_bytes() == new


def test_files_sharing_a_name_are_not_mixed_up(tmp_path):
    from revive.playbooks.windows import restore_file
    for i, data in enumerate((program("a"), program("b"))):
        winfix._put(f"{tmp_path}/{winstore.STORE}/amd64_thing-{i}_31bf3856ad364e35_10.0.1.1_none_f4caabb0ac0e067{i}/same.dll", data)
    root = Root(str(tmp_path), ignore_case=True)
    (tmp_path / "Windows/System32").mkdir()
    assert "no undamaged spare" in restore_file(root, winstore.Store(root), "Windows/System32/same.dll")
