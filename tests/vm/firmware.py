"""Firmware setups the ISO is boot-tested under (PLAN.md §4.2, §12.2).

The Secure Boot variants model Microsoft's 2011 -> 2023 CA rollover:
which CAs a PC trusts in `db` decides whether a given shim boots.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from typing import List, Optional

OVMF = "/usr/share/OVMF"
CERTS = "/usr/lib/python3/dist-packages/virt/firmware/certs"
MS_GUID = "77fa9abd-0359-416d-9d47-1b4c0b0b9ab7"  # Microsoft's signature owner GUID

WIN_PCA_2011 = "MicrosoftWindowsProductionPCA2011.pem"
UEFI_CA_2011 = "MicrosoftCorporationUEFICA2011.pem"   # "3rd-party" CA: signs shim
WIN_UEFI_2023 = "WindowsUEFICA2023.pem"
UEFI_CA_2023 = "MicrosoftUEFICA2023.pem"


@dataclass(frozen=True)
class Variant:
    name: str
    firmware: str                 # "bios" | "uefi"
    secure_boot: bool = False
    db: tuple = ()                # certificate files for db (Secure Boot only)
    kek: str = "all"              # --microsoft-kek value
    expect_boot: bool = True      # False: firmware must refuse our boot loader
    note: str = ""

    @property
    def code(self) -> Optional[str]:
        if self.firmware != "uefi":
            return None
        return f"{OVMF}/OVMF_CODE_4M.secboot.fd" if self.secure_boot else f"{OVMF}/OVMF_CODE_4M.fd"


VARIANTS: List[Variant] = [
    Variant("bios", "bios", note="SeaBIOS / legacy CSM path (isolinux)"),
    Variant("uefi", "uefi", note="UEFI, Secure Boot off"),
    Variant("uefi-sb-2011", "uefi", True, (WIN_PCA_2011, UEFI_CA_2011), kek="2011",
            note="Secure Boot, only the 2011 Microsoft CAs (most PCs sold before 2024)"),
    Variant("uefi-sb-2023", "uefi", True, (WIN_UEFI_2023, UEFI_CA_2023), kek="2023",
            note="Secure Boot, only the 2023 Microsoft CAs (new or updated PCs)"),
    Variant("uefi-sb-both", "uefi", True,
            (WIN_PCA_2011, UEFI_CA_2011, WIN_UEFI_2023, UEFI_CA_2023), kek="all",
            note="Secure Boot, both CA generations (PCs that took Microsoft's db update)"),
    Variant("uefi-sb-secured-core", "uefi", True, (WIN_PCA_2011, WIN_UEFI_2023), kek="all",
            expect_boot=False,
            note="Secure Boot without the 3rd-party CA ('Secured-core' default): must be refused"),
]


def by_name(name: str) -> Variant:
    for v in VARIANTS:
        if v.name == name:
            return v
    raise KeyError(name)


def prepare_vars(variant: Variant, workdir: str) -> Optional[str]:
    """Create a writable UEFI variable store for this variant; None for BIOS."""
    if variant.firmware != "uefi":
        return None
    os.makedirs(workdir, exist_ok=True)
    out = os.path.join(workdir, "OVMF_VARS.fd")
    blank = f"{OVMF}/OVMF_VARS_4M.fd"
    if not variant.secure_boot:
        shutil.copyfile(blank, out)
        return out
    cmd = [
        "virt-fw-vars", "--input", blank, "--output", out,
        "--enroll-generate", "SystemRevive Test PK",
        "--no-microsoft", "--microsoft-kek", variant.kek,
        "--sb",
    ]
    for cert in variant.db:
        cmd += ["--add-db", MS_GUID, os.path.join(CERTS, cert)]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return out
