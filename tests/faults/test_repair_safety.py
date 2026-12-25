"""What happens to the disk when a repair goes wrong half way."""
import os
import subprocess
import sys
import threading
import time

import pytest

from cases import CASES, loop_nodes, make
from disk import Image, sh

if os.geteuid() != 0 or not os.path.exists("/fixtures/bios.raw"):
    pytest.skip("needs root and the guest disks in /fixtures", allow_module_level=True)

from revive import repair, undo                 # noqa: E402
from revive.scan import Scan                    # noqa: E402
from test_repair import LIVE, bases, digest     # noqa: E402,F401

loop_nodes()


@pytest.fixture
def broken(tmp_path):
    c = next(c for c in CASES if c.id == "three-faults-at-once-bios")
    disk = make(c, str(tmp_path / "disk.raw"))
    yield disk, digest(disk), str(tmp_path / "undo")


def tried(disk):
    trial = repair.try_repairs(Scan(images=[disk], firmware="bios").run())
    assert len(trial.steps) >= 2, trial.failed
    return trial


def undo_all(base, disk):
    s = undo.sessions(base)[0]
    s.undo(undo.disk_list([disk]))
    return s


@pytest.mark.parametrize("writes", [0, 1, 7, 40])
def test_power_loss_while_writing(broken, writes):
    disk, before, base = broken
    trial = tried(disk)
    pid = os.fork()
    if pid == 0:
        real, count = undo._Target.write, [0]

        def write(self, off, data):
            if count[0] == writes:
                os.pwrite(self.fd, bytes(data[:512]), off)      # torn: only the first sector arrived
                os._exit(9)
            count[0] += 1
            real(self, off, data)
        undo._Target.write = write
        repair.commit(trial, base)
        os._exit(0)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 9, "the repair was over before the power loss"
    trial.close()
    s = undo.sessions(base)[0]
    assert s.interrupted and (writes == 0 or digest(disk) != before)
    undo_all(base, disk)
    assert digest(disk) == before


def test_power_loss_while_undoing(broken):
    disk, before, base = broken
    trial = tried(disk)
    repair.commit(trial, base)
    pid = os.fork()
    if pid == 0:
        real, count = undo._Target.write, [0]

        def write(self, off, data):
            if count[0] == 5:
                os._exit(9)
            count[0] += 1
            real(self, off, data)
        undo._Target.write = write
        undo_all(base, disk)
        os._exit(0)
    assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 9
    assert undo.sessions(base)[0].interrupted
    undo_all(base, disk)
    assert digest(disk) == before


def test_write_error_puts_everything_back(broken, monkeypatch):
    disk, before, base = broken
    trial = tried(disk)
    real, count = undo._Target.write, [0]

    def write(self, off, data):
        count[0] += 1
        if count[0] == 6:
            raise OSError(5, "Input/output error")
        real(self, off, data)
    monkeypatch.setattr(undo._Target, "write", write)
    with pytest.raises(undo.CannotWrite, match="old contents were put back"):
        repair.commit(trial, base)
    trial.close()
    assert digest(disk) == before


def test_no_room_for_the_backup(broken, monkeypatch):
    disk, before, base = broken
    trial = tried(disk)
    monkeypatch.setattr(undo.shutil, "disk_usage", lambda p: type("U", (), {"free": 1000})())
    with pytest.raises(undo.CannotWrite, match="free space"):
        repair.commit(trial, base)
    trial.close()
    assert digest(disk) == before


def test_damaged_backup_is_never_written_back(broken):
    disk, before, base = broken
    repair.commit(tried(disk), base)
    repaired = digest(disk)
    with open(os.path.join(undo.sessions(base)[0].folder, "disk-0.old"), "r+b") as f:
        f.seek(5000)
        f.write(b"\xff" * 100)
    with pytest.raises(undo.CannotWrite, match="damaged"):
        undo_all(base, disk)
    assert digest(disk) == repaired


