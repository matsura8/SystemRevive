"""Readers for Windows' own files, on data made from scratch, and rules that must stay quiet."""
import os
import struct
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "faults"))
from winmade import crash_dump, event_log, program      # noqa: E402

from revive import eventlog, minidump, winfiles        # noqa: E402
from revive.causes import CAUSES                       # noqa: E402
from revive.checks import winclues                     # noqa: E402


# --- program files -----------------------------------------------------------------
def test_intact_program():
    assert winfiles.damage(program()) == ""


@pytest.mark.parametrize("change", [lambda d: d[:3000] + bytes([d[3000] ^ 1]) + d[3001:], lambda d: d[:5000], lambda d: b"",
                                    lambda d: b"\0" * len(d), lambda d: b"XX" + d[2:], lambda d: d[:64] + b"\0" * 400 + d[464:]])
def test_damaged_program(change):
    assert winfiles.damage(change(program()))


def test_other_makers_wrong_checksum_is_no_damage():
    d = program(company="Some Printer Company")
    assert winfiles.damage(d[:3000] + b"\x91" + d[3001:]) == "" and winfiles.maker(d) == "Some Printer Company"


def test_16_bit_programs_are_left_alone():
    assert winfiles.damage(b"MZ" + b"\0" * 58 + struct.pack("<I", 64) + b"NE" + b"\0" * 200) == ""


# --- event logs --------------------------------------------------------------------
def write(tmp_path, data):
    p = tmp_path / "x.evtx"
    p.write_bytes(data)
    return str(p)


def test_events_come_newest_first_over_several_blocks(tmp_path):
    log = event_log([("disk", 7, 2, 1000 + i, {"0": f"disk {i}", "Name": "ä"}) for i in range(400)])
    assert len(log) > 4096 + 65536
    got = list(eventlog.events(write(tmp_path, log), lambda p, i, l: True))
    assert [e.data["0"] for e in got] == [f"disk {i}" for i in range(399, -1, -1)]
    assert (got[0].provider, got[0].id, got[0].level, got[0].time, got[0].data["Name"]) == ("disk", 7, 2, 1399.0, "ä")


def test_only_wanted_events_are_read(tmp_path):
    log = event_log([("a", 1, 4, 1, {}), ("b", 2, 2, 2, {})])
    assert [e.id for e in eventlog.events(write(tmp_path, log), lambda p, i, l: l == 2)] == [2]


def test_random_damage_never_crashes_the_reader(tmp_path):
    import random
    rnd = random.Random(1)
    good = event_log([("disk", 7, 2, i, {"0": "x" * 40}) for i in range(100)])
    for _ in range(150):
        bad = bytearray(good)
        for _ in range(30):
            bad[rnd.randrange(4096, 4096 + 30000)] = rnd.randrange(256)
        list(eventlog.events(write(tmp_path, bytes(bad)), lambda p, i, l: True))


# --- crash dumps -------------------------------------------------------------------
NT, BAD = ("ntoskrnl.exe", 0xFFFFF80000000000, 0x1000000), ("badnic.sys", 0xFFFFF80010000000, 0x20000)


def test_driver_at_the_failing_address():
    d = minidump.parse(crash_dump(0xD1, (0, 2, 0, BAD[1] + 0x123), [NT, BAD]))
    assert d.code == 0xD1 and d.suspect()[0] == "badnic.sys" and d.suspect()[2] > 0.8


def test_driver_on_the_stack_is_less_sure():
    d = minidump.parse(crash_dump(0x139, (3, 0, 0, 0), [NT, BAD], [5, NT[1] + 9, BAD[1] + 9]))
    assert d.suspect()[0] == "badnic.sys" and d.suspect()[2] < 0.7


def test_windows_itself_and_hardware_are_not_blamed_on_a_driver():
    assert minidump.parse(crash_dump(0xD1, (0, 2, 0, NT[1] + 5), [NT, BAD], [NT[1] + 9])).suspect()[0] == ""
    assert minidump.parse(crash_dump(0x124, (0, 0, 0, 0), [NT, BAD], [BAD[1] + 9])).suspect()[0] == ""


def test_an_unknown_layout_names_nobody():
    b = bytearray(crash_dump(0xD1, (0, 2, 0, BAD[1] + 1), [NT, BAD]))
    at = struct.unpack_from("<I", b, 0x2000 + 48)[0]
    b[at + 0x90:at + 0x94] = b"\xff\xff\xff\x7f"
    d = minidump.parse(bytes(b))
    assert d.code == 0xD1 and not d.drivers and d.suspect()[0] == ""


def test_cut_dumps_do_not_crash():
    whole = crash_dump(0xD1, (0, 2, 0, BAD[1] + 1), [NT, BAD], [1, 2])
    for n in range(0, len(whole), 97):
        minidump.parse(whole[:n])


