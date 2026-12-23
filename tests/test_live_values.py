import json

import pytest

from slicbot import ladder, ladder_draw, ladder_tree, live_values, slic_cloud


def test_guard_blocks_writes_and_stacked_statements():
    for bad in ('SELECT * INTO "x" FROM "y"', "SELECT 1; DROP DATABASE slicone", 'SELECT * FROM a  INTO b'):
        with pytest.raises(ValueError):
            slic_cloud.check_read_only(bad)
    # words inside quoted text are fine
    slic_cloud.check_read_only("SELECT * FROM \"into_table\" WHERE \"x\" = 'a; b into c'")
    slic_cloud.check_read_only('SHOW MEASUREMENTS')


def test_parse_one_row_keyed_by_normalised_address():
    body = {"results": [{"series": [{"name": "SIMATIC_1", "columns": ["time", "M103.2", "I251.0", "DB375.DBD16", "rig_id", "user"],
                                     "values": [[1_000_000, 0.0, None, 27.5, "r", "mark"]]}]}]}
    got = live_values.parse(body, now_ms=4_000_000)
    assert got["values"] == {"M103.2": 0.0, "I251.0": None, "DB375.DBD16": 27.5}
    assert got["age_s"] == 3000.0 and got["time_ms"] == 1_000_000
    assert live_values.parse({"results": [{}]})["values"] == {}


def test_fixed_statement_only_from_checked_map(tmp_path, monkeypatch):
    f = tmp_path / "map.json"
    f.write_text(json.dumps({"plcs": {"p1": {"measurement": "SIMATIC_1", "rig_id": "abc-123"},
                                       "p2": {"measurement": 'x" ; DROP', "rig_id": "abc"}}}))
    monkeypatch.setattr(live_values, "MAP_FILE", f)
    m = live_values.mapping("p1")
    assert m == {"measurement": "SIMATIC_1", "rig_id": "abc-123"}
    st = live_values._statement(m)
    assert st.startswith('SELECT * FROM "SIMATIC_1" WHERE "rig_id" = \'abc-123\'') and "LIMIT 1" in st
    slic_cloud.check_read_only(st)
    assert live_values.mapping("p2") is None and live_values.mapping("nope") is None


def test_ladder_carries_live_hooks():
    st = lambda op, o: {"op": op, "operand": o, "name": o, "address": o, "comment": "", "label": ""}
    tree = ladder_tree.convert([st("AN", "M103.2"), st("=", "M5.0")])
    svg, _h = ladder_draw.draw_network(tree)
    assert 'data-operand="M103.2" data-neg="1"' in svg and 'class="lv-bg"' in svg
    page = ladder._page("".join([ladder._LIVE_CSS, ladder._LIVE_BAR, ladder._LIVE_JS]))
    assert "slic-live" in page and "lv-blink" in page


def test_box_pin_addresses_are_live_hooks():
    """FLD_DI-style calls: the pin wires carry the bit address behind the symbol so they can be coloured."""
    from slicbot import ladder_draw, ladder_tree

    stl = [{"op": "CALL", "name": '"FLD_DI"', "address": "#fdi1", "operand":
            '#fdi1 (I_BitStat := "UpSW", I_NC := FALSE, Q_Out := "Out")',
            "args": [{"param": "I_BitStat", "dir": "in", "value": '"UpSW"', "operand": "I251.1"},
                     {"param": "I_NC", "dir": "in", "value": "FALSE", "operand": "FALSE"},
                     {"param": "Q_Out", "dir": "out", "value": '"Out"', "operand": "M349.0"}]}]
    tree = ladder_tree.convert(stl)
    svg, _h = ladder_draw.draw_network(tree, ladder_draw.natural_width(tree))
    assert 'lt-pin" data-operand="I251.1"' in svg and 'lt-pin" data-operand="M349.0"' in svg
    assert 'data-operand="FALSE"' not in svg


def test_db_value_pins_get_number_labels():
    from slicbot import ladder_draw, ladder_tree

    stl = [{"op": "CALL", "name": '"FLD_DI"', "address": "#fdi1", "operand": '#fdi1 (Q_Status := "Stat_DI_DW".oss[24])',
            "args": [{"param": "Q_Status", "dir": "out", "value": '"Stat_DI_DW".oss[24]', "operand": "DI441.DBB23"}]}]
    tree = ladder_tree.convert(stl)
    svg, _h = ladder_draw.draw_network(tree, ladder_draw.natural_width(tree))
    assert 'lt-num" data-operand="DB441.DBB23" data-fmt="int"' in svg


