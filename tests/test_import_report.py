"""Import report, multi-target projects, learned instruction ids, archive-map repair."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from slicbot import import_report
from slicbot.importers import proficy

SAMPLES = Path(__file__).resolve().parents[1] / "plc_programs" / "samples"


def _akita_ir():
    z = zipfile.ZipFile(SAMPLES / "Akita28_Hydraulics_v108.zip")
    name = next(n for n in z.namelist() if n.lower().endswith(".swxcf"))
    return proficy.ir_from_swxcf(z.read(name), file_name=name)


def test_report_is_ok_for_a_clean_project():
    report = import_report.build_report(_akita_ir())
    assert report["status"] == "ok"
    assert report["summary"]["failed"] == 0 and report["summary"]["attention"] == 0
    assert "OK" in import_report.render_text(report)


def test_report_flags_failed_and_attention_blocks():
    ir = {"vendor": "proficy", "format": "x", "blocks": [
        {"key": "A", "name": "A", "kind": "LD", "layout_source": "approximate", "networks": [],
         "parse": {"complete": False, "error": "unknown class ref 0x81e8 at slot 7",
                   "stop": {"offset": 100, "slot": 7, "of": 9, "hex": "aa bb", "hex_start": 76}}},
        {"key": "B", "name": "B", "kind": "LD", "layout_source": "exact", "networks": [],
         "gates": [{"id": 5, "name": "x", "pass": False, "detail": "rung 1 opcodes differ"}]},
    ]}
    report = import_report.build_report(ir)
    assert report["status"] == "failed"
    by_key = {b["key"]: b for b in report["blocks"]}
    assert by_key["A"]["status"] == "failed" and by_key["A"]["stopped_at"]["offset"] == 100
    assert by_key["B"]["status"] == "attention" and by_key["B"]["gate_failures"][0]["gate"] == 5
    text = import_report.render_text(report)
    assert "at byte 100" in text and "gate 5" in text


def test_report_written_beside_logic_json(tmp_path):
    from slicbot import logic_ir

    ir = _akita_ir()
    logic_ir.write(tmp_path / "logic.json", ir)
    stored = json.loads((tmp_path / "import_report.json").read_text())
    assert stored["status"] == "ok"
    assert (tmp_path / "import_report.txt").is_file()


def test_target_name_is_the_common_ending_of_length_prefixed_records():
    body = (b"\x00B" b"Accumulator_7 [LD Block,'_MAIN': Rung 00017] NCCON"
            b"\x00A" b"Accumulator_7 [LD Block,'_MAIN': Rung 00018] COIL")
    assert proficy._target_from_xref(body) == "Accumulator_7"


def test_learn_instruction_ids_from_xref():
    def net(index, instr):
        return {"index": index, "elements": [{"type": "function", "instruction": instr}]}

    blocks = [{"xref": {"1": [{"op": "OFDT_TENTHS", "args": []}, {"op": "OFDT_TENTHS", "args": []}],
                        "2": [{"op": "OFDT_TENTHS", "args": []}, {"op": "MOVE_INT", "args": []}]},
               "networks": [net(1, "unsupported: head 1 ID_39"),
                            {"index": 2, "elements": [
                                {"type": "function", "instruction": "unsupported: head 1 ID_39"},
                                {"type": "function", "instruction": "MOVE_INT"}]}]}]
    assert proficy.learn_instruction_ids(blocks) == {39: "OFDT_TENTHS"}
    # ambiguous votes are not learned
    blocks[0]["xref"]["3"] = [{"op": "UPCTR", "args": []}]
    blocks[0]["networks"].append(net(3, "unsupported: head 1 ID_39"))
    assert proficy.learn_instruction_ids(blocks) == {}


def test_duplicate_block_names_get_target_keys(monkeypatch):
    docs = [
        {"doc": "Document 10", "name": "_MAIN", "blob": b"", "xref": {}, "target": "Rig_A"},
        {"doc": "Document 20", "name": "_MAIN", "blob": b"", "xref": {}, "target": "Rig_B"},
        {"doc": "Document 20", "name": "Sub", "blob": b"", "xref": {}, "target": "Rig_B"},
    ]
    blocks, _ = proficy._build_ld_blocks_inner(docs, {}, {}, "f", lambda *a, **k: {})
    assert [b["key"] for b in blocks] == ["Rig_A/_MAIN", "Rig_B/_MAIN", "Sub"]
    assert blocks[0]["target"] == "Rig_A"


FOX = sorted(SAMPLES.glob("Fox6*.zip"))


@pytest.mark.skipif(not FOX, reason="FOX 6 sample not kept in the repository")
def test_fox6_all_targets_exact():
    z = zipfile.ZipFile(FOX[0])
    name = next(n for n in z.namelist() if n.lower().endswith(".swxcf"))
    ir = proficy.ir_from_swxcf(z.read(name), file_name=name)
    report = import_report.build_report(ir)
    assert report["status"] == "ok" and report["summary"]["blocks"] == 7


def test_box_output_chains_to_next_box_input():
    """MakeUp rung 7: ADD Q -> DIV IN1 and DIV Q -> MUL IN1 must both be wired."""
    from slicbot import ladder_graph as G

    ir = _akita_ir()
    block = next(b for b in ir["blocks"] if b["key"] == "MakeUp")
    net = next(n for n in block["networks"] if n["index"] == 7)
    pin_edges = {(e.a, e.b) for e in G.build_rung_graph(net).edges if e.a_pin == 0 and e.b_pin == 0}
    assert len(pin_edges) == 2


def test_readable_layout_conventions():
    """Coils right-aligned, open ENO gets a stub, output operands end at the coil column."""
    from slicbot import ladder

    html, _ = ladder.sheet_html(None, "AAScreenAddressing", ir=_akita_ir())
    assert "rd-fallback\">" not in html
    assert 'class="eno"' in html


def test_ui_role_labels_map_to_the_right_answer_style():
    """The portal sends "Tech"; it must get the technician style, not the driller one."""
    from slicbot import ai

    for label in ("Tech", "tech", "Technician", "TECH", " Tech "):
        assert ai.style_for(label) == "technician", label
        assert ai.can_see_tech_notes(label)
    assert ai.style_for("Driller") == "driller"
    assert ai.style_for("Rig Manager") == "driller"
    assert ai.style_for("Management") == "management"


def test_top_drive_all_blocks_exact():
    """Wire runs that start right of column 1 (unwired EN) are fed from the rail."""
    z = zipfile.ZipFile(SAMPLES / "TopDrive_EXI600_ARC_OEM_PBM_0A.zip")
    name = next(n for n in z.namelist() if n.lower().endswith(".swxcf"))
    ir = proficy.ir_from_swxcf(z.read(name), file_name=name)
    report = import_report.build_report(ir)
    assert report["summary"]["blocks"] == 13 and report["summary"]["failed"] == 0
    # Every block reads to the end with all gates passing; some function boxes keep an
    # unnamed id until the project's cross-reference covers them, and the report says so.
    assert not any(b.get("gate_failures") for b in report["blocks"])
    ids = report["learned_instruction_ids"]
    assert ids.get("89") == "GT_INT" and ids.get("95") == "GE_REAL"


def test_registry_applies_only_to_agreeing_families(tmp_path, monkeypatch):
    from slicbot import instruction_registry as R

    monkeypatch.setattr(R, "PATH", tmp_path / "ids.json")
    (tmp_path / "ids.json").write_text(json.dumps({"families": [
        {"name": "A", "ids": {"39": "OFDT_TENTHS", "89": "GT_INT"}, "sources": []}]}))
    assert R.resolve({39: "OFDT_TENTHS"}) == {39: "OFDT_TENTHS", 89: "GT_INT"}
    assert R.resolve({39: "SOMETHING_ELSE"}) == {}   # conflict: not this family
    assert R.resolve({}) == {}                       # nothing proven: no guess
    R.remember({39: "OFDT_TENTHS", 91: "GT_REAL"}, "x.SwxCF")
    assert R.resolve({39: "OFDT_TENTHS"})[91] == "GT_REAL"


def test_logic_pack_reads_wiring_as_conditions_and_selects_by_question():
    from slicbot import logic_pack

    pack = logic_pack.build(_akita_ir())
    assert pack["blocks"] and "networks" in pack["index"]
    allnets = [n["text"] for b in pack["blocks"] for n in b["nets"]]
    # a series/parallel condition is written with AND / OR, not as a list of boxes
    assert any(" AND " in t and " is ON when " in t for t in allnets)
    assert any("(" in t and " OR " in t for t in allnets)
    # selection: the index always, plus only networks that match the question words
    some = pack["blocks"][0]["nets"][0]["text"]
    word = next(w for w in some.replace(":", " ").split() if len(w) > 5 and w.isalpha())
    picked = logic_pack.select(pack, f"what does {word} do", budget=3000)
    assert pack["index"] in picked and "matching networks only" in picked
    assert len(picked) < 12000
    nothing = logic_pack.select(pack, "zzzzqqq xxyyzz")
    assert "No network matches" in nothing


def test_logic_pack_written_with_logic_json(tmp_path):
    from slicbot import logic_ir, logic_pack

    logic_ir.write(tmp_path / "logic.json", _akita_ir())
    stored = logic_pack.read(tmp_path)
    assert stored and stored["blocks"]


def test_confirmed_real_math_ids_in_registry():
    from slicbot import instruction_registry as reg
    ids = reg._load()["families"][0]["ids"]
    assert ids["72"] == "ADD_REAL" and ids["73"] == "SUB_REAL" and ids["91"] == "GT_REAL"


def test_vendor_table_names_remaining_top_drive_ids_but_never_overrides_proven():
    from slicbot import instruction_registry as reg
    got = reg.resolve({89: "GT_INT", 91: "GT_REAL"})
    assert got[83] == "MOVE_REAL" and got[80] == "EQ_INT" and got[85] == "NE_INT"
    assert got[101] == "LE_INT" and got[188] == "REAL_TO_DINT" and got[300] == "DINT_TO_REAL"
    # a project that proves a different meaning for an id the table also has is not given the table
    assert reg.resolve({89: "SOMETHING_ELSE"}) == {}


def test_top_drive_has_no_unnamed_instructions():
    import pathlib, zipfile
    from slicbot import import_report
    z = pathlib.Path(__file__).resolve().parent.parent / "plc_programs" / "samples" / "TopDrive_EXI600_ARC_OEM_PBM_0A.zip"
    if not z.exists():
        import pytest; pytest.skip("sample missing")
    rep = import_report.build_report(import_report._ir_for_file(z)[0][1])
    assert all(not b.get("unknown_instructions") for b in rep["blocks"])


def test_pin_table_falls_back_to_vendor_pins_but_never_overrides():
    from slicbot.pin_names import PIN_TABLE
    assert PIN_TABLE.get("SCALE_INT") == (["IHI", "ILO", "OHI", "OLO", "IN"], ["OUT"])  # trusted entry wins
    assert PIN_TABLE.get("NO_SUCH_INSTRUCTION") is None
    assert len(PIN_TABLE.vendor()) > 100


def test_vendor_id_table_is_large_and_agrees_with_builtin_ids():
    import json, pathlib
    from slicbot.importers import proficy_ld as L
    p = pathlib.Path(__file__).resolve().parent.parent / "slicbot" / "data" / "instruction_ids.json"
    ids = next(f for f in json.loads(p.read_text())["families"] if f.get("vendor"))["ids"]
    assert len(ids) > 500
    assert all(ids.get(str(i)) == n for i, n in L._INSTRUCTION_IDS.items())


def test_top_drive_addresses_match_machine_edition_printouts():
    """Every address Proficy Machine Edition prints on a rung must be the one we import.

    Truth file = addresses read from the user's Machine Edition PDF printouts (13 blocks).
    The old tag reader borrowed a neighbouring record's address and got all of them wrong.
    """
    truth = json.loads(
        (Path(__file__).resolve().parent / "golden" / "machine_edition"
         / "TopDrive_EXI600_addresses.json").read_text()
    )["blocks"]
    z = zipfile.ZipFile(SAMPLES / "TopDrive_EXI600_ARC_OEM_PBM_0A.zip")
    name = next(n for n in z.namelist() if n.lower().endswith(".swxcf"))
    ir = proficy.ir_from_swxcf(z.read(name), file_name=name)
    wrong = []
    seen = 0
    for block in ir["blocks"]:
        want = truth.get(block["name"])
        if want is None:
            continue
        for net in block["networks"]:
            if str(net.get("number")) not in want:
                continue
            got = set()
            for e in net.get("elements") or []:
                for holder in [e, e.get("instance") or {}] + [(p.get("operand") or {}) for p in e.get("pins") or []]:
                    if holder.get("address"):
                        got.add(holder["address"])
            seen += 1
            if sorted(got) != want[str(net["number"])]:
                wrong.append((block["name"], net["number"], sorted(got), want[str(net["number"])]))
    assert seen > 400
    assert not wrong, wrong[:5]


def test_akita_addresses_match_machine_edition_printouts():
    """Akita 28 printouts (18 blocks): every printed address is the imported one, including
    array elements (`st_80_t1_o2[1]` is base + 16 bits in a bit area)."""
    truth = json.loads(
        (Path(__file__).resolve().parent / "golden" / "machine_edition" / "Akita28_addresses.json").read_text()
    )["blocks"]
    ir = _akita_ir()
    wrong = []
    seen = 0
    for block in ir["blocks"]:
        want = truth.get(block["name"])
        if not want:
            continue
        for net in block["networks"]:
            if str(net.get("number")) not in want:
                continue
            got = set()
            for e in net.get("elements") or []:
                for holder in [e, e.get("instance") or {}] + [(p.get("operand") or {}) for p in e.get("pins") or []]:
                    if holder.get("address"):
                        got.add(holder["address"])
            seen += 1
            if sorted(got) != want[str(net["number"])]:
                wrong.append((block["name"], net["number"], sorted(got), want[str(net["number"])]))
    assert seen > 250
    assert not wrong, wrong[:5]