# --- rules -------------------------------------------------------------------------
@pytest.mark.parametrize("command", [
    r'"C:\Users\Kim\AppData\Local\Microsoft\OneDrive\OneDrive.exe" /background', r"C:\Program Files\App\app.exe -min",
    r"%windir%\system32\SecurityHealthSystray.exe", r'"C:\Users\Kim\AppData\Local\Discord\Update.exe" --processStart Discord.exe',
    r"C:\Windows\System32\rundll32.exe shell32.dll,Control_RunDLL", r"C:\ProgramData\Vendor\Updater\up.exe",
    r'powershell.exe -ExecutionPolicy Bypass -File "C:\Program Files\X\y.ps1"'])
def test_normal_programs_are_not_odd(command):
    assert winclues.odd(command) == ""


@pytest.mark.parametrize("command", [
    r"C:\Users\Kim\AppData\Local\Temp\upd.exe", r"C:\Users\Public\svc.exe -x", r"C:\ProgramData\x.exe", r"C:\Users\Kim\AppData\Roaming\a.exe",
    "powershell -w hidden -enc " + "QUJD" * 20, "mshta http://example.com/a.hta", r"C:\Users\Kim\Desktop\invoice.pdf.exe",
    r'wscript.exe "C:\Users\Kim\AppData\Roaming\x\y.vbs"', r"%TEMP%\a.exe"])
def test_malware_habits_are_odd(command):
    assert winclues.odd(command)


@pytest.mark.parametrize("text, path", [
    (r"\SystemRoot\System32\drivers\a.sys", "Windows/System32/drivers/a.sys"), (r"system32\DRIVERS\a.sys", "Windows/system32/DRIVERS/a.sys"),
    (r"\??\C:\Program Files\X\a.sys", "Program Files/X/a.sys"), (r"D:\x\a.sys", ""), (r"\Device\Harddisk1\a.sys", ""),
    (r"%SystemRoot%\system32\svchost.exe", "Windows/system32/svchost.exe")])
def test_registry_paths(text, path):
    assert winclues.local_path(text) == path


def test_registry_file_walk(tmp_path):
    from regf import empty_hive
    p = str(tmp_path / "h")
    empty_hive(p)
    assert winclues.hive_damage(p) == ""
    good = open(p, "rb").read()
    for at, value in ((4096, b"xxxx"), (4096 + 32, b"\x07\0\0\0"), (4096 + 8, b"\0\0\0\0")):
        with open(p, "wb") as f:
            f.write(good[:at] + value + good[at + 4:])
        assert winclues.hive_damage(p), at
    with open(p, "wb") as f:
        f.write(good[:5000])
    assert winclues.hive_damage(p) == "is cut short"


def test_new_causes_only_lead_to_exact_file_copies_and_stay_out_of_the_ais_list():
    from revive.ai import system_prompt
    new = [c for c in CAUSES.values() if not c.for_ai]
    assert len(new) > 15 and not [c.id for c in new if c.id in system_prompt()]
    assert {c.id for c in new if c.repair} == {"win.system_files.damaged", "win.driver.file_missing", "win.component_store.damaged"}
    assert {c.repair for c in new} == {"", "win.sfc", "win.store.restore"}


# --- what the AI gets to see -------------------------------------------------------
HARMLESS = ("2026-12-20 18:03 Service Control Manager event 7000: param1=Google Updater Service; param2=%%1053\n"
            "2026-12-20 18:01 Microsoft-Windows-Kernel-PnP event 219: DriverName=\\Driver\\WudfRd; Status=3221226341\n"
            "2026-12-20 18:01 volmgr event 161: 0000000001000000\n"
            "2026-12-20 18:01 Microsoft-Windows-WindowsUpdateClient event 20: errorCode=0x80240016")
TELLING = "2026-12-20 18:00 Service Control Manager event 7026: param1=badnic"


def last_errors(text):
    return {"id": "win.last_errors", "evidence": [{"source": "System event log, last time Windows ran", "text": text}]}


def test_everyday_errors_do_not_reach_the_ai():
    from revive import ai
    plain, noisy = ai.make_case("it doesn't start", [], []), ai.make_case("it doesn't start", [last_errors(HARMLESS)], [])
    assert ai.user_prompt(noisy) == ai.user_prompt(plain) and ai.rules_only(noisy) == ai.rules_only(plain)


def test_telling_errors_reach_the_ai_but_are_no_cause():
    from revive import ai
    case = ai.make_case("it doesn't start", [last_errors(HARMLESS + "\n" + TELLING)], [])
    assert "badnic" in ai.user_prompt(case) and "Google" not in ai.user_prompt(case)
    assert "win.last_errors" not in [c for c, _ in ai.rules_only(case)] and not case.findings