def test_describe_labels_logged_addresses():
    from slicbot import live_values

    ir = {"tags": [{"name": "HMI_ADS_Enable", "address": "M 103.2", "datatype": "BOOL", "comment": "c"}],
          "blocks": [{"key": "FB30", "name": "AutoDriller", "kind": "STL", "layout_source": "decoded_mc7", "networks": [
              {"number": 6, "stl": [{"op": "A", "operand": "M 103.2", "address": "M 103.2", "name": "HMI_ADS_Enable"}]}]}]}
    rows = live_values.describe({"M103.2": 0.0, "I9.9": 1.0}, ir)
    by = {r["address"]: r for r in rows}
    assert by["M103.2"]["symbol"] == "HMI_ADS_Enable" and by["M103.2"]["blocks"][0]["networks"] == [6]
    assert by["I9.9"]["symbol"] == "" and by["I9.9"]["value"] == 1.0


def test_chat_context_names_logged_values_and_symbols():
    from slicbot import chat_context

    ir = {"tags": [{"name": "HMI_ADS_Enable", "address": "M 103.2", "datatype": "BOOL", "comment": ""},
                   {"name": "DB375.os[9].Value", "address": "DB375.DBD176", "datatype": "REAL", "comment": ""}],
          "blocks": [{"key": "FB175", "name": "AQ", "kind": "STL", "layout_source": "decoded_mc7", "networks": [
              {"number": 1, "title": "Scale", "stl": [{"op": "CALL", "operand": "#a (X := y)", "args": [
                  {"param": "IQ_ScaledValue", "dir": "out", "value": '"Value_AQ_HMI".os[9].Value', "operand": "DI375.DBD176"}]}]}]}]}
    data = {"configured": True, "ok": True, "age_s": 3, "stale": False, "values": {"DB375.DBD176": 3.77, "M103.2": 0.0}}
    live = chat_context.battleship_text("p", ir, data)
    assert "DB375.DBD176 = 3.77" in live and "M103.2 = OFF" in live and "FB175 NW 1" in live
    sym = chat_context.symbol_text("what is the value of DB375.DBD176", ir, data["values"])
    assert "live value 3.77" in sym and "FB175 network 1" in sym
    other = chat_context.symbol_text("value of DB1.DBD4", ir, data["values"])
    assert "NOT logged" in other and "used 0 time(s)" in other


def test_plain_wording_finds_symbol_names():
    from slicbot import chat_context

    ir = {"tags": [{"name": "DWJoystickUpSW", "address": "I 251.1", "datatype": "BOOL", "comment": ""},
                   {"name": "DW_JoystickUpSW", "address": "M 349.0", "datatype": "BOOL", "comment": ""}]}
    got = chat_context._queries("What does the DW joystick up switch do in the program?", ir)
    assert "DWJoystickUpSW" in got and "DW_JoystickUpSW" in got


def test_portal_guide_only_for_how_to_questions():
    from slicbot import chat_context

    g = chat_context.portal_guide("how can i download a csv file of the live tags")
    assert "Tag list (CSV)" in g and "Export CSV" in g and "Download CSV" in g
    assert "Create CSV" not in g and "Tag history…" not in g
    assert chat_context.portal_guide("why is the pump off") == ""


def test_battleship_linked_plc_is_online_when_data_is_fresh(monkeypatch):
    from slicbot import live_values

    monkeypatch.setattr(live_values, "mapping", lambda pid: {"measurement": "M", "rig_id": "r"} if pid == "a" else None)
    monkeypatch.setattr(live_values.slic_cloud, "configured", lambda: True)
    data = {"a": {"ok": True, "no_data": False, "stale": False, "age_s": 3.2}}
    monkeypatch.setattr(live_values, "fetch", lambda pid: data[pid])
    rows = [{"id": "a", "online": False}, {"id": "b", "online": False}]
    out = live_values.apply_battleship(rows)
    assert out[0]["online"] is True and out[0]["source"] == "battleship" and out[0]["data_age_s"] == 3.2
    assert out[1]["online"] is False and "source" not in out[1]          # not linked: keeps its ping result
    data["a"] = {"ok": True, "no_data": False, "stale": True, "age_s": 300}
    assert live_values.apply_battleship(rows)[0]["online"] is False             # old data: offline


