# Windows stop codes (blue screens)

## Stop code 0x0000000A IRQL_NOT_LESS_OR_EQUAL
codes: 0x0A
seen: IRQL_NOT_LESS_OR_EQUAL
cause: win.bugcheck, hw.ram.errors
A driver touched memory it wasn't allowed to use. Think of the driver or device added last. If it happens with different programs and drivers, test the memory.

## Stop code 0x00000019 BAD_POOL_HEADER
codes: 0x19
seen: BAD_POOL_HEADER
cause: win.bugcheck, hw.ram.errors
The kernel's memory bookkeeping was overwritten, usually by a faulty driver such as a virus scanner or VPN filter. Bad memory can cause it too.

## Stop code 0x0000001A MEMORY_MANAGEMENT
codes: 0x1A
seen: MEMORY_MANAGEMENT
cause: hw.ram.errors, win.bugcheck
Windows found its memory tables damaged. Test the memory first, one module at a time, and turn off memory overclocking (XMP or EXPO).

## Stop code 0x0000001E KMODE_EXCEPTION_NOT_HANDLED
codes: 0x1E
seen: KMODE_EXCEPTION_NOT_HANDLED
cause: win.bugcheck
A kernel driver made an error nothing handled. The screen may name the driver file. Remove or update what was installed last.

## Stop code 0x00000023 FAT_FILE_SYSTEM
codes: 0x23
seen: FAT_FILE_SYSTEM
cause: fs.corrupt, hw.disk.failing
The driver for FAT drives failed, often because a FAT partition such as the EFI partition or a stick is damaged. Check that file system and the disk's health.

## Stop code 0x00000024 NTFS_FILE_SYSTEM
codes: 0x24
seen: NTFS_FILE_SYSTEM
cause: fs.corrupt, hw.disk.failing
The NTFS driver hit damaged structures. Look at the disk's health before repairing: a failing disk often shows up this way first.

## Stop code 0x0000003B SYSTEM_SERVICE_EXCEPTION
codes: 0x3B
seen: SYSTEM_SERVICE_EXCEPTION
cause: win.bugcheck
A program's call into the kernel failed, mostly because of a graphics, audio or security driver. Update or remove the newest driver.

## Stop code 0x0000003F NO_MORE_SYSTEM_PTES
codes: 0x3F
seen: NO_MORE_SYSTEM_PTES
cause: win.bugcheck
A driver used up a limited kernel resource, usually by never giving it back. Backup and virus scan software are typical.

## Stop code 0x00000050 PAGE_FAULT_IN_NONPAGED_AREA
codes: 0x50
seen: PAGE_FAULT_IN_NONPAGED_AREA
cause: hw.ram.errors, win.bugcheck
Memory that must always be present wasn't. Bad memory, a faulty driver or a damaged system file are the usual reasons. Test the memory first.

## Stop code 0x00000051 REGISTRY_ERROR
codes: 0x51
seen: REGISTRY_ERROR
cause: win.registry.damaged, hw.disk.failing
Windows couldn't read part of its registry. The registry file or the disk under it is damaged.

## Stop code 0x00000058 FTDISK_INTERNAL_ERROR
codes: 0x58
seen: FTDISK_INTERNAL_ERROR
cause: fs.unrecognized
Windows started from the outdated half of a software mirror. Start from the other disk and let the mirror sync again.

## Stop code 0x0000005C HAL_INITIALIZATION_FAILED
codes: 0x5C
seen: HAL_INITIALIZATION_FAILED
cause: win.bugcheck
Windows couldn't set up the mainboard. Update the firmware and return its settings to default.

## Stop code 0x0000005D UNSUPPORTED_PROCESSOR
codes: 0x5D
seen: UNSUPPORTED_PROCESSOR
cause:
This Windows needs processor features this PC lacks, or that are turned off in the firmware (for example NX or XD). It isn't damaged. Turn the feature on or use a Windows version that fits.

## Stop code 0x00000067 CONFIG_INITIALIZATION_FAILED
codes: 0x67
seen: CONFIG_INITIALIZATION_FAILED
cause: win.registry.damaged, hw.ram.errors
The registry couldn't be set up at startup. Suspect a damaged SYSTEM registry file or bad memory.

## Stop code 0x0000006B PROCESS1_INITIALIZATION_FAILED
codes: 0x6B
seen: PROCESS1_INITIALIZATION_FAILED
cause: win.system_files.missing, win.update.pending
An early system file couldn't be used. Often a half-finished update or a damaged file in System32.

