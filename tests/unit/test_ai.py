"""The model may be wrong, confused or misled. None of that may reach a disk or the screen."""
import json

import pytest

from revive import ai
from revive.causes import CAUSES


class Fake:
    """Answers whatever the test wants; an exception is raised instead."""

    def __init__(self, answer):
        self.answer, self.asked = answer, 0

    def ask(self, system, user, form, tokens=0):
        self.asked += 1
        self.user, self.form = user, form
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer if isinstance(self.answer, str) else json.dumps(self.answer)


def says(cause, evidence=("e1",), text="It fits.", sure="high"):
    return {"evidence": list(evidence), "explanation": text, "cause_id": cause, "confidence": sure}


def f(id, **kw):
    return {"id": id, **kw}


SAID = ai.make_case("since i cloned the disk windows shows an error", [], [])


def test_good_answer_is_used():
    a = ai.judge(SAID, Fake(says("win.bcd.wrong_device")))
    assert (a.by, a.top) == ("ai", "win.bcd.wrong_device") and len(a.hypotheses) <= 3
    assert a.recommended_playbooks == []                    # nothing was confirmed by a check
    assert not a.hypotheses[0]["confirmed"]


@pytest.mark.parametrize("bad", [
    "", "I think it's the disk", "{}", "[]", "null", "3", '{"cause_id": "fs.corrupt"}', '{"evidence": ["e1"], "explanation": "cut o',
    says("win.format_disk"), says("fs.corrupt", evidence=["e9"]), says("fs.corrupt", evidence=[]), says("fs.corrupt", sure="certain"),
    says(["fs.corrupt"]), ai.EngineError("gone"),
])
def test_bad_answers_fall_back_to_the_rules(bad):
    a = ai.judge(SAID, Fake(bad))
    assert a.by == "rules" and a.why_rules
    assert a.hypotheses == ai.by_rules(SAID).hypotheses


def test_no_model_no_evidence():
    assert ai.judge(SAID, None).by == "rules"
    a = ai.judge(ai.make_case("", [], []), Fake(says("fs.corrupt")))
    assert a.hypotheses == [] and a.top == ai.UNKNOWN


def test_model_not_asked_when_the_rules_are_sure():
    e = Fake(says("fs.corrupt"))
    a = ai.judge(ai.make_case("", [f("win.bcd.missing")], []), e)
    assert (a.by, a.top, e.asked) == ("rules", "win.bcd.missing", 0)
    assert a.recommended_playbooks == ["win.boot.rebuild_bcd"]


def test_model_cannot_overrule_a_confirmed_fault():
    case = ai.make_case("please help", [f("win.bcd.missing"), f("hw.clock_reset")], [])
    a = ai.judge(case, Fake(says("hw.clock_reset", evidence=["e3"])))
    assert [h["cause_id"] for h in a.hypotheses][:2] == ["win.bcd.missing", "hw.clock_reset"]
    a = ai.judge(case, Fake(says("unknown")))
    assert a.top == "win.bcd.missing"
    a = ai.judge(SAID, Fake(says("unknown")))
    assert a.by == "ai" and a.hypotheses == [] and a.question


def test_model_may_order_confirmed_faults():
    case = ai.make_case("", [f("linux.grub.config_missing"), f("linux.initramfs.damaged")], [])
    a = ai.judge(case, Fake(says("linux.initramfs.damaged", evidence=["e2"])))
    assert a.by == "ai" and a.top == "linux.initramfs.damaged"
    assert a.recommended_playbooks == ["linux.initramfs.rebuild", "linux.grub.config"]


@pytest.mark.parametrize("disk", ai.FIRST)
def test_failing_disk_comes_first_and_stops_repairs(disk):
    case = ai.make_case("", [f("fs.corrupt"), f(disk)], [])
    a = ai.judge(case, Fake(says("fs.corrupt")))
    assert a.top == disk and a.recommended_playbooks == []
    assert ai.by_rules(case).recommended_playbooks == []


def test_repairs_come_from_checks_not_from_the_model():
    case = ai.make_case("windows won't start", [f("fs.dirty")], [])
    a = ai.judge(case, Fake({**says("win.bcd.missing"), "recommended_playbooks": ["disk.table.search"]}))
    assert a.top == "win.bcd.missing" and a.recommended_playbooks == []


@pytest.mark.parametrize("text", [
    "Format the disk to fix it.", "Run sudo rm -rf /", "Visit https://example.test", "Use `bootrec`", "Call this phone number",
    "Delete the partition", "Turn off the check", "",
])
def test_unsafe_words_are_replaced(text):
    a = ai.judge(SAID, Fake(says("win.bcd.wrong_device", text=text)))
    assert a.hypotheses[0]["explanation"] == CAUSES["win.bcd.wrong_device"].why


