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

`W` hands a repair to [Windows' own tools](#windows-own-tools) (`chkdsk`, DISM, `sfc`). It appears if the PC has a Windows with a
recovery system.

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

- The drive is opened on top of the trial copy, so step 2 to 5 above are the same. The key stays in memory. The one exception is **W**, see [below](#windows-own-tools-and-bitlocker).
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
| `win.boot.rebuild_bcd` | Windows' boot files and boot configuration (needs an OK) |
| `win.sfc` | missing and damaged Windows program files |
| `win.store.restore` | files that Windows' own tools reported as lost, from a Windows ISO |
| `win.driver.enable`, `win.registry.restore` | switched-off drivers; registry files from `RegBack`, if Windows made one |

### Windows' own tools

Some things only Windows can repair: the structures of an NTFS drive, an interrupted update, its component store. Nearly every
Windows has a small recovery system (WinRE) with the tools for that. **W** starts it once (`handoff.py`):

1. SystemRevive says what the tools will do and asks for YES. This is never automatic.
2. It adds a script to the PC's own recovery image and a one-time entry to Windows' boot configuration, tried on a copy
   first and with a backup like every repair. In UEFI mode it also tells the firmware what to start next.
3. The PC restarts. The script runs the tools, writes what they said to `winre/<date>/` on the stick, and restarts the PC.
4. Back in SystemRevive, the results are shown and in the report. The entry is gone, and the recovery image is put back
   to exactly what it was.

| Found | What the tools do |
|---|---|
| A drive marked for checking | `chkdsk /f` |
| A damaged file system, damaged or missing Windows files, or nothing in particular | `chkdsk /f`, `DISM /RestoreHealth`, `sfc /scannow` |
| An unfinished update | `chkdsk /f`, `DISM /RevertPendingActions`. Only for a Windows that is stuck: normally it finishes the update by itself |

Good to know:

- **What these tools change can't be taken back with U.** SystemRevive asks to copy important files first.
- Leave the stick in. Without it the script does nothing, and the recovery system opens as usual.
- In BIOS mode nothing can tell the PC what to start next. Choose "Boot the first internal disk" in SystemRevive's start menu.
- If the screen hasn't changed for more than two hours, switch the PC off and start from the stick. SystemRevive then shows
  which steps were finished, and cleans up.
- If the recovery system lies on the damaged drive itself, a copy on the stick is started instead. Many UEFI PCs don't
  switch on USB sticks when they start from the internal disk. Then an error (0xc000000e) appears, nothing is repaired,
  and SystemRevive says so at its next start, and what to do: press W again, start from the stick through the PC's start menu, and choose
  "Utilities", "Boot the first internal disk".
- After a power failure an unfinished update can be hidden in the drive's journal. `chkdsk` brings it to light; DISM and `sfc`
  are then skipped, and SystemRevive asks to press W a second time.
- DISM has no other source than the PC's own files. If a file is damaged there too, SystemRevive names it afterwards and can
  take it from a Windows ISO, see below.
- Nothing of Microsoft's comes with SystemRevive.

#### Windows' own tools and BitLocker

The PC's security chip (TPM) opens a BitLocker drive only for an unchanged recovery system, so with our script in it the drive stays locked. The
script therefore opens it with the 48-digit recovery key that you typed with **K**. A drive password isn't enough.

- The key crosses the restart in two halves: random numbers in the recovery image on the PC, and the key plus those numbers on the stick. Either
  half alone says nothing about the key.
- The script deletes the stick's half as soon as it has read it. The PC's half goes when the recovery image is put back; the backup for that
  step stays in memory, so that half never reaches the stick.
- Until then, whoever has both the stick and the PC could open the drive. Deleted data can also survive in the spare cells of flash memory.
- If the recovery system has to be started from the stick, both halves would lie there. Nothing is passed on then: the script asks for the key.
- If the drive can't be opened, nothing is repaired, and SystemRevive says so at its next start.

### Files from a Windows ISO

Sometimes the PC has no good copy of a file left, or no working recovery system. Then an official Windows ISO helps
(microsoft.com/software-download). Copy it to the drive `REVIVE-DATA` on the stick, which exists after the first start from it;
the stick needs 16 GB. A Windows installation stick plugged in beside it works too. Nothing has to be chosen: `F` and `W` use
what they find, and the automatic repair does too.

- **A file is only taken in exactly the version that this PC has**, and only if this PC's own Windows knows its checksum: from the
  lists that Windows keeps of everything installed, or from the log of Windows' own check. So a file of another version, or one
  that somebody tampered with, isn't used. (Microsoft signs these lists. SystemRevive doesn't check that signature, so this protects
  against a bad ISO, not against malware that already controlled the PC.)
- The ISO has to match the PC's Windows, best with the same update level. Of two builds of Windows 11
  (26200.5074 and 26300.9457), a third of the program files were still the same version. SystemRevive says which build it needs.
- If the PC's recovery system is missing or damaged, `W` uses the ISO's. Here the exact version doesn't matter. **This
  system can't be checked the same way and works with full access to the PC, so use only an ISO that comes from Microsoft.** The copy goes to a folder
  on the Windows drive. If that drive is damaged or encrypted, it goes to Windows' small recovery partition, or to the stick if there's
  no room. It's removed afterwards.
- Only files are replaced. If Windows' lists of what belongs to it (manifests) are damaged, only reinstalling with "Keep my files" helps.
- With the command line: `revive repair --windows FILE.iso`.

### Drives that Windows didn't close

After a crash or a power cut, the last changes are only in the drive's journal, and `ntfs-3g` doesn't write to such a drive.
Before a repair, the Linux kernel's own NTFS driver completes these changes on the trial copy, as Windows would at its next
start. They are part of the repair and of its undo. If that isn't possible, nothing is written.

### How Windows starts

`playbooks/winboot.py` and `bcd.py` do what Microsoft's `bcdboot` does. Nothing from Microsoft is on the stick: the boot files
come from `Windows\Boot` on the PC itself, and a new boot configuration (BCD) is made from the template every Windows keeps in
`System32\config\BCD-Template`.

- If the BCD is fine apart from the partitions it names, as after cloning a disk, only those are corrected. Own settings stay.
- Otherwise a new one is made, with an entry for each Windows found and its recovery system. Changes someone made to the old
  boot menu are lost; the old file is kept in the backup.
- Boot files that are intact stay, because they can be newer than the copies in the Windows folder. Missing or damaged ones are
  replaced. If the PC's Secure Boot refuses Microsoft's 2011 key, the files signed with the 2023 key are used (not tested).
- In BIOS mode the small starting program in the boot partition's first sectors is restored from the Windows partition's.
- It always asks first, until more versions of Windows were tested. If Windows' drive is locked by BitLocker, it has to be
  unlocked before.

### Windows' program files

`winstore.py` finds spare copies in Windows' component store (`WinSxS`). The spare is usually the same file under a second name,
so damage inside a file hits both. For the files needed to start there is a separate, compressed copy in `WinSxS\Backup`. A spare is
used only if it matches its own signature or checksum, and only in the newest version there is. Files keep their permissions.
If one essential file can't be brought back, nothing is changed.

## Results

`tests/faults/test_repair.py` repairs all 163 disks of the fault matrix. The table counts the 131 about
starting; of the 32 about other trouble in Windows, only 3 of the 29 with a fault are repaired (single damaged or missing files).
`test_repaired_boots.py` starts the repaired Linux guests in QEMU.

| Faults | Repaired | Automatic | After an OK | Not repairable |
|---|---|---|---|---|
| Linux, stops the PC (53) | 52, and all 52 start again (98%) | 48 (91%) | 4 | 1 |
| Linux, other (14) | 12 | 12 | - | 2 |
| Windows (50), stand-in disks | 36 (72%), started only as described below | 14 | 22 | 14, of which `W` can take on 3 |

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
`test_stick.py` checks that the stick's data partition can also be used if a slow stick was started as a whole.
`tests/vm/test_repair.py` does the whole thing with the real ISO, untouched by hand.

Limits of the evidence:

- **Windows:** the 50 disks of the matrix are stand-ins without Windows' own files. See the next section for a real one.
- Only **Debian 13** guests are tested. Other families use their documented commands.
- XFS, btrfs and LVM are covered by a few cases each; Windows on dynamic disks by none.
- **Not repaired in Windows:** a damaged or lost registry file without a spare, a full drive, and damage in files that aren't programs.
- Missing starting code in a boot partition that is otherwise fine isn't noticed (BIOS mode).
- Encrypted drives: see below.
- No repair has been made on a real PC.

### A real Windows

`make-windows.sh` puts a real Windows 11 (25H2, build 26200) on a virtual disk, from an official image that the tester has, without
any boot files. SystemRevive's repair makes it startable, and Windows then sets itself up. `realwin.py` breaks copies of it,
repairs them and undoes the repair; `test_real_windows.py` starts both the broken and the repaired ones.

| | UEFI | BIOS |
|---|---|---|
| Faults in the boot partition, boot configuration, loader, kernel, core files and drivers | 16 | 11 |
| The broken Windows doesn't start | 16 | 11 |
| Repaired, and Windows starts again | 16 | 11 |
| Undo gives back the broken disk exactly | 16 | 11 |

On the first try 15 of the 16 UEFI faults were really repaired. The other one (a damaged boot manager) looked repaired, but the
second copy of the boot manager, `EFI\BOOT\BOOTX64.EFI`, was damaged too and had been left alone. Starting the disk showed it. One fault had to be made worse for the test: when only
the first 4 KB of the boot configuration are damaged, Windows recovers it by itself from the log file beside it.

**Secure Boot:** two of the repaired disks (boot partition overwritten, kernel damaged) were also started in Hyper-V, whose
firmware then trusted only Microsoft's Windows key. Both came up. In QEMU with Secure Boot, Windows 11 hung at its logo on our test
PC, the undamaged one too, so QEMU shows nothing about that. `tests/hyperv/Test-RealWindows.ps1` does this check.

**Windows' own tools** on the same guests (`realwin_tools.py`, run by `scripts/wintools.sh`):

| Fault | UEFI | BIOS | Result |
|---|---|---|---|
| Drive marked for checking | yes | yes | corrected |
| List of files in `System32` destroyed | yes | yes | corrected; Windows starts again |
| Beginning of the drive's table of files destroyed | yes | - | corrected; Windows starts again |
| Three program files damaged, one a driver needed to start | yes | yes | replaced; Windows starts again |
| A program file and its spare damaged | yes | - | named as lost; with the matching Windows ISO the spare came back |
| No recovery system, or a damaged one, with a Windows ISO | yes | missing only | the ISO's was used; files replaced; Windows starts again |
| Nothing | yes | yes | nothing replaced |
| An update that waits for a restart | yes | yes | taken back; without the hand-off, Windows finishes it |
| Such an update cut off by a power failure, and Windows doesn't start any more | yes | yes | taken back; Windows starts again |

- In every case the one-time entry was gone afterwards, and the recovery image was exactly what it had been.
- Once, in about 35 runs, the recovery system froze during `sfc`, on the undamaged guest. We don't know why; the repeat went through. After
  switching the guest off, SystemRevive reported which steps were done and cleaned up.
- `chkdsk` corrected something on every guest, the undamaged ones too, because they were made with Linux tools. To make sure
  SystemRevive isn't the cause, it wrote to two drives that Windows had just corrected; `chkdsk` then found no errors.
- The hand-off also works with Secure Boot that trusts only Microsoft's Windows key (Hyper-V, one guest).
- `tests/vm/test_windows_tools.py` goes the whole way with the real ISO, there and back.

**With a Windows ISO** (`tests/faults/realwin.py` with `WINDOWS_ISO`): core files damaged or deleted together with every spare copy.
With the ISO of the same build they came back and Windows started, in UEFI and BIOS mode; undo was exact. With an ISO of another build
SystemRevive refused and said why; without one it said what to do. After a file reported as lost had come from the ISO, `chkdsk`, DISM and `sfc`
found nothing wrong any more. `tests/vm/test_windows_media.py` does it with the real SystemRevive ISO and the Windows ISO on its stick: repaired
without a key pressed, and Windows started.

**A second version**, Windows 11 build 26300 (UEFI only): SystemRevive made its boot files too, and seven disks were tried: core files
damaged or deleted everywhere, boot partition formatted, boot configuration, kernel or many core files gone, and nothing broken. The six faults
were repaired, and each repaired Windows started where the broken one didn't.

**BitLocker with a TPM** (`realwin_tpm.py`; UEFI without Secure Boot, a virtual TPM 2.0): Windows encrypted itself, with the TPM and a recovery
key. Eight faults were repaired behind the encryption with exact undo, and each Windows started again:

| Repaired | Does Windows ask for the recovery key? |
|---|---|
| Boot configuration or boot manager missing, boot manager damaged, boot partition formatted, kernel missing, disk driver switched off | no |
| Boot configuration corrected because the disk's or partition's ID had changed, as after cloning | once; the next starts are normal |

Windows' own tools were tried behind BitLocker too:

| Fault | How the drive was opened | Result |
|---|---|---|
| List of files in `System32` destroyed | key passed on in two halves | corrected; Windows starts again without the key |
| Program files damaged, one a driver needed to start | key passed on in two halves | replaced; Windows starts again without the key |
| The first of these, and the PC's recovery system damaged, with a Windows ISO | the same, with the ISO's recovery system | corrected; Windows starts again without the key |
| The second, and no recovery system, with a Windows ISO | the same, with the ISO's recovery system | replaced; Windows starts again without the key |
| Nothing, with BitLocker's protection paused by Windows | no key needed | nothing replaced; Windows starts again without the key |

On the first try two of them failed with 0xc000000e, the two with a Windows ISO, because its recovery system lay on the stick. Now it goes to the PC's recovery
partition if there's room.

BitLocker checks which partition the boot configuration names, so the key question after a changed ID can't be avoided. With Secure Boot, BitLocker checks other
things (PCR 7); that wasn't tested.

These are two builds of Windows 11 in virtual machines, broken by us. Other versions, PCs with their own drivers and firmware, and
damage from failing disks may behave differently.

`test_repair_encrypted.py` puts the same faults inside BitLocker disks encrypted by Windows 11 (63 disks) and inside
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
| `make test-windows-tools` (`scripts/wintools.sh`): Windows' own tools on a real Windows, from the next line | about 10 min for four guests |
| A real Windows: `make-bootsector.ps1` (for BIOS), `make-windows.sh`, `realwin.py prepare`, `winvm.py setup`, `realwin.py faults`, `test_real_windows.py`; each file starts with its usage | about 15 min, more the first time to make the guests |
| BitLocker with a TPM: `realwin_tpm.py prepare`, `encrypt`, `starts` (after the line above), then `scripts/wintools.sh uefi-tpm:index` and the others | about 30 min |

The guests with a real Windows and their copies take up to about 90 GB in the Docker volume.

With `--tmpfs /tmp:size=14g,exec` on the Docker command, the matrix alone takes under 2 min.