## Stop code 0x00000074 BAD_SYSTEM_CONFIG_INFO
codes: 0x74
seen: BAD_SYSTEM_CONFIG_INFO
cause: win.registry.damaged, win.bcd.damaged
The SYSTEM registry file or the boot settings hold values Windows can't use. Typical after a crash while the registry was being written, or a wrong memory limit in the boot settings.

## Stop code 0x00000077 KERNEL_STACK_INPAGE_ERROR
codes: 0x77
seen: KERNEL_STACK_INPAGE_ERROR
cause: hw.disk.failing, hw.disk.cable, hw.ram.errors
Windows couldn't read its own memory back from the paging file. That points to the disk, its cable or, less often, the memory. Back up first.

## Stop code 0x0000007A KERNEL_DATA_INPAGE_ERROR
codes: 0x7A
seen: KERNEL_DATA_INPAGE_ERROR
cause: hw.disk.failing, hw.disk.cable
Data needed from the disk couldn't be read. Suspect the disk or its cable, and back up before any repair.

## Stop code 0x0000007B INACCESSIBLE_BOOT_DEVICE
codes: 0x7B
seen: INACCESSIBLE_BOOT_DEVICE | inaccessible boot device
cause: win.driver.boot_disabled, fs.unrecognized, win.update.pending
Windows started but can't reach its own drive. The classic reason is a changed storage mode in the firmware (AHCI, RAID, RST or VMD), also after a firmware update or an emptied CMOS battery. Set the mode back or turn the matching driver on. After an update, a pending update can be the reason.

## Stop code 0x0000007C BUGCODE_NDIS_DRIVER
codes: 0x7C
seen: BUGCODE_NDIS_DRIVER
cause: win.bugcheck
A network driver failed. Update it, or remove VPN and firewall software for a test.

## Stop code 0x0000007E SYSTEM_THREAD_EXCEPTION_NOT_HANDLED
codes: 0x7E, 0x1000007E
seen: SYSTEM_THREAD_EXCEPTION_NOT_HANDLED
cause: win.bugcheck
A driver failed, very often while Windows starts. The screen may name it. Start in safe mode and remove or replace that driver.

## Stop code 0x0000007F UNEXPECTED_KERNEL_MODE_TRAP
codes: 0x7F
seen: UNEXPECTED_KERNEL_MODE_TRAP
cause: hw.ram.errors, hw.cpu.machine_check, win.bugcheck
The processor reported an error the kernel can't handle. Bad memory, overclocking or overheating come first, faulty drivers second.

## Stop code 0x0000009C MACHINE_CHECK_EXCEPTION
codes: 0x9C
seen: MACHINE_CHECK_EXCEPTION
cause: hw.cpu.machine_check, hw.thermal, hw.ram.errors
The processor reported a hardware fault. Check cooling, undo overclocking, then test memory.

## Stop code 0x0000009F DRIVER_POWER_STATE_FAILURE
codes: 0x9F
seen: DRIVER_POWER_STATE_FAILURE
cause: win.bugcheck
A device didn't follow a change between sleep and wake. Update network, USB and graphics drivers.

## Stop code 0x000000A5 ACPI_BIOS_ERROR
codes: 0xA5
seen: ACPI_BIOS_ERROR
cause:
The firmware doesn't describe the PC in a way this Windows accepts. Update the firmware or load its default settings.

## Stop code 0x000000BE ATTEMPTED_WRITE_TO_READONLY_MEMORY
codes: 0xBE
seen: ATTEMPTED_WRITE_TO_READONLY_MEMORY
cause: win.bugcheck
A driver wrote to memory it must not change. The screen usually names the driver; update or remove it.

## Stop code 0x000000C2 BAD_POOL_CALLER
codes: 0xC2
seen: BAD_POOL_CALLER
cause: win.bugcheck
A driver asked for or returned memory wrongly. Remove the newest driver or security program.

## Stop code 0x000000C4 DRIVER_VERIFIER_DETECTED_VIOLATION
codes: 0xC4
seen: DRIVER_VERIFIER_DETECTED_VIOLATION
cause: win.bugcheck
Somebody turned on Driver Verifier, a test tool that crashes Windows on purpose when a driver misbehaves. Turn it off in safe mode with "verifier /reset".

## Stop code 0x000000C5 DRIVER_CORRUPTED_EXPOOL
codes: 0xC5
seen: DRIVER_CORRUPTED_EXPOOL
cause: win.bugcheck
A driver damaged kernel memory. Look at what was installed last.

