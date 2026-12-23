from slicbot import xref


Q = chr(34)


def _ir():
    return {
        "tags": [{"name": "DW_On", "address": "M4.1", "datatype": "BOOL", "comment": ""},
                 {"name": "DW_OffRequest", "address": "M 9.3", "datatype": "BOOL", "comment": ""}],
        "blocks": [
            {"key": "FB20", "name": "FB20", "kind": "STL", "layout_source": "decoded_mc7", "parse": {"complete": True},
             "networks": [{"number": 3, "title": "t", "stl": [
                 {"op": "A", "operand": "M4.1", "name": "DW_On", "address": "M4.1"},
                 {"op": "=", "operand": "M9.3", "name": "DW_OffRequest", "address": "M9.3"},
                 {"op": "CALL", "operand": f"FC1 (X := {Q}DW_On{Q})", "args": [
                     {"param": "X", "dir": "out", "value": f"{Q}DW_On{Q}", "operand": f"{Q}DW_On{Q}"}]}]}]},
            {"key": "FB201", "name": "LowPassFilter", "kind": "STL", "protected": True, "layout_source": "approximate",
             "networks": []},
        ],
    }


def test_norm_address():
    assert xref.norm_address("M 4.1") == "M4.1"
    assert xref.norm_address("A 251.5") == "Q251.5"


def test_search_by_name_and_address():
    for q in ("dw_on", "M 4.1"):
        res = xref.search(_ir(), q)["results"][0]
        assert res["address"] == "M4.1"
        assert [(u["block"], u["network"], u["access"]) for u in res["uses"]] == [("FB20", 3, "read"), ("FB20", 3, "write")]


def test_write_and_limits_reported():
    out = xref.search(_ir(), "DW_OffRequest")
    assert out["results"][0]["uses"][0]["access"] == "write"
    assert out["complete"] is False and out["blocks_limited"] == [{"block": "FB201", "state": "protected"}]


def test_blocks_summary():
    out = xref.search(_ir(), "DW_On")
    assert out["results"][0]["blocks"] == [{"block": "FB20", "block_name": "FB20", "networks": [3], "count": 2}]
    assert out["matching_blocks"][0]["block"] == "FB20"


def test_db_address_matches_di_spelling():
    from slicbot import xref

    assert xref.norm_address("DI495.DBB5") == xref.norm_address("DB495.DBB 5") == "DB495.DBB5"
    ir = {"tags": [{"name": "DB495.oss[6]", "address": "DB495.DBB5", "datatype": "BYTE", "comment": ""}],
          "blocks": [{"key": "FB195", "name": "DQ", "kind": "STL", "layout_source": "decoded_mc7", "networks": [
              {"number": 6, "stl": [{"op": "CALL", "operand": "#dq6 (Q_Status := x)", "args": [
                  {"param": "Q_Status", "dir": "out", "value": '"Stat_DQ_HMI".oss[6]', "operand": "DI495.DBB5"}]}]}]}]}
    r = xref.search(ir, "DB495.DBB5")
    assert r["matching_blocks"] and r["matching_blocks"][0]["networks"] == [6]


def test_usage_index_matches_search_and_compacts():
    ir = {"tags": [], "blocks": [
        {"key": "FB1", "name": "A", "kind": "STL", "networks": [
            {"number": 3, "stl": [{"op": "A", "operand": "M 4.1"}]},
            {"number": 7, "stl": [{"op": "=", "operand": "M4.1"}]}]},
        {"key": "FB2", "name": "B", "kind": "STL", "networks": [
            {"number": 2, "stl": [{"op": "CALL", "operand": "FB9", "args": [{"param": "x", "operand": "DI5.DBX0.1"}]}]}]}]}
    ix = xref.usage_index(ir)
    u = xref.used_in(ix, "M4.1", "")
    assert u["count"] == 1 and u["blocks"][0] == {"block": "FB1", "block_name": "A", "networks": [3, 7], "more": 0}
    assert xref.used_in(ix, "DB5.DBX0.1", "")["blocks"][0]["block"] == "FB2"  # DI/DB alias
    assert xref.used_in(ix, "M9.9", "nope") is None
    assert [b["block"] for b in xref.search(ir, "M4.1")["matching_blocks"]] == ["FB1"]
