"""Windows disks made from scratch: real partition tables, FAT, NTFS and
registry hives, but placeholder files instead of Windows programs. They test
the diagnosis; they can't boot."""
import os
import struct
import uuid

from disk import Image, sh
from regf import build as hive

DISK = "5ad2ba7e-3c5b-4ee1-9e35-0f6b1c2d3e4f"
WIN = "0b9c1f0e-77a1-4c1d-8a52-6d1f5e2a9b10"
SIGNATURE = 0x1BADB007
MIB = 1 << 20
BOOTMGR, LOADER = "{9dea862c-5cdd-4e70-acc1-f32b344d4795}", "{c4f3a1d2-9d5e-11ee-8a2b-001122334455}"
SYS = "Windows/System32"
CORE = ("ntoskrnl.exe", "hal.dll", "ntdll.dll", "kernel32.dll", "smss.exe", "csrss.exe", "wininit.exe",
        "winlogon.exe", "services.exe", "lsass.exe", "winload.efi", "winload.exe")


def device(part_guid=None, disk_guid=None, start=None, signature=None) -> bytes:
    b = bytearray(88)
    struct.pack_into("<II", b, 0x10, 6, 0)
    struct.pack_into("<I", b, 0x18, 0x48)
    if part_guid:
        b[0x20:0x30], b[0x38:0x48] = uuid.UUID(part_guid).bytes_le, uuid.UUID(disk_guid).bytes_le
    else:
        struct.pack_into("<Q", b, 0x20, start)
        struct.pack_into("<I", b, 0x34, 1)
        struct.pack_into("<I", b, 0x38, signature)
    return bytes(b)


def bcd_tree(osdevice, loader, with_entry=True):
    objects = {BOOTMGR: {"Description": {"@Type": 0x10100002}, "Elements": {
        "12000004": {"@Element": "Windows Boot Manager"}, "23000003": {"@Element": LOADER},
        "24000001": {"@Element": [LOADER]}}}}
    if with_entry:
        objects[LOADER] = {"Description": {"@Type": 0x10200003}, "Elements": {
            "11000001": {"@Element": osdevice}, "12000002": {"@Element": loader},
            "12000004": {"@Element": "Windows 11"}, "21000001": {"@Element": osdevice},
            "22000002": {"@Element": "\\Windows"}}}
    return {"Description": {"@KeyName": "BCD00000000"}, "Objects": objects}


def system_tree(**changes):
    start = dict.fromkeys(("disk", "partmgr", "volmgr", "mountmgr", "volume", "pci", "ACPI", "fltmgr", "storahci",
                           "stornvme"), 0)
    start.update({"Ntfs": 3, "Tcpip": 0, "usbhub": 3, "iaStorV": 3})
    start.update(changes)
    services = {k: {"@Start": v, "@Type": 1, "@ErrorControl": 3} for k, v in start.items() if v is not None}
    services["storvsc"] = {"@Start": 0, "StartOverride": {"@0": 3}}
    return {"Select": {"@Current": 1, "@Default": 1}, "ControlSet001": {"Services": services}}


def software_tree():
    return {"Microsoft": {"Windows NT": {"CurrentVersion": {
        "@ProductName": "Windows 10 Pro", "@CurrentBuild": "26100", "@DisplayVersion": "24H2"}}}}


def _put(path, data=b"placeholder, not a real Windows file\n" * 40):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def _windows(root):
    for n in CORE:
        _put(f"{root}/{SYS}/{n}")
    os.makedirs(f"{root}/{SYS}/config")
    os.makedirs(f"{root}/Users/Public")
    hive("/tmp/h", system_tree())
    sh("cp", "/tmp/h", f"{root}/{SYS}/config/SYSTEM")
    hive("/tmp/h", software_tree())
    sh("cp", "/tmp/h", f"{root}/{SYS}/config/SOFTWARE")


def _format(img, num, *cmd):
    with img.dev(num) as dev:
        sh(*cmd, dev)


def make_uefi(path):
    sh("truncate", "-s", "420M", path)
    sh("sgdisk", "-U", DISK, "-n", "1:0:+100M", "-t", "1:ef00", "-c", "1:EFI system partition",
       "-n", "2:0:+16M", "-t", "2:0c01", "-n", "3:0:+220M", "-t", "3:0700", "-u", f"3:{WIN}",
       "-n", "4:0:0", "-t", "4:2700", path)
    img = Image(path)
    _format(img, 1, "mkfs.fat", "-F", "32", "-n", "SYSTEM")
    _format(img, 3, "mkfs.ntfs", "-Q", "-F", "-L", "Windows")
    _format(img, 4, "mkfs.ntfs", "-Q", "-F")
    with img.mounted(1) as d:
        _put(f"{d}/EFI/Microsoft/Boot/bootmgfw.efi")
        _put(f"{d}/EFI/Boot/bootx64.efi")
        hive("/tmp/h", bcd_tree(device(WIN, DISK), "\\Windows\\system32\\winload.efi"))
        sh("cp", "/tmp/h", f"{d}/EFI/Microsoft/Boot/BCD")
    with img.mounted(3) as d:
        _windows(d)


def make_bios(path):
    sh("truncate", "-s", "360M", path)
    sh("sfdisk", path, input=f"label: dos\nlabel-id: {SIGNATURE:#x}\n2048,100M,7,*\n,,7\n")
    img = Image(path)
    # Stand-in boot code with the messages the genuine one carries.
    img.write(0, b"\x33\xc0\x8e\xd0" + b"\x90" * 300 + b"Invalid partition table\0Missing operating system\0")
    _format(img, 1, "mkfs.ntfs", "-Q", "-F", "-L", "System")
    _format(img, 2, "mkfs.ntfs", "-Q", "-F", "-L", "Windows")
    with img.mounted(1) as d:
        _put(f"{d}/bootmgr")
        os.makedirs(f"{d}/Boot")
        hive("/tmp/h", bcd_tree(device(start=img.parts()[2].start, signature=SIGNATURE), "\\Windows\\system32\\winload.exe"))
        sh("cp", "/tmp/h", f"{d}/Boot/BCD")
    with img.mounted(2) as d:
        _windows(d)
