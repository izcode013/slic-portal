"""Readable ladder: nets, real pin names, no lost rungs (vendor independent drawing)."""
from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

SAMPLE = Path(__file__).resolve().parents[1] / "plc_programs" / "samples" / "Akita28_Hydraulics_v108.zip"
pytestmark = pytest.mark.skipif(not SAMPLE.is_file(), reason="sample project missing")


@pytest.fixture(scope="module")
def ir():
    from slicbot.importers import proficy as P

    z = zipfile.ZipFile(SAMPLE)
    name = next(n for n in z.namelist() if n.lower().endswith(".swxcf"))
    return P.ir_from_swxcf(z.read(name), file_name=name)


def _net(ir, block, number):
    from slicbot import ladder_graph as G

    b = next(b for b in ir["blocks"] if b["name"] == block)
    n = next(n for n in b["networks"] if n["number"] == number)
    return G.build_rung_graph(n)


def test_every_block_draws_without_fallback(ir):
    from slicbot import ladder

    for block in ir["blocks"]:
        page, _ = ladder.sheet_html({}, block["key"], ir=ir)
        assert 'rd-fallback">' not in page, block["key"]


def test_vendor_grid_view_still_available(ir):
    from slicbot import ladder

    page, _ = ladder.sheet_html({}, "MakeUp", ir=ir, view="grid")
    assert "grid-sheet" in page and "rd-sheet" not in page


def test_every_input_terminal_has_a_source(ir):
    """No box input or contact is left floating after the net build."""
    from slicbot import ladder_graph as G

    bad = []
    for block in ir["blocks"]:
        for n in block["networks"]:
            if n.get("kind") != "logic":
                continue
            g = G.build_rung_graph(n)
            for net in g.nets:
                if net["sinks"] and not net["sources"]:
                    bad.append((block["name"], n["number"], net["sinks"][:2]))
    assert not bad, bad[:5]


def test_scale_int_uses_real_pin_names(ir):
    from slicbot import ladder

    page, _ = ladder.sheet_html({}, "MakeUp", ir=ir)
    for pin in ("IHI", "ILO", "OHI", "OLO", "OUT"):
        assert f">{pin}</text>" in page


def test_pulldown_nested_scale_feeds_ohi_pin(ir):
    g = _net(ir, "PullDown", 2)
    feeds = [(net["sources"], net["sinks"]) for net in g.nets if net["sinks"] and net["sinks"][0][2] == 2]
    assert feeds, "second SCALE_INT must feed pin 2 (OHI) of the first"
    # Pin names follow physical rows, so IN is the console pot (not OLO).
    from slicbot.ladder_graph import format_netlist

    assert "IN=PD_Console_Pot" in format_netlist(g)


def test_makeup_rung6_deadband_move_is_or_of_three(ir):
    g = _net(ir, "MakeUp", 6)
    move = next(nid for nid, n in g.nodes.items() if n.label.startswith("MOVE_INT"))
    net = next(n for n in g.nets if any(t[0] == move for t in n["sinks"]))
    assert len(net["sources"]) == 3
