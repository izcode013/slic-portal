"""Golden ladder checks for Proficy blocks imported from the stored grid."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "plc_programs" / "samples" / "Akita28_Hydraulics_v108.zip"
GOLDEN = ROOT / "tests" / "golden" / "ladder"


def _sample_ir():
    from slicbot.importers import proficy as proficy_imp

    if not SAMPLE.is_file():
        pytest.skip("Akita28_Hydraulics_v108.zip is not in plc_programs/samples")
    with zipfile.ZipFile(SAMPLE) as archive:
        name = next(n for n in archive.namelist() if n.lower().endswith(".swxcf"))
        return proficy_imp.ir_from_swxcf(archive.read(name), file_name=name)


def _rung(block: dict, number: int) -> dict:
    for network in block.get("networks") or []:
        if int(network.get("number") or 0) == number:
            return network
    raise AssertionError(f"{block.get('key')} has no rung {number}")


def _functions(network: dict) -> list[dict]:
    return [e for e in (network.get("elements") or []) if e.get("type") == "function"]


def _pin_matches(pin: dict, expected: dict) -> bool:
    if pin.get("pin") != expected.get("pin"):
        return False
    operand = pin.get("operand") or {}
    if "tag" in expected and operand.get("tag") != expected["tag"]:
        return False
    if "literal" in expected and str(operand.get("literal")) != str(expected["literal"]):
        return False
    if "address" in expected and (operand.get("address") or "") != expected["address"]:
        return False
    return True


def _assert_function(actual: dict, expected: dict, block: str, number: int) -> None:
    assert actual.get("instruction") == expected["instruction"], (block, number, actual.get("instruction"))
    if "col" in expected:
        assert actual.get("col") == expected["col"], (block, number, actual.get("col"), expected["col"])
    if "row" in expected:
        assert actual.get("row") == expected["row"], (block, number, actual.get("row"), expected["row"])
    if "params" in expected:
        assert actual.get("params") == expected["params"], (block, number, actual.get("params"))
    pins = actual.get("pins") or []
    for want in expected.get("pins") or []:
        assert any(_pin_matches(pin, want) for pin in pins), (block, number, want, pins)


def _check_file(path: Path, ir: dict) -> None:
    expected = json.loads(path.read_text(encoding="utf-8"))
    block = next(b for b in ir["blocks"] if b.get("key") == expected["block"])
    if "layout_source" in expected:
        assert block.get("layout_source") == expected["layout_source"]
    if "warning" in expected:
        assert block.get("warning") == expected["warning"]
    if "grid" in expected:
        assert block.get("grid") == expected["grid"]
    for want in expected.get("rungs") or []:
        network = _rung(block, want["number"])
        assert network.get("kind") == want["kind"], (expected["block"], want["number"], network.get("kind"))
        if "text" in want:
            assert (network.get("text") or "") == want["text"]
        if "text_startswith" in want:
            assert (network.get("text") or "").startswith(want["text_startswith"])
        functions = _functions(network)
        for item in want.get("functions") or []:
            match = next(
                (
                    fn
                    for fn in functions
                    if fn.get("instruction") == item["instruction"]
                    and ("col" not in item or fn.get("col") == item["col"])
                    and ("row" not in item or fn.get("row") == item["row"])
                ),
                None,
            )
            assert match is not None, (expected["block"], want["number"], item)
            _assert_function(match, item, expected["block"], want["number"])
        for item in want.get("contacts") or []:
            found = [
                e
                for e in (network.get("elements") or [])
                if e.get("type") == "contact"
                and e.get("tag") == item.get("tag")
                and e.get("kind") == item.get("kind")
            ]
            assert found, (expected["block"], want["number"], item)
            if "col" in item:
                assert found[0].get("col") == item["col"]
            if "connect" in item:
                assert found[0].get("connect") == item["connect"]
        for item in want.get("coils") or []:
            found = [
                e
                for e in (network.get("elements") or [])
                if e.get("type") == "coil" and e.get("tag") == item.get("tag")
            ]
            assert found, (expected["block"], want["number"], item)
            if "col" in item:
                assert found[0].get("col") == item["col"]
        for item in want.get("wires") or []:
            found = [
                e
                for e in (network.get("elements") or [])
                if e.get("type") == "wire" and e.get("row") == item.get("row") and e.get("col") == item.get("col")
            ]
            assert found, (expected["block"], want["number"], item)
            if "connect" in item:
                assert found[0].get("connect") == item["connect"]
    counts = expected.get("counts") or {}
    elements = [e for n in block.get("networks") or [] for e in (n.get("elements") or [])]
    if "contact_NO" in counts:
        assert sum(1 for e in elements if e.get("type") == "contact" and e.get("kind") == "NO") == counts["contact_NO"]
    if "contact_NC" in counts:
        assert sum(1 for e in elements if e.get("type") == "contact" and e.get("kind") == "NC") == counts["contact_NC"]
    if "coil" in counts:
        assert sum(1 for e in elements if e.get("type") == "coil") == counts["coil"]


@pytest.fixture(scope="module")
def sample_ir():
    return _sample_ir()


def test_ladder_golden_files(sample_ir):
    files = sorted(GOLDEN.glob("*/*/*.json"))
    assert files, "no golden ladder files"
    for path in files:
        _check_file(path, sample_ir)


def test_aa_hydraulics_addressing_golden(sample_ir):
    _check_file(GOLDEN / "proficy" / "Akita28_Hydraulics_v108" / "AAHydraulicsAddressing.json", sample_ir)


def test_pulldown_golden(sample_ir):
    _check_file(GOLDEN / "proficy" / "Akita28_Hydraulics_v108" / "PullDown.json", sample_ir)


def test_breakout_golden(sample_ir):
    _check_file(GOLDEN / "proficy" / "Akita28_Hydraulics_v108" / "BreakOut.json", sample_ir)
    block = next(b for b in sample_ir["blocks"] if b.get("key") == "BreakOut")
    rung = _rung(block, 7)
    names = [fn.get("instruction") for fn in _functions(rung)]
    assert names == ["ADD_INT", "DIV_INT", "MUL_INT"]
    div = next(fn for fn in _functions(rung) if fn.get("instruction") == "DIV_INT")
    mul = next(fn for fn in _functions(rung) if fn.get("instruction") == "MUL_INT")
    assert any(str((pin.get("operand") or {}).get("literal")) == "6" for pin in div.get("pins") or [])
    assert any(str((pin.get("operand") or {}).get("literal")) == "10" for pin in mul.get("pins") or [])
    makeup = next(b for b in sample_ir["blocks"] if b.get("key") == "MakeUp")
    assert makeup.get("layout_source") == "exact"
    assert makeup.get("warning") == "cross-reference out of date: validate the project in Machine Edition"
    from slicbot import ladder

    html, _height = ladder.sheet_html({}, "BreakOut", ir=sample_ir, view="grid")
    assert "cross-reference out of date: validate the project in Machine Edition" in html
    assert "Approximate layout" not in html
    assert "DIV_INT" in html


def test_stale_xref_rule_keeps_other_mismatches_approximate():
    from slicbot.ladder_gates import _check_xref

    known = {
        "type": "function",
        "instruction": "DIV_INT",
        "instruction_id": 51,
        "instruction_known": True,
        "pins": [{"operand": {"literal": "6"}}],
    }
    unknown = {
        "type": "function",
        "instruction": "unsupported: head 2 ID_999",
        "instruction_id": 999,
        "instruction_known": False,
        "pins": [],
    }
    add = {
        "type": "function",
        "instruction": "ADD_INT",
        "instruction_id": 45,
        "instruction_known": True,
        "pins": [{"operand": {"tag": "BO_MaxPressureCommand"}}],
    }

    def block_with(elements, xref_ops, xref_args):
        return {
            "networks": [{"number": 7, "kind": "logic", "elements": elements}],
            "xref": {"7": [{"op": op, "args": args} for op, args in zip(xref_ops, xref_args)]},
        }

    ok, _detail, warning = _check_xref(
        block_with([add, known], ["ADD_INT"], [["BO_MaxPressureCommand", "6"]])
    )
    assert ok and warning

    ok, _detail, warning = _check_xref(
        block_with([add, unknown], ["ADD_INT"], [["BO_MaxPressureCommand"]])
    )
    assert not ok and not warning

    ok, _detail, warning = _check_xref(
        block_with([add], ["ADD_INT", "MUL_INT"], [["BO_MaxPressureCommand"], []])
    )
    assert not ok and not warning

    ok, _detail, warning = _check_xref(
        block_with([add, known], ["ADD_INT"], [["BO_MaxPressureCommand"]])
    )
    assert not ok and not warning


def test_grid_renderer_draws_aa_and_pulldown(sample_ir):
    from slicbot import ladder

    html, _height = ladder.sheet_html({}, "AAHydraulicsAddressing", ir=sample_ir, view="grid")
    assert "MOVE_INT" in html
    assert "AI1006" in html
    assert "%AI1006" in html
    assert "Pressure Tranducer Inputs" in html
    assert "grid-sheet" in html
    pull, _height = ladder.sheet_html({}, "PullDown", ir=sample_ir, view="grid")
    assert "SCALE_INT" in pull
    assert "PD_Enable" in pull
    assert "Approximate layout" not in pull


def test_tia_sheet_stays_on_branch_drawing():
    from slicbot import ladder, logic_ir

    samples = ROOT / "docs" / "samples"
    if not samples.is_dir():
        pytest.skip("docs/samples missing")
    ir = logic_ir.from_openness_folder(samples)
    key = "TP1" if logic_ir.block_for_sheet(ir, "TP1") else (ir["blocks"][0]["key"] if ir.get("blocks") else "")
    if not key:
        pytest.skip("no TIA block")
    html, _height = ladder.sheet_html({}, key, ir=ir, view="grid")
    assert 'class="grid-sheet"' not in html
    assert 'class="network"' in html
