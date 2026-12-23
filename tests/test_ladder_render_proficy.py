"""Proficy ladder drawing checks against PME layout rules (render only)."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from slicbot import ladder, logic_ir

ROOT = Path(__file__).resolve().parents[1]
STORED = (
    ROOT
    / "program_versions"
    / "plcs"
    / "a66de168-9a84-439e-96cc-d605583116c4"
    / "20261211-143145-db5a09"
    / "logic.json"
)
RENDER_DIR = ROOT / "tests" / "golden" / "ladder" / "proficy" / "Akita28_Hydraulics_v108" / "render"


def _ir():
    if not STORED.is_file():
        pytest.skip("Stored Akita28 hydraulics logic.json is missing")
    ir = logic_ir.read(STORED)
    assert ir and ir.get("blocks")
    return ir


def _sheet(which: str) -> str:
    html, _height = ladder.sheet_html({}, which, ir=_ir(), view="grid")
    return html


def _style_px(style: str, name: str) -> float | None:
    match = re.search(rf"{name}:\s*([-\d.]+)px", style or "")
    return float(match.group(1)) if match else None


def _boxes(html: str, *, instruction: str | None = None, type_: str = "function") -> list[dict]:
    out = []
    for match in re.finditer(r'<div class="grid-box"[^>]*>', html):
        chunk = match.group(0)
        if f'data-type="{type_}"' not in chunk:
            continue
        if instruction and f'data-instruction="{instruction}"' not in chunk:
            continue
        style_match = re.search(r'style="([^"]*)"', chunk)
        style = style_match.group(1) if style_match else ""
        col = re.search(r'data-col="(\d+)"', chunk)
        out.append({
            "left": _style_px(style, "left"),
            "top": _style_px(style, "top"),
            "width": _style_px(style, "width"),
            "height": _style_px(style, "height"),
            "col": int(col.group(1)) if col else None,
            "html": chunk,
        })
    return out


def _ops(html: str, side: str) -> list[dict]:
    out = []
    for match in re.finditer(
        rf'<div class="grid-op {side}"[^>]*style="([^"]*)"[^>]*>(.*?)</div>',
        html,
        re.DOTALL,
    ):
        style, body = match.group(1), match.group(2)
        tag = re.search(r'data-label="([^"]*)"', body)
        addr = re.search(r'data-address="([^"]*)"', body)
        out.append({
            "left": _style_px(style, "left"),
            "top": _style_px(style, "top"),
            "width": _style_px(style, "width"),
            "tag": tag.group(1) if tag else "",
            "address": addr.group(1) if addr else "",
            "body": body,
        })
    return out


def _rung_html(html: str, number: int) -> str:
    match = re.search(
        rf'<section class="grid-rung" data-rung="{number}"[^>]*>.*?</section>',
        html,
        re.DOTALL,
    )
    assert match, f"rung {number} missing"
    return match.group(0)


def test_main_calls_share_x_and_rail_reaches_box():
    html = _sheet("_MAIN")
    calls = _boxes(html, type_="call")
    assert len(calls) >= 3
    xs = {c["left"] for c in calls[:3]}
    assert len(xs) == 1
    x = next(iter(xs))
    assert x == ladder._GRID_W  # column 1
    # Lead wire from the rail (x=0) reaches the box left edge.
    assert re.search(rf'left:0px;top:\d+px;width:{int(x)}px;height:2px', html)


def test_aa_rung3_move_boxes_and_operands():
    html = _sheet("AAHydraulicsAddressing")
    rung = _rung_html(html, 3)
    boxes = _boxes(rung, instruction="MOVE_INT")
    assert len(boxes) == 3
    assert [b["col"] for b in boxes] == [2, 5, 8]  # vendor columns, as stored in the golden JSON
    assert all(b["width"] == ladder._GRID_W for b in boxes)
    box1 = boxes[0]
    ins = [op for op in _ops(rung, "in") if op["tag"] == "AI1006"]
    outs = [op for op in _ops(rung, "out") if op["tag"] == "MainAir_AnInput"]
    assert ins and outs
    assert ins[0]["address"] == "%AI1006"
    # Input sits left of the box; its right edge is near the IN pin.
    assert ins[0]["left"] + ins[0]["width"] <= box1["left"] + 1
    assert box1["left"] - (ins[0]["left"] + ins[0]["width"]) <= 20
    # Output sits right of box 1 and left of box 2.
    assert outs[0]["left"] >= box1["left"] + box1["width"] - 1
    assert outs[0]["left"] < boxes[1]["left"]
    # Address under the tag in the same operand block.
    assert re.search(
        r'data-label="AI1006".*data-address="%AI1006"',
        ins[0]["body"],
        re.DOTALL,
    )
    # No operand text inside or above the box (ops are outside; box has pin names only).
    for box in boxes:
        assert "grid-tag" not in box["html"]
        assert "AI1006" not in box["html"]
    # Whole rung fits the canvas width.
    canvas = re.search(r'grid-canvas" style="height:(\d+)px;width:(\d+)px"', rung)
    assert canvas
    assert max(b["left"] + b["width"] for b in boxes) <= float(canvas.group(2))


def test_joysticks_rung4_contact_and_literal():
    html = _sheet("AAJoysticksDirection")
    rung = _rung_html(html, 4)
    assert 'data-symbol="contact"' in rung
    assert "---| |" not in rung and "---|/|" not in rung
    assert re.search(
        r'data-label="Screen_Tugger1_inv".*data-address="%M02153"',
        rung,
        re.DOTALL,
    )
    ins = [op for op in _ops(rung, "in") if op["tag"] == "-1"]
    outs = [op for op in _ops(rung, "out") if op["tag"] == "Tug1_dir"]
    assert ins
    boxes = _boxes(rung, instruction="MOVE_INT")
    assert boxes
    assert ins[0]["left"] + ins[0]["width"] <= boxes[0]["left"] + 1
    assert outs and outs[0]["address"] == "%R01955"
    assert outs[0]["left"] >= boxes[0]["left"] + boxes[0]["width"] - 1


def _approx_boxes(html: str) -> list[tuple[float, float, float, float, str]]:
    """Axis-aligned boxes for text-bearing absolute elements."""
    boxes = []
    for match in re.finditer(
        r'<(?:div|span)[^>]*class="([^"]*)"[^>]*style="([^"]*)"[^>]*(?:>(.*?)</(?:div|span)>|/>)',
        html,
        re.DOTALL,
    ):
        cls, style, body = match.group(1), match.group(2), match.group(3) or ""
        if not any(k in cls for k in ("grid-op", "grid-contact", "grid-coil", "grid-box", "grid-unsupported")):
            continue
        left = _style_px(style, "left")
        top = _style_px(style, "top")
        width = _style_px(style, "width") or ladder._GRID_W
        height = _style_px(style, "height") or 24
        if left is None or top is None:
            continue
        text = re.sub(r"<[^>]+>", " ", body)
        text = re.sub(r"\s+", " ", text).strip()
        if not text and "grid-box" not in cls:
            continue
        boxes.append((left, top, left + width, top + height, text[:40]))
    return boxes


def test_no_text_overlaps_in_sample_blocks():
    for which in ("_MAIN", "AAHydraulicsAddressing", "AAJoysticksDirection", "PullDown"):
        html = _sheet(which)
        for rung_match in re.finditer(
            r'<section class="grid-rung"[^>]*>[\s\S]*?</section>',
            html,
        ):
            rung = rung_match.group(0)
            boxes = _approx_boxes(rung)
            for i, a in enumerate(boxes):
                for b in boxes[i + 1 :]:
                    if a[0] >= b[2] - 1 or b[0] >= a[2] - 1 or a[1] >= b[3] - 1 or b[1] >= a[3] - 1:
                        continue
                    # Skip box chrome vs its own pin-side operands (they share a y band by design).
                    if not a[4] or not b[4]:
                        continue
                    if a[4] == b[4]:
                        continue
                    overlap_w = min(a[2], b[2]) - max(a[0], b[0])
                    overlap_h = min(a[3], b[3]) - max(a[1], b[1])
                    if overlap_w > 12 and overlap_h > 10:
                        pytest.fail(f"{which}: overlap {a[4]!r} vs {b[4]!r}")


def test_rung_height_matches_rows():
    html = _sheet("AAHydraulicsAddressing")
    rung = _rung_html(html, 3)
    rows = int(re.search(r'data-rows="(\d+)"', rung).group(1))
    height = int(re.search(r'data-height="(\d+)"', rung).group(1))
    expected = rows * ladder._GRID_H
    assert abs(height - expected) <= 24


def test_render_pngs_with_playwright():
    playwright = pytest.importorskip("playwright.sync_api")
    from playwright.sync_api import sync_playwright

    RENDER_DIR.mkdir(parents=True, exist_ok=True)
    targets = {
        "_MAIN": None,
        "AAHydraulicsAddressing": list(range(1, 9)),
        "AAJoysticksDirection": list(range(1, 7)),
        "PullDown": None,
    }
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        for which, rungs in targets.items():
            html, _height = ladder.sheet_html({}, which, ir=_ir(), view="grid")
            if rungs:
                keep = []
                for number in rungs:
                    match = re.search(
                        rf'<section class="grid-rung" data-rung="{number}"[\s\S]*?</section>',
                        html,
                    )
                    if match:
                        keep.append(match.group(0))
                # Rebuild a short page with only the requested rungs.
                head = html.split('<div class="grid-sheet">', 1)[0]
                html = head + '<div class="grid-sheet">' + "".join(keep) + "</div></body></html>"
            path = RENDER_DIR / f"{which}.png"
            page.set_content(html, wait_until="load")
            page.locator(".grid-sheet").screenshot(path=str(path))
            assert path.is_file() and path.stat().st_size > 1000
        browser.close()
