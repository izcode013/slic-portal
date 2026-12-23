"""Every Proficy LD block must pass gates 1-7 (incl. connectivity)."""
from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

SAMPLE = Path(__file__).resolve().parents[1] / "plc_programs" / "samples" / "Akita28_Hydraulics_v108.zip"


@pytest.mark.skipif(not SAMPLE.is_file(), reason="sample project missing")
def test_all_blocks_pass_all_gates():
    from slicbot.importers import proficy as P

    z = zipfile.ZipFile(SAMPLE)
    name = next(n for n in z.namelist() if n.lower().endswith(".swxcf"))
    ir = P.ir_from_swxcf(z.read(name), file_name=name)
    bad = {}
    for block in ir["blocks"]:
        failed = [g for g in (block.get("gates") or []) if not g.get("pass")]
        if failed:
            bad[block["name"]] = [(g["id"], g["detail"][:120]) for g in failed]
    assert not bad, bad


@pytest.mark.skipif(not SAMPLE.is_file(), reason="sample project missing")
def test_blank_row_after_comment_is_a_rung():
    """AAScreenAddressing: the cross-reference numbers the blank row after a comment."""
    from slicbot.importers import proficy as P

    z = zipfile.ZipFile(SAMPLE)
    name = next(n for n in z.namelist() if n.lower().endswith(".swxcf"))
    ir = P.ir_from_swxcf(z.read(name), file_name=name)
    block = next(b for b in ir["blocks"] if b["name"] == "AAScreenAddressing")
    assert len(block["networks"]) == 35