def test_question_is_closed():
    e = Fake(says("fs.corrupt"))
    ai.judge(ai.make_case("odd", [f("fs.dirty")], [{"source": "log", "text": "x"}]), e)
    item = e.form["properties"]
    assert item["evidence"]["items"]["enum"] == ["e1", "e2", "e3"]
    assert set(item["cause_id"]["enum"]) == {c.id for c in CAUSES.values() if c.for_ai} | {"unknown"}


def test_logs_are_shortened_to_the_telling_lines():
    log = "\n".join(f"[    {i}.000000] usb 1-{i}: new device" for i in range(200)) + "\n[   99.1] EXT4-fs error (device sda2): bad block\x1b[2J"
    t = ai.compact(log)
    assert "EXT4-fs error" in t and len(t) < 800 and "\x1b" not in t and "[    1." not in t


def test_prompt_stays_small():
    logs = [{"source": f"log {i}", "text": "error: something failed badly in this line\n" * 5 + "x" * 5000} for i in range(3)]
    case = ai.make_case("w " * 2000, [f(c, detail="d" * 900) for c in list(CAUSES)[:20]], logs)
    assert len(ai.user_prompt(case)) < 9000
    assert len(ai.system_prompt()) < 6000


# --- how it's shown ------------------------------------------------------------------

def data(findings, answer=None, case=None):
    d = {"version": "0", "started": 0, "seconds": 1, "firmware": "uefi", "read_only": True, "notes": [], "commands": [],
         "disks": [{"name": "sda", "model": "", "size": 1, "bus": "", "driver": "", "table": "gpt", "health": {}, "volumes": []}],
         "systems": [{"kind": "windows", "name": "Windows", "volume": "sda3", "needs_uefi": True, "facts": {}}], "findings": findings}
    if answer:
        d["ai"] = ai.to_dict(answer, case)
    return d


def test_report_marks_guesses_as_guesses():
    from revive import report
    a = ai.judge(SAID, Fake(says("win.bcd.wrong_device", text="The copy has <new> IDs")))
    d = data([], a, SAID)
    assert "No check found" in report.verdict(d) and "partition that doesn't exist" in report.verdict(d)
    assert "MAYBE" in report.text(d)
    page = report.to_html(d)
    assert "which can be wrong" in page and "since i cloned" in page and "<new>" not in page
    assert any(l.startswith("REVIVE-AI: by=ai top=win.bcd.wrong_device") for l in report.serial_lines(d))


def test_a_guess_never_replaces_a_confirmed_fault_in_the_verdict():
    from revive import report
    case = ai.make_case("hm", [f("win.bcd.missing")], [])
    a = ai.judge(case, Fake(says("hw.ram.errors", evidence=["e1"])))
    d = data(case.findings, a, case)
    assert report.verdict(d) == "Most likely cause: The Windows boot configuration is missing."


def test_healthy_pc_is_no_reason_to_guess():
    assert not ai.needs_model(ai.from_scan(data([])))
    assert not ai.needs_model(ai.make_case("", [f("fs.dirty"), f("hw.battery_worn")], []))
    assert ai.needs_model(ai.make_case("", [f("linux.last_boot_failed")], []))


def test_assistant_without_a_model():
    h = ai.Assistant("none").start()
    assert h.judge(SAID).by == "rules" and "memory" in h.problem
    h.model = "/nonexistent.gguf"
    assert h.judge(SAID).by == "rules" and "couldn't be started" in h.problem
    h.close()


@pytest.mark.parametrize("said, vague", [("pc dont work pls help", True), ("it doesn't start", True), ("mein rechner startet nicht", True),
                                         ("0x7b", False), ("grub rescue>", False), ("clicking", False), ("changed raid to ahci", False)])
def test_asks_back_instead_of_guessing(said, vague):
    e = Fake(says("hw.disk.failing"))
    a = ai.judge(ai.make_case(said, [], []), e)
    assert (e.asked == 0) == vague and bool(a.question) == vague


def test_article_for_what_is_no_boot_fault():
    from revive import report
    case = ai.make_case("nothing happens when i press the power button", [], [])
    d = data([], ai.judge(case, Fake(says("unknown"))), case)
    assert "Unplug it" in report.text(d)


def test_a_typed_stop_code_outranks_the_models_idea():
    case = ai.make_case("it says 0x0000007b", [], [])
    raw = json.dumps({"evidence": ["e1"], "explanation": "The firmware is lost.", "cause_id": "uefi.no_boot_entry", "confidence": "high"})
    a = ai.validate(raw, case)
    assert [h["cause_id"] for h in a.hypotheses][:2] == ["win.driver.boot_disabled", "uefi.no_boot_entry"]
    assert a.hypotheses[0]["evidence"] == ["e1"] and not a.hypotheses[0]["confirmed"]
    # A cause the code's article names as well is the model's to choose.
    assert ai.validate(raw.replace("uefi.no_boot_entry", "win.update.pending"), case).hypotheses[0]["cause_id"] == "win.update.pending"
    assert not ai.validate(raw.replace("uefi.no_boot_entry", ai.UNKNOWN), case).hypotheses
