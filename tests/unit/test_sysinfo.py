import os
from dataclasses import replace
import struct

import pytest

from revive import sysinfo
from revive.console import mirror_to_serial, render

GUID = sysinfo.EFI_GLOBAL_GUID


def put(root, path, data):
    full = os.path.join(str(root), path.lstrip("/"))
    os.makedirs(os.path.dirname(full), exist_ok=True)
    mode = "wb" if isinstance(data, bytes) else "w"
    with open(full, mode) as f:
        f.write(data)


def efivar(value):
    # efivarfs layout: u32 attributes + data
    return struct.pack("<I", 0x6) + bytes([value])


@pytest.fixture
def uefi_root(tmp_path):
    put(tmp_path, "/sys/firmware/efi/fw_platform_size", "64\n")
    put(tmp_path, f"/sys/firmware/efi/efivars/SecureBoot-{GUID}", efivar(1))
    put(tmp_path, f"/sys/firmware/efi/efivars/SetupMode-{GUID}", efivar(0))
    put(tmp_path, "/proc/meminfo", "MemTotal:        8040192 kB\nMemFree: 1 kB\n")
    put(tmp_path, "/proc/cpuinfo",
        "processor\t: 0\nmodel name\t: Test CPU\nflags\t\t: fpu sse avx avx2\n\n"
        "processor\t: 1\nmodel name\t: Test CPU\nflags\t\t: fpu sse avx avx2\n")
    put(tmp_path, "/proc/cmdline",
        "boot=live components quiet console=ttyS0,115200n8 console=tty0 revive.mode=auto\n")
    put(tmp_path, "/sys/class/dmi/id/sys_vendor", "QEMU\n")
    put(tmp_path, "/etc/systemrevive-edition", "standard\n")
    return tmp_path


def test_parse_cmdline():
    params = sysinfo.parse_cmdline("quiet revive.mode=diagnose revive.debug revive.=x")
    assert params == {"mode": "diagnose", "debug": ""}


@pytest.mark.parametrize("cmd,expected", [
    ("revive.mode=auto", "auto"),
    ("revive.mode=shell", "shell"),
    ("revive.mode=bogus", "assist"),
    ("", "assist"),
])
def test_boot_mode_defaults_to_assist(cmd, expected):
    assert sysinfo.boot_mode(sysinfo.parse_cmdline(cmd)) == expected


def test_serial_consoles():
    assert sysinfo.serial_consoles("console=ttyS0,115200n8 console=tty0 console=hvc0") == ["ttyS0", "hvc0"]


@pytest.mark.parametrize("mib,tier", [
    (None, "none"), (1500, "none"), (2048, "lite"), (6143, "lite"), (6144, "standard"),
])
def test_ai_tier(mib, tier):
    assert sysinfo.ai_tier(mib) == tier


def test_collect_uefi_secure_boot(uefi_root):
    st = sysinfo.collect(str(uefi_root))
    assert st.firmware == "uefi"
    assert st.uefi_bitness == 64
    assert st.secure_boot is True
    assert st.setup_mode is False
    assert st.mem_mib == 7851
    assert st.ai_tier == "standard"
    assert st.cpu == {"model": "Test CPU", "threads": 2, "isa": "avx2"}
    assert st.mode == "auto"
    assert st.edition == "standard"
    assert st.serial_consoles == ["ttyS0"]
    marker = st.marker()
    assert marker.startswith("REVIVE-STATUS: boot=ok ")
    assert "firmware=uefi" in marker and "secureboot=on" in marker and "mode=auto" in marker


def test_collect_bios(tmp_path):
    put(tmp_path, "/proc/cmdline", "boot=live")
    st = sysinfo.collect(str(tmp_path))
    assert st.firmware == "bios"
    assert st.secure_boot is None
    assert st.mem_mib is None and st.ai_tier == "none"
    assert st.edition == "dev"
    assert "secureboot=n/a" in st.marker()


def test_secure_boot_off(uefi_root):
    put(uefi_root, f"/sys/firmware/efi/efivars/SecureBoot-{GUID}", efivar(0))
    assert sysinfo.secure_boot(str(uefi_root)) is False


def test_missing_secureboot_variable_means_off(uefi_root):
    # UEFI firmware built without Secure Boot doesn't define the variable.
    os.remove(os.path.join(str(uefi_root), f"sys/firmware/efi/efivars/SecureBoot-{GUID}"))
    assert sysinfo.secure_boot(str(uefi_root)) is False


def test_unreadable_efivars_is_unknown(tmp_path):
    put(tmp_path, "/sys/firmware/efi/fw_platform_size", "64\n")
    assert sysinfo.secure_boot(str(tmp_path)) is None


def test_truncated_efivar_is_unknown(uefi_root):
    put(uefi_root, f"/sys/firmware/efi/efivars/SecureBoot-{GUID}", b"\x06\x00")
    assert sysinfo.secure_boot(str(uefi_root)) is None


def test_render_mentions_key_facts(uefi_root):
    text = render(sysinfo.collect(str(uefi_root)))
    assert "Secure Boot    : ON" in text
    assert "Automatic repair" in text
    assert "tried on a copy first" in text
    assert "Nothing will be written" in render(replace(sysinfo.collect(str(uefi_root)), mode="diagnose"))


def test_mirror_to_serial_writes_only_named_consoles(uefi_root, tmp_path):
    dev = tmp_path / "dev"
    dev.mkdir()
    (dev / "ttyS0").write_text("")
    (dev / "ttyS1").write_text("")
    mirror_to_serial(sysinfo.collect(str(uefi_root)), dev_root=str(dev))
    assert "REVIVE-STATUS: boot=ok" in (dev / "ttyS0").read_text()
    assert (dev / "ttyS1").read_text() == ""


def test_serial_lines_survive_a_busy_port(monkeypatch):
    """While the login prompt writes, the port says "try again" or takes only a part."""
    from revive import console
    got, answers = [], [BlockingIOError(), 3, BlockingIOError(), 2, 100]

    def write(fd, data):
        a = answers.pop(0)
        if isinstance(a, OSError):
            raise a
        got.append(data[:a])
        return len(data[:a])
    monkeypatch.setattr(console.os, "write", write)
    console._write_all(9, b"REVIVE-DIAG: done")
    assert b"".join(got) == b"REVIVE-DIAG: done"


def test_a_dead_serial_port_does_not_stop_the_diagnosis(monkeypatch):
    from revive import console

    def write(fd, data):
        raise BlockingIOError()
    monkeypatch.setattr(console.os, "write", write)
    console._write_all(9, b"x", seconds=0.1)
