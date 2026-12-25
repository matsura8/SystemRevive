"""Files from the user's Windows installation medium: what Windows' log says is lost, and what may be put in its place."""
import hashlib
import os
import shutil
import subprocess

import pytest

from revive import winmedia, winstore
from revive.storage import Root

NOTEPAD = "amd64_microsoft-windows-notepad_31bf3856ad364e35_10.0.26100.5074_none_0b0e5aea1fe015d3"
OTHER = "amd64_microsoft-windows-other_31bf3856ad364e35_10.0.26100.5074_none_0b0e5aea1fe015d4"
SUM = "1552f6a579b77b61460df56cb4b2ce0a34fe96b6176829d7916275b806edc2bb"
# from a real log, shortened
LOG = f"""
2026-12-25 09:01:34, Info                  CSI    00000008 Hashes for file member [l:11]'notepad.exe' do not match.
 Expected: {{l:32 ml:33 b:{SUM}}}.
2026-12-25 09:01:34, Info                  CSI    00000009 Warning: Unable to repair payload file ([l:11]'notepad.exe') for component ([l:86 ml:140]'{NOTEPAD}') from backups directory with disposition (2). A backup file may not exist or may be corrupt. Falling back to WU.
2026-12-25 09:04:16, Info                  CBS    (p)\tCSI Payload Corrupt\t(n)\t\t\t{NOTEPAD}\\notepad.exe
2026-12-25 09:04:16, Info                  CBS    (p)\tCSI Payload Corrupt\t(Fixed)\t\t\t{OTHER}\\other.dll
2026-12-25 09:04:16, Info                  CBS    (p)\tCSI Payload Corrupt\t(n)\t\t\t{OTHER}\\..\\..\\evil.dll
2026-12-25 09:04:16, Info                  CBS    (p)\tCSI Payload Corrupt\t(n)\t\t\t{OTHER}\\sub folder\\file.txt
"""


def test_lost_files():
    assert winstore.lost_files(LOG) == {f"{NOTEPAD}/notepad.exe": {SUM}, f"{OTHER}/sub folder/file.txt": set()}
    assert winstore.lost_files("nothing of interest") == {}


def test_checksums_in_the_older_form():
    import base64
    text = LOG.replace(SUM, base64.b64encode(bytes.fromhex(SUM)).decode())
    assert winstore.lost_files(text)[f"{NOTEPAD}/notepad.exe"] == {SUM}


def test_still_lost(tmp_path):
    root, folder = Root(str(tmp_path), ignore_case=True), tmp_path / "Windows/WinSxS" / NOTEPAD
    path, right = f"{NOTEPAD}/notepad.exe", {hashlib.sha256(b"good").hexdigest()}
    assert winstore.still_lost(root, path, right)
    folder.mkdir(parents=True)
    (folder / "notepad.exe").write_bytes(b"bad")
    assert winstore.still_lost(root, path, right) and winstore.still_lost(root, path, set())
    (folder / "notepad.exe").write_bytes(b"good")
    assert not winstore.still_lost(root, path, right)


def test_only_files_that_windows_knows(tmp_path):
    from test_winboot import program
    good = program("good")
    lay = winmedia.winfiles.layout(good)
    cat = tmp_path / "Windows/System32/CatRoot/{F750E6C3-38EE-11D1-85E5-00C04FC295EE}"
    cat.mkdir(parents=True)
    (cat / "one.cat").write_bytes(b"xx" + winmedia.winfiles.authentihash(good, lay, "sha256") + b"yy")
    known = winmedia.Catalogues(Root(str(tmp_path), ignore_case=True))
    assert winmedia.genuine(good, set(), known)
    assert not winmedia.genuine(program("evil"), set(), known)                     # intact, but nobody knows it
    assert not winmedia.genuine(b"some text", set(), known)                         # can't be proven without a checksum
    assert winmedia.genuine(b"some text", {hashlib.sha256(b"some text").hexdigest()}, known)
    assert not winmedia.genuine(good, {SUM}, known)                                 # Windows' log has the last word


XML = """<WIM><IMAGE INDEX="1"><WINDOWS><ARCH>9</ARCH><EDITIONID>{}</EDITIONID><LANGUAGES><LANGUAGE>en-US</LANGUAGE></LANGUAGES>
<VERSION><MAJOR>10</MAJOR><BUILD>26200</BUILD><SPBUILD>5074</SPBUILD></VERSION></WINDOWS><NAME>Windows 11 Pro</NAME></IMAGE></WIM>"""


def image(folder, files, edition="Professional"):
    """A stand-in for sources/install.wim."""
    top = folder / "tree"
    for name, data in files.items():
        path = top / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    (folder / "sources").mkdir(exist_ok=True)
    wim = str(folder / "sources/install.wim")
    subprocess.run(["wimlib-imagex", "capture", str(top), wim, "Windows 11 Pro", "--image-property=WINDOWS/ARCH=9",
                    f"--image-property=WINDOWS/EDITIONID={edition}", "--image-property=WINDOWS/VERSION/BUILD=26200",
                    "--image-property=WINDOWS/VERSION/SPBUILD=5074", "--image-property=WINDOWS/LANGUAGES/LANGUAGE=en-US"],
                   check=True, capture_output=True)
    shutil.rmtree(top)
    return wim


@pytest.mark.skipif(not shutil.which("wimlib-imagex"), reason="needs wimlib")
def test_medium(tmp_path):
    image(tmp_path, {f"Windows/WinSxS/{NOTEPAD}/notepad.exe": b"good", f"Windows/WinSxS/{OTHER}/sub folder/file.txt": b"text",
                     f"Windows/WinSxS/{OTHER}/what [a-z].txt": b"odd name", winmedia.RECOVERY: b"MSWIM"})
    (tmp_path / "boot").mkdir()
    (tmp_path / "boot/boot.sdi").write_bytes(b"$SDI0001")
    with winmedia.opened(str(tmp_path)) as media:
        m, = media
        assert m.about() == {"name": os.path.basename(tmp_path), "windows": "Windows 11", "build": "26200.5074", "arch": "amd64", "languages": "en-US"}
        assert m.choose("Professional") == m.choose("Core") == "1"
        assert m.holders("1", "NOTEPAD.EXE") == [NOTEPAD]
        got = m.fetch("1", [f"{NOTEPAD.upper()}/Notepad.exe", f"{OTHER}/sub folder/file.txt", f"{OTHER}/what [a-z].txt", f"{OTHER}/gone.dll"])
        assert got == {f"{NOTEPAD}/notepad.exe": b"good", f"{OTHER}/sub folder/file.txt": b"text", f"{OTHER}/what [a-z].txt": b"odd name"}
        assert m.recovery() == "1" and m.recovery_size("1") == 5
        assert m.copy_recovery("1", str(tmp_path / "copy.wim")) == b"$SDI0001" and (tmp_path / "copy.wim").read_bytes() == b"MSWIM"


@pytest.mark.skipif(not shutil.which("wimlib-imagex"), reason="needs wimlib")
def test_what_is_no_medium(tmp_path):
    (tmp_path / "sources").mkdir()
    (tmp_path / "sources/install.wim").write_bytes(b"MSWIM" + bytes(300))
    (tmp_path / "broken.iso").write_bytes(bytes(70000))
    assert winmedia.look(str(tmp_path)) == [] and winmedia.look("") == [] and winmedia.look(str(tmp_path / "nowhere")) == []
