# Diagnosis

`revive` starts a diagnosis at boot, shows the result on the console and saves an
HTML and a JSON report. It can also be run by hand:

```sh
revive scan                          # this PC
revive scan --image disk.img         # a disk image, e.g. a clone of a failing disk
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
3. `scan.py` ranks the findings. A failing disk comes before the damage it causes, and a
   damaged partition before the "drive not found" errors it leads to.

All faults are described in `revive/causes.py`: title, explanation, advice, and the
on-screen texts that belong to them.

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
  placeholder files instead of Windows programs, because Windows can't be redistributed.
  The boot configuration parser was checked by hand against files made by `bcdedit`
  (GPT and MBR), and the event log reader against a real log. No complete Windows
  installation has been diagnosed yet.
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
