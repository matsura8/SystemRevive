"""Windows disks made from scratch: real partition tables, FAT, NTFS and
registry hives and event logs, but empty programs instead of Windows' own. They test
the diagnosis; they can't boot."""
import os
import struct
import uuid

from disk import Image, sh
from regf import build as hive
from winmade import event_log, program

DISK = "5ad2ba7e-3c5b-4ee1-9e35-0f6b1c2d3e4f"
WIN = "0b9c1f0e-77a1-4c1d-8a52-6d1f5e2a9b10"
SIGNATURE = 0x1BADB007
MIB = 1 << 20
BOOTMGR, LOADER = "{9dea862c-5cdd-4e70-acc1-f32b344d4795}", "{c4f3a1d2-9d5e-11ee-8a2b-001122334455}"
TMP = f"/tmp/hive-{os.getpid()}"                  # tests run side by side
SYS = "Windows/System32"
CORE = ("ntoskrnl.exe", "hal.dll", "ntdll.dll", "kernel32.dll", "smss.exe", "csrss.exe", "wininit.exe",
        "winlogon.exe", "services.exe", "lsass.exe", "winload.efi", "winload.exe", "userinit.exe", "shell32.dll", "notepad.exe")
CLASS = "{4d36e967-e325-11ce-bfc1-08002be10318}"
SID = "S-1-5-21-1111111111-2222222222-3333333333-1001"
NOW = 1_790_000_000                    # when this Windows last ran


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


def system_tree(control=None, setup=None, extra=None, **changes):
    start = dict.fromkeys(("disk", "partmgr", "volmgr", "mountmgr", "volume", "pci", "ACPI", "fltmgr", "storahci",
                           "stornvme"), 0)
    start.update({"Ntfs": 3, "Tcpip": 0, "usbhub": 3, "iaStorV": 3})
    start.update(changes)
    services = {k: {"@Start": v, "@Type": 1, "@ErrorControl": 3} for k, v in start.items() if v is not None}
    services["storvsc"] = {"@Start": 0, "@Type": 1, "@ErrorControl": 3, "StartOverride": {"@0": 3}}
    services["volsnap"] = {"@Start": 0, "@Type": 1, "@ErrorControl": 3, "@ImagePath": "\\SystemRoot\\System32\\drivers\\volsnap.sys"}
    for n in ("RpcSs", "DcomLaunch", "EventLog", "ProfSvc"):
        services[n] = {"@Start": 2, "@Type": 32, "@ErrorControl": 1, "@ImagePath": "%SystemRoot%\\system32\\svchost.exe -k rpcss"}
    services.update(extra or {})
    settings = {"Class": {CLASS: {"@UpperFilters": ["partmgr"]}}, "Session Manager": {
        "@BootExecute": ["autocheck autochk *"],
        "SubSystems": {"@Windows": "%SystemRoot%\\system32\\csrss.exe ObjectDirectory=\\Windows SharedSection=1024,20480,768"}}}
    settings.update(control or {})
    return {"Select": {"@Current": 1, "@Default": 1}, "ControlSet001": {"Services": services, "Control": settings},
            "Setup": {"@SystemSetupInProgress": 0, "@SetupType": 0, **(setup or {})}}


def software_tree(logon=None, exe='"%1" %*', run=None, profiles=None):
    return {"Microsoft": {"Windows NT": {"CurrentVersion": {
        "@ProductName": "Windows 10 Pro", "@CurrentBuild": "26100", "@DisplayVersion": "24H2",
        "Winlogon": {"@Shell": "explorer.exe", "@Userinit": "C:\\Windows\\system32\\userinit.exe,", **(logon or {})},
        "ProfileList": profiles or {SID: {"@ProfileImagePath": "C:\\Users\\Kim"}}}},
        "Windows": {"CurrentVersion": {"Run": {"@SecurityHealth": "%windir%\\system32\\SecurityHealthSystray.exe", **(run or {})}}}},
        "Classes": {".exe": {"@": "exefile"}, "exefile": {"shell": {"open": {"command": {"@": exe}}}}}}


def healthy_events():
    """Three days of an ordinary PC, with the errors every PC has."""
    out = []
    for day in (3, 2, 1):
        t = NOW - day * 86400
        out += [("Microsoft-Windows-Kernel-General", 12, 4, t, {"MajorVersion": "10"}), ("EventLog", 6005, 4, t + 20, {}),
                ("Microsoft-Windows-DistributedCOM", 10016, 3, t + 60, {"param1": "application-specific"}),
                ("Service Control Manager", 7000, 2, t + 65, {"param1": "Some Updater Service", "param2": "%%1053"}),
                ("Microsoft-Windows-WindowsUpdateClient", 19, 4, t + 900, {"updateTitle": "Security Update KB5000001"}),
                ("EventLog", 6006, 4, t + 30000, {})]
    return out


