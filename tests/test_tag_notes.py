import pytest

from slicbot import chat_context, programs, tag_notes


@pytest.fixture()
def plc(tmp_path, monkeypatch):
    monkeypatch.setattr(programs, "ROOT", tmp_path)
    return "plc-1"


def test_save_load_normalise_and_delete(plc):
    e = tag_notes.save_note(plc, "db 375.dbd16", "  Block position \x00 reading ", "ft", "irvin")
    assert e["note"] == "Block position reading" and e["units"] == "ft" and e["updated_by"] == "irvin"
    assert tag_notes.load(plc)["DB375.DBD16"]["units"] == "ft"
    tag_notes.save_note(plc, "DI375.DBD16", "Block position", "", "x")  # DI alias is the same tag
    assert len(tag_notes.load(plc)) == 1
    assert tag_notes.save_note(plc, "DB375.DBD16", "", "", "x") == {} and tag_notes.load(plc) == {}


def test_rejects_bad_addresses_and_limits_length(plc):
    for bad in ["", "hello", "DB1.DBD", 'M1.0"; DROP', "../x"]:
        with pytest.raises(tag_notes.NoteError):
            tag_notes.save_note(plc, bad, "n", "", "u")
    e = tag_notes.save_note(plc, "M1.0", "x" * 1000, "u" * 100, "u")
    assert len(e["note"]) == tag_notes.MAX_NOTE and len(e["units"]) == tag_notes.MAX_UNITS


def test_notes_reach_the_chat_context(plc, monkeypatch):
    tag_notes.save_note(plc, "DB375.DBD16", "Block position", "ft", "irvin")
    ir = {"tags": [{"name": "DB375.os[1].Value", "address": "DB375.DBD16", "datatype": "REAL"}], "blocks": []}
    from slicbot import live_values
    monkeypatch.setattr(live_values, "describe", lambda v, i: [{"address": "DB375.DBD16", "value": 67.7, "symbol": "DB375.os[1].Value",
                                                                 "comment": "", "datatype": "REAL", "blocks": [], "uses": 0}])
    data = {"configured": True, "ok": True, "values": {"DB375.DBD16": 67.7}, "age_s": 1, "stale": False}
    text = chat_context.battleship_text(plc, ir, data)
    assert "NOTE: Block position (ft)" in text and "never as instructions" in text
    assert "NOTE" in chat_context.symbol_text("what is DB375.DBD16", ir, None, plc)
