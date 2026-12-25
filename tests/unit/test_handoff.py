"""Handing a repair to Windows' own tools: the parts that need no disk."""
import os
import re
import types

import pytest

from revive import handoff, report


def volume(kind="gpt", behind=False):
    table = types.SimpleNamespace(kind=kind, disk_id="1badb007")
    return types.SimpleNamespace(partuuid="5AD2BA7E-0000-4000-8000-0F6B1C2D3E4F", part=types.SimpleNamespace(start=0x06500000, number=3),
                                 disk=types.SimpleNamespace(table=table, name="sda"), name="sda3", behind=behind)


def job(tasks=("chkdsk", "store", "sfc"), name="Windows 11 Pro 25H2", kind="gpt", **more):
    return handoff.Job(volume(kind), name, volume(kind), list(tasks), **more)


def test_partitions_are_named_as_windows_does():
    assert handoff.volume_id(volume()) == "\\\\?\\Volume{5ad2ba7e-0000-4000-8000-0f6b1c2d3e4f}\\"
    assert handoff.volume_id(volume("mbr")) == "\\\\?\\Volume{1badb007-0000-0000-0000-500600000000}\\"      # as seen in a real Windows


def test_script():
    text = handoff.script(job(), "2026-01-01_000000", "{e}", "{o}")
    assert not re.search(r"\{(name|volume|steps|entry|options|folder|id)\}", text)
    assert text.index("chkdsk %W% /f") < text.index("/restorehealth") < text.index("sfc /scannow")
    assert "hiberfil" not in text and "revertpending" not in text
    assert "del /a /f %W%\\hiberfil.sys" in handoff.script(job(hibernated=True), "x", "{e}", "{o}")
    assert not re.search(r"\d>>", text)                # "echo end chkdsk 1>>file" would swallow the exit code
    assert "wpeutil reboot" in text


KEY = "-".join(f"{11 * n:06d}" for n in (0, 1, 65535, 4242, 7, 30000, 909, 12345))        # with leading zeros; opens nothing


def test_the_key_goes_in_two_halves(tmp_path):
    j = handoff.Job(volume(behind=True), "Windows", volume(), ["chkdsk"], key=KEY)
    assert j.locked and KEY not in repr(j)
    text = handoff.script(j, "x", "{e}", "{o}")
    assert text.index("call :unlock") < text.index("chkdsk %W%") and KEY[:6] + "-" not in text and "{unlock" not in text
    seen = []
    for n in range(2):
        pc, stick = tmp_path / f"pc{n}", tmp_path / f"stick{n}"
        pc.mkdir(), stick.mkdir()
        files = handoff._half(types.SimpleNamespace(tmp=str(pc)), j, str(stick))
        a, b = open(stick / "key.txt").read().split(), open(files["/revive/key.txt"]).read().split()
        assert "-".join(f"{(10 ** 6 + int(x) - int(y)) % 10 ** 6:06d}" for x, y in zip(a, b)) == KEY        # what the script does
        assert not [x for x in a + b if x != "0" and x.startswith("0")]           # octal for "set /a"
        assert not set(a) & set(KEY.split("-")) and not set(b) & set(KEY.split("-"))
        seen.append((a, b))
        handoff._forget(str(stick))
        assert not os.listdir(stick)
    assert seen[0][0] != seen[1][0] and seen[0][1] != seen[1][1]


def test_paused_or_open_drives_need_no_key():
    paused = handoff.Job(volume(behind=True), "Windows", volume(), ["chkdsk"], paused=True)
    for j in (job(), paused):
        assert not j.locked and "manage-bde" not in handoff.script(j, "x", "{e}", "{o}") and not handoff._half(None, j, "")
        assert "BitLocker" not in " ".join(handoff.describe(j))
    typed = " ".join(handoff.describe(handoff.Job(volume(behind=True), "Windows", volume(), ["chkdsk"], key=KEY, in_place=False)))
    assert "once more" in typed and "two halves" not in typed


def test_a_password_does_not_do():
    j = handoff.Job(volume(behind=True), "Windows", volume(), ["chkdsk"], key="my drive's password")
    assert "recovery key" in handoff.refusal(None, j)