def test_merge_tags_marks_live_and_appends_extras():
    from slicbot import live_values as lv
    tags = [{"name": "A", "address": "DB375.DBD16", "plc": "P"}, {"name": "B", "address": "DB1.DBD0", "plc": "P"},
            {"name": "C", "address": "DI375.DBD16", "plc": "P"}]
    live = {"configured": True, "ok": True, "values": {"DB375.DBD16": 1.5, "M103.2": 1.0}, "age_s": 3.0, "stale": False}
    s = lv.merge_tags(tags, live, None)
    assert s["status"] == "live" and s["logged"] == 2 and s["total"] == 3
    assert [t["live"] for t in tags[:3]] == [True, False, True]  # DI alias counts
    assert tags[3]["extra"] and tags[3]["address"] == "M103.2" and s["live"] == 3 and s["extra"] == 1


def test_merge_tags_stale_or_off_marks_nothing():
    from slicbot import live_values as lv
    tags = [{"name": "A", "address": "M1.0", "plc": "P"}]
    s = lv.merge_tags(tags, {"configured": True, "ok": True, "values": {"M1.0": 1.0}, "stale": True, "age_s": 400}, None)
    assert s["status"] == "stale" and s["live"] == 0 and tags[0]["live"] is False
    s = lv.merge_tags(tags, {"configured": False, "ok": False, "values": {}}, None)
    assert s["status"] == "off"


def test_values_logic_text_adds_networks_for_value_questions_only():
    from slicbot import chat_context as cc, logic_pack
    ir = {"tags": [{"name": "DWJoystickUpSW", "address": "I251.1", "datatype": "BOOL"}],
          "blocks": [{"key": "FB141", "name": "DI_DW", "kind": "STL", "layout_source": "decoded_mc7", "networks": [
              {"number": 22, "title": "141022 - DW Joystick Up SW", "stl": [{"op": "A", "operand": "I251.1", "address": "I251.1"}],
               "summary": ["CALL FLD_DI"], "layout": "stl"},
              {"number": 1, "title": "Block interface", "stl": [{"op": "A", "operand": "I251.1", "address": "I251.1"}],
               "summary": [], "layout": "stl"}]}]}
    pack = logic_pack.build(ir)
    data = {"ok": True, "values": {"I251.1": 0.0}}
    out = cc.values_logic_text("what do these values do?", "pX", ir, data, pack)
    assert "DW Joystick Up SW" in out and "Block interface" not in out and "FB141" in out
    assert cc.values_logic_text("how do I download a csv", "pX", ir, data, pack) == ""
    assert cc.values_logic_text("what do these values do?", "pX", ir, {"ok": False, "values": {}}, pack) == ""


def test_annotate_addresses_adds_tag_names_once():
    from slicbot import chat_context as cc
    syms = {"M200.2": "DW_ImmediateStop", "DB321.DBD416": "DB321.os[21].Value", "I251.1": "DWJoystickUpSW"}
    t = cc.annotate_addresses("The stop M200.2 is set. DW_ImmediateStop (M200.2) already named; I251.1 DWJoystickUpSW too. "
                              "Reading DB321.DBD416 = 12 and DI321.DBD416, and M9.9 has no symbol, `M200.2` in ticks.", syms)
    assert "stop DW_ImmediateStop (M200.2) is set" in t
    assert t.count("DW_ImmediateStop (M200.2)") == 3  # one new, one existing, one in ticks
    assert "I251.1 DWJoystickUpSW too" in t and "DWJoystickUpSW (I251.1)" not in t
    assert "DB321.os[21].Value (DB321.DBD416) = 12" in t and "DB321.os[21].Value (DI321.DBD416)" in t
    assert "M9.9 has no symbol" in t and "`DW_ImmediateStop (M200.2)`" in t
    assert cc.annotate_addresses("no addresses here", syms) == "no addresses here" and cc.annotate_addresses("M200.2", {}) == "M200.2"
    assert cc.symbol_map({"tags": [{"name": "A", "address": "M 1.0"}, {"name": "M1.0", "address": "M1.0"}]}) == {"M1.0": "A"}


def test_ladder_page_handles_zoom_and_find_messages():
    from slicbot import ladder
    page = ladder._page("<h2>x</h2>")
    assert "slic-zoom" in page and "slic-find" in page and "slic-find-result" in page and "lt-find-box" in page
    assert page.rstrip().endswith("</body></html>")


