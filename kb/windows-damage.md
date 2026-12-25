# Damaged Windows files, registry, updates and sign-in

match: exact

## A critical system driver is missing or damaged
codes: 0xc00000ba, 0xc0000011
seen: a critical system driver is missing or corrupt | a critical system driver is missing or contains errors
cause: win.system_files.missing, fs.corrupt, hw.disk.failing
The Windows loader couldn't use a driver file. The screen names it. The file is gone, damaged, or from another Windows version, for example after an unfinished update or a bad removal. The boot configuration is fine in this case.
source: azure/virtual-machines/windows/boot-error-0xc00000ba, azure/virtual-machines/windows/boot-error-0xc0000011

## 0xC0000102: a file needed at startup is corrupt
codes: 0xc0000102
seen: STATUS_FILE_CORRUPT_ERROR
cause: fs.corrupt, win.system_files.missing, hw.disk.failing
Either the file named on the screen is damaged or the file system around it is. Check the disk's health first, then the file system, then the file.
source: azure/virtual-machines/windows/error-code-0xC0000102-status-file-corrupt

## 0xC0000017: not enough memory to start
codes: 0xc0000017
seen: STATUS_NO_MEMORY | There isn't enough memory available to create a ramdisk device
cause: fs.full, win.bcd.damaged, hw.ram.errors
Windows couldn't get the memory it needs to start. A full system drive with no room for the page file is common, and so is a wrong memory limit or bad-memory list in the boot configuration.
source: azure/virtual-machines/windows/troubleshoot-windows-stop-error

## Stop code 0x0000005A CRITICAL_SERVICE_FAILED
codes: 0x5A
seen: CRITICAL_SERVICE_FAILED | CRITICAL SERVICE FAILED
cause: win.system_files.missing, win.update.pending
A driver or service Windows can't start without didn't load. Often a driver without a valid signature, or a damaged system file after an update.
source: azure/virtual-machines/windows/troubleshoot-critical-service-failed-boot-error

## Domain controller restarts with 0xC00002E1 or 0xC00002E2
codes: 0xc00002e1, 0xc00002e2
seen: STATUS_DS_INIT_FAILURE | STATUS_DS_CANT_START | Directory Services could not start
cause: fs.full, fs.corrupt
Only on Windows servers that manage a domain. The directory database can't be opened: its drive is full, missing or damaged. Don't restore old copies of it without the person who runs the network.
source: azure/virtual-machines/windows/troubleshoot-directory-service-initialization-failure

## The screen names a registry file
seen: the system registry file is missing or contains errors | Windows\System32\config\system | system32\config\software | System hive error | registry file failure
cause: win.registry.damaged, fs.corrupt, hw.disk.failing
A file in Windows\System32\config can't be loaded. These hold the registry. They are often damaged when power fails while Windows is shutting down. If it happens again, suspect the disk or memory.
source: azure/virtual-machines/windows/boot-error-0xc000014c, windows-server/performance/registry-troubleshooting-advanced-users

## The RegBack folder is empty
seen: regback folder is empty | regback files are 0 bytes | regback files are 0 kb | regback is empty
cause: win.registry.damaged
Since Windows 10 version 1803 this is normal: Windows no longer keeps a spare copy of the registry there. A restore point is the usual way back, or a backup of the whole drive. Never copy the empty files over the real ones.
source: windows-client/installing-updates-features-roles/system-registry-no-backed-up-regback-folder

## Resetting or refreshing the PC fails
seen: There was a problem resetting your PC | could not reset this pc | reset this pc fails | unable to reset your pc
cause: win.registry.damaged, win.system_files.missing, hw.disk.failing
The reset needs a readable registry and intact recovery files. When it returns to the recovery menu without doing anything, one of the registry files is often damaged. A reset can remove files, so copy important ones off first.
source: windows-client/performance/cannot-refresh-reset-pc-automatic-repair-fail

## An operating system wasn't found
seen: An operating system wasn't found | Try disconnecting any drives that don't contain an operating system | This is not a bootable disk
cause: disk.mbr.no_active, win.bootmgr.missing, disk.table.missing, win.bcd.missing
The boot sector ran but found no partition it may start from. On older (BIOS) PCs exactly one partition must be marked active, and it must hold the boot files. Unplug USB drives first.
source: azure/virtual-machines/windows/os-not-found, azure/virtual-machines/windows/troubleshoot-guide-not-bootable-disk

## Marked the wrong partition as active
seen: mark partition as active | marked it as active | set the partition active | marked my c drive as active | made the partition active
cause: win.bootmgr.missing, disk.mbr.no_active
On older (BIOS) PCs only the partition with the boot files may be active, often the small "System Reserved" one. If another is marked, the PC looks for its boot files in the wrong place. Marking the right one again is enough; no files are lost.
source: windows-server/performance/computer-not-start-active-partition

