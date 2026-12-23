"""STEP 7 MC7 decoder: checked against Siemens STL printouts of the Akita 28 project."""
from __future__ import annotations

import json
import re
from pathlib import Path

from slicbot.importers import mc7

DATA = Path(__file__).parent / "data"
GOLD = Path(__file__).parent / "golden" / "step7"


def _hex(name: str) -> bytes:
    return bytes.fromhex((DATA / name).read_text())


def test_fc93_matches_printed_stl():
    res = mc7.decode(
        _hex("mc7_fc93.hex"),
        ["XInput", "XLow", "XHigh", "YLow", "YHigh", "LIMIT", "YOutput"],
        {0: ("HELPFAKTOR1", 4), 4: ("HELPFAKTOR2", 4)},
    )
    assert res["complete"] and res["undecoded_bytes"] == 0
    names = {"_001": "OKAY", "_002": "MIN"}  # the author's label names are not kept in machine code
    lines = [re.sub(r"_00\d", lambda m: names[m.group(0)], t) for t in mc7.to_text(res)]
    assert lines == json.loads((GOLD / "FC93_stl.json").read_text())


def test_ob1_calls_match_printout_in_order():
    res = mc7.decode(_hex("mc7_ob1.hex"))
    got = [s["operand"] for s in res["statements"] if s["op"] == "CALL"]
    assert got == json.loads((GOLD / "OB1_calls.json").read_text())


def test_unknown_bytes_are_never_guessed():
    res = mc7.decode(bytes.fromhex("fe 6b 65 00"))
    assert not res["complete"] and res["undecoded_bytes"] == 2
    assert [s["op"] for s in res["statements"]] == ["??", "BE"]


def test_short_bit_logic_and_timers():
    res = mc7.decode(bytes.fromhex("80 64 2c 11 a0 64 3c 11 f8 11 b0 64"))
    assert mc7.to_text(res) == ["A M100.0", "SS T 17", "AN M100.0", "R T 17", "A T 17", "R M100.0"]


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text).upper().replace('"', "").lstrip("#")


def _keyed(rows):
    return {(tuple(k) if isinstance(k, list) else k): tuple(v) for k, v in rows}


def test_real_blocks_decode_exactly_like_the_source():
    """Ten blocks of the Akita 28 project: machine code decoded == source SIMATIC Manager generated."""
    blocks = json.loads((GOLD / "mc7_blocks.json").read_text())
    assert len(blocks) >= 10
    for key, b in blocks.items():
        res = mc7.decode(bytes.fromhex(b["code"]), b["params"], _keyed(b["temps"]), _keyed(b["statics"]))
        assert res["complete"], key
        stmts = [s for s in res["statements"]]
        if stmts[-1]["op"] == "BE":  # the exported source leaves the implicit final BE out
            stmts = stmts[:-1]
        got = [_norm(s["op"] + (" " + (s.get("symbol") or s["operand"]) if (s.get("symbol") or s["operand"]) else ""))
               for s in stmts]
        assert got == b["expected"], key


def test_open_db_is_folded_into_the_data_access():
    res = mc7.decode(bytes.fromhex("20 68 7e 43 00 6c"))
    assert [(s["op"], s["operand"]) for s in res["statements"]] == [("L", "DB104.DBD108")]


def test_long_bit_and_short_forms():
    res = mc7.decode(bytes.fromhex("00 b1 01 5d 01 31 01 51 41 31 01 91 a9 01 9b 3b 12 36 13 36"))
    assert mc7.to_text(res) == ["AN M349.1", "O M337.1", "= M401.1", "ON M1.1", "= M59.3", "L MW 54", "T MW 54"]


def test_constants_and_compares():
    res = mc7.decode(bytes.fromhex("38 01 44 7a 00 00 30 03 00 64 21 20 39 60 30 0c 02 00 2c 11"))
    assert mc7.to_text(res) == ["L 1.000000e+003", "L 100", ">I", "<>D", "L S5T#2S", "SS T 17"]
