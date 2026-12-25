"""A real Windows with BitLocker, unlocked by the PC's TPM.

    dev:   realwin_tpm.py prepare       a copy of the prepared Windows (realwin.py) that will encrypt itself
    test:  realwin_tpm.py encrypt       Windows does so, with a TPM and a recovery key; both stay in /realwin
    test:  realwin_tpm.py starts <disks>    does Windows start by itself, or does it ask for the key, and how often?

The key is made by the test Windows and kept beside the disk. It protects nothing but this disk.
"""
import json
import os
import re
import sys
import time

import realwin
from disk import Image, loop_nodes

HERE = realwin.HERE
BASE, BOARD, KEY = f"{HERE}/uefi-tpm.raw", f"{HERE}/uefi-tpm.raw.board", f"{HERE}/uefi-tpm.key.json"
OUT = "/src/out/tpm"
ENCRYPT = r"""@echo off
if exist C:\revive-encrypted goto state
rem Windows takes over a new TPM only after a while
powershell -noprofile -command "Initialize-Tpm | Out-Null; while (-not (Get-Tpm).TpmOwned) { Start-Sleep 2 }"
manage-bde -protectors -add C: -tpm >COM1 2>&1
for /f %%k in ('manage-bde -protectors -add C: -recoverypassword ^| findstr /r "[0-9][0-9][0-9][0-9][0-9][0-9]-"') do >COM1 echo REVIVE-KEY %%k
manage-bde -on C: -usedspaceonly -skiphardwaretest >C:\revive-on.txt
>COM1 echo REVIVE-ON %errorlevel%
findstr /v "[0-9][0-9][0-9][0-9][0-9][0-9]-" C:\revive-on.txt >COM1
:wait
ping -n 6 127.0.0.1 >nul
manage-bde -status C: | findstr /c:"Protection On" >nul || goto wait
echo x>C:\revive-encrypted
manage-bde -status C: >COM1
manage-bde -protectors -get C: | findstr /v "[0-9][0-9][0-9][0-9][0-9][0-9]-" >COM1
shutdown /s /f /t 3
exit
:state
>COM1 echo REVIVE-UNLOCKED
"""


def prepare():
    realwin.copy(f"{HERE}/uefi.raw", BASE)
    img = Image(BASE)
    with img.mounted(realwin.windows_part(img)) as d:
        with open(f"{d}/revive.cmd", "a", newline="\r\n") as f:
            f.write('start "" /b cmd /c C:\\revive-bitlocker.cmd\n')                   # a service has only 30 seconds
        with open(f"{d}/revive-bitlocker.cmd", "w", newline="\r\n") as f:
            f.write(ENCRYPT)


def encrypt():
    import winvm
    vm, start = winvm.Machine(BASE, "uefi", write=True, mem=8192, cpus=8, board=BOARD), time.time()
    try:
        while time.time() - start < 1500 and vm.proc.poll() is None:
            time.sleep(5)
            if vm.proc.poll() is None:
                try:
                    vm.picture(f"{OUT}/encrypt.png")
                except (RuntimeError, OSError):
                    pass
        text = vm.text()
    finally:
        vm.close()
    key = re.search(r"REVIVE-KEY (\d{6}(?:-\d{6}){7})", text)
    print(re.sub(r"\d{6}(-\d{6}){7}", "(key)", text)[-2500:], round(time.time() - start), "s")
    assert key and "Protection On" in text
    with open(KEY, "w") as f:
        json.dump({"recovery": key.group(1)}, f)


def starts(disk):
    """Up to three starts in a row, until Windows came up twice by itself. "by itself", "key": after the recovery key was typed, "no": not at all."""
    import winvm
    with open(KEY) as f:
        key = json.load(f)["recovery"]
    now, out, shot = f"{HERE}/now-{disk}.raw", [], lambda n: f"{OUT}/{disk}-{n}.png"
    realwin.copy_pc(f"{HERE}/{disk}.raw", now, "uefi-tpm")
    while len(out) < 3 and out[-2:] != ["by itself"] * 2 and "no" not in out:
        n = len(out) + 1
        vm, start, asked, seen = winvm.Machine(now, "uefi", write=True, board=realwin.board(now, "uefi-tpm")), time.time(), False, []
        try:
            while "REVIVE-UNLOCKED" not in vm.text() and time.time() - start < 300 and vm.proc.poll() is None:
                time.sleep(3)
                if not asked and time.time() - start > 25:
                    seen = (seen + [vm.still(shot(n))])[-6:]
                    if len(seen) == 6 and len(set(seen)) <= 2:   # a starting Windows shows something that moves; here only the cursor blinks
                        vm.type(key.replace("-", "") + "\n")
                        asked = True
            up = "REVIVE-UNLOCKED" in vm.text()
            out.append(("key" if asked else "by itself") if up else "no")
            time.sleep(5)
            if up:
                vm.off()
        finally:
            vm.close()
        print("starts", disk, out, round(time.time() - start), "s", flush=True)
    return out


if __name__ == "__main__":
    loop_nodes()
    with realwin.volume():
        if sys.argv[1] == "starts":
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(4) as pool:
                for disk, r in zip(sys.argv[2:], pool.map(starts, sys.argv[2:])):
                    print("result", disk, r, flush=True)
        else:
            globals()[sys.argv[1]]()