## Stop code 0x000000CA PNP_DETECTED_FATAL_ERROR
codes: 0xCA
seen: PNP_DETECTED_FATAL_ERROR
cause: win.bugcheck
A device driver reported impossible device information. Unplug extra devices and start again.

## Stop code 0x000000D1 DRIVER_IRQL_NOT_LESS_OR_EQUAL
codes: 0xD1
seen: DRIVER_IRQL_NOT_LESS_OR_EQUAL
cause: win.bugcheck
A driver used memory at the wrong moment. Network drivers are the usual suspects. The screen often names the file.

## Stop code 0x000000DA SYSTEM_PTE_MISUSE
codes: 0xDA
seen: SYSTEM_PTE_MISUSE
cause: win.bugcheck
A driver misused memory management. Update or remove recent drivers.

## Stop code 0x000000EA THREAD_STUCK_IN_DEVICE_DRIVER
codes: 0xEA
seen: THREAD_STUCK_IN_DEVICE_DRIVER
cause: win.bugcheck, hw.thermal
The graphics driver hangs. Update it and check that the graphics card isn't too hot.

## Stop code 0x000000ED UNMOUNTABLE_BOOT_VOLUME
codes: 0xED
seen: UNMOUNTABLE_BOOT_VOLUME
cause: fs.superblock_damaged, fs.corrupt, hw.disk.failing
Windows found its drive but can't open the file system on it. Check the disk's health, then repair the file system.

## Stop code 0x000000EF CRITICAL_PROCESS_DIED
codes: 0xEF
seen: CRITICAL_PROCESS_DIED
cause: win.system_files.missing, hw.disk.failing, win.update.pending
A process Windows can't live without ended. Damaged system files, an unfinished update or a failing disk are likely.

## Stop code 0x000000F4 CRITICAL_OBJECT_TERMINATION
codes: 0xF4
seen: CRITICAL_OBJECT_TERMINATION
cause: hw.disk.failing, hw.disk.cable, win.system_files.missing
A vital process stopped, very often because the disk went away for a moment. Check the cable, the connector and the disk's health.

## Stop code 0x000000FC ATTEMPTED_EXECUTE_OF_NOEXECUTE_MEMORY
codes: 0xFC
seen: ATTEMPTED_EXECUTE_OF_NOEXECUTE_MEMORY
cause: win.bugcheck, hw.ram.errors
Something tried to run data as a program. Usually a faulty driver, sometimes bad memory.

## Stop code 0x000000FE BUGCODE_USB_DRIVER
codes: 0xFE
seen: BUGCODE_USB_DRIVER
cause: win.bugcheck
A USB driver or device failed. Unplug everything except keyboard and mouse.

## Stop code 0x00000101 CLOCK_WATCHDOG_TIMEOUT
codes: 0x101
seen: CLOCK_WATCHDOG_TIMEOUT
cause: hw.cpu.machine_check, hw.thermal
One processor core stopped answering. Undo overclocking, update the firmware and check cooling.

## Stop code 0x00000109 CRITICAL_STRUCTURE_CORRUPTION
codes: 0x109
seen: CRITICAL_STRUCTURE_CORRUPTION
cause: hw.ram.errors, win.bugcheck
Windows found its own code or data changed in memory. Bad memory or a driver that patches the kernel.

## Stop code 0x0000010E VIDEO_MEMORY_MANAGEMENT_INTERNAL
codes: 0x10E
seen: VIDEO_MEMORY_MANAGEMENT_INTERNAL
cause: win.bugcheck
The graphics driver mishandled its memory. Start in safe mode and install the driver again.

## Stop code 0x00000113 VIDEO_DXGKRNL_FATAL_ERROR
codes: 0x113
seen: VIDEO_DXGKRNL_FATAL_ERROR
cause: win.bugcheck
The graphics system failed. Start in safe mode and install the graphics driver again.

## Stop code 0x00000116 VIDEO_TDR_FAILURE
codes: 0x116
seen: VIDEO_TDR_FAILURE | VIDEO_TDR_ERROR
cause: win.bugcheck, hw.thermal
The graphics card stopped answering and couldn't be reset. Driver, heat, power supply or the card itself.

## Stop code 0x00000119 VIDEO_SCHEDULER_INTERNAL_ERROR
codes: 0x119
seen: VIDEO_SCHEDULER_INTERNAL_ERROR
cause: win.bugcheck
The graphics scheduler failed. Reinstall the driver and undo graphics overclocking.