def test_chat_links_build_and_markdown():
    from slicbot import chat_links
    logged = {"M200.2": "M200.2", "DB375.DBD16": "DB375.DBD16"}
    ir = {"tags": [{"name": "DW_ImmediateStop", "address": "M200.2"}]}
    q = "graph DW_ImmediateStop and DB375.DBD16 for the last 6 hours"
    link = chat_links.build(q, "answer M200.3 and Q1.0", ir, logged, "rig-1", "plc-1")
    assert link["tags"] == ["M200.2", "DB375.DBD16"] and link["range"] == "6h"
    assert link["graph"] == "/rigs/rig-1/plcs/plc-1/tag-history?tags=M200.2,DB375.DBD16&range=6h&view=graph"
    md = chat_links.markdown(link, {"M200.2": "DW_ImmediateStop"})
    assert "[Open graph" in md and "DW_ImmediateStop (M200.2)" in md and "http" not in md
    assert chat_links.build("what does M200.2 do", "", ir, logged, "r", "p") is None  # no graph intent
    assert chat_links.build("graph M9.9", "", ir, logged, "r", "p") is None  # not logged
    assert chat_links.build("graph M200.2", "", ir, logged, "r/../x", "p") is None  # unsafe id


def test_chat_links_cap_and_table():
    from slicbot import chat_links
    logged = {f"M1.{i}": "c" for i in range(8)} | {f"M2.{i}": "c" for i in range(8)}
    q = "plot " + " ".join(f"M1.{i} M2.{i}" for i in range(8))
    link = chat_links.build(q, "", None, logged, "r", "p")
    assert len(link["tags"]) == 12 and link["capped"]
    assert "at most 12" in chat_links.markdown(link)
    assert chat_links.prefers_table("export a table of M1.1") and not chat_links.prefers_table("graph and table")


def test_chat_links_these_tags_from_history_and_all():
    from slicbot import chat_links
    logged = {"M200.2": "c", "DB375.DBD16": "c"}
    hist = [{"q": "what is M200.2 and DB375.DBD16", "a": "..."}]
    link = chat_links.build("graph all these tags side by side", "no addresses", None, logged, "r", "p", hist)
    assert link["tags"] == ["M200.2", "DB375.DBD16"]
    link = chat_links.build("graph all tags", "", None, logged, "r", "p", [])
    assert sorted(link["tags"]) == sorted(logged)
    assert chat_links.build("graph these", "", None, logged, "r", "p", []) is None


def test_chat_links_odd_ids_are_quoted_not_rejected():
    from slicbot import chat_links
    link = chat_links.build("graph all tags", "", None, {"M1.0": "c"}, "rig one", "plc.1", [])
    assert "/rigs/rig%20one/plcs/plc.1/" in link["graph"]
    assert chat_links.build("graph all tags", "", None, {"M1.0": "c"}, "a/b", "p", []) is None


def test_parse_last_strips_prefix_and_skips_empty():
    body = {"results": [{"series": [{"columns": ["time", "last_DB375.DBD16", "last_%R00341", "last_M1.0"],
                                     "values": [[0, 27.5, 3772.35, None]]}]}]}
    got = live_values.parse_last(body)
    assert got["values"] == {"DB375.DBD16": 27.5, "%R00341": 3772.35}
    assert got["raw"]["%R00341"] == "%R00341"
    assert live_values.parse_last({"results": [{}]})["values"] == {}


def test_fetch_merges_newest_row_with_last_of_each_field(monkeypatch):
    monkeypatch.setattr(live_values.slic_cloud, "rig_database", lambda r: "rig_x")
    live_values._cache.clear()
    live_values._last_cache.clear()
    monkeypatch.setattr(live_values, "mapping", lambda p: {"measurement": "SIMATIC_1", "rig_id": "r"})
    monkeypatch.setattr(live_values.slic_cloud, "configured", lambda: True)
    now = int(__import__("time").time() * 1000)

    def fake(sql, timeout=30.0, epoch="ms", **kw):
        if "LAST(*)" in sql:
            return {"results": [{"series": [{"columns": ["time", "last_I251.0", "last_DB375.DBD16", "last_M103.2"],
                                             "values": [[0, 1.0, 20.0, 0.0]]}]}]}
        return {"results": [{"series": [{"columns": ["time", "DB375.DBD16", "I251.0"], "values": [[now - 2000, 27.5, None]]}]}]}

    monkeypatch.setattr(live_values.slic_cloud, "query", fake)
    out = live_values.fetch("pX")
    assert out["ok"] and not out["stale"]
    assert out["values"] == {"DB375.DBD16": 27.5, "I251.0": 1.0, "M103.2": 0.0}  # newest row wins, the rest from LAST(*)
    assert out["logged"] == ["DB375.DBD16", "I251.0", "M103.2"]
    live_values._cache.clear()
    live_values._last_cache.clear()

    def partial(sql, timeout=30.0, epoch="ms", **kw):
        if "LAST(*)" in sql:
            raise RuntimeError("timeout")
        return fake(sql)

    monkeypatch.setattr(live_values.slic_cloud, "query", partial)
    out = live_values.fetch("pY")
    assert out["ok"] and "partial" in out and out["values"]["DB375.DBD16"] == 27.5
    live_values._cache.clear()
    live_values._last_cache.clear()


