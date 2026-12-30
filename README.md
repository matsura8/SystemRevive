# SystemRevive

An offline, AI-assisted USB recovery disk that diagnoses and repairs Windows and
Linux boot failures and finds hardware faults. Free and open source (GPL-3.0-or-later).

> **Status: Phase 4 (Windows repairs), fourth part.** The ISO boots (UEFI with or without Secure Boot, and
> legacy BIOS), explains what is wrong and repairs most Linux boot faults, damaged
> partition tables and file systems, and Windows' boot files, boot configuration and core program files.
> It tries repairs on a copy first and can undo them. For what only Windows can repair, it starts the PC's own Windows
> recovery system once, with `chkdsk`, DISM and `sfc`; what those change can't be undone.
> Files that are lost on the PC, and a missing recovery system, can come from a Windows ISO that you copy to the stick.
> It also reports damaged registry entries, trouble in the event logs, crashes
> and signs of malware, but doesn't repair those. A small AI on the stick, offline, weighs
> unclear cases and what you type; it never decides about a repair. With their key, BitLocker and LUKS
> drives can be examined and, as an experiment, repaired. That includes BitLocker drives that the PC's security chip (TPM) unlocks. Repaired Windows was only started
> in virtual machines, with two builds of Windows 11. SystemRevive hasn't been tried on failing hardware or on a real PC,
> so make a backup of anything you can't lose.
> See [docs/diagnosis.md](docs/diagnosis.md), [docs/repair.md](docs/repair.md),
> [docs/malware.md](docs/malware.md), [docs/ai.md](docs/ai.md) and [PLAN.md](PLAN.md).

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

The ISO is written to `out/systemrevive-<edition>-<date>.iso` with a `.sha256` file. The date is that of the last commit:
the same source gives the same ISO ([docs/reproducible.md](docs/reproducible.md)).

## Testing

The boot smoke tests start the ISO in QEMU as a USB stick under several firmware
setups (SeaBIOS, OVMF, OVMF with Secure Boot) and wait for the console to report
that it booted.

```powershell
.\scripts\test.ps1          # VM boot tests
.\scripts\test.ps1 -Unit    # Python unit tests only
.\scripts\test.ps1 -Faults  # fault matrix on disk images (no ISO needed)
.\scripts\test.ps1 -Repairs # repair those disks and start the guests again
```

```sh
make test-unit
make test-faults
make test-repairs
make test-vm
make test-ai      # the AI against the rules, on cases it was never tuned on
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

The Standard ISO with both AI models is about 4.7 GB and needs a stick of 8 GB or more.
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
| `tests/vm/` | QEMU boot harness, firmware variants, diagnosis and repair on the real ISO |
| `scripts/` | Windows wrappers for building and testing |
| `tests/ai/` | Cases the AI is scored on |
| `kb/` | Knowledge base: more than 200 articles on codes and messages |
| `model/` | Which AI models are used, with checksums, and how they are scored |
| `training/` | Training examples and script for fine-tuning |

## License

GPL-3.0-or-later. Bundled Debian packages keep their own licenses. Some editions
include redistributable non-free firmware; see PLAN.md §5.3.
