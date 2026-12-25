"""Repairs every broken disk of the matrix and checks what that did to it.

For each case: diagnose, repair a copy-on-write trial, write it, then check that
  * the fault is gone, or that a fault we can't repair is refused with a reason
  * no file was lost or changed that the repair had no business with
  * undo brings back the broken disk, byte for byte
Repaired Linux disks are kept in /fixtures/repaired for test_repaired_boots.py.
"""
import hashlib
import json
import os
import re
import subprocess

import pytest

from cases import CASES, REPAIR, base_image, loop_nodes, make
from disk import Image, sh

if os.geteuid() != 0 or not os.path.exists("/fixtures/uefi.raw"):
    pytest.skip("needs root and the guest disks in /fixtures", allow_module_level=True)

loop_nodes()
KEEP = "/fixtures/repaired"
LIVE = "/fixtures/live"
os.environ.setdefault("REVIVE_LIVE_ROOT", LIVE)

# What a repair may change. Everything else must stay exactly as it was.
MAY_CHANGE = {
    "fs.": r"lost\+found",
    "disk.": r"^(boot/|EFI/|var/lib/(grub|shim))",
    "uefi.": r"^(boot/|EFI/|var/lib/(grub|shim))",
    "linux.fstab": r"^etc/fstab$",
    "linux.boot": r"^(boot/|EFI/|etc/fstab$)",
    "linux.grub": r"^(boot/|EFI/|var/lib/(grub|shim))",
    "linux.bootloader": r"^(boot/|EFI/|var/lib/(grub|shim))",
    "linux.initramfs": r"^(boot/|var/lib/initramfs-tools/)",
    "linux.kernel": r"^(boot/|usr/lib/modules/|var/lib/(initramfs-tools|dpkg)/)",
    "linux.modules": r"^(boot/|usr/lib/modules/|var/lib/(initramfs-tools|dpkg)/)",
    "linux.init": r"^usr/(lib|lib64|sbin|bin)/",
    "linux.packages": r"^(var/lib/dpkg/|var/log/|var/cache/)",
    "win.driver": r"config/SYSTEM$",
    "win.registry": r"config/(SYSTEM|SOFTWARE)",
    "win.bcd": r"^(EFI/|Boot/|bootmgr$|BOOTNXT$)",
    "win.bootmgr": r"^(EFI/|Boot/|bootmgr$|BOOTNXT$)",
    "win.loader": r"^(EFI/Microsoft/Boot/BCD|Windows/(System32|WinSxS/.*)/winload\.(efi|exe))$",
    "win.system_files": r"^Windows/(System32|WinSxS/.*)/(ntoskrnl\.exe|ntdll\.dll)$",
}


@pytest.fixture(scope="session", autouse=True)
def bases():
    import fcntl
    with open("/tmp/bases.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for name in ("winuefi", "winbios"):
            base_image(name)
        if not os.path.exists(f"{LIVE}/boot"):          # stands in for the running SystemRevive
            sh("mkdir", "-p", LIVE)
            sh("tar", "-C", LIVE, "-xf", "/fixtures/root.tar", "--exclude=./dev/*")
        os.makedirs(KEEP, exist_ok=True)


def digest(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def files(path, keys=None):
    """{(partition start, file): content hash} of everything that can be opened."""
    from revive.runner import Runner
    from revive.storage import Storage
    st, out = Storage(Runner(), [path], keys=keys), {}
    try:
        st.discover()
        st.mount_all()
        for v in st.volumes:
            if not v.root:
                continue
            for base, _, names in os.walk(v.root.path):
                for n in names:
                    p = os.path.join(base, n)
                    rel = os.path.relpath(p, v.root.path)
                    try:
                        data = os.readlink(p).encode() if os.path.islink(p) else open(p, "rb").read()
                    except OSError:
                        continue
                    out[v.fs.type == "vfat", v.name if not v.part else v.part.start, rel] = hashlib.md5(data).hexdigest()
    finally:
        st.close()
    return out


@pytest.mark.parametrize("c", CASES, ids=lambda c: c.id)
def test_repair(c, tmp_path):
    from revive import repair, undo
    from revive.scan import Scan
    disk = make(c, str(tmp_path / "disk.raw"))
    broken, before = digest(disk), files(disk)
    scan = Scan(images=[disk], firmware=c.firmware).run()
    want = REPAIR.get(c.id, "auto") if c.expect else "none"

    trial = repair.try_repairs(scan)
    shown = "\n".join(repair.describe(trial) + [f"   not repaired: {x['id']}: {x['why']}" for x in trial.failed] + [trial.problem])
    record = {"id": c.id, "steps": [[s.cause, s.risk] for s in trial.steps], "failed": trial.failed, "want": want, "text": shown}
    try:
        with open(f"{KEEP}/{c.id}.json", "w") as f:
            json.dump(record, f, indent=1)
        print(shown)
        assert digest(disk) == broken, "trying a repair changed the disk"
        fixed = c.expect in [s.cause for s in trial.steps]
        if want in ("no", "none"):
            assert not fixed, shown
            assert want == "none" or any(x["id"] == c.expect and x["why"] for x in trial.failed), shown
            if want == "none":
                assert not trial.steps, shown
        else:
            assert fixed, shown
            assert want == "partly" or (trial.risk == 3) == (want == "ask"), f"risk {trial.risk}\n{shown}"
        if not trial.steps:
            return
        session = repair.commit(trial, str(tmp_path / "undo"))
    finally:
        trial.close()

    data = Scan(images=[disk], firmware=c.firmware).run().to_dict()
    left = [(f["id"], f["detail"]) for f in data["findings"] if f["severity"] == "critical"]
    refused = {x["id"] for x in trial.failed}
    assert not [x for x in left if x[0] not in refused] and (not left or want in ("no", "partly")), left

    after, allowed = files(disk), re.compile("|".join(
        p for s in trial.steps for k, p in MAY_CHANGE.items() if s.cause.startswith(k)) or "$^")
    if any("hibernated" in w for s in trial.steps for w in s.warnings):
        allowed = re.compile(allowed.pattern + r"|^hiberfil\.sys$")        # the user agreed to this
    lost = [k for k in before if k not in after and not allowed.search(k[2])]
    changed = [k for k in before if k in after and after[k] != before[k] and not allowed.search(k[2])]
    assert not lost and not changed, f"lost {lost[:5]} changed {changed[:5]}"

    if not c.base.startswith("win") and c.stops is not None and want != "no":
        subprocess.run(["cp", "--sparse=always", disk, f"{KEEP}/{c.id}.raw"], check=True)
    undo.Session.load(session.folder).undo(undo.disk_list([disk]))
    assert digest(disk) == broken, "undo didn't restore the disk exactly"
