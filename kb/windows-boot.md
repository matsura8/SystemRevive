# Windows doesn't get as far as a blue screen

## 0xc000000e: a required device isn't connected
codes: 0xc000000e
seen: A required device isn't connected or can't be accessed | The boot selection failed because a required device is inaccessible
cause: win.bcd.wrong_device, win.loader.missing, hw.disk.none
The boot configuration names a drive or file that wasn't found. Typical after cloning to a new SSD, moving partitions or removing a second disk. The boot configuration can be rebuilt.

## 0xc000000f: boot configuration missing or unreadable
codes: 0xc000000f
seen: The Boot Configuration Data for your PC is missing or contains errors | An error occurred while attempting to read the boot configuration data
cause: win.bcd.missing, win.bcd.damaged, fs.corrupt
The boot manager started but can't read its settings file (BCD). It can be rebuilt. If it comes back, check the disk.

## 0xc0000001: a required file is missing or damaged
codes: 0xc0000001
cause: win.registry.damaged, win.system_files.missing, win.loader.missing
A general failure early in the start. The registry, a boot driver or the loader can't be used.

## 0xc0000034: boot configuration missing information
codes: 0xc0000034
seen: The Boot Configuration Data file is missing some required information
cause: win.bcd.missing, win.update.pending
The settings file or an entry in it isn't there. Interrupted updates can leave Windows like this.

## 0xc0000098: no valid entry for an operating system
codes: 0xc0000098
seen: The Boot Configuration Data file doesn't contain valid information for an operating system
cause: win.bcd.damaged, win.bcd.missing
The boot configuration exists, but has no usable entry for Windows. It can be rebuilt.

## 0xc00000bb: disk isn't fit for this start
codes: 0xc00000bb
seen: The request is not supported
cause: win.bcd.damaged, fw.mode_mismatch
The boot manager met something it can't start in this mode. Check the boot mode and rebuild the boot configuration.

## 0xc00000e9: input/output error at startup
codes: 0xc00000e9
seen: An unexpected I/O error has occurred
cause: hw.disk.failing, hw.disk.cable, hw.disk.read_errors
The boot manager couldn't read from the disk. Check the cable and the disk's health, unplug USB drives, and back up before repairing.

## 0xc000014c: boot configuration or registry unreadable
codes: 0xc000014c
seen: The Windows Boot Configuration Data (BCD) store file contains some invalid information
cause: win.bcd.damaged, win.registry.damaged
A registry-type file needed at startup is damaged. That can be the boot configuration or the SYSTEM registry file; the screen names the file.

## 0xc0000185: disk didn't answer while reading boot files
codes: 0xc0000185
cause: win.bcd.damaged, hw.disk.cable, hw.disk.failing
Reading the boot files failed. A loose cable, a failing disk or a damaged boot configuration. Check the hardware first.

## 0xc0000225: boot selection failed
codes: 0xc0000225
seen: The boot selection failed because a required device is inaccessible | An unexpected error has occurred
cause: win.bcd.wrong_device, win.bcd.damaged, win.registry.damaged
The boot manager can't find the system files it was told to start. Common after cloning or converting a disk between MBR and GPT.

## 0xc0000242: boot configuration invalid
codes: 0xc0000242
cause: win.bcd.damaged
The boot configuration holds invalid data and can be rebuilt.

## 0xc0000359: wrong kind of driver file
codes: 0xc0000359
cause: win.loader.missing, win.system_files.missing
A 64-bit file is needed but another kind was found. System files need repair.

## 0xc0000428: signature can't be verified
codes: 0xc0000428
seen: Windows cannot verify the digital signature for this file
cause: win.loader.missing, win.system_files.missing, win.bootmgr.missing
A startup file isn't signed the way the PC expects. It was replaced, damaged, or belongs to another Windows version than the boot manager.

## 0xc0000454: firmware or driver conflict at startup
codes: 0xc0000454
cause: win.bcd.damaged
Seen after changes to firmware or Secure Boot settings. Load firmware defaults first.

## 0xc0000605: preview version expired
codes: 0xc0000605
seen: A component of the operating system has expired
cause:
This Windows was a test version with an end date. It isn't damaged. Install a regular version; files can be copied off first.

## 0xc0210000: BitLocker key can't be loaded
codes: 0xc0210000
seen: BitLocker key required
cause: fs.locked
The drive is encrypted and the PC's security chip didn't release the key, often after a firmware update or changed boot files. The recovery key is needed; it's usually in the owner's Microsoft account.

## 0x80070002 or 0x80070490 during startup repair or updates
codes: 0x80070002, 0x80070490
cause: win.update.pending, win.bcd.damaged
A file or entry wasn't found. After updates it means the update didn't finish; from boot tools it means the EFI partition or its letter wasn't found.

## BOOTMGR is missing
seen: BOOTMGR is missing | BOOTMGR is missing Press Ctrl+Alt+Del to restart
cause: win.bootmgr.missing, disk.mbr.no_active
The first Windows program isn't where the boot sector looks for it. The wrong partition may be marked as active, or the file was deleted. Unplug USB sticks first.

## BOOTMGR is compressed
seen: BOOTMGR is compressed
cause: win.bootmgr.missing
The whole drive was compressed to save space, and the boot sector can't read compressed files. The boot manager has to be written again uncompressed.

