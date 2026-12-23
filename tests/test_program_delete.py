import json

import pytest

from slicbot import history, live_values, programs, tag_notes


def test_delete_all_moves_everything_to_trash(tmp_path, monkeypatch):
    monkeypatch.setattr(programs, "ROOT", tmp_path / "plcs")
    monkeypatch.setattr(programs, "TRASH", tmp_path / "_deleted")
    plc = programs._plc_dir("plc-1")
    (plc / "20261215-120127-8d695d").mkdir(parents=True)
    (plc / "20261215-120127-8d695d" / "meta.json").write_text("{}")
    (plc / "20261215-120127-8d695d" / "logic.json").write_text("{}")
    (plc / "active.json").write_text(json.dumps({"id": "20261215-120127-8d695d"}))
    (plc / "tag_notes.json").write_text("{}")
    live_values._cache["plc-1"] = (0, {})
    history._cols_cache["plc-1"] = (0, {})
    out = programs.delete_all("plc-1", by="irvin")
    assert out["ok"] and out["versions"] == 1 and out["kept_as"].startswith("plc-1-")
    assert not plc.exists() and programs.active_id("plc-1") is None and programs.logic_document("plc-1") is None
    kept = tmp_path / "_deleted" / out["kept_as"]
    assert (kept / "20261215-120127-8d695d" / "logic.json").is_file() and (kept / "tag_notes.json").is_file()
    assert json.loads((kept / "deleted.json").read_text())["by"] == "irvin"
    assert "plc-1" not in live_values._cache and "plc-1" not in history._cols_cache
    with pytest.raises(programs.ProgramError):
        programs.delete_all("plc-1")  # nothing left
    with pytest.raises(programs.ProgramError):
        programs.delete_all("../x")
