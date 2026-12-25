# Diagnosis

`revive` starts a diagnosis at boot, shows the result on the console and saves an
HTML and a JSON report. It can also be run by hand:

```sh
revive scan                          # this PC
revive scan --image disk.img         # a disk image, e.g. a clone of a failing disk
revive scan --thorough               # every Windows program file, not only those that fit in 15 seconds
revive scan --unlock                 # ask for the keys of encrypted drives
revive scan --malware                # also look for known malware, see malware.md
revive explain "0xc000000e"          # what an on-screen error means
revive hwtest --minutes 30           # memory and processor under load
```

## What it never does

A diagnosis doesn't write to the disks it examines:

- `revive/runner.py` can start only a fixed list of programs, and refuses arguments
  that would make them write or repair.
- Every internal disk is locked read-only in the kernel (`blockdev --setro`) before
  anything on it is opened. A disk that can't be locked isn't mounted.
- Mounts also skip journal replay (`noload`, `norecovery`, `rescue=nologreplay`).
- Nothing from an examined disk is executed. Its symbolic links can't lead outside it,
  and its text is cleaned before it's shown.

The tests compare a hash of the whole disk before and after each diagnosis.

The PC's own firmware is outside our control. UEFI firmware based on EDK II, including
the one in QEMU, repairs a partition table (GPT) with one good copy as soon as the PC is
switched on, without SystemRevive or any other stick attached. On such PCs that fault may
be gone before SystemRevive starts.

## Reports on the stick

At the first start from a USB stick, `revive/stick.py` adds an NTFS partition named
`REVIVE-DATA` to the free space of **that stick**. It does so only if the stick is
recognisably the unmodified SystemRevive image and its third partition slot is empty.
Reports go to `REVIVE-DATA/reports/<date>/`. From a DVD, in `toram` mode, or with
`revive.nodata` on the kernel command line, the report stays in memory.

## How it decides

1. `storage.py` finds disks and reads partition tables itself (`ptable.py`), because the
   kernel shows nothing when a table is damaged. `fsprobe.py` recognises file systems and
   finds backup headers.
2. The modules in `revive/checks/` compare what a system needs to start with what is there.
   Only Windows can check an NTFS drive completely. SystemRevive notices one that can't be opened, is marked for checking,
   or has an unreadable folder among the most important ones.
3. `scan.py` ranks the findings. A failing disk comes before the damage it causes, and a
   damaged partition before the "drive not found" errors it leads to.

All faults are described in `revive/causes.py`: title, explanation, advice, and the
on-screen texts that belong to them.

## Encrypted drives

A drive encrypted with BitLocker or LUKS is reported as locked. **K** on the results screen asks for its key and
examines everything again, this time with the drive's contents.

- **BitLocker:** the 48-digit recovery key, or the drive's password if it has one. The screen shows the ID of the
  key that fits, and names the block with a typing mistake. A Windows password or PIN doesn't work, and the PC's
  security chip (TPM) can't help: it releases the key only to Windows' own startup. If the drive has a TPM key, the screen says so.
- **LUKS:** the passphrase, also with LVM inside. The keyboard layout is US English.
- **Paused BitLocker protection:** Windows then leaves the key readable on the drive, so it's opened without asking.