## BOOTMGR image is corrupt
seen: BOOTMGR image is corrupt. The system cannot boot
cause: win.bootmgr.missing, hw.ram.errors, fs.corrupt
The boot manager file is damaged, or damaged while loading. Test memory if a fresh copy doesn't help.

## NTLDR is missing
seen: NTLDR is missing | NTDETECT failed
cause: win.bootmgr.missing, disk.mbr.no_active
Message of Windows XP or of an old boot sector. The PC may be trying to start from the wrong disk.

## Operating System not found, Missing operating system
seen: Operating System not found | Missing operating system | Error loading operating system
cause: disk.table.missing, disk.mbr.no_active, hw.disk.none, fw.mode_mismatch
The firmware or the boot sector found nothing to start. Look first whether the firmware lists the disk, then at boot order and boot mode, then at the partition list.

## A disk read error occurred
seen: A disk read error occurred. Press Ctrl+Alt+Del to restart
cause: hw.disk.read_errors, hw.disk.failing, hw.disk.cable
The very first read from the disk failed. The disk or its cable is suspect. It also happens when a clone kept the wrong disk geometry.

## winload.efi or winload.exe missing or damaged
seen: winload.efi is missing or corrupt | winload.exe is missing or corrupt | \Windows\system32\winload.efi
cause: win.loader.missing, win.bcd.wrong_device
The boot configuration points to the Windows loader, but it isn't there or can't be read. Either the file is gone or the entry points to the wrong partition.

## ntoskrnl.exe missing or damaged
seen: ntoskrnl.exe is missing or corrupt | Windows could not start because the following file is missing or corrupt
cause: win.system_files.missing, win.bcd.wrong_device, fs.corrupt
The Windows kernel can't be loaded. System files or the file system are damaged, or the boot entry points to the wrong partition.

## Preparing Automatic Repair, again and again
seen: Preparing Automatic Repair | Diagnosing your PC | Automatic Repair couldn't repair your PC | Startup Repair couldn't repair your PC
cause: win.startup_repair_failed, win.registry.damaged, win.system_files.missing
Windows noticed two or more failed starts and its own repair didn't help. Its log (SrtTrail.txt) names what it found; SystemRevive reads that.

## Getting Windows ready, stuck
seen: Getting Windows ready. Don't turn off your computer | Working on updates | Undoing changes made to your computer | We couldn't complete the updates
cause: win.update.pending
An update is being finished or taken back. Give it an hour or two once, with power connected. If it loops, the pending update has to be undone.

## Spinning dots for ever
seen: spinning dots | stuck on loading circle | windows logo and nothing else happens
cause: win.driver.boot_disabled, win.update.pending, fs.ntfs_dirty, hw.disk.failing
The kernel started and something doesn't answer: a driver, an update or a slow, failing disk. Look at the disk's health first.

## Scanning and repairing drive at every start
seen: Scanning and repairing drive | Checking file system on C: | One of your disks needs to be checked for consistency
cause: fs.ntfs_dirty, hw.disk.failing, fs.corrupt
Windows marked the drive for a check. Once is normal after a power cut. Every time means the damage comes back, so check the disk's health.

## Asks for the BitLocker recovery key
seen: Enter the recovery key for this drive | BitLocker recovery | aka.ms/myrecoverykey
cause: fs.locked
The PC noticed a change to its firmware, boot order or boot files and wants proof of ownership. The key is normally stored in the owner's Microsoft account or with the company. Without it the data can't be read.

## Black screen with only a mouse pointer
seen: black screen with cursor | black screen with mouse pointer
cause: win.update.pending, win.registry.damaged
Windows itself started, but the desktop didn't. Graphics driver, an unfinished update or a damaged user profile. Boot files are fine in this case.

## Windows starts only with the other disk plugged in
seen: only boots with the old drive connected | won't boot when i remove the old disk
cause: uefi.esp.missing, win.bcd.wrong_device, win.bootmgr.missing
The boot files sit on the other disk. The Windows disk needs its own boot partition and boot configuration.

## After cloning Windows to a new SSD
seen: cloned my drive to a new ssd | after cloning
cause: win.bcd.wrong_device, uefi.no_boot_entry, win.driver.boot_disabled
The clone has new partition IDs, so the boot configuration still names the old ones. Unplug the old disk, then rebuild the boot configuration. An NVMe target also needs its driver turned on.

## After changing SATA mode, RAID, RST or VMD in the BIOS
seen: changed sata mode | switched from raid to ahci | changed vmd setting
cause: win.driver.boot_disabled
Windows loads only the storage drivers it needed before. With another controller mode it can't see its drive any more. Set the mode back, or turn the driver on.

## Two Windows installations, one no longer in the menu
seen: windows boot menu missing entry | dual boot windows gone from menu
cause: win.bcd.damaged, win.bcd.wrong_device
The boot configuration lost an entry. The second Windows is normally still intact.

## Windows disappeared after installing Linux
seen: windows missing from grub | can't boot windows after installing ubuntu
cause: linux.grub.config_missing, uefi.stale_entry, win.bootmgr.missing
The Linux boot menu may simply not list Windows. Look in the firmware's boot menu for "Windows Boot Manager" before repairing anything.

## Fast Startup and hibernation
seen: Windows is hibernated, refused to mount | unsafe state, NTFS partition is in an unsafe state
cause: win.hibernated
"Shut down" in Windows usually saves the kernel's state. Changing the drive from another system then can damage files. Use Restart once, or give up the saved session.
