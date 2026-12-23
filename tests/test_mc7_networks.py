"""Network boundaries, titles and comments read from the project's own tables (real blocks, Akita 29)."""
import json
from pathlib import Path

import pytest

from slicbot.importers import step7_project as sp

DATA = json.loads((Path(__file__).parent / "golden" / "step7" / "network_tables.json").read_bytes())


@pytest.mark.parametrize("key", sorted(DATA))
def test_network_table_titles_and_comments(key):
    d = DATA[key]
    table = sp.network_table(d["code_len"], bytes.fromhex(d["addinfo"]), bytes.fromhex(d["cmt"]), bytes.fromhex(d["cmtinfo"]))
    assert table is not None
    assert len(table) >= len([e for e in d["expect"] if e[3]])
    by_number = {i + 1: n for i, n in enumerate(table)}
    for number, title, comment, count in d["expect"]:
        if count:
            assert by_number[number]["title"] == title
            assert " ".join(by_number[number]["comment"].split()) == " ".join(comment.split())
    # contiguous and covering the whole code
    assert table[0]["start"] == 0
    for a, b in zip(table, table[1:]):
        assert a["end"] == b["start"]


def test_network_table_rejects_inconsistent_data():
    d = DATA["FB1"]
    add = bytes.fromhex(d["addinfo"])
    assert sp.network_table(d["code_len"] + 500, add, b"", b"") is None  # lengths do not add up to the code
    assert sp.network_table(d["code_len"], b"", b"", b"") is None
    # missing comment records: boundaries still known, no invented text
    t = sp.network_table(d["code_len"], add, b"", b"")
    assert t and all(n["title"] == "" and n["comment"] == "" for n in t)


def test_split_networks_groups_by_offset():
    table = [{"start": 0, "end": 4, "title": "A", "comment": ""}, {"start": 4, "end": 1 << 30, "title": "", "comment": "c"}]
    stl = [{"op": "A", "_off": 0}, {"op": "=", "_off": 2}, {"op": "L", "_off": 4}, {"op": "BE", "_off": 6}]
    nets = sp.split_networks(stl, table)
    assert [n["number"] for n in nets] == [1, 2]
    assert [[s["op"] for s in n["stl"]] for n in nets] == [["A", "="], ["L"]]
    assert nets[0]["title"] == "A" and nets[1]["comment"] == "c"


def test_unconditional_fb_call_and_fp_on_instance_bit():
    from slicbot.importers import mc7
    # real bytes from FB30: BLD 3 call without the "= L x.0" part, then FP on an instance bit (49 50)
    call = bytes.fromhex("1003fb7cfb79013bfe6f0004fe0b84000000fb72013bfe6b0004fb7c1004")
    res = mc7.decode(call + b"\x65\x00")
    assert res["undecoded_bytes"] == 0 or res["statements"][0]["op"] == "CALL"
    st = res["statements"][0]
    assert (st["op"], st["operand"]) == ("CALL", "FB315, DB315")
    fp = mc7.decode(bytes.fromhex("495200280000"), statics={(40, 2): ("Pulse2", 0)})
    assert (fp["statements"][0]["op"], fp["statements"][0]["operand"]) == ("FP", "#Pulse2")


def test_counter_instructions_and_fn_on_m():
    from slicbot.importers import mc7
    res = mc7.decode(bytes.fromhex("6c01" "30080030" "5c01" "7c01" "4201" "b801" "49b61770"))
    assert res["undecoded_bytes"] == 0
    assert [(s["op"], s["operand"]) for s in res["statements"]] == [
        ("CU", "C 1"), ("L", "C#30"), ("S", "C 1"), ("R", "C 1"), ("L", "C 1"), ("A", "C 1"), ("FN", "M6000.6")]
