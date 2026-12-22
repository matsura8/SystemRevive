# Hardware signs

## S.M.A.R.T. status bad
seen: S.M.A.R.T. Status Bad, Backup and Replace | SMART failure predicted | Imminent failure | Hard Disk 1 Failure
cause: hw.disk.failing
The disk itself predicts its failure. Copy the data now, replace the disk, and don't run repairs on it first.

## SMART 1: Raw read error rate
seen: Raw_Read_Error_Rate
cause:
On many disks, Seagate above all, this number is huge and means nothing. Judge the disk by attributes 5, 187, 197 and 198.

## SMART 5: Reallocated sectors
seen: Reallocated_Sector_Ct
cause: hw.disk.failing
Bad spots that were replaced by spare ones. A few that never grow can be harmless. A growing number means the disk is dying.

## SMART 9: Power-on hours
seen: Power_On_Hours
cause:
How long the disk has run. Age alone isn't a fault: 40,000 hours are about four and a half years without a break.

## SMART 10: Spin retry count
seen: Spin_Retry_Count
cause: hw.disk.failing
The disk needed several tries to start turning. Its motor or bearings, or the power supply, are weak.

## SMART 184: End-to-end error
seen: End-to-End_Error
cause: hw.disk.failing
Data changed inside the disk's own electronics. Replace the disk.

## SMART 187: Reported uncorrectable errors
seen: Reported_Uncorrect
cause: hw.disk.failing
Reads that failed for good. More than zero is a serious sign.

## SMART 188: Command timeout
seen: Command_Timeout
cause: hw.disk.cable, hw.disk.failing
The disk didn't answer in time. A bad cable, power trouble or a failing disk.

## SMART 190 and 194: Temperature
seen: Temperature_Celsius | Airflow_Temperature_Cel
cause: hw.thermal
Hard disks should stay below about 50 degrees, SSDs below about 70. Improve the airflow.

## SMART 196: Reallocation events
seen: Reallocated_Event_Count
cause: hw.disk.failing
How often the disk had to move data off a bad spot. Read it together with attribute 5.

## SMART 197: Current pending sectors
seen: Current_Pending_Sector
cause: hw.disk.failing
Spots the disk can't read at the moment. Anything stored there is in danger. Copy the disk before a repair.

## SMART 198: Offline uncorrectable
seen: Offline_Uncorrectable
cause: hw.disk.failing
Spots that couldn't be read in a self-test either. The disk is failing.

## SMART 199: UDMA CRC errors
seen: UDMA_CRC_Error_Count | Interface CRC error
cause: hw.disk.cable
Data was damaged between disk and mainboard. Replace the SATA cable. The number never goes back; it only must stop growing.

## SSD wear: percentage used, media wearout
seen: Percentage Used | Media_Wearout_Indicator | Wear_Leveling_Count | SSD_Life_Left
cause: hw.disk.worn
How much of the rated write life is gone. At 100 percent an SSD may still work for long, but plan a replacement.

## NVMe: critical warning
seen: Critical Warning: 0x04 | available spare has fallen below threshold | NVM subsystem reliability has been degraded
cause: hw.disk.failing, hw.disk.worn
The NVMe drive reports a serious state itself. Bit 0x08 means it only allows reading now. Copy the data at once.

## Clicking or grinding hard disk
seen: clicking noise from hard drive | grinding noise | drive keeps clicking
cause: hw.disk.failing
The heads don't find their place. Turn the PC off, and don't keep trying: each start can make it worse. Important data is a case for a recovery company.

## Disk not listed in the BIOS
seen: hard drive not detected in bios | ssd not showing up in bios | drive not recognized
cause: hw.disk.none
If the firmware doesn't list the disk, no software repair can help. Reseat it, try another port and cable, then another PC.

## Intel RST or VMD hides the disk
seen: no drives found, need intel rst driver | vmd controller
cause: hw.disk.none, win.driver.boot_disabled
Newer Intel laptops put the drive behind a VMD controller. Some systems then see no disk. Don't switch the mode without preparing Windows, or it stops with INACCESSIBLE_BOOT_DEVICE.

## Memory: random crashes, different blue screens
seen: different blue screen every time | random crashes and reboots | memtest errors | corrected memory errors
cause: hw.ram.errors, hw.cpu.machine_check
A new stop code each time is typical of bad memory. Turn off XMP or EXPO, then test each module alone.