def _put(path, data=b"placeholder, not a real Windows file\n" * 40):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def _windows(root):
    for n in CORE:
        _put(f"{root}/{SYS}/{n}", program(n))
    _put(f"{root}/Windows/explorer.exe", program("explorer"))
    for n in ("disk", "partmgr", "volmgr", "mountmgr", "volume", "pci", "ACPI", "fltmgr", "storahci", "stornvme", "Tcpip", "storvsc", "volsnap"):
        _put(f"{root}/{SYS}/drivers/{n}.sys", program(n))
    _put(f"{root}/{SYS}/drivers/etc/hosts", b"# Copyright (c) 1993-2009 Microsoft Corp.\r\n127.0.0.1 localhost\r\n0.0.0.0 ads.example.com\r\n")
    _put(f"{root}/{SYS}/winevt/Logs/System.evtx", event_log(healthy_events()))
    os.makedirs(f"{root}/Users/Kim")
    hive(TMP, {"Software": {"Microsoft": {"Windows": {"CurrentVersion": {"Run": {
        "@OneDrive": '"C:\\Users\\Kim\\AppData\\Local\\Microsoft\\OneDrive\\OneDrive.exe" /background'}}}}}})
    sh("cp", TMP, f"{root}/Users/Kim/NTUSER.DAT")
    os.makedirs(f"{root}/{SYS}/config")
    os.makedirs(f"{root}/Users/Public")
    _spares(root)
    hive(TMP, system_tree())
    sh("cp", TMP, f"{root}/{SYS}/config/SYSTEM")
    hive(TMP, software_tree())
    sh("cp", TMP, f"{root}/{SYS}/config/SOFTWARE")
    hive(TMP, {"SAM": {}})
    for n in ("SAM", "SECURITY", "DEFAULT"):
        sh("cp", TMP, f"{root}/{SYS}/config/{n}")


KEY = "31bf3856ad364e35_10.0.26100.5074_none_08242f0f64036cc8"


def packed(data):
    """The form of files in WinSxS/Backup, with the contents simply stored."""
    size = 1 << 20
    parts = [data[i:i + size] for i in range(0, len(data), size)]
    return struct.pack("<4sII", b"DCS\1", len(parts), len(data)) + b"".join(struct.pack("<II", len(p) + 4, len(p)) + p for p in parts)


def _spares(root):
    """Windows' own spare copies: second names for the same files, packed copies of the core, boot files."""
    names = [f"{SYS}/{n}" for n in CORE] + [f"{SYS}/drivers/{n}" for n in os.listdir(f"{root}/{SYS}/drivers") if n.endswith(".sys")]
    os.makedirs(f"{root}/Windows/WinSxS/Backup")
    for rel in names:
        n = rel.rsplit("/", 1)[1]
        part = f"amd64_test-{n.replace('.', '-').lower()}_{KEY}"
        os.makedirs(f"{root}/Windows/WinSxS/{part}")
        os.link(f"{root}/{rel}", f"{root}/Windows/WinSxS/{part}/{n}")
        if n in CORE[:12]:
            with open(f"{root}/{rel}", "rb") as f:
                _put(f"{root}/Windows/WinSxS/Backup/{part}_{n}_0fb0ab79", packed(f.read()))
    for n in ("bootmgfw.efi", "bootmgr.efi", "memtest.efi", "en-US/bootmgfw.efi.mui"):
        _put(f"{root}/Windows/Boot/EFI/{n}", program(n))
    for n in ("bootmgr", "bootnxt", "memtest.exe", "en-US/bootmgr.exe.mui"):
        _put(f"{root}/Windows/Boot/PCAT/{n}", program(n))
    _put(f"{root}/Windows/Boot/Fonts/segoe_slboot.ttf")
    _put(f"{root}/Windows/Boot/Resources/bootres.dll", program("bootres"))
    _put(f"{root}/{SYS}/en-US/winload.efi.mui")
    hive(TMP, template())
    sh("cp", TMP, f"{root}/{SYS}/config/BCD-Template")


def template():
    """Like the template Windows makes boot configurations from, with the entries that matter."""
    def thing(kind, **elements):
        return {"Description": {"@Type": kind}, "Elements": {k[1:]: {"@Element": v} for k, v in elements.items()}}
    settings = "{7ea2e1ac-2e61-4728-aaa3-896d9d0a9f0e}"
    out = {settings: thing(0x20100000), "{6efb52bf-1766-41db-a6b3-0ee5eff72bd7}": thing(0x20200003, _14000006=[settings]),
           BOOTMGR: thing(0x10100002, _12000004="Windows Boot Manager", _14000006=[settings], _25000004=b"\x1e", _45000001=b"\1"),
           "{b2721d73-1db4-4c62-bf78-c548a880142d}": thing(0x10200005, _12000002="\\boot\\memtest.exe", _1600000b=b"\1")}
    for n, end in enumerate(("efi", "exe")):
        shared = {"_12000005": "en-US", "_45000001": b"\2"}
        out["{b012b84d-c47c-4ed5-b722-c0c42163e56%d}" % n] = thing(0x10200003, _22000002="\\windows", _25000020=b"\0",
                                                                  _42000002=f"\\system32\\winload.{end}", **shared)
        out["{7254a080-1510-4e85-ac0f-e7fb3d44473%d}" % n] = thing(0x10200003, _26000022=b"\1", _42000003="\\boot.wim",
                                                                  _42000002=f"\\system32\\winload.{end}", **shared)
        out["{0c334284-9a41-4de1-99b3-a7e87e8ff07%d}" % n] = thing(0x10200004, _22000002="\\hiberfil.sys",
                                                                  _42000002=f"\\system32\\winresume.{end}", **shared)
    return {"Description": {"@KeyName": "BCD00000000"}, "Objects": out}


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
        _put(f"{d}/EFI/Microsoft/Boot/bootmgfw.efi", program("bootmgfw.efi"))
        _put(f"{d}/EFI/Boot/bootx64.efi", program("bootmgfw.efi"))
        hive(TMP, bcd_tree(device(WIN, DISK), "\\Windows\\system32\\winload.efi"))
        sh("cp", TMP, f"{d}/EFI/Microsoft/Boot/BCD")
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
        hive(TMP, bcd_tree(device(start=img.parts()[2].start, signature=SIGNATURE), "\\Windows\\system32\\winload.exe"))
        sh("cp", TMP, f"{d}/Boot/BCD")
    with img.mounted(2) as d:
        _windows(d)
