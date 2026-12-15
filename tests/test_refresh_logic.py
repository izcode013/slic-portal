"""Refresh stored program logic without uploading again."""
from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

import pytest

from slicbot import programs

ROOT = Path(__file__).resolve().parents[1]
STORED = (
    ROOT
    / "program_versions"
    / "plcs"
    / "a66de168-9a84-439e-96cc-d605583116c4"
    / "20261211-143145-db5a09"
)
SAMPLE = ROOT / "plc_programs" / "samples" / "Akita28_Hydraulics_v108.zip"
PLC = "a66de168-9a84-439e-96cc-d605583116c4"
HYDRAULICS = {
    "id": PLC,
    "name": "Hydraulics",
    "equipment": "",
    "notes": "",
}


def _copy_stored(tmp: Path) -> Path:
    if not STORED.is_dir():
        pytest.skip("Stored Akita28 hydraulics program is missing")
    dest = tmp / PLC / STORED.name
    shutil.copytree(STORED, dest)
    (tmp / PLC / "active.json").write_text(
        json.dumps({"id": STORED.name, "at": "2026-12-11T14:31:45", "by": "test"}),
        encoding="utf-8",
    )
    return dest


def _comparable(ir: dict) -> dict:
    data = json.loads(json.dumps(ir))
    for key in ("refreshed_at", "importer_version", "importer_versions"):
        data.pop(key, None)
    return data


def test_pack_for_hydraulics_is_not_transfer_pump():
    assert programs.pack_for_plc(HYDRAULICS, "Akita28_Hydraulics_v108.zip") == "Hydraulics"
    assert (
        programs.pack_for_plc(
            {"name": "S7-1200", "equipment": "Transfer Pump"},
            "TPC - Click to TIA.rar",
        )
        == "TPC"
    )


def test_refresh_matches_fresh_upload():
    tmp = Path(tempfile.mkdtemp())
    old_root = programs.ROOT
    programs.ROOT = tmp
    try:
        version = _copy_stored(tmp)
        if not SAMPLE.is_file():
            pytest.skip("Akita28_Hydraulics_v108.zip is not in plc_programs/samples")
        fresh_id = "fresh-plc"
        programs.upload(
            fresh_id,
            programs.pack_for_plc(HYDRAULICS, SAMPLE.name),
            SAMPLE.name,
            SAMPLE.read_bytes(),
            uploaded_by="test",
        )
        fresh = json.loads(
            (tmp / fresh_id / programs.active_id(fresh_id) / "logic.json").read_text(encoding="utf-8")
        )
        before = (version / "logic.json").read_bytes()
        result = programs.refresh_logic(PLC, row=HYDRAULICS, reload=False)
        assert result["ok"]
        assert result["pack"] == "Hydraulics"
        refreshed = json.loads((version / "logic.json").read_text(encoding="utf-8"))
        assert (version / "logic.prev.json").read_bytes() == before
        assert any(str(b.get("key") or "").startswith("ST:") or "MAVG" in str(b.get("name") or "") for b in refreshed["blocks"])
        assert _comparable(refreshed)["blocks"] == _comparable(fresh)["blocks"]
        assert refreshed.get("layout_source") == fresh.get("layout_source")
        assert refreshed.get("importer_version")
        assert refreshed.get("refreshed_at")
        meta = json.loads((version / "meta.json").read_text(encoding="utf-8"))
        assert meta["pack"] == "Hydraulics"
        assert meta["importer_version"] == refreshed["importer_version"]
        assert meta["refreshed_at"] == refreshed["refreshed_at"]
        assert meta.get("import_summary")
    finally:
        programs.ROOT = old_root


def test_failed_refresh_leaves_logic_unchanged():
    tmp = Path(tempfile.mkdtemp())
    old_root = programs.ROOT
    programs.ROOT = tmp
    try:
        version = _copy_stored(tmp)
        before = (version / "logic.json").read_bytes()
        meta_before = (version / "meta.json").read_bytes()
        prev_path = version / "logic.prev.json"
        prev_before = prev_path.read_bytes() if prev_path.is_file() else None
        project = version / "project"
        if project.is_dir():
            shutil.rmtree(project)
        with pytest.raises(programs.ProgramError):
            programs.refresh_logic(PLC, row=HYDRAULICS, reload=False)
        assert (version / "logic.json").read_bytes() == before
        assert (version / "meta.json").read_bytes() == meta_before
        # Failure must not create a new prev from the current (unchanged) logic.json.
        if prev_before is None:
            assert not (version / "logic.prev.json").exists()
        else:
            assert (version / "logic.prev.json").read_bytes() == prev_before

    finally:
        programs.ROOT = old_root