def test_discover_lists_measurements(monkeypatch, tmp_path):
    monkeypatch.setattr(live_values.slic_cloud, "rig_database", lambda r: "rig_x")
    f = tmp_path / "m.json"
    f.write_text(json.dumps({"plcs": {"p1": {"name": "Main", "measurement": "SIMATIC_1", "rig_id": "r1"}}}))
    monkeypatch.setattr(live_values, "MAP_FILE", f)
    monkeypatch.setattr(live_values.slic_cloud, "configured", lambda: True)
    now = int(__import__("time").time() * 1000)

    def fake(sql, timeout=30.0, epoch="ms", **kw):
        if sql == "SHOW MEASUREMENTS":
            return {"results": [{"series": [{"values": [["SIMATIC_1"], ["GE_1"], ["Console PLC GE"]]}]}]}
        if "LAST(*)" in sql:
            return {"results": [{"series": [{"columns": ["time", "last_%R1", "last_%R2"], "values": [[0, 1.0, 2.0]]}]}]} if "GE_1" in sql else {"results": [{"series": [{"columns": ["time", "last_M1.0"], "values": [[0, 1.0]]}]}]}
        if "GE_1" in sql:
            return {"results": [{}]}
        return {"results": [{"series": [{"columns": ["time", "M1.0"], "values": [[now - 1000, 1.0]]}]}]}

    monkeypatch.setattr(live_values.slic_cloud, "query", fake)
    out = live_values.discover()
    by = {x["measurement"]: x for x in out["measurements"]}
    assert by["SIMATIC_1"]["status"] == "live" and by["SIMATIC_1"]["linked_to"] == ["Main"]
    assert by["GE_1"]["status"] == "empty" and by["GE_1"]["fields"] == 2
    assert by["Console PLC GE"]["status"] == "live"


def test_extra_rows_are_marked_logged_so_they_can_be_ticked():
    tags = [{"name": "A", "address": "M1.0"}]
    live = {"configured": True, "ok": True, "stale": False, "no_data": False, "age_s": 1,
            "values": {"M1.0": 1.0, "%AI0100": 19.0}}
    summary = live_values.merge_tags(tags, live, None)
    extra = next(t for t in tags if t.get("extra"))
    assert extra["address"] == "%AI0100" and extra["live"] and extra["logged"] and extra["value"] == 19.0
    assert summary["extra"] == 1


