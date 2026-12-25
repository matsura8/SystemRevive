# Linux start and boot loader messages

## grub rescue prompt
seen: grub rescue> | error: unknown filesystem. Entering rescue mode...
cause: linux.grub.files_missing, disk.partition.lost, fs.superblock_damaged
The first part of GRUB runs but can't find the rest of itself. The partition with /boot/grub was deleted, moved, formatted or damaged. If a partition was removed or resized just before, that is the reason.

## grub prompt without a menu
seen: grub> | GNU GRUB minimal BASH-like line editing is supported
cause: linux.grub.config_missing, linux.boot.wrong_root
GRUB and its modules are fine, but the menu file isn't found. It can be made again.

## error: no such partition
seen: error: no such partition
cause: disk.partition.lost, linux.grub.files_missing
GRUB looks for a partition that isn't in the list any more. Usually one was deleted or renumbered. Don't create a new one in its place.

## error: no such device: (long ID)
seen: error: no such device:
cause: linux.boot.wrong_root, disk.partition.lost
The menu names a drive ID that doesn't exist here. The file system was formatted again, cloned or restored.

## error: file '/boot/vmlinuz' not found
seen: error: file '/boot/vmlinuz not found
cause: linux.kernel.missing, linux.boot.wrong_root
The kernel file the menu names is gone, for example after cleaning up /boot by hand. An older entry under "Advanced options" may still work.

## error: you need to load the kernel first
seen: error: you need to load the kernel first
cause: linux.kernel.missing, linux.kernel.damaged
A follow-up message: the kernel couldn't be loaded one line earlier. The message before it says why.

## error: invalid magic number, premature end of file
seen: error: invalid magic number | error: premature end of file /boot/vmlinuz
cause: linux.kernel.damaged, fs.full
The kernel file is empty or cut short. That happens when /boot was full during an update.

## error: symbol 'grub_...' not found
seen: error: symbol 'grub_calloc' not found | error: symbol not found | grub_is_lockdown not found
cause: linux.grub.files_missing, disk.grub_core_missing
The part of GRUB in the boot sector is older than the modules on disk. GRUB was updated for another disk. Reinstall it on the disk the PC starts from.

## error: attempt to read or write outside of disk hd0
seen: error: attempt to read or write outside of disk 'hd0'
cause: linux.grub.files_missing, fs.corrupt
An old BIOS can't read the end of a large disk, or the partition is bigger than the disk after a bad resize or clone.

## Only the word GRUB and a blinking cursor
seen: GRUB _ | GRUB loading, error | Loading stage1.5
cause: disk.grub_core_missing, disk.mbr.boot_code_missing
The boot sector starts, but the second part behind it was overwritten, for example by a partition tool. GRUB can be reinstalled.

## bad shim signature
seen: error: bad shim signature | Loading vmlinuz ... bad shim signature
cause: linux.kernel.damaged
With Secure Boot on, GRUB refuses a kernel that isn't signed by the distribution. Self-made kernels need their own key. If nobody changed the kernel, it's damaged.

## Verification failed: Security Violation
seen: Verification failed: (0x1A) Security Violation | Secure Boot Violation | Invalid signature detected
cause: linux.bootloader.missing, uefi.esp.damaged
Secure Boot refuses the boot loader. It was replaced, isn't signed, or its signature was withdrawn. A fresh signed boot loader package solves it.

## SBAT self-check failed
seen: SBAT self-check failed: Security Policy Violation | Verifying shim SBAT data failed
cause: linux.bootloader.missing
A firmware or Windows update blocks old boot loaders. The boot loader needs an update; the installed system itself is fine.

## Kernel panic: unable to mount root fs on unknown-block
seen: Kernel panic - not syncing: VFS: Unable to mount root fs on unknown-block(0,0) | VFS: Cannot open root device
cause: linux.initramfs.missing, linux.initramfs.damaged, fs.unrecognized
The kernel runs, but has no startup image and so no driver for its drive. The image can be built again. With numbers other than (0,0) the drive was found but its file system wasn't usable.

