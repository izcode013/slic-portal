"""Call parameters decoded from real Akita 29 machine code (FC call, system timer, multi-instance FB, instance DB call).

Each fixture is the byte range of one call plus the block's variable maps; the expected arguments were
checked against the source SIMATIC Manager generated for the same blocks.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from slicbot.importers import mc7

CASES = json.loads((Path(__file__).parent / "golden" / "step7" / "mc7_calls.json").read_text())


def _keys(m: dict) -> dict:
    out = {}
    for k, v in m.items():
        if "." in k:
            a, b = k.split(".")
            key = (int(a), int(b)) if a.isdigit() and b.isdigit() else (a, int(b)) if b.isdigit() else k
        elif k.startswith("inst"):
            key = k
        else:
            key = int(k)
        out[key] = tuple(v)
    return out


@pytest.mark.parametrize("case", CASES, ids=[f"{c['block']}-{c['callee_key']}" for c in CASES])
def test_call_arguments_match_source(case):
    callee = {"order": [tuple(o) for o in case["callee"]["order"]], "statics": _keys(case["callee"]["statics"])}
    res = mc7.decode(bytes.fromhex(case["hex"]), [], _keys(case["temps"]), _keys(case["statics"]),
                     {case["callee_key"]: callee})
    calls = [s for s in res["statements"] if s["op"] == "CALL"]
    assert len(calls) == 1 and not calls[0]["inner_extra"]
    got = [(a["param"], a["dir"], a["operand"], a.get("symbol", "")) for a in calls[0]["args"]]
    assert got == [tuple(e) for e in case["expected"]]
    assert calls[0]["operand"] == case["operand"]


def test_unknown_callee_stays_partial():
    case = CASES[0]
    res = mc7.decode(bytes.fromhex(case["hex"]), [], _keys(case["temps"]), _keys(case["statics"]), {})
    call = [s for s in res["statements"] if s["op"] == "CALL"][0]
    assert call["inner_extra"] and not res["complete"]