Everything is opened for reading only, and only if the kernel confirms that it refuses writes. The key goes to
`cryptsetup` through a pipe and stays in memory until the PC is turned off or the shell is opened. Only [W](repair.md#windows-own-tools-and-bitlocker)
passes it on, and says so first. It isn't in the
report, the list of commands, the serial output or the AI's text. **The report itself isn't encrypted**: names of
files and log lines from the drive are saved on the stick.

[Repairs](repair.md#encrypted-drives) inside an unlocked drive are possible too, after you agree to them.

Tested with small disks that Windows 11's own BitLocker encrypted (XTS-AES 128 and AES-CBC 128, recovery key,
password, paused protection), a whole Windows 11 that a virtual TPM unlocks, and with LUKS 1 and 2 made by `cryptsetup`. Not tested: drives of a real PC,
256-bit keys, BitLocker To Go sticks, drives that are only partly encrypted (these are refused), smart cards,
key files, and the Elephant diffuser of Windows 7.

## Windows beyond starting up

`revive/checks/winclues.py` looks for trouble in a Windows that may well start. It mostly only reports;
damaged and missing program files can be [repaired](repair.md#windows-program-files).

| What | How |
|---|---|
| Damaged program files | Each file is compared with its own checksum and signature (`winfiles.py`), those needed for starting first. Also what `sfc` wrote to `CBS.log` |
| Registry files | Every block and entry of the five main files is walked through, and each user's file |
| Registry settings | Startup drivers without a file, broken filter drivers, sign-in programs, core services turned off, `.exe` handling, stuck Safe Mode, unfinished setup, damaged profiles |
| Event logs | See below |
| Crashes | The small dumps name the driver at the failing address, or one that was at work (`minidump.py`) |
| Signs of malware | What Defender recorded, programs starting from odd places, blocked security websites. A real scan: [malware.md](malware.md) |

**Event logs.** `eventlog.py` reads the System, Application and Defender logs of the installed Windows as
they were when it last ran: disk and hardware errors, lost power, overheating, stop codes, failed
updates, registry recoveries, temporary profiles, crashes of the desktop, and malware that wasn't
removed. The errors of the last start are listed as a note. The AI gets the findings, and of that list only
the lines about starting, disks, drivers and signing in: with every line, the Standard model's score on the
60 development cases fell from 51 to 47, because it guessed in four cases that it had rightly called unknown. The Security log isn't read.

How well this was tested:

- On one real, heavily used Windows 11, all 7946 program files and all 247 registry files that weren't in
  use passed as intact, and no other rule raised a false alarm. The one report was true: an old Defender
  entry. One PC is little evidence; other PCs may still cause false alarms.
- The log reader gave the same provider, number, level and time as Windows' own for each of about 9900 events.
- 31 broken or healthy disks made for these checks (fourth set in `cases.py`) all gave the expected result
  on the first run. They were written together with the rules, so that says little about unknown faults.
- The crash dump reader has only seen dumps made by our own tests, because no real one was at hand.
  It names no driver if the file doesn't look exactly as expected.

Not covered: encrypted drives without their key, program files that Windows stored compressed (CompactOS), 32-bit crash
dumps, and big dumps (`MEMORY.DMP`), of which only the stop code is read.

## Accuracy

`tests/faults/cases.py` breaks healthy disks in one way each and states the one cause that
must come first. Healthy controls must give no problem at all.

The figures below are from the **first** run of each set, before anything was fixed in
response. They are the better guide to faults nobody has tested yet:

| First run | Linux and boot | Windows |
|---|---|---|
| First set | 41 of 47 | 38 of 39 |
| Second set, written after the engine was tuned on the first | 8 of 12 | 7 of 8 |
| Together | 49 of 59 (83%) | 45 of 47 (96%) |

Three of the four Linux misses in the second set were faults the catalogue had no entry
for at the time. All cases pass now, but they have been tuned for; a new kind of fault is
more likely to be missed than these figures for the current matrix suggest.

Limits of the evidence:

- **Linux** guests are real Debian 13 systems. `test_stops_boot.py` starts them in QEMU to
  confirm that the faults really stop a PC and that the healthy ones start. Other
  distributions are covered by code but not by tests.
- **Windows** disks have real partition tables, FAT, NTFS and registry files, but
  empty programs instead of Windows' own, because Windows can't be redistributed.
  The boot configuration parser was checked by hand against files made by `bcdedit`
  (GPT and MBR), and the event log reader against a real log. In addition, 16 faults were made in a complete
  Windows 11 in a virtual machine; see [repair.md](repair.md#a-real-windows).
- **Hardware** rules (disk health, memory errors, heat, clock, battery) have unit tests
  with made-up values only. Virtual machines can't produce these faults.
- RAID and encrypted Linux systems have no complete test.

## Running the tests

| Command | What it does | Time |
|---|---|---|
| `make test-unit` | rules and parsers | seconds |
| `make test-faults` | whole matrix on disk images, no ISO needed | about 1 min |
| `make test-stops-boot` | starts the broken guests themselves | about 6 min |
| `make broken-guests test-vm` | boots the ISO next to each broken disk | about 10 min |

The guest disks live in the Docker volume `systemrevive-fixtures` (about 25 GB with all
broken disks). `docker volume rm systemrevive-fixtures` frees the space.
