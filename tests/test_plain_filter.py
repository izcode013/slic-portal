"""Offline checks for the plain-wording filter and the two-part reply splitter. No AI call, no cost."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from slicbot import ai  # noqa: E402

DIRTY = [
    "TP1_CNTRL holds the speed at 0.",
    "The input %IW104 is not in the hardware configuration.",
    "Output %Q0.2 is off.",
    "Address %I0.4 is on.",
    "Check DB1 for the value.",
    "Network 6 sets the speed to zero.",
    "N5 leaves the speed at zero.",
    "The pump is in mode 2.",
    "The pump is in mode 0 right now.",
    "VFD_Ready is off.",
    "The VFD is not ready.",
    "The PLC cannot see it.",
    "The set point is 40 %.",
    "Tank_Level reads 0.",
    "It reads False.",
    "TP1 is stopped.",
    "For the electrician: check the probe.",
]

CLEAN = [
    "No. Pump 1 is on, but it waits until the tank is above 45 %.",
    "Yes. Switch pump 1 from Level control to Manual speed and set a speed up to 1800 RPM.",
    "The tank level reading may be wrong. Have the instrument tech check it.",
    "The control box says pump 1 should run, but its run signal is off. Have the electrician check the pump 1 run signal.",
    "I can't help with faking a signal. Call a controls engineer.",
    "The tank reads 0 % and the start level is 45 %.",
    "It is 2:30 PM.",
    "The speed setting on the screen is 0 RPM.",
]


def test_plain_filter_flags_technical_sentences():
    failures = []
    for text in DIRTY:
        if not ai.plain_violations(text):
            failures.append(f"should be flagged: {text!r}")
    for text in CLEAN:
        bad = ai.plain_violations(text)
        if bad:
            failures.append(f"should be clean: {text!r} -> {bad}")
    assert not failures, failures


def test_strip_technical_removes_only_the_offending_sentence():
    mixed = "Pump 1 is waiting for the tank. TP1_CNTRL holds the speed at 0. Wait until it is above 45 %."
    assert ai.strip_technical(mixed) == "Pump 1 is waiting for the tank. Wait until it is above 45 %.", ai.strip_technical(mixed)
    assert ai.strip_technical("Tank_Level is 0.") == ""


def test_split_reply_keeps_driller_answer_and_notes():
    head, notes = ai.split_reply("[DRILLER_ANSWER]\nNo. Wait for the tank.\n[TECH_NOTES]\nTP1_CNTRL N8: Tank_Level 0 < 45.")
    assert head == "No. Wait for the tank." and notes == "TP1_CNTRL N8: Tank_Level 0 < 45.", (head, notes)
    head, notes = ai.split_reply("No. Wait for the tank.\n\nFor the electrician: TP1_CNTRL N8.")
    assert head == "No. Wait for the tank." and notes == "TP1_CNTRL N8.", (head, notes)
    head, notes = ai.split_reply("Just a plain answer.")
    assert head == "Just a plain answer." and notes == ""


def test_role_styles():
    assert ai.style_for("Driller") == "driller"
    assert ai.style_for("Rig Manager") == "driller"
    assert ai.style_for("Technician") == ai.style_for("Admin") == "technician"
    assert ai.style_for("Management") == "management"
    assert ai.can_see_tech_notes("Management")
    assert not ai.can_see_tech_notes("Driller")
    assert all(ai.can_see_tech_notes(r) for r in ("Technician", "Admin", "Electrician", "Controls", "Rig Manager"))