def test_rig_database_is_found_per_rig_with_legacy_fallback(monkeypatch):
    rid = "06e5ff6a-aad6-47ee-8bef-73d5af0fe2f5"
    assert slic_cloud.pick_database(rid, ["_internal", "slicone", "rig_06E5FF6AAAD647EE8BEF73D5AF0FE2F5"]) == "rig_06E5FF6AAAD647EE8BEF73D5AF0FE2F5"
    assert slic_cloud.pick_database(rid, ["slicone", "rig_other"]) is None
    seen = []

    def fake(sql, timeout=30.0, epoch="ms", db=None):
        seen.append((sql, db))
        return {"results": [{"series": [{"values": [["slicone"], ["rig_06e5ff6aaad647ee8bef73d5af0fe2f5"]]}]}]}

    slic_cloud._db_cache.clear()
    monkeypatch.setattr(slic_cloud, "query", fake)
    assert slic_cloud.rig_database(rid) == "rig_06e5ff6aaad647ee8bef73d5af0fe2f5"
    assert seen == [("SHOW DATABASES", "")]
    slic_cloud.rig_database(rid)
    assert len(seen) == 1  # cached
    slic_cloud._db_cache.clear()
    monkeypatch.setattr(slic_cloud, "query", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    assert slic_cloud.rig_database("zz-1") == slic_cloud.config.SLIC_INFLUX_DB  # falls back to the legacy database
    slic_cloud._db_cache.clear()


def test_query_sends_the_requested_database_and_rejects_odd_names(monkeypatch):
    monkeypatch.setattr(slic_cloud.config, "SLIC_INFLUX_HOST", "http://h:8086")
    monkeypatch.setattr(slic_cloud.config, "SLIC_PUBLIC_KEY", "ro1")
    monkeypatch.setattr(slic_cloud.config, "SLIC_SECRET_KEY", "s1")
    urls = []

    class R:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b'{"results": []}'

    monkeypatch.setattr(slic_cloud.urllib.request, "urlopen", lambda req, timeout=0: urls.append(req.full_url) or R())
    slic_cloud.query("SHOW MEASUREMENTS", db="rig_abc")
    slic_cloud.query("SHOW DATABASES", db="")
    assert "db=rig_abc" in urls[0] and "db=" not in urls[1]
    with pytest.raises(ValueError):
        slic_cloud.query("SHOW MEASUREMENTS", db='x"; DROP')


def test_battleship_pause_stops_every_read_and_expires(tmp_path, monkeypatch):
    from slicbot import history
    monkeypatch.setattr(slic_cloud, "SWITCH_FILE", tmp_path / "sw.json")
    monkeypatch.setattr(slic_cloud, "_sw_state", None)
    monkeypatch.setattr(slic_cloud.config, "SLIC_INFLUX_HOST", "http://h:8086")
    monkeypatch.setattr(slic_cloud.config, "SLIC_PUBLIC_KEY", "ro1")
    monkeypatch.setattr(slic_cloud.config, "SLIC_SECRET_KEY", "s1")
    assert slic_cloud.configured() and slic_cloud.disconnected_state() is None
    st = slic_cloud.set_connected(False, "irvin", 30)
    assert st["by"] == "irvin" and 29 <= st["minutes_left"] <= 30
    assert not slic_cloud.configured() and slic_cloud.has_keys()
    assert "disconnected" in slic_cloud.off_reason()
    with pytest.raises(RuntimeError):
        slic_cloud.query("SHOW DATABASES", db="")
    assert slic_cloud.ping()["disconnected"]["by"] == "irvin"
    # saved to disk, so it survives an API restart
    monkeypatch.setattr(slic_cloud, "_sw_state", None)
    assert slic_cloud.disconnected_state()["by"] == "irvin"
    # tags see "off" and nothing live, with the reason
    monkeypatch.setattr(live_values, "mapping", lambda p: {"measurement": "M", "rig_id": "r"})
    live = live_values.fetch("pz")
    tags = [{"name": "A", "address": "M1.0"}]
    summary = live_values.merge_tags(tags, live, None)
    assert summary["status"] == "off" and summary["disconnected"]["by"] == "irvin" and len(tags) == 1 and not tags[0]["live"]
    with pytest.raises(history.HistoryError):
        monkeypatch.setattr(history, "logged_columns", lambda p, m: {})
        history.fetch("pz", ["M1.0"], 1_800_000_000_000 - 600_000, 1_800_000_000_000)
    # reconnect, and a pause that ran out is ignored
    slic_cloud.set_connected(True)
    assert slic_cloud.configured()
    monkeypatch.setattr(slic_cloud, "_sw_state", {"until": 1.0})
    assert slic_cloud.disconnected_state() is None


def test_chat_links_ge_addresses_from_answer():
    from slicbot import chat_links
    ans = "R00648 (%R00648) changed 23 times; AI0271 (%AI0271) too; %M00002 and %R00431."
    logged = {"%R00648": 1, "%AI0271": 1, "%M00002": 1, "%R00431": 1, "%R09999": 1}
    link = chat_links.build("show me in the graph where the torque changes in the last hour", ans, None, logged, "rig", "plc")
    assert link["tags"] == ["%R00648", "%AI0271", "%M00002", "%R00431"]
    assert link["range"] == "1h" and "view=graph" in link["graph"]


def test_chat_links_prefers_tags_named_in_question():
    from slicbot import chat_links
    ir = {"tags": [{"name": "DRL_REV", "address": "%M00002"}, {"name": "QUILL_RPM", "address": "%R00431"}]}
    logged = {"%M00002": 1, "%R00431": 1, "%R00366": 1}
    link = chat_links.build("graph DRL_REV and QUILL_RPM in the last hour", "also R00366 (%R00366)", ir, logged, "r", "p")
    assert link["tags"] == ["%M00002", "%R00431"]
