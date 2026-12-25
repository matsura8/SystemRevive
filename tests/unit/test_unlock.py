"""Recovery keys as people type them, and rules that keep keys and drives safe."""
import pytest

from revive.runner import NotAllowed, RepairRunner, Runner, check_allowed
from revive.unlock import parse_dump, parse_table, tidy

GOOD = "-".join(f"{n * 11:06d}" for n in (1, 65535, 777, 40000, 12345, 0, 54321, 9))


@pytest.mark.parametrize("typed", [GOOD, GOOD.replace("-", ""), GOOD.replace("-", " "), f"  {GOOD} ", GOOD.replace("-", "\u2013")])
def test_recovery_key_in_any_form(typed):
    assert tidy("bitlocker", typed) == (GOOD, "")


def test_typing_mistakes_are_named():
    groups = GOOD.split("-")
    groups[2], groups[5] = "008548", "999999"
    key, wrong = tidy("bitlocker", "-".join(groups))
    assert not key and "block 3 and 6 (008548, 999999)" in wrong
    assert "This one has 47" in tidy("bitlocker", GOOD.replace("-", "")[:-1])[1]


def test_passwords_stay_as_typed():
    assert tidy("bitlocker", "My pass-word 1") == ("My pass-word 1", "") and tidy("bitlocker", "12345678") == ("12345678", "")
    assert tidy("luks", " spaces count ") == (" spaces count ", "") and tidy("luks", GOOD) == (GOOD, "")
    assert tidy("luks", "")[1] and tidy("bitlocker", " ")[1]


DUMP = """Info for BITLK device /dev/loop2.
Version:      \t2
GUID:         \tf51df622-f653-4c35-b834-06f89cc960ea
Description:  \tMYPC Windows 12/23/2026

Keyslots:
 0: VMK
\tGUID:       \t35310dfc-e176-4d69-b760-68b5a21e16c1
\tProtection: \tVMK protected with recovery passphrase
\tSalt:       \ta0
 1: VMK
\tGUID:       \t6f31dcad-63b8-409e-9a22-6b0dd5ae6001
\tProtection: \tVMK protected with %s
"""


def test_reading_what_a_drive_wants():
    c = parse_dump(DUMP % "passphrase")
    assert (c.id, c.label) == ("f51df622-f653-4c35-b834-06f89cc960ea", "MYPC Windows 12/23/2026")
    assert c.key_ids == ["35310DFC-E176-4D69-B760-68B5A21E16C1"] and c.password and not c.free
    assert parse_dump(DUMP % "clear key").free and not parse_dump(DUMP % "TPM").password
    assert parse_dump(DUMP % "TPM").tpm and parse_dump(DUMP % "TPM and PIN").tpm and not c.tpm
    assert parse_dump("").key_ids == []


@pytest.mark.parametrize("argv", [
    ("cryptsetup", "open", "--type", "bitlk", "/dev/x", "n"), ("cryptsetup", "luksFormat", "/dev/x"),
    ("cryptsetup", "reencrypt", "/dev/x"), ("cryptsetup", "open", "--readonly", "--persistent", "/dev/x", "n"),
    ("cryptsetup", "luksAddKey", "--readonly", "/dev/x"), ("dislocker", "-c", "-V", "/dev/x", "--", "/m")])
def test_encryption_tools_can_only_read(argv):
    with pytest.raises(NotAllowed):
        check_allowed(argv)


def test_a_key_is_not_recorded():
    r = Runner()
    r.check = lambda argv: None
    assert r.run("cat", secret="topsecret").out == "topsecret"
    assert "topsecret" not in str(r.log)


@pytest.mark.parametrize("argv", [
    ("cryptsetup", "luksFormat", "/dev/null"), ("cryptsetup", "luksAddKey", "/dev/null"), ("cryptsetup", "erase", "/dev/null"),
    ("cryptsetup", "open", "--type", "luks", "/dev/zero", "x"), ("cryptsetup", "open", "--allow-discards", "/dev/null", "x"),
    ("cryptsetup", "close", "somebody-elses"), ("dmsetup", "remove", "x"), ("dmsetup", "table", "--showkeys", "x")])
def test_repairs_cannot_change_keys_or_other_drives(argv):
    with pytest.raises(NotAllowed):
        RepairRunner(["/dev/null"]).check(argv)


def test_repairs_may_open_the_trial_copy():
    RepairRunner(["/dev/null"]).check(("cryptsetup", "open", "--type", "luks", "--key-file=-", "/dev/null", "x"))


def test_what_a_mapping_is_made_of():
    assert parse_table("0 16 crypt aes-xts-plain64 :64:logon:x 0 7:3 67712 1 sector_size:512\n16 128 zero \n"
                       "144 2048 linear 254:15 2048\n") == [
        (0, 8192, "crypt", "7:3", 67712 * 512), (8192, 65536, "zero", "", 0), (144 * 512, 1 << 20, "linear", "254:15", 1 << 20)]