## Stop code 0x00000124 WHEA_UNCORRECTABLE_ERROR
codes: 0x124
seen: WHEA_UNCORRECTABLE_ERROR
cause: hw.cpu.machine_check, hw.thermal, hw.ram.errors
The hardware reported an error that can't be corrected. Load default firmware settings, check cooling, test the memory, then suspect processor, mainboard or an NVMe drive.

## Stop code 0x00000133 DPC_WATCHDOG_VIOLATION
codes: 0x133
seen: DPC_WATCHDOG_VIOLATION
cause: win.bugcheck, hw.disk.failing
A driver took too long. Storage drivers and old SSD firmware are common reasons.

## Stop code 0x00000139 KERNEL_SECURITY_CHECK_FAILURE
codes: 0x139
seen: KERNEL_SECURITY_CHECK_FAILURE
cause: win.bugcheck, hw.ram.errors
The kernel noticed that one of its structures was damaged. Incompatible drivers first, bad memory second.

## Stop code 0x0000013A KERNEL_MODE_HEAP_CORRUPTION
codes: 0x13A
seen: KERNEL_MODE_HEAP_CORRUPTION
cause: win.bugcheck
A driver damaged kernel memory. Graphics drivers and tools that control fans or lights are frequent causes.

## Stop code 0x00000144 BUGCODE_USB3_DRIVER
codes: 0x144
seen: BUGCODE_USB3_DRIVER
cause: win.bugcheck
A USB 3 controller or device failed. Unplug devices and try other ports.

## Stop code 0x00000154 UNEXPECTED_STORE_EXCEPTION
codes: 0x154
seen: UNEXPECTED_STORE_EXCEPTION
cause: hw.disk.failing, hw.disk.cable
Windows' memory store hit an error it couldn't explain. In practice this is often a failing or badly connected disk.

## Stop code 0x0000015F CONNECTED_STANDBY_WATCHDOG_TIMEOUT_LIVEDUMP
codes: 0x15F
seen: CONNECTED_STANDBY_WATCHDOG_TIMEOUT_LIVEDUMP
cause: win.bugcheck
A record about a device that kept a laptop from sleeping. It isn't a reason for a PC that won't start.

## Stop code 0x0000017E MICROCODE_REVISION_MISMATCH
codes: 0x17E
seen: MICROCODE_REVISION_MISMATCH
cause:
Processor cores run different microcode. A firmware update normally fixes it.

## Stop code 0x000001CA SYNTHETIC_WATCHDOG_TIMEOUT
codes: 0x1CA
seen: SYNTHETIC_WATCHDOG_TIMEOUT
cause: hw.cpu.machine_check, win.bugcheck
The whole system stood still for too long. On a real PC think of overclocking, firmware or a stuck driver.

## Stop code 0x000001D3 WIN32K_CRITICAL_FAILURE
codes: 0x1D3, 0x164
seen: WIN32K_CRITICAL_FAILURE
cause: win.bugcheck
The part of Windows that draws windows failed. Graphics drivers are the first suspect.

## Stop code 0xC0000218 registry file failure
codes: 0xC0000218
seen: STATUS_CANNOT_LOAD_REGISTRY_FILE | The registry cannot load the hive
cause: win.registry.damaged, hw.disk.failing
Windows can't load a registry file. The file is damaged or missing, for example after a power cut. It can be restored from a backup copy if there is one.

## Stop code 0xC000021A STATUS_SYSTEM_PROCESS_TERMINATED
codes: 0xC000021A
seen: STATUS_SYSTEM_PROCESS_TERMINATED | WINLOGON_FATAL_ERROR
cause: win.system_files.missing, win.update.pending
The logon part of Windows ended unexpectedly. Mostly mismatched system files after an update or restore that didn't finish.

## Stop code 0xC0000221 STATUS_IMAGE_CHECKSUM_MISMATCH
codes: 0xC0000221
seen: STATUS_IMAGE_CHECKSUM_MISMATCH
cause: win.system_files.missing, hw.disk.failing, hw.ram.errors
A driver or system file is damaged. The screen names it. Check disk and memory too, because files seldom change by themselves.

## Blue screen with a restart so quick that it can't be read
seen: restarts before I can read the blue screen
cause: win.bugcheck, win.driver.boot_disabled
Windows restarts by itself after a crash. Press F8 or use the startup options to turn off "automatic restart on system failure", or let SystemRevive read the saved crash record.

## Sad face screen: Your device ran into a problem
seen: Your device ran into a problem and needs to restart | Your PC ran into a problem and needs to restart
cause: win.bugcheck
This is the general Windows crash screen. The useful part is the stop code near the bottom, for example INACCESSIBLE_BOOT_DEVICE.