## Kernel panic: No working init found
seen: Kernel panic - not syncing: No working init found | No init found. Try passing init= bootarg
cause: linux.init.missing, fs.corrupt
The root drive opened, but the first program (/sbin/init, normally systemd) can't be started. Core files are missing or damaged.

## Kernel panic: Attempted to kill init
seen: Kernel panic - not syncing: Attempted to kill init! exitcode=
cause: linux.init.missing, linux.initramfs.damaged, hw.ram.errors
The first program ended. A missing system library (exit code 0x7f00) is typical after an interrupted upgrade.

## error while loading shared libraries at startup
seen: error while loading shared libraries: libc.so.6 | cannot open shared object file
cause: linux.init.missing, linux.packages.unfinished
A basic library is gone, usually after an interrupted upgrade or a deleted link in /lib64. Nothing can start without it.

## Initramfs unpacking failed
seen: Initramfs unpacking failed: write error | Initramfs unpacking failed: ZSTD-compressed data is corrupt | Initramfs unpacking failed: Decoding failed
cause: linux.initramfs.damaged, hw.ram.errors
The startup image is cut short or damaged. "Decoding failed" alone is often harmless. If the start stops afterwards, build the image again.

## ALERT! UUID does not exist. Dropping to a shell!
seen: ALERT! UUID= does not exist. Dropping to a shell! | Gave up waiting for root file system device | (initramfs) | BusyBox built-in shell
cause: linux.boot.wrong_root, fs.superblock_damaged, linux.modules.missing, hw.disk.failing
The startup image can't find the root drive. Its ID changed, its header is damaged, the driver for the disk is missing, or the disk doesn't answer.

## initramfs prompt that asks to run fsck by hand
seen: The root filesystem on /dev/ requires a manual fsck | UNEXPECTED INCONSISTENCY; RUN fsck MANUALLY | fsck exited with status code 4
cause: fs.corrupt, hw.disk.failing
The file system has errors the automatic check won't fix alone. Check the disk's health, then repair.

## dracut: Could not boot, entering emergency mode
seen: dracut-initqueue timeout | Warning: /dev/disk/by-uuid/ does not exist | Generating "/run/initramfs/rdsosreport.txt"
cause: linux.boot.wrong_root, linux.initramfs.damaged, linux.modules.missing
Fedora, RHEL and openSUSE say this when the root drive isn't found in time. The ID is wrong, or the startup image lacks the driver, for example after moving the disk to another PC.

## You are in emergency mode
seen: You are in emergency mode. After logging in, type "journalctl -xb" | Give root password for maintenance | Cannot open access to console, the root account is locked
cause: linux.fstab.missing_device, linux.fstab.invalid, fs.corrupt
A drive needed at startup couldn't be mounted. Most often /etc/fstab names a drive that was removed or formatted, or has a typing error.

## A start job is running for /dev/disk/by-uuid
seen: A start job is running for /dev/disk/by-uuid | A start job is running for dev-disk-by | (1min 30s)
cause: linux.fstab.missing_device, linux.fstab.missing_swap
Linux waits 90 seconds for a drive named in /etc/fstab. If the start goes on afterwards, it was swap or an optional drive.

## Timed out waiting for device, Dependency failed for
seen: Timed out waiting for device | Dependency failed for Local File Systems | Dependency failed for /home
cause: linux.fstab.missing_device, hw.disk.failing
The drive named in the message didn't appear. It's unplugged, was formatted, or has failed.

## Failed to mount /boot/efi
seen: Failed to mount /boot/efi | Failed to mount boot-efi.mount
cause: uefi.esp.damaged, linux.modules.missing, linux.fstab.missing_device
The EFI partition can't be opened: damaged, formatted again with a new ID, or the driver for FAT is missing because the kernel's drivers are.

## unknown filesystem type
seen: mount: unknown filesystem type | unknown filesystem type 'vfat' | unknown filesystem type 'ext5'
cause: linux.fstab.invalid, linux.modules.missing
Either a typing error in /etc/fstab, or the running kernel has no driver folder that fits. The second is likely if it names an ordinary type such as vfat.

