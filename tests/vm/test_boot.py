"""Phase 0 exit check: the ISO boots as a USB stick on every firmware setup
(PLAN.md §15) and reports the right firmware and Secure Boot state."""
import os

import pytest

from firmware import VARIANTS
from qemu import boot


@pytest.mark.parametrize("variant", VARIANTS, ids=[v.name for v in VARIANTS])
def test_boot(variant, iso, runs_dir):
    workdir = os.path.join(runs_dir, variant.name)
    result = boot(variant, iso, workdir, stop_on_reject=not variant.expect_boot)
    fallback = " (KVM failed, reran with TCG)" if result.kvm_fallback else ""
    print(f"{variant.name}: booted={result.booted} accel={result.accel}{fallback} "
          f"{result.seconds:.0f}s {result.fields}")
    assert not result.hypervisor_failure, "QEMU/KVM failed; see qemu-stderr.txt in " + workdir
    detail = (f"{variant.note}\nafter {result.seconds:.0f}s, serial log {result.serial_log}:\n"
              f"{result.tail()}")

    if not variant.expect_boot:
        assert not result.booted, "firmware should have refused the boot loader\n" + detail
        assert result.rejected, "no Secure Boot rejection message seen\n" + detail
        return

    assert result.booted, "no REVIVE-STATUS line on the serial console\n" + detail
    f = result.fields
    assert f["firmware"] == variant.firmware, detail
    expected_sb = ("on" if variant.secure_boot else "off") if variant.firmware == "uefi" else "n/a"
    assert f["secureboot"] == expected_sb, detail
    assert f["mode"] == "auto", "default boot entry must be Automatic\n" + detail
