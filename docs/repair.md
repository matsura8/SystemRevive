# Repairs

SystemRevive repairs what its [diagnosis](diagnosis.md) finds, as far as it knows a safe
way. It works out every repair on a copy first, writes only what turned out to help, and
can put the old contents back.

## Using it

| Boot menu entry | What happens |
|---|---|
| **Automatic repair** (default) | Diagnoses the PC. If something stops it from starting, tries repairs on a copy, shows them, and writes them after 20 seconds. Any key stops that. Risky repairs are never made this way. |
| **Guided** | Shows the diagnosis. `F` tries repairs and asks before writing. |
| **Diagnose only** | Nothing is written to the PC's disks. |

`U` takes the last repair back. After a repair, remove the stick and restart the PC.

By hand, in the shell (`S`) or on a disk image:

```sh
revive repair --trial                      # work out repairs, write nothing
revive repair                              # ask, then write
revive repair --image disk.img --firmware uefi --backup /mnt/other
revive undo --list
revive undo
```

## How a repair works

1. `overlay.py` puts a copy-on-write layer in RAM over each disk (device-mapper snapshot).
   The disk itself stays locked read-only in the kernel.
2. A playbook from `revive/playbooks/` repairs the layer. Tools can only reach devices of
   the layer (`RepairRunner`). The installed Linux's own tools (`update-initramfs`,
   `grub-install`, `dpkg`, ...) run in a chroot with reduced rights, no network and only
   the layer's devices.
3. The whole diagnosis runs again on the layer. If the fault is still there, or a new
   serious one appeared, the step is dropped and the layer starts over without it.
4. After consent, `undo.py` saves the old contents of every block that will change to
   `REVIVE-DATA/undo/<date>/` on the stick, reads them back, and only then writes.
   Without a place for that backup, nothing is written.
5. In automatic and guided mode the real disk is diagnosed once more.

If the power fails while it writes, the next start from the same stick offers to put the
old contents back (automatic mode does it by itself after 20 seconds).

Undo restores the disk byte for byte. It refuses once the PC has used the disk again,
because old blocks would then damage newer files. Copies of changed settings files are in
the backup's `files/` folder for that case.

## What it won't do

- Repair a disk that is failing: copy it to a healthy one first.
- Change the drives of a hibernated Linux, or systems on RAID.
- Without an explicit OK, and typing YES: rebuild partition tables, make a new EFI
  partition, discard a Windows hibernation, or change how a PC with BitLocker starts (have
  the recovery key ready).

## Repairs

| Playbook | What it does |
|---|---|
| `disk.gpt.*`, `disk.mbr.*` | GPT copies, boot code, end marker, active partition |
| `disk.table.*` | lost partitions and tables, from what is on the disk (needs an OK) |
| `fs.*` | file system repair, headers from their backup, freeing space |
| `linux.fstab.*` | wrong or missing drives in `/etc/fstab` |
| `linux.initramfs.*`, `linux.kernel.*` | startup image; kernel, from the system's own files or packages, another installed kernel, or as a last resort SystemRevive's own |
| `linux.grub.*` | boot loader and menu |
| `linux.base.*`, `linux.packages.*` | missing system files (only byte-identical ones), interrupted updates |
| `uefi.*` | EFI partition, firmware boot entries |
| `win.driver.enable`, `win.registry.restore` | switched-off drivers; registry files from `RegBack`, if Windows made one |

**Not yet (Phase 4):** rebuilding Windows' boot configuration (BCD), replacing Windows
system files, `chkdsk`, taking back Windows updates. These cover most Windows
boot faults in the matrix, so for now most of them are diagnosed but not repaired.

## Results

`tests/faults/test_repair.py` repairs all 130 disks of the fault matrix.
`test_repaired_boots.py` starts the repaired Linux guests in QEMU.

| Faults | Repaired | Automatic | After an OK | Not repairable |
|---|---|---|---|---|
| Linux, stops the PC (53) | 52, and all 52 start again (98%) | 48 (91%) | 4 | 1 |
| Linux, other (14) | 12 | 12 | - | 2 |
| Windows (49) | 14, not started (see below) | 10 | 4 | 35 |

On the **first** try, before anything was fixed in response, 48 of the 53 Linux faults
(91%) were repaired and the guest started again. That is the better guide to faults nobody
has tested. The two kinds of failure this exposed looked repaired to the diagnosis and only
showed when the guest was started, so the diagnosis was extended to notice them too.

In every case the tests also check that

- trying a repair didn't change the disk,
- no file was lost or changed that the repair had no business with,
- undo gives back the broken disk, bit for bit.

`test_repair_safety.py` cuts the power at several points while writing and while undoing,
makes writes fail, fills and damages the backup, and uses the disk before undoing.
`tests/vm/test_repair.py` does the whole thing with the real ISO, untouched by hand.

Limits of the evidence:

- **Windows** disks are stand-ins without Windows' own files, so nothing shows yet that a
  repaired Windows starts.
- Only **Debian 13** guests are tested. Other families use their documented commands.
- XFS, btrfs and LVM are covered by a few cases each; encrypted Linux and Windows on
  dynamic disks by none.
- No repair has been made on a real PC.

## Running the tests

| Command | Time |
|---|---|
| `make test-repairs` (`.\scripts\test.ps1 -Repairs`) | about 6 min |
| `make broken-guests test-vm` | about 15 min |

With `--tmpfs /tmp:size=14g,exec` on the Docker command, the matrix alone takes under 2 min.
