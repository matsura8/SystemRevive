# Firmware, partitions and file systems

## No bootable device
seen: No bootable device | No bootable device -- insert boot disk and press any key | Reboot and Select proper Boot device | No boot device available | Boot device not found | Please install an operating system on your hard disk
cause: hw.disk.none, uefi.no_boot_entry, disk.table.missing, fw.mode_mismatch, uefi.esp.missing
The firmware found nothing to start. First look whether it lists the disk at all. If it does, the boot entry, the EFI partition, the boot mode or the partition list is the problem.

## Checking media presence, Start PXE over IPv4
seen: Start PXE over IPv4 | Checking Media Presence | PXE-E61: Media test failure, check cable | PXE-M0F: Exiting PXE ROM | Media present
cause: uefi.no_boot_entry, hw.disk.none, disk.table.missing
The PC tries to start from the network because no disk was usable. It isn't a network fault. Look at the disk and its boot entry.

## PC always lands in the BIOS setup
seen: goes straight to bios | boots into uefi setup every time | keeps opening the bios
cause: uefi.no_boot_entry, uefi.esp.missing, hw.disk.none
The firmware has nothing to start and shows its setup instead. If the disk is listed, the boot entry or the EFI partition is missing.

## Boot entry points to a file that's gone
seen: Failed to open \EFI\ubuntu\shimx64.efi - Not Found | Boot0001 Not Found
cause: uefi.stale_entry, uefi.no_boot_entry
The firmware remembers a boot loader that was removed. Old entries are harmless as long as another one works.

## Failed to open \EFI\BOOT\mmx64.efi
seen: Failed to open \EFI\BOOT\mmx64.efi - Not Found | Failed to load image: Not Found | start_image() returned Not Found
cause: linux.bootloader.missing, uefi.esp.damaged
The signed Linux starter wants to open its key manager or GRUB and can't find it. The boot loader files on the EFI partition are incomplete.

## UEFI or Legacy: wrong boot mode
seen: switched to legacy | enabled csm | changed uefi to legacy | selected boot image did not authenticate
cause: fw.mode_mismatch
A system installed in UEFI mode doesn't start in Legacy (CSM) mode, and the other way round. GPT disks belong to UEFI, MBR disks to Legacy. Set the mode back.

## BIOS was reset or updated and now nothing starts
seen: updated bios and now | reset bios to defaults and now it won't boot | after bios update
cause: fw.mode_mismatch, uefi.no_boot_entry, win.driver.boot_disabled
Default settings can change the boot mode, the storage mode, Secure Boot and the list of boot entries. Compare these before repairing the system itself.

## Invalid partition table
seen: Invalid partition table | Invalid partition table!
cause: disk.mbr.no_active, disk.gpt.primary_damaged, disk.table.missing
The boot sector's list of partitions doesn't make sense, for example two active partitions, or none.

## GPT header corrupt, using backup
seen: Primary GPT header is corrupt | Alternate GPT is invalid, using primary GPT | GPT:Primary header thinks Alt. header is not at the end of the disk
cause: disk.gpt.primary_damaged, disk.gpt.backup_damaged
One of the two copies of the partition table is damaged. The good one can replace it. The last message is normal after cloning to a larger disk.

## Partition shows as RAW or unallocated
seen: drive shows as raw | you need to format the disk before you can use it | unallocated space where my partition was
cause: fs.superblock_damaged, disk.partition.lost, fs.unrecognized
Windows doesn't recognise the file system or the partition's entry is gone. Don't format it: the data is usually still there.

## Formatted or deleted the wrong partition
seen: formatted the wrong partition | accidentally deleted partition | deleted recovery partition
cause: disk.partition.lost, uefi.esp.missing, uefi.esp.damaged
A deleted entry can be put back while nothing was written over it. After formatting, files need recovery software. Don't use the disk until then.

## Deleted the small system or EFI partition
seen: deleted the 100mb partition | deleted system reserved | deleted efi partition
cause: uefi.esp.missing, win.bcd.missing, win.bootmgr.missing
The small partition holds the boot files. Without it nothing starts, but Windows or Linux itself is intact. It can be made and filled again.

## Initialised the disk by mistake
seen: disk manager asked to initialize disk | initialized disk
cause: disk.table.missing, disk.gpt.destroyed
Initialising writes a new, empty partition list. The old partitions can usually be found by searching. Write nothing else to the disk.

## Power cut or forced off while running
seen: power went out | power cut | pulled the plug | battery died during update
cause: fs.dirty, fs.corrupt, win.registry.damaged, win.update.pending
Files that were being written may be damaged. File systems normally heal themselves. If the start fails, look at the file system, the registry and unfinished updates.

## File system wasn't closed properly
seen: recovering journal | was not cleanly unmounted, check forced | EXT4-fs: recovery complete
cause: fs.dirty
Normal after a power cut: the file system repairs itself from its journal. It's no fault by itself.

## Boot sector virus or deleted boot sector
seen: ran fdisk /mbr | used a tool to fix mbr | dd wrong disk
cause: disk.mbr.boot_code_missing, disk.table.missing, disk.gpt.destroyed
Writing to the start of a disk removes the boot code or the partition list. Both can usually be restored if the rest wasn't overwritten.

## Blinking cursor, nothing else
seen: blinking cursor on black screen | black screen with underscore | flashing cursor top left
cause: disk.mbr.boot_code_missing, disk.grub_core_missing, disk.mbr.no_active, fw.mode_mismatch
The PC started something from the disk that does nothing. In BIOS mode the boot code is missing or damaged. Unplug sticks and check the boot order too.

## USB stick or external drive left plugged in
seen: works when i unplug the usb | usb drive plugged in
cause:
The PC tries to start from the stick. Remove it or change the boot order. Nothing is broken.

## Secure Boot turned on or off
seen: turned on secure boot | secure boot violation | tpm enabled for windows 11
cause: fw.mode_mismatch, linux.bootloader.missing, fs.locked
Secure Boot refuses starters without a valid signature. Turning it on often also turns off Legacy mode. BitLocker may ask for its key after a change.

## Converted the disk from MBR to GPT
seen: converted mbr to gpt | mbr2gpt
cause: uefi.esp.missing, win.bcd.wrong_device, fw.mode_mismatch
After the conversion the PC must start in UEFI mode and needs an EFI partition with boot files. If one of these is missing, nothing starts.

## Moved the disk to another PC
seen: moved hard drive to another computer | swapped motherboard | new motherboard
cause: win.driver.boot_disabled, uefi.no_boot_entry, fw.mode_mismatch, linux.boot.wrong_root
The new PC has no boot entry for the disk, may use another boot mode, and has another storage controller whose driver isn't active yet.

## Files are gone or drives are encrypted by ransomware
seen: files encrypted pay bitcoin | your files have been encrypted | readme decrypt
cause:
That is an attack, not a boot fault. Disconnect the PC from the network, don't pay in a hurry, keep the disk as it is and get expert help. Repairs could destroy evidence and data.

## Forgotten Windows or Linux password
seen: forgot my password | can't log in | wrong pin
cause:
The start works; only the login doesn't. SystemRevive doesn't reset passwords.

## Slow PC, pop-ups, internet problems
seen: computer is slow | no internet | printer doesn't work | pop ups
cause:
That isn't a start fault. SystemRevive can only check disk health, memory and file systems for it.
