"""Take pictures of the console: screens.py ISO DISK OUTDIR [key ...]

Boots the ISO next to DISK, waits for the diagnosis, saves a screenshot, then
presses each key (QEMU names: ret, down, esc, s ...; "wait" = 10 seconds) and saves one more each.
"""
import os
import re
import socket
import subprocess
import sys
import time

from firmware import by_name
from qemu import build_command


def main(iso, disk, out, keys):
    os.makedirs(out, exist_ok=True)
    log, sock = f"{out}/serial.log", "/tmp/mon"
    cmd = build_command(by_name("bios"), iso, None, log, internal_disk=disk)
    cmd[cmd.index("-monitor") + 1] = f"unix:{sock},server=on,wait=off"
    cmd = [c + ",snapshot=on" if c.endswith(disk) else c for c in cmd]
    p = subprocess.Popen(cmd)
    try:
        for _ in range(150):
            time.sleep(1)
            if os.path.exists(log) and re.search("REVIVE-DIAG", open(log, errors="replace").read()):
                break
        m = socket.socket(socket.AF_UNIX)
        m.connect(sock)
        for i, key in enumerate([None, *keys]):
            if key == "wait":
                time.sleep(10)
            elif key:
                m.sendall(f"sendkey {key}\n".encode())
            time.sleep(2)
            m.sendall(f"screendump {out}/screen{i}.ppm\n".encode())
            time.sleep(1)
        print(re.findall("REVIVE-(?:FINDING|SAVE|DIAG).*", open(log, errors="replace").read()))
    finally:
        p.kill()


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4:])