def test_undo_is_refused_after_the_disk_was_used(broken):
    disk, before, base = broken
    repair.commit(tried(disk), base)
    with Image(disk).mounted(1) as d:
        with open(f"{d}/home/new-file", "w") as f:
            f.write("written after the repair")
    used = digest(disk)
    with pytest.raises(undo.CannotWrite, match="was used since"):
        undo_all(base, disk)
    assert digest(disk) == used


def test_failing_disk_is_left_alone(broken):
    from revive import causes
    disk, before, base = broken
    scan = Scan(images=[disk], firmware="bios").run()
    name = next(i for i in repair.FAILING if i in causes.CAUSES)
    scan.add(name, target=scan.storage.disks[0].name, disk=scan.storage.disks[0])
    trial = repair.try_repairs(scan)
    trial.close()
    assert not trial.steps and any("failing" in x["why"] for x in trial.failed)
    assert digest(disk) == before


def test_automatic_mode_never_takes_the_risky_way(tmp_path):
    c = next(c for c in CASES if c.id == "gpt-both-zeroed")
    disk = make(c, str(tmp_path / "disk.raw"))
    trial = repair.try_repairs(Scan(images=[disk], firmware=c.firmware).run(), max_risk=2)
    trial.close()
    assert not trial.steps and any("explicit OK" in x["why"] for x in trial.failed)


def test_command_line(broken):
    """trial changes nothing; --yes repairs; undo restores."""
    disk, before, base = broken
    def revive(*args):
        return subprocess.run([sys.executable, "-m", "revive", *args], capture_output=True, text=True,
                              cwd="/src", env={**os.environ, "REVIVE_LIVE_ROOT": LIVE})
    r = revive("repair", "--image", disk, "--firmware", "bios", "--trial")
    assert r.returncode == 0 and "trial copy" in r.stdout, r.stdout + r.stderr
    assert digest(disk) == before
    r = revive("repair", "--image", disk, "--firmware", "bios", "--yes", "--backup", base)
    assert r.returncode == 0 and "Repairs that were made" in r.stdout, r.stdout + r.stderr
    assert digest(disk) != before
    r = revive("undo", "--backup", base, "--image", disk)
    assert r.returncode == 0, r.stdout + r.stderr
    assert digest(disk) == before


def test_drive_in_use_for_a_moment(tmp_path, monkeypatch):
    """Another program has the Windows drive for itself for a second, just when the repair wants to open it."""
    c = next(c for c in CASES if c.id == "bcd-garbage-bios")
    disk, real, held = make(c, str(tmp_path / "disk.raw")), repair.Context.ntfs, []

    def ntfs(self, opts, dev, where):
        if opts.startswith("rw") and not held:
            fd = os.open(dev, os.O_RDONLY | os.O_EXCL)
            held.append(threading.Timer(1.2, os.close, [fd]))
            held[0].start()
        return real(self, opts, dev, where)
    monkeypatch.setattr(repair.Context, "ntfs", ntfs)
    trial = repair.try_repairs(Scan(images=[disk], firmware="bios").run())
    try:
        assert held and trial.steps and not trial.failed, trial.failed
    finally:
        trial.close()


def test_cleaning_up_leaves_other_loop_devices_alone(broken, tmp_path):
    """The trial's loop device is gone already, and its number belongs to somebody else."""
    disk, _, _ = broken
    trial = tried(disk)
    layer = next(iter(trial.overlay.layers.values()))
    subprocess.run(["losetup", "-d", layer.dev], check=True)
    other = tmp_path / "other.img"
    other.write_bytes(bytes(1 << 20))
    backing = f"/sys/block/{os.path.basename(layer.dev)}/loop/backing_file"
    for _ in range(100):
        if not os.path.exists(backing):
            break
        time.sleep(0.05)
    subprocess.run(["losetup", layer.dev, str(other)], check=True)
    dev = layer.dev
    try:
        trial.close()
        assert os.path.exists(backing) and open(backing).read().strip() == str(other)
    finally:
        subprocess.run(["losetup", "-d", dev], check=False)
