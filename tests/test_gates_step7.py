"""The gates must not turn a partly decoded STEP 7 block into an 'exact' one."""
from slicbot import ladder_gates


def _block(key, source, complete=None):
    b = {"key": key, "name": key, "kind": "STL", "layout_source": source,
         "networks": [{"index": 1, "number": 1, "title": "x", "kind": "logic", "stl": [], "branches": [[]], "output": []}]}
    if complete is not None:
        b["parse"] = {"complete": complete, "error": "" if complete else "Only part of this block's machine code is decoded."}
    return b


def test_partial_machine_code_block_stays_approximate_and_decoded_is_not_exact():
    ir = {"vendor": "step7", "blocks": [_block("OB1", "approximate", False), _block("FC1", "decoded_mc7", True),
                                        _block("DB1", "exact")]}
    summary = ladder_gates.apply_gates(ir)
    got = {b["key"]: b["layout_source"] for b in ir["blocks"]}
    assert got == {"OB1": "approximate", "FC1": "decoded_mc7", "DB1": "exact"}
    assert (summary["exact"], summary["approximate"], summary["decoded_mc7"], summary["blocks"]) == (1, 1, 1, 3)
    assert summary["failed"][0]["block"] == "OB1"
