from slicbot import chat_history as ch


def test_window_parse():
    assert ch.wants_window("what has been doing in the last hour?") == 60
    assert ch.wants_window("what changed in the past 30 minutes") == 30
    assert ch.wants_window("what happened over the last 2 days") == 2880
    assert ch.wants_window("what is the speed now") is None


def test_summarize(monkeypatch):
    def q(sql, *, timeout=0, db=None, epoch=None):
        fn = sql.split("SELECT ")[1].split("(")[0]
        v = {"COUNT": 4, "MIN": 0, "MAX": 1, "FIRST": 0, "LAST": 1}[fn]
        return {"results": [{"series": [{"columns": ["time", f"{fn.lower()}_%M00285"], "values": [[0, v]]}]}]}
    monkeypatch.setattr(ch.slic_cloud, "query", q)
    monkeypatch.setattr(ch.slic_cloud, "configured", lambda: True)
    monkeypatch.setattr(ch.slic_cloud, "rig_database", lambda r: "db")
    monkeypatch.setattr(ch.live_values, "mapping", lambda p: {"measurement": "M", "rig_id": "r"})
    monkeypatch.setattr(ch.live_values, "describe", lambda v, ir: [{"address": a, "symbol": "LOW_TRQ"} for a in v])
    t = ch.summarize("p", None, 60)
    assert "%M00285 [LOW_TRQ]: 4 logged changes" in t and "last 60 min" in t


def test_summarize_empty(monkeypatch):
    monkeypatch.setattr(ch.slic_cloud, "query", lambda *a, **k: {"results": [{}]})
    monkeypatch.setattr(ch.slic_cloud, "configured", lambda: True)
    monkeypatch.setattr(ch.slic_cloud, "rig_database", lambda r: "db")
    monkeypatch.setattr(ch.live_values, "mapping", lambda p: {"measurement": "M", "rig_id": "r"})
    assert "Nothing was logged" in ch.summarize("p", None, 60)


def test_followup_reuses_window():
    from slicbot import chat_history as c
    hist = [{"q": "what has been doing in the last hour?", "a": "which machine?"}]
    assert c.wants_window_in_chat("try again", hist) == 60
    assert c.wants_window_in_chat("try again", []) is None
    assert c.wants_window_in_chat("what is the pressure now", hist) is None


def test_summarize_reports_asked_tag_that_never_changed(monkeypatch):
    def q(sql, *, timeout=0, db=None, epoch=None):
        fn = sql.split("SELECT ")[1].split("(")[0]
        v = {"COUNT": 4, "MIN": 0, "MAX": 1, "FIRST": 0, "LAST": 1}[fn]
        return {"results": [{"series": [{"columns": ["time", f"{fn.lower()}_%M00002"], "values": [[0, v]]}]}]}
    monkeypatch.setattr(ch.slic_cloud, "query", q)
    monkeypatch.setattr(ch.slic_cloud, "configured", lambda: True)
    monkeypatch.setattr(ch.slic_cloud, "rig_database", lambda r: "db")
    monkeypatch.setattr(ch.live_values, "mapping", lambda p: {"measurement": "M", "rig_id": "r"})
    monkeypatch.setattr(ch.live_values, "describe", lambda v, ir: [{"address": a, "symbol": "X"} for a in v])
    t = ch.summarize("p", None, 60, focus=["%M00285"])
    assert "%M00285 [X]: NO change was logged" in t and "asked about" in t


def test_technician_style_does_not_refer_to_controls_engineer():
    from slicbot import ai
    t = ai.STYLES["technician"]
    assert "Never tell them to speak to" in t and "read-only" in t
