# SystemRevive

An offline, AI-assisted USB recovery disk that diagnoses and repairs Windows and
Linux boot failures and finds hardware faults. Free and open source (GPL-3.0-or-later).

> **Status: Phase 1 (diagnosis only).** The ISO boots (UEFI with or without Secure
> Boot, and legacy BIOS), examines the PC without changing its disks, and explains
> what is wrong. It doesn't repair anything yet and has no AI yet; those are Phases 2
> to 4. It hasn't been tried on a complete Windows installation or on failing
> hardware. See [docs/diagnosis.md](docs/diagnosis.md) for how it works and how
> accurate it is, and [PLAN.md](PLAN.md) for the design and roadmap.

## Building

Everything builds inside Docker, so the host only needs Docker (Linux engine)
with privileged containers allowed. On Windows, Docker Desktop with the WSL 2
backend works.

Windows (PowerShell):

```powershell
.\scripts\build.ps1
```

Linux:

```sh
make iso
```

The ISO is written to `out/systemrevive-<edition>-<date>.iso` with a `.sha256` file.

## Testing

The boot smoke tests start the ISO in QEMU as a USB stick under several firmware
setups (SeaBIOS, OVMF, OVMF with Secure Boot) and wait for the console to report
that it booted.

```powershell
.\scripts\test.ps1          # VM boot tests
.\scripts\test.ps1 -Unit    # Python unit tests only
.\scripts\test.ps1 -Faults  # fault matrix on disk images (no ISO needed)
```

```sh
make test-unit
make test-faults
make test-vm
```

KVM is used when `/dev/kvm` is available to Docker; otherwise QEMU falls back to
software emulation, which is much slower. Under nested virtualization (Docker
Desktop on WSL 2) KVM can't run OVMF's Secure Boot build, which needs System
Management Mode. The harness detects that crash and reruns those variants in
software emulation automatically (about 70 s each). Serial logs for every run are
in `tests/vm/runs/<variant>/`.

| Variant | Firmware | Expected |
|---|---|---|
| `bios` | SeaBIOS | boots |
| `uefi` | OVMF, Secure Boot off | boots |
| `uefi-sb-2011` | Secure Boot, 2011 Microsoft CAs only | boots |
| `uefi-sb-2023` | Secure Boot, 2023 Microsoft CAs only | boots |
| `uefi-sb-both` | Secure Boot, both CA generations | boots |
| `uefi-sb-secured-core` | Secure Boot, no 3rd-party CA | refused by firmware |

`test_internal_disk` also boots with a SATA disk that has an unreplayed ext4
journal and checks that not one byte of it changes.

### Hyper-V (Windows hosts)

```powershell
.\tests\hyperv\Test-HyperV.ps1    # as administrator, about 16 GB of free RAM
```

This boots the ISO in seven throwaway Hyper-V VMs (generation 1 and 2, as DVD and
as USB-style disk, Secure Boot off, on, and Windows-only keys). Each VM also gets
an internal disk with ext4, NTFS, swap, LVM, RAID and EFI partitions. The script
checks from inside that none of them is mounted or activated, compares the disk's
contents afterwards, and removes the VMs. Logs and screenshots are in
`out/hyperv/<variant>/`.

## Writing to a USB stick

Write the ISO in raw (DD) mode with Rufus, balenaEtcher, Fedora Media Writer, or:

```sh
sudo dd if=systemrevive.iso of=/dev/sdX bs=4M conv=fsync status=progress
```

### Secure Boot

The disk boots with Secure Boot on through Debian's Microsoft-signed shim. Some
"Secured-core" PCs ship with the Microsoft 3rd-party UEFI CA turned off. On those,
enable the option named something like "Allow Microsoft 3rd Party UEFI CA" in the
firmware setup.

## Repository layout

| Path | Contents |
|---|---|
| `build/` | Build container, `live-build` configuration, boot menus |
| `revive/` | The Python orchestrator that runs on the rescue system |
| `tests/unit/` | Unit tests for `revive` |
| `tests/faults/` | Fault matrix: healthy guests, and the ways they are broken |
| `tests/vm/` | QEMU boot harness, firmware variants, diagnosis on the real ISO |
| `scripts/` | Windows wrappers for building and testing |
| `kb/`, `model/`, `training/` | Knowledge base, model manifest, fine-tuning (from Phase 3) |

## License

GPL-3.0-or-later. Bundled Debian packages keep their own licenses. Some editions
include redistributable non-free firmware; see PLAN.md §5.3.