## Windows restarts over and over
seen: windows reboot loop | windows boot loop | windows keeps restarting before login | stuck in a restart loop
cause: win.update.pending, win.registry.damaged, win.system_files.missing, hw.disk.failing
The usual reasons: an update that can't finish, a damaged registry file, or a service marked as critical that doesn't start. After updates, also check for a full drive and for read errors, because both stop the update half-way.
source: azure/virtual-machines/windows/troubleshoot-reboot-loop, windows-server/performance/disk-corruption-prevents-windows-server-update-restart

## Failure configuring Windows updates
seen: Failure configuring Windows updates | Reverting changes | Error applying update operations | Fatal error applying update operations | Undoing changes. Don't turn off your computer
cause: win.update.pending, fs.full, fs.corrupt
An update couldn't be finished and is being taken back. With many updates that takes hours, so give it one long, undisturbed try. If it starts again each time, the waiting update has to be undone from outside.
source: azure/virtual-machines/windows/troubleshoot-stuck-updating-boot-error

## Update stops with C01A001D
codes: 0xC01A001D
seen: C01A001D | STATUS_LOG_FULL
cause: fs.full, win.update.pending
Windows ran out of room for its log of file changes while installing an update. The system drive is nearly full, or old transaction logs are in the way.
source: azure/virtual-machines/windows/unresponsive-vm-apply-windows-update

## Update rolled back with 0x8007000D
codes: 0x8007000D
seen: ERROR_INVALID_DATA
cause: win.update.pending, fs.corrupt, win.registry.damaged
The update met data it couldn't read: a damaged file of an earlier update or a damaged registry entry. Windows normally goes back to the state before the update.
source: windows-server/installing-updates-features-roles/error-invalid-data-startup-installing-updates

## 0x80070570: the file or directory is corrupted and unreadable
codes: 0x80070570
seen: The file or directory is corrupted and unreadable | ERROR_FILE_CORRUPT
cause: fs.corrupt, hw.disk.failing, hw.disk.read_errors
A file can't be read correctly. During updates it can be just a bad download. If other files are affected too, the file system or the disk is damaged, so check the disk's health before repairing.
source: windows-client/installing-updates-features-roles/troubleshoot-windows-update-error-0x80070570

## Updates fail with 0x80071A91 or 0x800719E4
codes: 0x80071A91, 0x800719E4
seen: ERROR_RM_NOT_ACTIVE | Transaction support within the specified resource manager is not started | ERROR_LOG_FULL
cause: fs.corrupt, win.update.pending, fs.full
Windows records file and registry changes in transaction logs. These logs are full or damaged, so updates can't finish. Often left behind by an earlier failed update or a disk error.
source: windows-client/installing-updates-features-roles/troubleshoot-windows-update-error-0x80071a91, windows-server/installing-updates-features-roles/error-0x800719e4-windows-update-fails

## The Windows component store is damaged
codes: 0x80073712, 0x800F0831, 0x80073701, 0x800F081F, 0x800705B9
seen: The component store has been corrupted | The component store is repairable | ERROR_SXS_COMPONENT_STORE_CORRUPT | CBS_E_STORE_CORRUPTION | The source files could not be found
cause: win.update.pending, win.system_files.missing, fs.full, hw.disk.failing
Windows keeps spare copies of its files in the WinSxS folder; updates and repairs need them. Interrupted updates and full drives damage it. Windows usually still starts. The repair needs matching Windows installation files.
source: azure/virtual-machines/windows/troubleshoot-cbs-component-store-corruption-azure-vm

## System File Checker found damaged files
seen: Windows Resource Protection found corrupt files | found corrupt files but was unable to fix some of them | sfc found corrupt files | Cannot repair member file
cause: win.system_files.missing, hw.disk.failing, hw.ram.errors
Windows compared its own files with their recorded checksums and some don't match. If it couldn't fix them, its spare copies are damaged too. Files seldom change by themselves, so check disk and memory as well.
source: windows-client/installing-updates-features-roles/analyze-sfc-program-log-file-entries, windows-server/installing-updates-features-roles/system-file-checker

## Windows always starts in Safe Mode
seen: keeps booting into safe mode | always starts in safe mode | stuck in safe mode | boots into safe mode every time
cause:
Someone or something turned on the "Safe boot" option, and it stays on until it's turned off in System Configuration. Nothing is broken. It can also be removed from the boot configuration.
source: windows-server/performance/cannot-boot-into-normal-mode, azure/virtual-machines/windows/troubleshoot-rdp-safe-mode

## Windows works in Safe Mode but not normally
seen: only boots in safe mode | works in safe mode | safe mode works but | only starts in safe mode
cause: win.bugcheck
Boot files, disk and registry are good enough to start. A driver or program that Safe Mode leaves out is the reason, mostly one added or updated recently: graphics, antivirus, storage tools. Remove the newest one first.
source: windows-server/performance/not-boot-in-normal-mode-driver-issue

