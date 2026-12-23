"""Data blocks must show their fields in the viewer (they used to render as an empty network)."""
from slicbot import ladder


def _ir(verified=True):
    block = {"key": "DB241", "name": "Eng1DataStore1", "kind": "DB", "layout_verified": verified,
             "networks": [{"index": 1, "number": 1, "title": "Data block", "kind": "logic", "stl": [],
                           "data": ["Speed : REAL  // rpm", "Run : BOOL"], "branches": [[]], "output": []}]}
    return {"vendor": "step7", "blocks": [block]}


def test_data_block_lists_fields_and_comments():
    page, height = ladder.sheet_html({}, "DB241", ir=_ir())
    assert "Speed : REAL" in page and "rpm" in page and "Run : BOOL" in page
    assert "Eng1DataStore1" in page and height > 80
    assert "not verified" not in page


def test_unverified_data_block_says_so():
    page, _ = ladder.sheet_html({}, "DB241", ir=_ir(verified=False))
    assert "not verified" in page
