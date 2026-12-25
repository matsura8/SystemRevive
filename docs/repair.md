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
revive repair --unlock                     # ask for the keys of encrypted drives first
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

## Encrypted drives

Once a BitLocker or LUKS drive is [unlocked](diagnosis.md#encrypted-drives) with **K**, `F` also repairs what is inside.
**This is experimental: it has only been tested on small disks made for it, never on a real PC.** Have a copy of important files.

- The drive is opened on top of the trial copy, so step 2 to 5 above are the same. The key never leaves the memory.
- The undo backup holds the drive's blocks as they are on the disk, encrypted. Undo therefore needs no key, and the
  backup shows nothing without it. The readable copies of changed files are left out.
- A checksum covers everything on the drive that isn't contents: key slots, headers, BitLocker's own data. A repair
  that would change any of it is dropped.
- A new Linux startup image is only used if it holds the tool and a usable entry for every drive the system is on. Debian's
  tools find these drives by asking the kernel, which they aren't allowed to do here. So while the image is built they see
  a copy of `/etc/crypttab` in which these drives have the option `initramfs`. The file on the drive stays as it is.
- Automatic mode never does this, because the key has to be typed first.
- Only read, never repaired: BitLocker drives with paused protection, unusual encryption setups, and a LUKS drive while
  another one on the same disk is still locked (Linux might be hibernated there).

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
- XFS, btrfs and LVM are covered by a few cases each; Windows on dynamic disks by none.
- Encrypted drives: see below.
- No repair has been made on a real PC.

`test_repair_encrypted.py` puts the same faults inside BitLocker disks encrypted by Windows 11 (58 faults) and inside
LUKS 2, with and without LVM (34 faults). What is repaired on an open disk is repaired there too, with the same checks for
lost files, exact undo, power cuts and untouched encryption data, except:

- A lost partition table or entry can't be restored for encrypted partitions, which don't tell their size.

`test_repaired_boots.py` starts the 25 repaired LUKS guests whose fault had stopped them: each asks for its passphrase and
reaches the login. `tests/vm/test_encrypted.py` does unlock, repair, start and undo with the real ISO. An image that couldn't
open its drive, for example because it lacks the key file, is refused. All of this is Debian 13 with one LUKS 2 drive;
other families, several encrypted drives and encrypted `/boot` aren't tested.

`check-bitlocker.ps1` then lets Windows look at the repaired BitLocker disks: it unlocks them with the recovery key,
protection is still on, all files are the same, and `chkdsk` finds nothing it doesn't also find on the untouched disk.

## Running the tests

| Command | Time |
|---|---|
| `make test-repairs` (`.\scripts\test.ps1 -Repairs`) | about 6 min |
| `TESTS=tests/faults/test_repair_encrypted.py scripts/repairs.sh`, in the container; the BitLocker disks come from `make-bitlocker.ps1`, the guests' extra packages from `make-crypt-debs.sh` | about 3 min |
| `make broken-guests test-vm` | about 15 min |

With `--tmpfs /tmp:size=14g,exec` on the Docker command, the matrix alone takes under 2 min.