## Signs out again right after signing in
seen: logs on and logs off immediately | logs me out immediately | signs out as soon as i sign in | logs in then straight back to login screen
cause: win.registry.damaged, win.system_files.missing
Windows reads from the registry which program opens the desktop. If that entry was changed or userinit.exe is gone, it signs out at once. Malware, or removing it carelessly, is a known reason.
source: windows-server/user-profiles-and-logon/cannot-log-on-windows

## Empty desktop after signing in
seen: no icons or taskbar | blank desktop after login | desktop is empty no start menu | explorer.exe doesn't start
cause:
Windows started and the sign-in worked, so it isn't a start fault. The desktop program (Explorer), the user's profile or account permissions are the place to look. Safe Mode shows whether an added program is to blame.
source: windows-client/shell-experience/windows-logon-process-failed-spawn-user-app, windows-client/shell-experience/scenario-guide-black-screen-after-sign-in

## Please wait for the Group Policy Client
seen: Please wait for the Group Policy Client | Applying Group Policy | Applying Registry policy
cause:
Windows is applying settings from a company network. That can take up to an hour when there are many or the network doesn't answer. Try once without the network cable.
source: azure/virtual-machines/windows/please-wait-for-the-group-policy-client

## The Windows start menu waits for a choice
seen: Choose an operating system to start, or press TAB to select a tool | Choose an operating system
cause:
Not a fault. The boot configuration says that the menu should be shown. Choose Windows and press Enter. The waiting time can be changed later in Windows.
source: azure/virtual-machines/windows/troubleshoot-guide-windows-boot-manager-menu

## BitLocker: locked out or too many attempts
seen: You're locked out! | Too many PIN entry attempts | Plug in the USB drive that has the BitLocker key | Enter the password to unlock this drive
cause: fs.locked
The drive is encrypted and the PC refuses more guesses. Waiting may lift the limit for a PIN; the 48-digit recovery key always works. Without PIN, password or key the data can't be read by anyone.
source: azure/virtual-machines/windows/troubleshoot-bitlocker-boot-error, windows-client/windows-security/bitlocker-too-many-pin-entry-attempts

## PC turns off on the BitLocker screen
seen: turns off on the bitlocker screen | shuts down while i enter the recovery key | shuts down after a minute at bitlocker recovery
cause: fs.locked
That is intended: on UEFI PCs the recovery screen switches the PC off after about a minute without a key press. Have the recovery key ready before turning it on.
source: windows-client/windows-security/bitlocker-recovery-auto-shutdown-in-uefi-mode

## Old Secure Boot certificates
seen: secure boot certificates expired | secure boot certificate update | uefi ca 2023 | windows production pca 2011
cause: fs.locked, uefi.no_boot_entry
The Secure Boot certificates from 2011 run out in 2026 and are being replaced by ones from 2023. PCs with old firmware may then ask for the BitLocker key or reject a newer boot manager. A firmware update from the maker comes first.
source: windows-client/windows-security/update-secure-boot-certificates

## Windows upgrade failed and went back
codes: 0xC1900101, 0x80092003
seen: 0xC1900101 | We couldn't install Windows 11 | We've set your PC back to the way it was right before you started | The installation failed in the SAFE_OS phase
cause: win.update.pending
A driver or security program got in the way of a new Windows version, and setup restored the old one. Unplug extra devices, update storage and network drivers, and remove other makers' antivirus before the next try.
source: windows-client/setup-upgrade-and-drivers/upgrade-fails-with-error-0xc1900101-0x20017, windows-client/setup-upgrade-and-drivers/windows-10-windows-11-23h2-upgrade-fails-0x000000c1-0x80092003

## Disks larger than 2 TB
seen: only shows 2 tb | only shows 2048 gb | disk larger than 2 tb | 3tb drive only
cause: fw.mode_mismatch
A disk with the older MBR partition list can use only 2 TB. Larger ones need GPT, and to start Windows from them the PC must be in UEFI mode. Some firmware can't reach files beyond 2 TB, so the PC stops starting after an update moved them there.
source: windows-server/backup-and-storage/support-for-hard-disks-exceeding-2-tb, windows-client/windows-security/unified-extensible-firmware-interface-not-boot

## BlInitializeLibrary failed
codes: 0xC000009A
seen: BlInitializeLibrary failed
cause:
The PC's firmware hands over its memory in too many small pieces for the Windows boot manager. Windows isn't damaged. Update the firmware, load its defaults and unplug extra cards.
source: windows-client/setup-upgrade-and-drivers/blinitializelibrary-failed-start-os-on-64-bit-uefi-based-computer

