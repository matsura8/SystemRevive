"""Start a disk with a real Windows in QEMU.

    winvm.py setup <disk> <uefi|bios> <pictures> [seconds]   let a new Windows prepare itself (writes to the disk)
    winvm.py check <disk> <uefi|bios> <pictures>             exit 0 when Windows' services run (the disk isn't changed)

A small service in the test guest (see realwin.py) writes SIGNAL to the serial port once Windows is up.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

OVMF = "/usr/share/OVMF"
SIGNAL = "SYSTEMREVIVE-WINDOWS-IS-UP"


class Machine:
    def __init__(self, disk, firmware, write=False, secure=False, mem=4096, cpus=4, fmt="raw",
                 cpu="host,hv-relaxed,hv-vapic,hv-spinlocks=0x1fff,hv-time", stick="", once=False, board=""):
        """board: a folder with the PC's TPM and its firmware settings, made if it doesn't exist. Like the disk, it only changes with write."""
        self.work, self.tpm = tempfile.mkdtemp(), None
        if board:
            os.makedirs(board, exist_ok=True)
            self.board = board if write else shutil.copytree(board, f"{self.work}/board")
        self.serial = f"{self.work}/serial.txt"
        cmd = ["qemu-system-x86_64", "-machine", "q35,smm=on", "-accel", "kvm",
               "-cpu", cpu,
               "-m", str(mem), "-smp", str(cpus), "-display", "none", "-vga", "std", "-nic", "none",
               "-qmp", f"unix:{self.work}/qmp,server=on,wait=off", "-serial", f"file:{self.serial}", "-rtc", "base=localtime",
               "-drive", f"file={disk},format={fmt},if=none,id=d,cache=unsafe,snapshot={'off' if write else 'on'}",
               "-device", "ide-hd,drive=d,bus=ide.0,bootindex=0"]
        if stick:
            cmd += ["-device", "qemu-xhci,id=x", "-drive", f"file={stick},format=raw,if=none,id=s,cache=unsafe",
                    "-device", "usb-storage,bus=x.0,drive=s,removable=on"]
        cmd += ["-no-reboot"] if once else []                # ends when the guest restarts
        if firmware == "uefi":
            code, variables = ("OVMF_CODE_4M.secboot.fd", "OVMF_VARS_4M.ms.fd") if secure else ("OVMF_CODE_4M.fd", "OVMF_VARS_4M.fd")
            settings = f"{self.board if board else self.work}/vars.fd"
            if not os.path.exists(settings):
                shutil.copy(f"{OVMF}/{variables}", settings)
            cmd += ["-global", "driver=cfi.pflash01,property=secure,value=on"] if secure else []
            cmd += ["-drive", f"if=pflash,format=raw,unit=0,readonly=on,file={OVMF}/{code}",
                    "-drive", f"if=pflash,format=raw,unit=1,file={settings}"]
        if board:
            self.tpm = subprocess.Popen(["swtpm", "socket", "--tpm2", "--tpmstate", f"dir={self.board}", "--ctrl", f"type=unixio,path={self.work}/tpm"],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            while not os.path.exists(f"{self.work}/tpm"):
                assert self.tpm.poll() is None, "swtpm doesn't start"
                time.sleep(0.05)
            cmd += ["-chardev", f"socket,id=t,path={self.work}/tpm", "-tpmdev", "emulator,id=tpm,chardev=t", "-device", "tpm-crb,tpmdev=tpm"]
        with open(f"{self.work}/err", "w") as err:
            self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=err)
        self.sock = socket.socket(socket.AF_UNIX)
        for _ in range(100):
            try:
                self.sock.connect(f"{self.work}/qmp")
                break
            except OSError:
                time.sleep(0.1)
        else:
            with open(f"{self.work}/err") as err:
                raise RuntimeError(err.read())
        self.io = self.sock.makefile("rw")
        self.io.readline()
        self.ask("qmp_capabilities")

    def ask(self, what, **args):
        self.io.write(json.dumps({"execute": what, "arguments": args}) + "\n")
        self.io.flush()
        while True:
            line = self.io.readline()
            if not line:
                raise RuntimeError("the virtual machine is gone")
            answer = json.loads(line)
            if "return" in answer or "error" in answer:
                return answer

    def type(self, text):
        for c in text:
            self.ask("send-key", keys=[{"type": "qcode", "data": {"\n": "ret", "-": "minus"}.get(c, c)}])
            time.sleep(0.08)

    def picture(self, path):
        self.ask("screendump", filename=path, format="png")

    def still(self, path):
        """The picture's contents, to see whether anything on the screen moves."""
        self.picture(path)
        with open(path, "rb") as f:
            return f.read()

    def text(self):
        try:
            with open(self.serial, "rb") as f:
                return f.read().decode("latin-1")
        except OSError:
            return ""

    def off(self, wait=120):
        """Press the power button, and wait until Windows has shut down."""
        end = time.monotonic() + wait
        while time.monotonic() < end and self.proc.poll() is None:
            try:
                self.ask("system_powerdown")
            except (RuntimeError, OSError, ValueError):
                break
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                pass
        return self.proc.poll() is not None

    def close(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()
        self.sock.close()
        if self.tpm:
            try:
                self.tpm.wait(5)                             # it ends with the PC
            except subprocess.TimeoutExpired:
                self.tpm.kill()
                self.tpm.wait()
        shutil.rmtree(self.work, ignore_errors=True)


def boot(disk, firmware, pictures, timeout=150, **how):
    """(did Windows come up, seconds)"""
    os.makedirs(os.path.dirname(pictures) or ".", exist_ok=True)
    vm, start = Machine(disk, firmware, **how), time.monotonic()
    try:
        up = False
        while time.monotonic() - start < timeout and vm.proc.poll() is None and not up:
            time.sleep(1)
            up = SIGNAL in vm.text()
        if vm.proc.poll() is None:
            vm.picture(pictures + ".png")
        return up, round(time.monotonic() - start)
    finally:
        vm.close()


def setup(disk, firmware, pictures, limit):
    vm = Machine(disk, firmware, write=True, mem=8192, cpus=8)
    start, n = time.monotonic(), 0
    try:
        while time.monotonic() - start < limit and vm.proc.poll() is None and not os.path.exists(pictures + ".stop"):
            time.sleep(10)
            n += 1
            try:
                vm.picture(f"{pictures}-{n:02d}.png")
            except (RuntimeError, OSError):
                vm.proc.wait(20)                  # it shut down by itself, as it should
        return vm.off()
    finally:
        vm.close()


if __name__ == "__main__":
    what, disk, firmware, pictures = sys.argv[1:5]
    if what == "check":
        ok, seconds = boot(disk, firmware, pictures)
        print("up" if ok else "NOT UP", seconds)
    else:
        ok = setup(disk, firmware, pictures, float(sys.argv[5]) if len(sys.argv) > 5 else 600)
        print("shut down" if ok else "had to be stopped")
    sys.exit(0 if ok else 1)
