import pytest

from slicbot import history, live_values

M = {"measurement": "SIMATIC_1", "rig_id": "abc-123"}


def test_statement_is_fixed_shape_and_integers_only():
    sql = history.build_statement(M, ["I251.0", "DB375.DBD16"], 1_700_000_000_000, 1_700_003_600_000, 60)
    assert sql.startswith("SELECT max(\"I251.0\") AS \"v0\", mean(\"DB375.DBD16\") AS \"v1\" FROM \"SIMATIC_1\"")
    assert "\"rig_id\" = 'abc-123'" in sql and "time >= 1700000000000ms" in sql and "GROUP BY time(60s) fill(none)" in sql
    raw = history.build_statement(M, ["M103.2"], 1_700_000_000_000, 1_700_000_100_000, 0)
    assert "GROUP BY" not in raw and "ORDER BY time ASC" in raw
    with pytest.raises(history.HistoryError):
        history.build_statement(M, ['x"; DROP'], 1, 2, 60)


def test_range_rules():
    now = 1_800_000_000_000
    assert history.check_range(now - 3600_000, now, now_ms=now) == (now - 3600_000, now)
    assert history.check_range(now - 3600_000, now + 10**9, now_ms=now)[1] == now  # future end is clamped
    for bad in [(now, now - 1), (now - 40 * 86_400_000, now), ("x", now), (0, now)]:
        with pytest.raises(history.HistoryError):
            history.check_range(*bad, now_ms=now)


def test_step_choice():
    assert history.pick_step(3600, "auto") == 5            # 3600/1500 = 2.4 -> next round step is 5 s
    assert history.pick_step(31 * 86400, "auto") == 3600 * 2 or history.pick_step(31 * 86400, "auto") >= 1800
    assert history.pick_step(100, "raw") == 0 and history.pick_step(100, 60) == 60
    with pytest.raises(history.HistoryError):
        history.pick_step(100, 7)


def test_parse_and_csv():
    body = {"results": [{"series": [{"columns": ["time", "v0", "v1"], "values": [[1000, 1.0, None], [2000, 0.0, 2.5]]}]}]}
    got = history.parse(body, 2)
    assert got["times"] == [1000, 2000] and got["values"] == [[1.0, 0.0], [None, 2.5]]
    data = {"series": [{"address": "I251.0", "name": "DWJoystickDownSW"}, {"address": "DB375.DBD16", "name": ""}], **got}
    text = history.to_csv(data, "America/Regina").decode()
    lines = text.strip().split("\r\n")
    assert lines[0] == "time,time_utc,I251.0 (DWJoystickDownSW),DB375.DBD16"
    assert lines[1].endswith("1970-01-01T00:00:01+00:00,1.0,") and lines[1].startswith("1969-12-31T18:00:01-06:00")


def test_fetch_guards(monkeypatch):
    monkeypatch.setattr(history.slic_cloud, "rig_database", lambda r: "rig_x")
    monkeypatch.setattr(live_values, "mapping", lambda p: M)
    monkeypatch.setattr(history.slic_cloud, "configured", lambda: True)
    monkeypatch.setattr(history, "logged_columns", lambda p, m: {"I251.0": "I251.0"})
    seen = []
    monkeypatch.setattr(history.slic_cloud, "query", lambda sql, timeout=30.0, **kw: seen.append(sql) or {"results": [{"series": [{"columns": ["time", "v0"], "values": [[1_800_000_000_000, 1.0]]}]}]})
    now = 1_800_000_000_000
    monkeypatch.setattr(history.time, "time", lambda: now / 1000)
    out = history.fetch("p", ["i 251.0"], now - 600_000, now, "auto", hold=False)
    assert out["points"] == 1 and out["series"][0]["address"] == "I251.0" and seen and seen[0].startswith("SELECT")
    with pytest.raises(history.HistoryError):
        history.fetch("p", ["M1.0"], now - 600_000, now)  # not logged
    with pytest.raises(history.HistoryError):
        history.fetch("p", [], now - 600_000, now)
    with pytest.raises(history.HistoryError):
        history.fetch("p", [f"M{i}.0" for i in range(history.MAX_TAGS + 1)], now - 600_000, now)