## Stop code 0x00000080 NMI_HARDWARE_FAILURE
codes: 0x80
seen: NMI_HARDWARE_FAILURE
cause: hw.cpu.machine_check, hw.ram.errors
The hardware raised an alarm that can't be ignored. Mostly memory, an added card or the mainboard; on servers also a button for this purpose. Remove what was added last and test the memory.
source: windows-client/performance/nmi-hardware-failure-error

## Stop code 0x000000E6 DRIVER_VERIFIER_DMA_VIOLATION
codes: 0xE6
seen: DRIVER_VERIFIER_DMA_VIOLATION
cause: win.bugcheck
A driver used memory it wasn't given. Seen with Wi-Fi and storage drivers and old firmware. Update the firmware and that driver.
source: windows-client/performance/stop-error-0xe6-wireless-device-driver-dmar

## Security software stops Windows from starting
seen: csagent.sys | crowdstrike | blue screen after antivirus update | blue screen after installing antivirus
cause: win.bugcheck
Antivirus programs load a driver early in the start. A faulty update of it can stop Windows with a blue screen every time. Windows itself isn't damaged; the maker's driver has to be removed or replaced from outside.
source: windows-client/setup-upgrade-and-drivers/upgrade-fails-with-error-0xc1900101-0x20017, windows-server/performance/not-boot-in-normal-mode-driver-issue

## Moved the drive to another controller or slot
seen: moved the raid card | moved it to another sata port | changed the sas controller | switched from sata to nvme | changed the disk controller
cause: win.driver.boot_disabled, linux.modules.missing
Windows starts only the storage drivers it needed last time, and Linux may have packed only those into its startup image. Put the drive back where it was, or turn on the driver for the new place.
source: windows-server/performance/inaccessible-boot-device-stop-error, azure/virtual-machines/windows/troubleshoot-nvme-boot-failure

## Doesn't start after restoring a system image
seen: restored a system image | restored from a backup image | after system image recovery | after restoring from backup it won't boot
cause: win.bcd.wrong_device, uefi.no_boot_entry
The restored boot configuration still names the partitions of the old disk. The data is fine. The boot configuration has to be rebuilt for the new ones.
source: windows-server/performance/windows-fail-to-start-status-0xc000000e

## Repairing the drive ends in a blue screen
seen: blue screen after repairing drive | chkdsk then blue screen | restart to repair drive errors
cause: fs.corrupt, hw.disk.failing, fs.ntfs_dirty
The file system is damaged so badly that Windows' own repair doesn't finish. Don't let it try again and again: copy the data off first, then check the disk's health.
source: windows-server/backup-and-storage/stop-error-from-drive-repair-restart

## Windows events 129, 154 or 157 about a disk
seen: Reset to device, \Device\RaidPort | has been surprise removed | The IO operation failed due to a hardware error | event 129 | event id 129
cause: hw.windows_disk_errors, hw.disk.cable, hw.disk.failing
The disk didn't answer in time or vanished while in use. Check cable and power plug first, then the disk's health and its firmware. With an SSD, power saving can be the reason.
source: windows-server/backup-and-storage/troubleshoot-data-corruption-and-disk-errors, windows-server/backup-and-storage/disk-event-id-154

## Windows event 6008: unexpected shutdown
seen: The previous system shutdown at | event 6008 | event id 6008
cause:
It says only that the PC went off without shutting down: power cut, power supply, heat or a crash. An event 1001 right after it means a blue screen. Files or the registry may have been damaged by it.
source: windows-server/performance/troubleshoot-unexpected-reboots-system-event-logs, windows-server/performance/registry-troubleshooting-advanced-users

## Programs no longer open
seen: exe files won't open | can't open any exe | no programs will open | every program opens with notepad
cause:
Windows starts, so it isn't a start fault. The registry entry that says how programs are run was changed, by a bad tool or by malware. Check the PC for malware.
source: windows-server/setup-upgrade-and-drivers/cant-open-exe-files

## Disk is unknown, not initialized or foreign
seen: You must initialize a disk before Logical Disk Manager can access it | disk unknown not initialized | disk 1 not initialized | foreign disk
cause: disk.table.missing, disk.gpt.destroyed, hw.disk.failing
Windows sees the disk but no partition list. If there was data on it, don't initialize it: that writes a new, empty list. "Foreign" means a dynamic disk from another PC, which can be imported.
source: windows-server/backup-and-storage/troubleshoot-disk-management

## Drive is full for no visible reason
seen: drive full for no reason | disk space disappearing | c drive keeps filling up | files don't add up to used space
cause: fs.full, fs.corrupt
Restore points, the hibernation file, update leftovers, crash dumps and hidden folders don't show in the usual view. A damaged file system can count free space as used as well.
source: windows-server/backup-and-storage/disk-space-problems-on-ntfs-volumes
