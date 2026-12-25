"""Every fault SystemRevive can name, in plain language.

`severity`:  critical = stops the PC from starting (or data is at risk)
             warning  = a real problem, but probably not why it won't start
             info     = worth knowing
`repair`:    playbook that will fix it (Phase 2/4); "" = needs a person
`symptoms`:  text people see on screen, used by `revive explain`
All text is original to this project.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Tuple


@dataclass(frozen=True)
class Cause:
    id: str
    severity: str
    title: str
    why: str
    advice: str
    repair: str = ""
    symptoms: Tuple[str, ...] = ()
    for_ai: bool = True              # in the list the AI picks from; it was trained on exactly these


CAUSES: Dict[str, Cause] = {}


def _c(id: str, severity: str, title: str, why: str, advice: str, repair: str = "", *symptoms: str) -> None:
    CAUSES[id] = Cause(id, severity, title, why, advice, repair, symptoms)


def _found(id: str, severity: str, title: str, why: str, advice: str, repair: str = "") -> None:
    """A cause only the checks can name, not the AI."""
    CAUSES[id] = Cause(id, severity, title, why, advice, repair, for_ai=False)


# --- hardware -------------------------------------------------------------------
_c("hw.disk.failing", "critical", "The disk is failing",
   "The disk's own health data reports damaged areas or a failure warning. Errors in files or the "
   "operating system are then usually a result, not the cause.",
   "Copy important data off this disk before trying any repair, then replace it.", "disk.clone_first",
   "S.M.A.R.T. status bad, backup and replace", "SMART failure predicted on hard disk")
_c("hw.disk.read_errors", "critical", "The disk can't read some of its data",
   "The system got read errors from this disk while it was being examined.",
   "Treat the disk as failing: copy data off first. If it's a SATA disk, also try another cable.",
   "disk.clone_first", "I/O error", "Buffer I/O error on dev", "A disk read error occurred")
_c("hw.disk.cable", "warning", "Data gets corrupted between the disk and the PC",
   "The disk counted transfer errors (CRC). That nearly always means a bad SATA cable or connector.",
   "Replace the SATA cable or use another port.")
_c("hw.disk.worn", "warning", "The SSD is worn out",
   "The drive has used up its rated write life. It may still work, but could fail or turn read-only.",
   "Back up and plan a replacement.")
_c("hw.disk.none", "critical", "No internal disk was found",
   "SystemRevive sees no disk except its own. The disk may be dead or loose, or hidden by a RAID setting.",
   "Check that the BIOS/UEFI setup lists the disk. If it does, look for a storage mode setting (RAID, RST or VMD). "
   "If it doesn't, reseat or replace the disk.", "",
   "No bootable device", "Boot device not found", "Operating System not found", "No boot device available")
_c("hw.ram.errors", "critical", "The memory (RAM) has errors",
   "The memory controller recorded errors. Bad memory causes random crashes and can damage files.",
   "Test one memory module at a time and replace the bad one.", "",
   "MEMORY_MANAGEMENT", "0x0000001A", "PAGE_FAULT_IN_NONPAGED_AREA", "0x00000050")
_c("hw.cpu.machine_check", "warning", "The processor reported a hardware error",
   "The processor's error reporting logged a fault. Causes include overheating, unstable overclocking, "
   "bad memory or a failing part.",
   "Set the BIOS/UEFI to default settings, check cooling, then test the memory.", "",
   "WHEA_UNCORRECTABLE_ERROR", "0x00000124", "Machine check exception", "mce: [Hardware Error]")
_c("hw.thermal", "warning", "The PC is running too hot",
   "A temperature sensor is at or above its critical limit. PCs shut down or freeze when that happens.",
   "Clean the fans and vents, and check that the cooler is seated.")
_c("hw.clock_reset", "warning", "The PC's clock was reset",
   "The hardware clock shows a date before SystemRevive was built. Usually the small battery on the "
   "mainboard is empty; BIOS/UEFI settings may have been lost too.",
   "Replace the CMOS battery (usually a CR2032). Then check the boot order, Secure Boot and storage mode settings.",
   "", "CMOS checksum error", "CMOS battery low", "Date and time not set")
_c("hw.battery_worn", "info", "The laptop battery is worn",
   "The battery holds less than half of its original charge.", "Replace it if run time matters.")
_c("hw.windows_disk_errors", "warning", "Windows logged disk errors before it stopped",
   "The Windows event log contains disk errors.",
   "Back up first. Check the disk's health data and its cable.")
_c("hw.windows_hw_errors", "warning", "Windows logged hardware errors before it stopped",
   "The Windows event log contains hardware error reports (WHEA).",
   "Check cooling and memory, and undo any overclocking.")

# --- partition table and boot sector ----------------------------------------------
_c("disk.gpt.primary_damaged", "critical", "The partition table is damaged, but its backup is good",
   "The main copy of the partition table (GPT) can't be used. The copy at the end of the disk is intact.",
   "The table can be restored from the backup. Don't create new partitions on this disk.",
   "disk.gpt.restore_primary", "Invalid partition table", "No bootable device")
_c("disk.gpt.backup_damaged", "warning", "The backup partition table is damaged",
   "The PC can start without it, but there's no safety copy.", "It can be rebuilt from the main copy.",
   "disk.gpt.restore_backup")
_c("disk.gpt.destroyed", "critical", "The partition table is destroyed",
   "Both copies of the partition table are unusable, so no system on this disk can be found.",
   "The partitions can often be found again by searching the disk. Don't format it.", "disk.table.search")
_c("disk.table.missing", "critical", "The disk has no partition table",
   "The disk isn't empty, but nothing describes where its partitions are.",
   "The partitions can often be found again by searching the disk. If this is a new disk, ignore this.",
   "disk.table.search", "Operating System not found", "Missing operating system")
_c("disk.partition.lost", "critical", "A partition is missing from the partition list",
   "The disk has a file system in a place that no partition covers. The partition's entry was probably deleted; "
   "its data is still there.",
   "The entry can be added back. Don't create a new partition in that place.", "disk.table.restore_entry",
   "error: no such partition", "No bootable device")
_c("disk.mbr.signature_missing", "critical", "The boot sector lacks its end marker",
   "The partition list is there, but the two marker bytes that make the sector valid are gone, so the PC ignores it.",
   "The marker can be written back.", "disk.mbr.fix_signature", "No bootable device")
_c("disk.mbr.boot_code_missing", "critical", "The boot sector has no boot code",
   "This disk starts the old (BIOS) way, but the small program in its first sector is gone.",
   "The boot code can be written back.", "disk.mbr.write_code", "No bootable device", "blinking cursor on black screen")
_c("disk.mbr.no_active", "critical", "No partition is marked as the one to start from",
   "Windows on an MBR disk needs exactly one active partition.", "The mark can be set again.",
   "disk.mbr.set_active", "Missing operating system", "Invalid partition table")
_c("disk.grub_core_missing", "critical", "The second part of the GRUB boot loader is missing",
   "The boot sector starts GRUB, but the space where the rest of GRUB belongs is empty.",
   "Reinstall GRUB on this disk.", "linux.grub.install", "GRUB _", "GRUB loading, error")

# --- UEFI ------------------------------------------------------------------------
_c("uefi.esp.missing", "critical", "The EFI system partition is missing",
   "The PC starts through a small EFI partition, and none was found.",
   "A new one can be created and filled again.", "uefi.esp.create", "No bootable device")
_c("uefi.esp.damaged", "critical", "The EFI system partition is damaged",
   "The small partition the PC starts from can't be read.",
   "It can be repaired, or formatted and filled again.", "uefi.esp.repair", "No bootable device")
_c("uefi.no_boot_entry", "critical", "The PC's firmware doesn't know what to start",
   "The system's boot loader is present, but the firmware has no entry for it and there is no fallback loader.",
   "The boot entry can be created again.", "uefi.entry.create", "No bootable device", "drops into UEFI setup")
_c("uefi.stale_entry", "warning", "A firmware boot entry points to a file that's gone",
   "The firmware will try this entry and fail.", "The entry can be corrected or removed.", "uefi.entry.fix")
_c("fw.mode_mismatch", "warning", "The PC may be set to the wrong boot mode",
   "SystemRevive was started in a different mode (BIOS or UEFI) than the installed system uses.",
   "In the BIOS/UEFI setup, switch the boot mode (CSM/Legacy or UEFI) to match the installed system.", "",
   "No bootable device")

# --- file systems ------------------------------------------------------------------
_c("fs.superblock_damaged", "critical", "A file system's main header is damaged",
   "The main header is unusable, but a backup copy was found, so the data is probably still there.",
   "The header can be restored from the backup. Don't format the partition.", "fs.restore_superblock",
   "can't find ext4 filesystem", "wrong fs type, bad option, bad superblock", "UNMOUNTABLE_BOOT_VOLUME", "0x000000ED")
_c("fs.unrecognized", "critical", "A partition can't be recognised",
   "The partition should hold a file system, but no known one was found, and no backup header either.",
   "Don't format it. Copy the disk before attempting recovery.", "",
   "VFS: Unable to mount root fs", "INACCESSIBLE_BOOT_DEVICE")
_c("fs.corrupt", "critical", "A file system has errors",
   "A read-only check found damaged structures.", "Back up what you can, then repair the file system.", "fs.check",
   "UNEXPECTED INCONSISTENCY; RUN fsck MANUALLY", "emergency mode", "NTFS_FILE_SYSTEM", "0x00000024",
   "structure needs cleaning")
_c("fs.mount_failed", "critical", "A file system can't be opened",
   "It was recognised but couldn't be opened, even for reading.",
   "Back up the partition as an image, then check it.", "fs.check")
_c("fs.dirty", "info", "A file system wasn't closed properly",
   "The PC lost power or crashed. This normally heals by itself at the next start.",
   "Nothing to do unless the PC still doesn't start.", "fs.check")
_c("fs.ntfs_dirty", "warning", "Windows marked this drive for checking",
   "Windows will run a disk check at the next start. If that check hangs or repeats, the drive may be damaged.",
   "Let the check finish once. If it returns each time, check the disk's health.", "fs.ntfs.check",
   "Scanning and repairing drive", "Checking file system on C:")
_c("fs.full", "warning", "A drive is full",
   "Systems can fail to start or to finish updates when there's no space left.",
   "Free some space.", "fs.free_space", "No space left on device")
_c("fs.locked", "info", "A volume is encrypted and wasn't examined",
   "Its contents can't be read without the key, so faults inside it can't be seen.",
   "Press K on the results screen to unlock it with the BitLocker recovery key or the LUKS passphrase.")

# --- Linux --------------------------------------------------------------------------
_c("linux.fstab.missing_device", "critical", "Linux waits for a drive that isn't there",
   "The list of drives to mount at startup (/etc/fstab) names one that doesn't exist on this PC. "
   "Linux then stops in emergency mode.",
   "Correct or remove that line. If the drive was unplugged, plug it back in.", "linux.fstab.fix",
   "You are in emergency mode", "A start job is running for /dev/disk/by-uuid",
   "Give root password for maintenance", "Timed out waiting for device", "Dependency failed for Local File Systems")
_c("linux.fstab.missing_swap", "warning", "Linux waits for swap space that isn't there",
   "/etc/fstab names a swap partition that doesn't exist. Startup is delayed by about 90 seconds.",
   "Correct or remove that line.", "linux.fstab.fix", "A start job is running for /dev/disk/by-uuid")
_c("linux.fstab.missing", "critical", "The list of drives to mount is missing",
   "/etc/fstab is missing or empty.", "It can be recreated from the partitions found.", "linux.fstab.rebuild")
_c("linux.fstab.invalid", "critical", "The list of drives to mount has a faulty line",
   "Linux can't use a line in /etc/fstab, so a drive isn't mounted and startup stops in emergency mode.",
   "Correct that line.", "linux.fstab.fix", "You are in emergency mode", "unknown filesystem type",
   "Failed to mount", "Give root password for maintenance")
_c("linux.kernel.damaged", "critical", "The Linux kernel file is damaged",
   "The file exists but isn't a usable kernel, often because the disk was full during an update.",
   "Reinstall the kernel package.", "linux.kernel.reinstall", "error: invalid magic number",
   "error: premature end of file /boot/vmlinuz", "bad shim signature")
_c("linux.kernel.missing", "critical", "The Linux kernel is missing",
   "The boot menu refers to a kernel file that doesn't exist.", "Reinstall the kernel package.",
   "linux.kernel.reinstall", "error: file '/boot/vmlinuz' not found", "error: you need to load the kernel first",
   "vmlinuz not found")
_c("linux.initramfs.missing", "critical", "The Linux startup image (initramfs) is missing",
   "The kernel is there, but the small startup image it needs isn't.", "It can be built again.",
   "linux.initramfs.rebuild", "VFS: Unable to mount root fs on unknown-block", "initrd.img not found",
   "Kernel panic - not syncing: VFS", "Failed to execute /init")
_c("linux.initramfs.damaged", "critical", "The Linux startup image (initramfs) is damaged",
   "The file exists but is empty or cut short, often because the disk was full during an update.",
   "It can be built again.", "linux.initramfs.rebuild", "Kernel panic - not syncing: VFS",
   "Initramfs unpacking failed", "VFS: Unable to mount root fs on unknown-block")
_c("linux.modules.missing", "critical", "The kernel's drivers are missing",
   "The folder with drivers for the kernel that starts doesn't exist.", "Reinstall the kernel package.",
   "linux.kernel.reinstall", "Failed to load kernel modules")
_c("linux.grub.config_missing", "critical", "The boot menu configuration is missing",
   "GRUB is installed but its configuration file is gone, so it stops at a prompt.",
   "The configuration can be generated again.", "linux.grub.config", "grub>", "GNU GRUB minimal BASH-like line editing")
_c("linux.grub.files_missing", "critical", "GRUB's own files are missing",
   "The boot loader starts but can't find its modules.", "Reinstall GRUB.", "linux.grub.install",
   "grub rescue>", "error: unknown filesystem", "error: file '/boot/grub/i386-pc/normal.mod' not found",
   "normal.mod not found")
_c("linux.boot.wrong_root", "critical", "The boot menu points to a drive that doesn't exist",
   "The boot configuration looks for the system on a drive ID that isn't on this PC, for example after "
   "cloning or restoring a disk.",
   "The configuration can be generated again with the right ID.", "linux.grub.config",
   "ALERT! UUID does not exist. Dropping to a shell!", "error: no such device", "(initramfs)",
   "Gave up waiting for root file system device", "dracut-initqueue timeout")
_c("linux.bootloader.missing", "critical", "The Linux boot loader is missing",
   "The EFI partition has no boot loader for this Linux system.", "Reinstall the boot loader.",
   "linux.grub.install", "No bootable device")
_c("linux.packages.unfinished", "warning", "A software update was interrupted",
   "Some packages are only half installed.", "Finish the installation.", "linux.packages.finish",
   "dpkg was interrupted, you must manually run 'dpkg --configure -a'")
_c("linux.init.missing", "critical", "Core system files are missing",
   "The first program Linux starts (init) doesn't exist, so the system can't start.",
   "Reinstall the base system packages.", "linux.base.reinstall", "No working init found",
   "Kernel panic - not syncing: No working init", "Attempted to kill init", "No init found. Try passing init= bootarg")
_c("linux.last_boot_failed", "info", "The last start of Linux had failures",
   "The system journal lists services or drives that failed.", "See the listed messages.")

# --- Windows ---------------------------------------------------------------------------
_c("win.bcd.missing", "critical", "The Windows boot configuration is missing",
   "The file that tells Windows how to start (BCD) is gone.", "It can be rebuilt.", "win.boot.rebuild_bcd",
   "0xc000000f", "0xc0000098", "0xc0000034", "The Boot Configuration Data for your PC is missing",
   "The Boot Configuration Data file is missing some required information")
_c("win.bcd.damaged", "critical", "The Windows boot configuration is damaged",
   "The file that tells Windows how to start (BCD) can't be read or has no entry for Windows.", "It can be rebuilt.",
   "win.boot.rebuild_bcd", "0xc0000098", "0xc000014c", "0xc0000185")
_c("win.bcd.wrong_device", "critical", "Windows is looked for on a partition that doesn't exist",
   "The boot configuration names a partition that isn't on this PC, for example after cloning a disk.",
   "It can be rebuilt.", "win.boot.rebuild_bcd", "0xc000000e", "0xc0000225",
   "A required device isn't connected or can't be accessed")
_c("win.bootmgr.missing", "critical", "The Windows boot manager is missing",
   "The first Windows program the PC starts is gone.", "It can be copied back from the Windows folder.",
   "win.boot.rebuild_bcd", "BOOTMGR is missing", "bootmgfw.efi not found")
_c("win.loader.missing", "critical", "The Windows loader is missing",
   "The boot configuration is there, but the program it starts (winload) isn't.",
   "Windows system files need repair.", "win.sfc", "winload.efi is missing or corrupt", "0xc000000e",
   "0xc0000359", "0xc0000428")
_c("win.system_files.missing", "critical", "Core Windows files are missing",
   "Files Windows can't start without don't exist.", "Windows system files need repair.", "win.sfc",
   "ntoskrnl.exe is missing or corrupt", "0xc0000221", "hal.dll is missing or corrupt")
_c("win.driver.boot_disabled", "critical", "The driver Windows needs to reach its disk is turned off",
   "Windows can't open its own drive. This often follows a change of the storage mode (AHCI, RAID, VMD) in the "
   "BIOS/UEFI, or a clean-up tool.",
   "Undo a recent storage mode change, or turn the driver back on.", "win.driver.enable",
   "INACCESSIBLE_BOOT_DEVICE", "0x0000007B", "0x7B")
_c("win.registry.damaged", "critical", "The Windows registry is damaged",
   "A core settings file is missing, empty or unreadable.", "It can be restored from a backup copy.",
   "win.registry.restore", "0xc0000218", "REGISTRY_ERROR", "STOP: c0000218", "0x00000051", "0xc000014c", "0xc0000001")
_c("win.update.pending", "warning", "A Windows update is unfinished",
   "Windows has file changes waiting for the next start. If Windows keeps restarting, this update is the likely cause.",
   "If Windows is stuck in a restart loop, undo the pending update.", "win.update.revert",
   "Undoing changes made to your computer", "Getting Windows ready", "Working on updates",
   "We couldn't complete the updates")
_c("win.bugcheck", "warning", "Windows crashed recently (blue screen)",
   "Windows saved a crash record.", "See the stop code below for what it points to.", "",
   "Your device ran into a problem and needs to restart")
_c("win.hibernated", "info", "Windows is hibernated or used Fast Startup",
   "Windows saved its state to disk. Changing files on this drive now could damage them.",
   "Choose Restart (not Shut down) in Windows before repairs, or agree to lose the saved session.")
_c("win.startup_repair_failed", "info", "Windows Startup Repair already tried",
   "Windows ran its own repair and recorded what it found.", "See the recorded result.", "",
   "Startup Repair couldn't repair your PC", "Preparing Automatic Repair", "Automatic Repair couldn't repair your PC")

# --- Windows: damage and settings beyond starting up -------------------------------------
SFC = ("In the Windows recovery menu, open the command prompt and run: sfc /scannow /offbootdir=C:\\ /offwindir=C:\\Windows "
       "(use the letter Windows' drive has there). If that can't repair it, reinstall Windows with \"Keep my files\".")
_found("win.system_files.damaged", "warning", "Windows program files are damaged",
       "Files that belong to Windows no longer match the checksum or signature they were shipped with, or aren't programs any more. "
       "That comes from a failing disk, bad memory, a crash while writing, or malware.",
       "Check the disk's health first. " + SFC, "win.sfc")
_found("win.driver.file_missing", "warning", "A driver Windows loads at startup is gone",
       "The registry tells Windows to load this driver, but its file doesn't exist. If the driver is marked as essential, Windows "
       "won't start without it.",
       "If a program was just removed (often security or backup software), the driver was probably left behind by it. Go back to a "
       "restore point from before that.", "win.sfc")
_found("win.driver.filter_broken", "critical", "A device driver chain in Windows is broken",
       "Windows is told to load an extra driver for a whole kind of device, and that driver doesn't exist. Then no device of that "
       "kind works. For disks, Windows can't start at all.",
       "This is usually left over from security, backup or CD software. Go back to a restore point from before it was removed.")
_found("win.signin.settings", "warning", "The programs Windows starts at sign-in were changed",
       "After you sign in, Windows starts two programs named in the registry. If they're wrong, you get an empty desktop or are "
       "signed out again at once. Malware also uses these settings.",
       "If this isn't a kiosk PC, go back to an earlier restore point, and check the PC for malware.")
_found("win.session.settings", "critical", "Settings Windows needs to start its core are damaged",
       "The registry no longer names the program that provides Windows' core services, so startup ends in a blue screen.",
       "Go back to an earlier restore point in the Windows recovery menu.")
_found("win.service.disabled", "warning", "A service Windows can't do without is turned off",
       "A core service is set to never start. Windows may hang while starting, refuse to sign in, or lose its network.",
       "This often comes from \"tuning\" tools. Go back to a restore point from before that.")
_found("win.registry.partly_damaged", "warning", "A Windows registry file is partly damaged",
       "The file can be opened, but parts of it break its own rules, or it's a file about accounts and users that can't be opened.",
       "Check the disk's health, then go back to an earlier restore point in the Windows recovery menu.")
_found("win.registry.recovered", "warning", "Windows had to repair its registry",
       "Windows found a damaged registry file and recovered it. Recent settings may be lost. If it happens again, look for the reason.",
       "Check the disk's health and its cable, and test the memory.")
_found("win.exe_association", "warning", "Windows no longer knows how to open programs",
       "The setting that says how .exe files are started was changed, so programs don't open or open something else. Malware does this.",
       "Check the PC for malware, then go back to an earlier restore point.")
_found("win.safe_mode_stuck", "warning", "Windows is set to always start in Safe Mode",
       "The boot configuration has the Safe Mode option turned on permanently.",
       "In Windows, run msconfig, open the Boot tab and clear \"Safe boot\".")
_found("win.setup_unfinished", "warning", "Windows setup never finished",
       "The registry says that an installation or upgrade is still running. If Windows restarts over and over with a setup message, "
       "this is why.",
       "Let setup continue once. If it always stops at the same place, install Windows again; choose \"Keep my files\" if it's offered.")
_found("win.profile.damaged", "warning", "A user's Windows profile is damaged",
       "Windows can't load this user's settings. The user gets a temporary, empty desktop or can't sign in. The files are still there.",
       "Copy the user's files first. Then create a new account and move them over.")
_found("win.update.failed", "warning", "Windows updates keep failing",
       "Windows tried to install an update and gave up. This can be the reason for restart loops and long waits at startup.",
       "Look up the error code with T, and make sure there's enough free space.")
_found("win.component_store.damaged", "warning", "Windows' own repair files are damaged",
       "Windows keeps a store of its files to repair itself and install updates. Its log says that this store is damaged.",
       "In Windows, run: DISM /Online /Cleanup-Image /RestoreHealth. SystemRevive can take the files from a Windows ISO on this stick, or from a "
       "Windows installation stick.", "win.store.restore")
_found("win.driver.crashing", "warning", "A driver is crashing Windows",
       "The crash records point to one driver, a piece of software for a device or a program.",
       "Update that driver from the device maker's website, or go back to the previous version in Device Manager. If Windows doesn't "
       "start, try Safe Mode.")
_found("win.unexpected_shutdowns", "warning", "The PC went off without shutting down, several times",
       "Windows noticed after restarting that it hadn't been shut down. Without a crash record, that points to lost power, "
       "overheating or a freeze.",
       "Check the power cable and power supply, clean the fans, and test the memory.")
_found("win.app_crashing", "warning", "A part of Windows' desktop keeps crashing",
       "A program that Windows needs for signing in or for its desktop ends with an error again and again.",
       "Remove what was installed just before it started, and update the graphics driver.")
_found("win.last_errors", "info", "What Windows logged before it stopped",
       "These are the errors from the last time Windows ran. Many PCs log some that don't matter.",
       "Look for messages that fit what you see.")
_found("mal.seen_by_windows", "warning", "Windows found malware on this PC",
       "Microsoft Defender recorded malware and didn't record that all of it was removed.",
       "Run a full scan with an up-to-date scanner. Don't sign in to bank or mail accounts on this PC until it's clean.")
_found("mal.found", "warning", "The malware scanner recognised files on this PC",
       "ClamAV knows these files as malware. It can be wrong, above all with tools for administrators and old installers.",
       "Nothing was deleted. Copy your documents (no programs) to a safe place, then clean the PC with an up-to-date scanner or "
       "reinstall it. Change your passwords from another PC.")
_found("mal.autostart", "warning", "A program starts with Windows from an unusual place",
       "Normal programs start from Program Files. This one starts from a temporary or shared folder, or hides its command. "
       "Malware does that; a few harmless programs do too.",
       "If you don't know this program, check the PC with a malware scanner.")
_found("mal.blocked_sites", "warning", "Security and update websites are blocked on this PC",
       "The hosts file sends addresses of security companies or Microsoft's update service somewhere else. Malware does this to "
       "stay hidden; some privacy tools do it too.",
       "If you didn't set this up, check the PC with a malware scanner.")
_found("win.defender_off", "info", "Microsoft Defender is turned off by a policy",
       "A setting that normally only administrators use keeps Defender off.",
       "If nobody did that on purpose, check the PC for malware.")

SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}

# Windows stop codes: name, what it usually points to.
STOP_CODES = {
    0x0A: ("IRQL_NOT_LESS_OR_EQUAL", "a faulty driver or bad memory"),
    0x1A: ("MEMORY_MANAGEMENT", "bad memory"),
    0x1E: ("KMODE_EXCEPTION_NOT_HANDLED", "a faulty driver"),
    0x24: ("NTFS_FILE_SYSTEM", "a damaged file system or failing disk"),
    0x3B: ("SYSTEM_SERVICE_EXCEPTION", "a faulty driver"),
    0x50: ("PAGE_FAULT_IN_NONPAGED_AREA", "bad memory or a faulty driver"),
    0x7A: ("KERNEL_DATA_INPAGE_ERROR", "a failing disk or cable"),
    0x7B: ("INACCESSIBLE_BOOT_DEVICE", "a storage driver or storage mode problem"),
    0x7E: ("SYSTEM_THREAD_EXCEPTION_NOT_HANDLED", "a faulty driver"),
    0x9F: ("DRIVER_POWER_STATE_FAILURE", "a driver that doesn't handle sleep"),
    0xC2: ("BAD_POOL_CALLER", "a faulty driver"),
    0xD1: ("DRIVER_IRQL_NOT_LESS_OR_EQUAL", "a faulty driver, often network"),
    0xED: ("UNMOUNTABLE_BOOT_VOLUME", "a damaged file system"),
    0xEF: ("CRITICAL_PROCESS_DIED", "damaged system files or a failing disk"),
    0x101: ("CLOCK_WATCHDOG_TIMEOUT", "an unstable or failing processor"),
    0x116: ("VIDEO_TDR_FAILURE", "the graphics driver or graphics card"),
    0x124: ("WHEA_UNCORRECTABLE_ERROR", "a hardware fault"),
    0x133: ("DPC_WATCHDOG_VIOLATION", "a storage driver or SSD firmware"),
    0x139: ("KERNEL_SECURITY_CHECK_FAILURE", "a faulty driver or bad memory"),
    0x154: ("UNEXPECTED_STORE_EXCEPTION", "a failing disk"),
    0xC000021A: ("STATUS_SYSTEM_PROCESS_TERMINATED", "damaged system files"),
}


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def explain(text: str, limit: int = 4) -> List[Tuple[Cause, str]]:
    """Causes whose on-screen text matches what the user saw, best first."""
    want = _norm(text)
    if len(want) < 3:
        return []
    words, hits = set(want.split()), []
    codes = {int(h, 16) for h in re.findall(r"0x0*([0-9a-f]+)", text.lower())}
    for cause in CAUSES.values():
        best, shown = 0.0, ""
        for symptom in cause.symptoms:
            s = _norm(symptom)
            m = re.fullmatch(r"0x0*([0-9a-f]+)", symptom.lower())
            if m:
                score = 1.0 if int(m.group(1), 16) in codes else 0.0
            elif s in want or (len(want) >= 6 and want in s):
                score = 0.95
            else:
                sw = set(s.split())
                score = len(sw & words) / len(sw) * 0.8 if len(sw) > 2 else 0.0
            if score > best:
                best, shown = score, symptom
        if best >= 0.55:
            hits.append((best, cause, shown))
    hits.sort(key=lambda h: (-h[0], SEVERITY_ORDER[h[1].severity]))
    return [(c, s) for _, c, s in hits[:limit]]
