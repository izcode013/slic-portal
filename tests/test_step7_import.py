"""STEP 7 Classic source import (.awl + symbol table)."""
from __future__ import annotations

from pathlib import Path

from slicbot import import_report, logic_pack
from slicbot.importers import detect_members, import_archive
from slicbot.importers import step7

DATA = Path(__file__).parent / "data"


def _members():
    return [(p.name, p.read_bytes()) for p in (DATA / "sample_step7.awl", DATA / "sample_step7.sdf")]


def test_detected_as_step7_source():
    d = detect_members(_members(), "p.zip")
    assert d.format == "step7_source" and d.supported


def test_symbols_and_blocks():
    res = import_archive(_members(), file_name="p.zip", pack="x", classify_fn=lambda *a: None)
    assert res.ok, res.message
    ir = res.ir
    assert ir["vendor"] == "step7" and ir["format"] == "step7_source"
    assert {t["name"]: t["address"] for t in ir["tags"]}["Start_PB"] == "I0.0"
    ob = next(b for b in ir["blocks"] if b["key"] == "OB1")
    assert [n["number"] for n in ob["networks"]] == [1, 2, 3, 4]


def test_seal_in_network_becomes_contacts_and_coil():
    ir = import_archive(_members(), file_name="p.zip", pack="x", classify_fn=lambda *a: None).ir
    net = next(b for b in ir["blocks"] if b["key"] == "OB1")["networks"][0]
    assert net["title"].startswith("Motor start")
    names = [[c["name"] for c in chain] for chain in net["branches"]]
    assert names == [["Start_PB"], ["Motor_Run", "Stop_PB"]] or names == [["Start_PB", "Motor_Run", "Stop_PB"]]
    assert net["output"][0]["name"] == "Motor_Run" and net["output"][0]["address"] == "Q4.0"
    assert any("Motor_Run" in line for line in net["summary"])


def test_or_groups_and_set_coil():
    ir = import_archive(_members(), file_name="p.zip", pack="x", classify_fn=lambda *a: None).ir
    net = next(b for b in ir["blocks"] if b["key"] == "OB1")["networks"][1]
    assert [[c["name"] for c in ch] for ch in net["branches"]] == [["I0.2", "Start_PB"], ["M1.0"]]
    assert [o["op"] for o in net["output"]] == ["coil", "scoil"]


def test_non_boolean_network_keeps_statements():
    ir = import_archive(_members(), file_name="p.zip", pack="x", classify_fn=lambda *a: None).ir
    net = next(b for b in ir["blocks"] if b["key"] == "OB1")["networks"][2]
    assert net["layout"] == "stl" and [s["op"] for s in net["stl"]][:4] == ["L", "L", "/I", "T"]


def test_logic_pack_and_report_work():
    ir = import_archive(_members(), file_name="p.zip", pack="x", classify_fn=lambda *a: None).ir
    pack = logic_pack.build(ir)
    assert "OB1" in pack["index"]
    assert "Motor_Run" in logic_pack.select(pack, "what starts the motor")
    import_report.build_report(ir)


def test_german_mnemonics():
    txt = "ORGANIZATION_BLOCK OB 1\nBEGIN\nNETWORK\n U E 0.0;\n UN E 0.1;\n = A 4.0;\nEND_ORGANIZATION_BLOCK\n"
    ir = step7.ir_from_step7({"a.awl": txt.encode()}, {})
    net = ir["blocks"][0]["networks"][0]
    assert [c["name"] for c in net["branches"][0]] == ["I0.0", "I0.1"] and net["output"][0]["name"] == "Q4.0"


# ---- real SIMATIC Manager export (Akita 28/29 project, Generate Source + symbol export) ----

def _real(name: str) -> bytes:
    from pathlib import Path
    return (Path(__file__).parent / "data" / name).read_bytes()


def test_manager_asc_symbols_are_fixed_width():
    from slicbot.importers import step7
    rows = {r["name"]: r for r in step7.parse_symbols({"Symbols.asc": _real("akita_symbols.asc")})}
    assert rows["Scale_Analog"]["address"] == "FC93"
    assert rows["ADS_NormalStop"]["address"] == "M5.2"
    assert rows["100ms Interrupt"]["address"] == "OB35"
    assert rows["ADS_DB"]["address"] == "DB91"  # instance DB of FB30: the DB number is the address


def test_symbolic_block_header_is_numbered_from_symbols():
    from slicbot.importers import step7
    ir = step7.ir_from_step7({"a.awl": _real("akita_fc93.awl")}, {"Symbols.asc": _real("akita_symbols.asc")})
    assert [b["key"] for b in ir["blocks"]] == ["FC93"]
    assert ir["blocks"][0]["name"] == "Scale_Analog"


def test_exported_fc93_matches_siemens_printout():
    import json, re
    from pathlib import Path
    from slicbot.importers import step7
    ir = step7.ir_from_step7({"a.awl": _real("akita_fc93.awl")}, {"Symbols.asc": _real("akita_symbols.asc")})
    got = [(st["label"] + ": " if st["label"] else "") + st["op"] + (" " + st["operand"] if st["operand"] else "")
           for n in ir["blocks"][0]["networks"] for st in n["stl"]]
    want = json.loads((Path(__file__).parent / "golden" / "step7" / "FC93_stl.json").read_text())
    norm = lambda x: re.sub(r"\s+", " ", x.replace("#", "").strip())
    assert [norm(x) for x in got] == [norm(x) for x in want if x != "BE"]  # the source omits the implicit final BE