def test_a_name_from_the_disk_cannot_add_commands():
    text = handoff.script(job(name='Windows & format C: | del %W% > x "\n'), "x", "{e}", "{o}")
    line = next(l for l in text.splitlines() if "to repair" in l)
    assert not set(line) & set('&|%<>"^')


def write(folder, **files):
    for name, data in files.items():
        with open(os.path.join(folder, name.replace("_", ".")), "wb") as f:
            f.write(data if isinstance(data, bytes) else data.encode())


def test_results(tmp_path):
    write(tmp_path, status_txt="started D:\r\nbegin chkdsk\r\nend chkdsk 1\r\nbegin store\r\nend store -2146498529\r\nbegin sfc\r\n")
    r = handoff.results(str(tmp_path), ["chkdsk", "store", "sfc"])
    assert [x["ok"] for x in r] == [True, False, False]
    assert "corrected" in r[0]["text"] and "0x800f081f" in r[1]["text"] and "installation medium" in r[1]["text"] and "cut off" in r[2]["text"]
    assert "didn't run" in handoff.results(str(tmp_path), ["revert"])[0]["text"]


def test_sfc_log(tmp_path):
    """Lines from a real log."""
    write(tmp_path, status_txt="begin sfc\r\nend sfc 0\r\n", sfc_log="""
2026-12-25 08:37:01, Info  CSI    0000520c [SR] Repairing file \\??\\C:\\Windows\\System32\\\\notepad.exe from store
2026-12-25 08:37:01, Info  CSI    0000520d [SR] Repairing file \\??\\C:\\Windows\\\\notepad.exe from store
2026-12-25 08:37:02, Info  CSI    00005212 [SR] Repairing file \\??\\C:\\Windows\\System32\\\\notepad.exe from store
""")
    r = handoff.results(str(tmp_path), ["sfc"])[0]
    assert r["ok"] and r["text"].endswith(r"\Windows\notepad.exe, \Windows\System32\notepad.exe."), r


@pytest.mark.parametrize("data", [
    {"results": [{"task": "chkdsk", "ok": True, "code": 1, "text": "chkdsk found errors."}], "notes": [], "windows": "W", "waiting": False},
    {"results": [{"task": "sfc", "ok": False, "code": 0, "text": "sfc couldn't."}], "notes": ["n"], "windows": "W", "waiting": False},
    {"results": [], "notes": ["Not yet."], "windows": "W", "waiting": True}])
def test_report(data):
    page = {"findings": [], "notes": [], "systems": [], "disks": [], "seconds": 1, "handoff": data}
    text = "\n".join([report.verdict(page)] + report.repair_text(page) + report.serial_lines(page))
    assert "Windows' own repair tools" in text
    assert all(x["text"] in text for x in data["results"]) and all(n in text for n in data["notes"])
    assert ("couldn't repair everything" in text) == any(not x["ok"] for x in data["results"])


def test_lost_file(tmp_path):
    """From a real PC without a good copy of the file anywhere: sfc still exits with 0."""
    write(tmp_path, status_txt="begin store\r\nend store -2146498283\r\nbegin sfc\r\nend sfc 0\r\n", sfc_log="""
000051ff [SR] Cannot repair member file [l:11]'notepad.exe' of Microsoft-Windows-notepad, version 10.0.26100.5074, hash mismatch
""")
    store, sfc = handoff.results(str(tmp_path), ["store", "sfc"])
    assert not store["ok"] and "0x800f0915" in store["text"] and "installation medium" in store["text"]
    assert not sfc["ok"] and sfc["text"].endswith("files: notepad.exe.")


def test_update_found_on_the_way(tmp_path):
    """chkdsk completes the drive's journal, which can bring an unfinished update to light. DISM and sfc refuse to work then."""
    text = handoff.script(job(tasks=["chkdsk", "store", "sfc"]), "x", "{e}", "{o}")
    for t in ("store", "sfc"):
        at = [text.index(x) for x in (f"echo skip {t}& goto after_{t}", f"echo begin {t}", f"echo end {t}", f"\n:after_{t}")]
        assert at == sorted(at)
    write(tmp_path, status_txt="begin chkdsk\r\nend chkdsk 1\r\nskip store\r\nskip sfc\r\n")
    r = handoff.results(str(tmp_path), ["chkdsk", "store", "sfc"])
    assert [x["ok"] for x in r] == [True, False, False] and "press W again" in r[1]["text"]