def test_logged_columns_uses_last_of_every_field(monkeypatch):
    monkeypatch.setattr(history.slic_cloud, "rig_database", lambda r: "rig_x")
    seen = []
    body = {"results": [{"series": [{"columns": ["time", "last_I251.0", "last_%R00341", "last_M1.0"],
                                     "values": [[0, 1.0, 3772.35, None]]}]}]}
    monkeypatch.setattr(history.slic_cloud, "query", lambda sql, timeout=30.0, **kw: seen.append(sql) or body)
    history._cols_cache.clear()
    live_values._last_cache.clear()
    assert history.logged_columns("pp", M) == {"I251.0": "I251.0", "%R00341": "%R00341"}
    assert seen[0].startswith("SELECT LAST(*) FROM") and "now() - 31d" in seen[0] and "\"rig_id\" = 'abc-123'" in seen[0]
    history.logged_columns("pp", M)
    assert len(seen) == 1  # cached


def test_hold_forward_fills_and_extends():
    from slicbot import history as h
    out = h.hold_forward([2000, 4000], [[5.0, None], [None, None]], [1.0, 7.0], 1000, 6000)
    assert out["times"] == [1000, 2000, 4000, 6000]
    assert out["values"][0] == [1.0, 5.0, 5.0, 5.0]
    assert out["values"][1] == [7.0, 7.0, 7.0, 7.0]  # never changed in the window: flat line from the earlier value
    assert out["changed"][0] == [False, True, False, False]


def test_hold_forward_without_seed_starts_at_first_change():
    from slicbot import history as h
    out = h.hold_forward([2000], [[3.0]], [None], 1000, 3000)
    assert out["times"] == [2000, 3000] and out["values"][0] == [3.0, 3.0]


def test_envelope_statement_has_min_max_for_numbers_only():
    sql = history.build_statement(M, ["I251.0", "DB375.DBD16"], 1_700_000_000_000, 1_700_003_600_000, 60, envelope=True)
    assert 'min("DB375.DBD16") AS "n1"' in sql and 'max("DB375.DBD16") AS "x1"' in sql and '"n0"' not in sql


def test_fetch_returns_min_max_envelope(monkeypatch):
    monkeypatch.setattr(history.slic_cloud, "rig_database", lambda r: "rig_x")
    monkeypatch.setattr(live_values, "mapping", lambda p: M)
    monkeypatch.setattr(history.slic_cloud, "configured", lambda: True)
    monkeypatch.setattr(history, "logged_columns", lambda p, m: {"%R00648": "%R00648"})
    now = 1_800_000_000_000
    monkeypatch.setattr(history.time, "time", lambda: now / 1000)
    body = {"results": [{"series": [{"columns": ["time", "v0", "n0", "x0"], "values": [[now - 300_000, 10.0, -5.0, 27999.0]]}]}]}
    monkeypatch.setattr(history.slic_cloud, "query", lambda sql, timeout=30.0, **kw: body)
    out = history.fetch("p", ["%R00648"], now - 3_600_000, now, "auto", hold=False)
    assert out["values"][0] == [10.0] and out["mins"][0] == [-5.0] and out["maxs"][0] == [27999.0]


def test_values_are_not_rounded():
    body = {"results": [{"series": [{"columns": ["time", "v0"], "values": [[1, 1.8970000743865967], [2, 1.897]]}]}]}
    assert history.parse(body, 1)["values"][0] == [1.8970000743865967, 1.897]


def test_raw_keeps_the_exact_value():
    body = {"results": [{"series": [{"columns": ["time", "v0"], "values": [[1, 1.8970000743865967]]}]}]}
    assert history.parse(body, 1, exact=True)["values"][0] == [1.8970000743865967]
