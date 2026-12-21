"""Read-only facts about the machine SystemRevive booted on.

Every function takes the root of the file system to read from (default "/"),
so unit tests can point it at a fixture tree instead of the live system.
Nothing here writes anywhere.
"""
from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional

from revive import __version__

MODES = ("auto", "assist", "diagnose", "shell")
DEFAULT_MODE = "assist"  # the safe choice when the boot entry didn't say

EFI_GLOBAL_GUID = "8be4df61-93ca-11d2-aa0d-00e098032b8c"

# PLAN.md §6, memory tiers (MiB of usable RAM).
AI_TIERS = (
    (2 * 1024, "none"),
    (6 * 1024, "lite"),
    (None, "standard"),
)


def _p(root: str, path: str) -> str:
    return os.path.join(root, path.lstrip("/"))


def _read_text(root: str, path: str) -> Optional[str]:
    try:
        with open(_p(root, path), encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def _read_bytes(root: str, path: str) -> Optional[bytes]:
    try:
        with open(_p(root, path), "rb") as f:
            return f.read()
    except OSError:
        return None


# --- kernel command line -----------------------------------------------------

def parse_cmdline(text: str) -> Dict[str, str]:
    """Return the `revive.*` parameters (without the prefix) from a cmdline."""
    params: Dict[str, str] = {}
    for token in text.split():
        if not token.startswith("revive."):
            continue
        key, _, value = token[len("revive."):].partition("=")
        if key:
            params[key] = value
    return params


def boot_mode(params: Dict[str, str]) -> str:
    mode = params.get("mode", DEFAULT_MODE)
    return mode if mode in MODES else DEFAULT_MODE


def serial_consoles(cmdline: str) -> List[str]:
    """Device names of serial consoles given as console=ttyS0,115200 etc."""
    devices = []
    for token in cmdline.split():
        if token.startswith("console="):
            dev = token[len("console="):].split(",", 1)[0]
            if dev.startswith(("ttyS", "ttyAMA", "ttyUSB", "hvc")):
                devices.append(dev)
    return devices


# --- firmware ----------------------------------------------------------------

def firmware_type(root: str = "/") -> str:
    return "uefi" if os.path.isdir(_p(root, "/sys/firmware/efi")) else "bios"


def uefi_bitness(root: str = "/") -> Optional[int]:
    text = _read_text(root, "/sys/firmware/efi/fw_platform_size")
    try:
        return int(text.strip()) if text else None
    except ValueError:
        return None


def _efi_bool(root: str, name: str) -> Optional[bool]:
    # efivarfs files: 4 bytes of attributes, then the variable's data.
    data = _read_bytes(root, f"/sys/firmware/efi/efivars/{name}-{EFI_GLOBAL_GUID}")
    if data is None or len(data) < 5:
        return None
    return data[4] == 1


def _efivars_readable(root: str) -> bool:
    try:
        return bool(os.listdir(_p(root, "/sys/firmware/efi/efivars")))
    except OSError:
        return False


def secure_boot(root: str = "/") -> Optional[bool]:
    """True/False on UEFI, None on BIOS or when efivars can't be read.

    Firmware without Secure Boot support has no SecureBoot variable at all;
    that counts as off.
    """
    if firmware_type(root) != "uefi":
        return None
    value = _efi_bool(root, "SecureBoot")
    if value is None and _efivars_readable(root):
        name = f"SecureBoot-{EFI_GLOBAL_GUID}"
        if not os.path.exists(_p(root, f"/sys/firmware/efi/efivars/{name}")):
            return False
    return value


def setup_mode(root: str = "/") -> Optional[bool]:
    if firmware_type(root) != "uefi":
        return None
    return _efi_bool(root, "SetupMode")


# --- memory and CPU ----------------------------------------------------------

def mem_total_mib(root: str = "/") -> Optional[int]:
    text = _read_text(root, "/proc/meminfo")
    if not text:
        return None
    for line in text.splitlines():
        if line.startswith("MemTotal:"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                return int(parts[1]) // 1024
    return None


def ai_tier(mem_mib: Optional[int]) -> str:
    if mem_mib is None:
        return "none"
    for limit, tier in AI_TIERS:
        if limit is None or mem_mib < limit:
            return tier
    return "standard"


def cpu_info(root: str = "/") -> Dict[str, object]:
    text = _read_text(root, "/proc/cpuinfo") or ""
    model = ""
    flags: List[str] = []
    cores = 0
    for line in text.splitlines():
        key, _, value = line.partition(":")
        key = key.strip()
        if key == "processor":
            cores += 1
        elif key == "model name" and not model:
            model = value.strip()
        elif key == "flags" and not flags:
            flags = value.split()
    # Which llama.cpp CPU path the AI runtime will get (PLAN.md §2).
    if "avx512f" in flags:
        isa = "avx512"
    elif "avx2" in flags:
        isa = "avx2"
    elif "avx" in flags:
        isa = "avx"
    else:
        isa = "sse"
    return {"model": model, "threads": cores, "isa": isa}


def dmi(root: str = "/") -> Dict[str, str]:
    out = {}
    for name in ("sys_vendor", "product_name", "board_vendor", "bios_version"):
        text = _read_text(root, f"/sys/class/dmi/id/{name}")
        if text:
            out[name] = text.strip()
    return out


# --- the live system itself --------------------------------------------------

def edition(root: str = "/") -> str:
    text = _read_text(root, "/etc/systemrevive-edition")
    return text.strip() if text else "dev"


@dataclass
class Status:
    version: str
    edition: str
    mode: str
    firmware: str
    uefi_bitness: Optional[int]
    secure_boot: Optional[bool]
    setup_mode: Optional[bool]
    mem_mib: Optional[int]
    ai_tier: str
    cpu: Dict[str, object] = field(default_factory=dict)
    dmi: Dict[str, str] = field(default_factory=dict)
    serial_consoles: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, object]:
        return asdict(self)

    def marker(self) -> str:
        """One-line, grep-friendly summary written to serial consoles."""
        def onoff(v: Optional[bool]) -> str:
            return "n/a" if v is None else ("on" if v else "off")

        return (
            "REVIVE-STATUS: boot=ok"
            f" version={self.version}"
            f" edition={self.edition}"
            f" mode={self.mode}"
            f" firmware={self.firmware}"
            f" secureboot={onoff(self.secure_boot)}"
            f" ram_mib={self.mem_mib if self.mem_mib is not None else 'unknown'}"
            f" ai_tier={self.ai_tier}"
            f" cpu_isa={self.cpu.get('isa', 'unknown')}"
        )


def collect(root: str = "/") -> Status:
    cmdline = _read_text(root, "/proc/cmdline") or ""
    params = parse_cmdline(cmdline)
    mem = mem_total_mib(root)
    return Status(
        version=__version__,
        edition=edition(root),
        mode=boot_mode(params),
        firmware=firmware_type(root),
        uefi_bitness=uefi_bitness(root),
        secure_boot=secure_boot(root),
        setup_mode=setup_mode(root),
        mem_mib=mem,
        ai_tier=ai_tier(mem),
        cpu=cpu_info(root),
        dmi=dmi(root),
        serial_consoles=serial_consoles(cmdline),
    )
