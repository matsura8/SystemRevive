"""Boot a guest disk in QEMU and see whether it reaches a login prompt.

    guestvm.py seed  <disk> <uefi|bios>   boot, log in, shut down (writes to the disk)
    guestvm.py check <disk> <uefi|bios>   exit 0 when it reaches the login prompt
"""
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time

OVMF = "/usr/share/OVMF"


def boot(disk, firmware, seed=False, timeout=90, extra=(), stop=None, phrase="", mem=768):
    """Returns (reached_login, serial_text). Without `seed` the disk isn't changed.
    `phrase` is typed when the startup image asks for the passphrase of an encrypted drive."""
    work = tempfile.mkdtemp()
    sock = os.path.join(work, "serial")
    cmd = ["qemu-system-x86_64", "-machine", "q35", "-accel", "kvm" if os.path.exists("/dev/kvm") else "tcg",
           "-cpu", "max", "-m", str(mem), "-smp", "2", "-display", "none", "-monitor", "none", "-nic", "none",
           "-no-reboot", "-chardev", f"socket,id=s,path={sock},server=on,wait=on", "-serial", "chardev:s",
           "-drive", f"file={disk},format=raw,if=none,id=d,snapshot={'off' if seed else 'on'}",
           "-device", "ide-hd,drive=d,bus=ide.0", *extra]
    if firmware == "uefi":
        shutil.copy(f"{OVMF}/OVMF_VARS_4M.fd", f"{work}/vars.fd")
        cmd += ["-drive", f"if=pflash,format=raw,unit=0,readonly=on,file={OVMF}/OVMF_CODE_4M.fd",
                "-drive", f"if=pflash,format=raw,unit=1,file={work}/vars.fd"]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    text, start, stage, asked = "", time.monotonic(), 0, 0
    s = socket.socket(socket.AF_UNIX)
    try:
        while not os.path.exists(sock) and proc.poll() is None:
            time.sleep(0.1)
        s.connect(sock)
        s.settimeout(1)
        while time.monotonic() - start < timeout and proc.poll() is None:
            try:
                data = s.recv(65536)
                if not data:
                    break
                text += data.decode("utf-8", "replace")
            except socket.timeout:
                pass
            if stop and time.monotonic() - start > 60 and "Linux version" not in text and "Booting" not in text:
                return False, text              # healthy guests start their kernel within seconds
            if stop and stage == 0 and re.search(stop, text):
                return False, text
            if phrase and text.count("Please unlock disk") > asked:
                asked += 1
                time.sleep(1)
                s.sendall(phrase.encode() + b"\n")
            if stage == 0 and " login: " in text:
                if not seed:
                    return True, text
                time.sleep(2)
                s.sendall(b"root\n")
                stage = 1
            elif stage == 1 and "Password: " in text:
                s.sendall(b"guest\n")
                stage = 2
            elif stage == 2 and "root@guest" in text:
                s.sendall(b"journalctl --flush; sync; systemctl poweroff\n")
                stage = 3
        return stage == 3 and proc.wait(30) == 0, text
    finally:
        s.close()
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    ok, log = boot(sys.argv[2], sys.argv[3], seed=sys.argv[1] == "seed")
    if not ok:
        print(log[-1500:])
    print(f"{sys.argv[1]} {sys.argv[2]}: {'ok' if ok else 'FAILED'}")
    sys.exit(0 if ok else 1)