## EDAC or mce lines about memory
seen: EDAC MC0: 1 CE memory read error | EDAC MC0: UE | mce: [Hardware Error]: Machine check events logged
cause: hw.ram.errors, hw.cpu.machine_check
CE errors were corrected, UE errors weren't. Repeated ones on the same slot mean that module should be replaced.

## Installer reports damaged files at random places
seen: cannot copy files required for installation 0x80070570 | checksum errors when extracting | corrupted downloads every time
cause: hw.ram.errors, hw.disk.failing
Data changes on its way. If different files are affected each time, test the memory first.

## PC turns off by itself under load
seen: shuts down when gaming | turns off after a few minutes | sudden power off
cause: hw.thermal
It protects itself from heat, or the power supply gives up. Clean fans and vents and check that the processor fan turns.

## CPU over temperature error
seen: CPU Over Temperature Error | CPU fan error | Fan error 
cause: hw.thermal
The processor got too hot at the last start, or its fan doesn't report. Check the fan, its plug and the dust.

## thermal throttling in the log
seen: Core temperature above threshold, cpu clock throttled | critical temperature reached
cause: hw.thermal
The processor slows itself down because of heat. "Critical temperature reached" means Linux switched the PC off.

## CMOS checksum error, wrong date
seen: CMOS checksum error - defaults loaded | CMOS battery low | date and time wrong after every shutdown | press F1 to continue
cause: hw.clock_reset
The small battery on the mainboard is empty and settings are forgotten. Replace it (CR2032), then set date, boot order, boot mode and storage mode again. Lost settings can also stop the installed system from starting.

## Certificate errors and failed updates because of the date
seen: certificate is not yet valid | clock is years off
cause: hw.clock_reset
With a wrong date, secure connections fail. Set the clock; if it's wrong again after a night without power, change the battery.

## Beeps and no picture
seen: beeps when turning on | no display just beeping | three beeps
cause: hw.ram.errors
The PC fails its self-test before any system starts. The number of beeps is explained in the mainboard manual. Loose memory or graphics cards come first: reseat them.

## No sign of life
seen: nothing happens when i press the power button | completely dead | no lights
cause:
Power supply, power button, mainboard or battery. Software can't be the reason. Unplug it, hold the power button for 30 seconds and try with only the charger.

## Picture stays black but fans run
seen: fans spin but no display | black screen no bios logo
cause: hw.ram.errors
If not even the maker's logo appears, the start stops before the disk matters. Reseat the memory, try one module, and check the monitor cable and input.

## Machine check exception
seen: Machine check exception | mce: [Hardware Error] | Uncorrected hardware error
cause: hw.cpu.machine_check, hw.thermal, hw.ram.errors
The processor logged a hardware fault. Firmware defaults, cooling, memory, then processor and mainboard.

## Windows event 7, 51 or 153 from "disk"
seen: The device has a bad block | An error was detected on device \Device\Harddisk0 during a paging operation | The IO operation at logical block address was retried
cause: hw.windows_disk_errors, hw.disk.failing, hw.disk.cable
Windows had trouble reading the disk. Event 7 is a bad block, 153 a repeated request, often a cable. Back up and check the disk's health.

## Windows event WHEA-Logger
seen: WHEA-Logger | A corrected hardware error has occurred | A fatal hardware error has occurred
cause: hw.windows_hw_errors, hw.cpu.machine_check
Windows logged hardware errors. Corrected ones from "PCI Express Root Port" are often harmless; fatal ones aren't.

## Windows event 41 Kernel-Power
seen: Kernel-Power 41 | The system has rebooted without cleanly shutting down first
cause:
It only says that the PC went off without shutting down. The reason can be a power cut, heat, the power supply or a crash.

## Windows event 55 from NTFS
seen: The file system structure on the disk is corrupt and unusable | A corruption was discovered in the file system structure
cause: fs.corrupt, hw.windows_disk_errors, hw.disk.failing
NTFS found damage on a drive. Check the disk's health before repairing it.

## Swollen laptop battery
seen: battery bulging | trackpad lifting | battery swollen
cause: hw.battery_worn
A swollen battery is dangerous. Switch the laptop off, don't charge it, and have the battery replaced.

## Laptop only runs with the charger
seen: laptop dies when unplugged | battery health poor | plugged in not charging
cause: hw.battery_worn
The battery is worn out or not recognised. The PC's data and system aren't affected.