## wrong fs type, bad option, bad superblock
seen: wrong fs type, bad option, bad superblock on | can't find ext4 filesystem | VFS: Can't find ext4 filesystem
cause: fs.superblock_damaged, fs.corrupt, fs.unrecognized
The main header of the file system can't be used. ext4 and others keep copies, so it can often be restored. Don't format.

## EXT4-fs error
seen: EXT4-fs error (device | ext4_lookup: deleted inode referenced | EXT4-fs (sda2): Remounting filesystem read-only
cause: fs.corrupt, hw.disk.failing
Linux found damage and stopped writing. If I/O errors appear near it, the disk is the cause and must be copied first.

## EXT4-fs: Can't read superblock, group descriptors corrupted
seen: unable to read superblock | group descriptors corrupted | ext4_check_descriptors: Checksum for group 0 failed
cause: fs.superblock_damaged, hw.disk.read_errors
The start of the file system is damaged. A backup header usually helps, unless the disk can't be read there.

## XFS: Structure needs cleaning
seen: Structure needs cleaning | XFS (sda2): Metadata corruption detected | XFS: Corruption of in-memory data detected
cause: fs.corrupt, hw.disk.failing, hw.ram.errors
XFS found damage and shut itself down. It can be repaired with the drive unmounted. "In-memory" points to bad memory too.

## BTRFS: open_ctree failed
seen: BTRFS error (device open_ctree failed | btrfs parent transid verify failed | BTRFS: failed to read chunk root
cause: fs.superblock_damaged, fs.corrupt, hw.disk.failing
btrfs can't open the drive. Copy the disk before trying to repair: some btrfs repairs make things worse.

## Read-only file system
seen: Read-only file system | cannot create temp file for here-document: Read-only file system
cause: fs.corrupt, hw.disk.failing
Linux switched the drive to reading only because of errors. Look for I/O errors in the log.

## Buffer I/O error, blk_update_request: I/O error
seen: Buffer I/O error on dev | blk_update_request: I/O error, dev sda | critical medium error, dev | Unrecovered read error
cause: hw.disk.read_errors, hw.disk.failing, hw.disk.cable
The disk couldn't deliver data. Copy what matters now. Repairs would stress the disk further.

## ata: failed command, hard resetting link
seen: ata1.00: failed command: READ FPDMA QUEUED | ata1: hard resetting link | ata1: SATA link down | ICRC ABRT | BadCRC
cause: hw.disk.cable, hw.disk.failing
The connection to a SATA disk breaks down. BadCRC or ICRC means the cable or connector; UNC means bad spots on the disk.

## nvme: controller is down, will reset
seen: nvme nvme0: controller is down; will reset | nvme0: I/O timeout | Device not ready; aborting reset
cause: hw.disk.failing
The NVMe drive stopped answering. Reseat it, update its firmware, and back up. Some laptops need its power saving turned off.

## No space left on device
seen: No space left on device | cannot write: No space left on device | gzip: stdout: No space left on device
cause: fs.full, linux.initramfs.damaged, linux.packages.unfinished
The drive or /boot is full. If this happened during an update, the new startup image or kernel is probably cut short. With space still free, the drive has run out of file entries (inodes), usually through a folder with masses of tiny files.

## dpkg was interrupted
seen: dpkg was interrupted, you must manually run 'dpkg --configure -a' | dpkg: error processing package | Errors were encountered while processing
cause: linux.packages.unfinished, fs.full
An installation stopped half way, by a power cut or a full drive. It can be finished later without losing anything.

## Failed to load kernel modules
seen: Failed to load kernel modules | modprobe: FATAL: Module not found in directory /lib/modules | Failed to start Load Kernel Modules
cause: linux.modules.missing
The kernel that runs has no driver folder. The kernel package was half removed, or /boot has a newer kernel than the system. Keyboard, network and EFI partition often fail with it.

## No keyboard, mouse or network after an update
seen: keyboard doesn't work after update | no network after kernel update
cause: linux.modules.missing, linux.packages.unfinished
The drivers for the running kernel aren't there. Start an older kernel from "Advanced options" or reinstall the kernel.

## Black screen after the GRUB menu
seen: black screen after grub | screen goes black after choosing ubuntu | blank screen after boot menu
cause: linux.initramfs.missing, linux.packages.unfinished
Often only the graphics driver fails while the system runs. Try the recovery entry or "nomodeset". Boot files are probably fine if the disk light keeps working.

## Login screen returns after the right password
seen: login loop | back to login screen after password
cause: fs.full
The start works; the desktop session can't be written or started. A full drive is the most common reason, then wrong file permissions in the home folder.

## Cannot open access to console, the root account is locked
seen: Cannot open access to console, the root account is locked. See sulogin(8)
cause: linux.fstab.missing_device, linux.fstab.invalid, fs.corrupt
Emergency mode without a root password, so no shell opens. The reason is listed above the message, nearly always a drive in /etc/fstab.

## systemd: Freezing execution
seen: Failed to mount API filesystems. Freezing execution | systemd[1]: Freezing execution
cause: linux.init.missing, linux.modules.missing
systemd can't go on. Basic folders or files are missing, or the kernel is too old or lacks its drivers.

## Failed to start Login Service, Failed to connect to bus
seen: Failed to start systemd-logind | Failed to connect to bus: No such file or directory
cause: fs.full, linux.packages.unfinished, linux.init.missing
Basic services don't start. A full drive or a half-finished upgrade are the usual reasons.

## Out of memory: Killed process
seen: Out of memory: Killed process | oom-kill
cause:
The PC ran out of memory while running. That's no boot fault by itself. A missing swap partition can contribute.

## LUKS: No key available with this passphrase
seen: No key available with this passphrase | cryptsetup: ERROR: cryptdata: cryptsetup failed, bad password or options | Please unlock disk
cause: fs.locked
The passphrase was wrong, or the keyboard layout at startup differs from the usual one. Try typing it as on a US keyboard.

## Volume group not found
seen: Volume group "vg0" not found | cannot process volume group | lvm: Failed to find logical volume
cause: linux.boot.wrong_root, disk.partition.lost, hw.disk.failing
The start needs an LVM volume and its disk isn't there. A disk is missing, its partition was deleted, or the volume was renamed.

## mdadm: no arrays found
seen: mdadm: No arrays found in config file or automatically | md/raid1:md0: active with 1 out of 2 mirrors | DegradedArray
cause: hw.disk.failing, linux.boot.wrong_root
A software RAID is incomplete. One of its disks may have failed. Check all disks before rebuilding.

## Ubuntu or Debian is gone after a Windows update
seen: windows update removed grub | pc boots straight into windows since update
cause: uefi.no_boot_entry, linux.bootloader.missing
Windows put its own boot manager first. Linux is normally intact; its boot entry only has to be created or moved up again.

## After deleting files in /boot
seen: deleted old kernels from boot | cleaned up /boot
cause: linux.kernel.missing, linux.initramfs.missing
When kernels or images are removed by hand, the menu still points to them. Reinstall the kernel, build the image and make the menu again.

## After resizing or deleting a partition with GParted
seen: resized partition with gparted | deleted a partition and now
cause: disk.partition.lost, linux.grub.files_missing, linux.fstab.missing_device
Partition numbers or IDs changed, or the wrong partition was removed. A removed partition's data is still there until something is written over it.

## After taking out or formatting a second drive
seen: removed a hard drive and now linux won't boot | formatted second disk
cause: linux.fstab.missing_device, linux.fstab.missing_swap
Linux still expects that drive in /etc/fstab and stops in emergency mode. The line can be made optional.

## Raspberry Pi and other ARM boards
seen: raspberry pi won't boot | rainbow screen
cause:
SystemRevive is for PCs with Intel or AMD processors. ARM boards start in another way that it doesn't examine.
