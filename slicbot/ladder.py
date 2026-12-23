"""Live ladder for the transfer-pump program.

Monitor text is green for True/On and red for False/Off/empty.
Technicians see True/False; drillers/managers see On/Off.
Symbol shapes follow docs/TIA_LAD_Reference.md (samples win if they disagree).
"""
import html
import re

from slicbot import explain

_GREEN = "#3DDC97"
_RED = "#E06A6A"
_GREY = "#8A97A1"
_WIRE = "#5C6B76"
_INK = "#E7EEF2"
_MUTED = "#A9B8C4"
_AMBER = "#F3D48A"

# True while building a sheet: crew wording (On/Off) vs tech (True/False).
_CREW_LABELS = False
_PME_STYLE = False

# Bump when the rung list / symbol map changes so a running app reloads once.
_rungs = 15
# After Logic Refresh, prefer Openness XML over the hand-built fallback.
USE_XML = True


def sheet_html(values: dict | None, which: str, *, crew: bool = False, dark: bool = False,
               folder=None, ir=None, view: str = "readable") -> tuple[str, int]:
    """Full HTML document and a height that fits the rungs. dark=True uses the chart's dark palette.
    folder: a PLC's own export folder; ir: optional logic IR (preferred over XML)."""
    global _CREW_LABELS, _PME_STYLE
    _CREW_LABELS = bool(crew)
    values = values or {}
    heading, block, rungs = _sheet(which, values, folder, ir=ir)
    if ir:
        from slicbot import logic_ir

        drawn = logic_ir.block_for_sheet(ir, which)
        if drawn and (
            drawn.get("kind") == "ST"
            or (
                not drawn.get("grid")
                and not any(rung.get("grid_draw") for rung in rungs)
                and (ir.get("vendor") or "") == "proficy"
                and drawn.get("kind") not in {"LD", None, ""}
            )
        ):
            body, height = _render_text_block(drawn)
            page = _page(body)
            return (_dim(page) if dark else page), height
        if drawn and drawn.get("kind") == "DB" and any(
                isinstance(n, dict) and n.get("data") for n in drawn.get("networks") or []):
            body, height = _render_data_block(drawn)
            page = _page(body)
            return (_dim(page) if dark else page), height
        if drawn and drawn.get("kind") == "STL" and drawn.get("networks"):
            body, height = _render_step7_block(drawn)
            page = _page(body)
            return (_dim(page) if dark else page), height
        if drawn and not drawn.get("networks"):
            body = (
                f"<h2>{html.escape(str(drawn.get('name') or which))}</h2>"
                f"<p>unsupported: {html.escape(str(drawn.get('kind') or 'block'))}</p>"
            )
            page = _page(body)
            return (_dim(page) if dark else page), 80
    if any(rung.get("grid_draw") for rung in rungs):
        if (view or "readable") != "grid":
            from slicbot import ladder_readable

            body, height = ladder_readable.render_block(heading, block, rungs, _grid_rung)
            page = _page(body)
            return (_dim(page) if dark else page), height
        body, height = _render_grid(heading, block, rungs)
        page = _page(body)
        return (_dim(page) if dark else page), height
    # TIA and L5X keep the branches/output drawing.
    style = "tia"
    _PME_STYLE = False
    body = _render(heading, block, rungs, style=style)
    height = 36
    for rung in rungs:
        height += 132 + 88 * max(0, len(rung["branches"]) - 1)
        try:
            for item in rung["out"](False):
                if item.get("kind") == "fb":
                    pins = max(len(item.get("inputs") or []), len(item.get("outputs") or []), 1)
                    height += 36 + 64 * pins
        except Exception:
            pass
    page = _page(body)
    return (_dim(page) if dark else page), height


# Light ladder colours -> dark palette used by the Chart (bg #212121, panel #2C2C2C).
_DARK_MAP = {
    "#d0d0d0": "#212121",  # page background
    "#fff": "#2C2C2C",  # networks, contact/coil fills
    "#f7f7f7": "#363636",  # compare / box fills
    "#e6e6e6": "#383838",  # network header
    "#b5b5b5": "#4A4A4A",  # network border
    "#c8c8c8": "#4A4A4A",  # header rule
    "#4d4d4d": "#6E6E6E",  # box border
    "#1a1a1a": "#F3F3F3",  # body text
    "#333": "#D0D0D0",
    "#222": "#E6E6E6",
    "#555": "#B8B8B8",
    "#111": "#D6D6D6",  # wires and contact outlines
    "#aaa": "#777777",
    "#128a3e": "#3DDC97",  # ON (green)
    "#c8102e": "#E06A6A",  # OFF (red)
    "#8a5a00": "#F3D48A",  # calc values
    "#2a4a9a": "#8FB4FF",  # PME CALL border
    "#1a3a8a": "#B7CCFF",  # PME CALL label
    "#2a4fd0": "#8FB4FF",  # PME power rail and wires
    "#b0b0b0": "#4A4A4A",  # PME sheet border
    "#c4c4c4": "#4A4A4A",  # PME grid dots
}
_HEX_RE = re.compile(r"#[0-9a-fA-F]{3,6}\b")


def _dim(page: str) -> str:
    """Re-colour the light ladder page for dark mode in a single pass (no chained swaps)."""
    return _HEX_RE.sub(lambda m: _DARK_MAP.get(m.group(0).lower(), m.group(0)), page)


def _sheet(which: str, values: dict, folder=None, ir=None) -> tuple[str, str, list]:
    """Prefer logic IR, then SimaticML export, then built-in TPC rungs."""
    meta = {
        "OB1": ("OB1", '"Main"'),
        "AI": ("FB1", '"AI_Scaling"'),
        "TANK": ("FC1", '"TANK"'),
        "TP1": ("FC2", '"TP1_CNTRL"'),
        "TP2": ("FC3", '"TP2_CNTRL"'),
    }
    heading, block = meta.get(which, (which, f'"{which}"'))
    if ir:
        try:
            from slicbot import logic_ir
            ir_block = logic_ir.block_for_sheet(ir, which)
            if ir_block:
                heading = which
                block = f'"{ir_block.get("name") or which}"'
            parsed = logic_ir.sheet_rungs(ir, which, values)
            if parsed is not None and not _ir_calls_broken(parsed):
                return heading, block, parsed
            # Any stored program IR stays on its own sheets (never TPC sample rungs).
            if ir.get("blocks"):
                return heading, block, parsed or []
            if (ir.get("vendor") or "") != "tia":
                return heading, block, parsed or []
        except Exception:
            if (ir or {}).get("blocks") or (ir or {}).get("vendor") not in (None, "", "tia"):
                return heading, block, []
    if USE_XML and folder is not None:
        try:
            from slicbot import tia_xml
            parsed = tia_xml.sheet_rungs(which, values, folder)
            if parsed:
                return heading, block, parsed
        except Exception:
            pass
    # Built-in TPC sheets are only a last resort for the sample program, never a foreign upload.
    if folder is not None:
        return heading, block, []
    built = {
        "OB1": _main(values),
        "AI": _scaling(values),
        "TANK": _tank(values),
        "TP1": _pump(values, "TP1"),
        "TP2": _pump(values, "TP2"),
    }
    return heading, block, built.get(which, [])


def _ir_calls_broken(rungs: list) -> bool:
    """True when IR lost FB/FC names and only has generic Call CALL."""
    for rung in rungs:
        try:
            outs = rung["out"](False)
        except Exception:
            continue
        for item in outs:
            if item.get("kind") == "calc" and item.get("title") == "CALL":
                detail = (item.get("detail") or "").strip()
                if detail in {"", "CALL", "?"}:
                    return True
    return False


_ADDR = {
    "TP1_VFD_Running": "%I0.0", "TP2_VFD_Running": "%I0.1",
    "TP1_VFD_Ready": "%I0.2", "TP2_VFD_Ready": "%I0.3",
    "TP1_Local_PLC": "%I0.4", "TP1_DH_PLC": "%I0.5",
    "TP2_Local_PLC": "%I0.6", "TP2_DH_PLC": "%I0.7",
    "BP1_Lamp": "%Q0.0", "BP2_Lamp": "%Q0.1",
    "TP1_VFD_Run": "%Q0.2", "TP2_VFD_Run": "%Q0.3",
    "AI_TP1_Speed": "%IW100", "AI_TP2_Speed": "%IW102", "AI_Level_Probe": "%IW64",
    "AI_TP1_Current": "%IW106", "AI_TP2_Current": "%IW108",
}


def _page(body: str) -> str:
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8">
<style>
  html, body {{ margin: 0; background: #d0d0d0; color: #1a1a1a; font-family: "Segoe UI", sans-serif; }}
  body {{ padding: 10px 12px 16px; overflow-x: auto; }}
  h2 {{ margin: 0 0 8px; font-size: 13px; font-weight: 600; color: #333; }}
  .network {{ background: #fff; border: 1px solid #b5b5b5; margin: 0 0 8px; min-width: 760px; }}
  .nethead {{ background: #e6e6e6; border-bottom: 1px solid #c8c8c8; padding: 3px 8px; font-size: 13px; font-weight: 600; }}
  .netnote {{ padding: 3px 28px 0; color: #555; font-size: 12px; min-height: 8px; }}
  .canvas {{
    display: flex; align-items: flex-start; padding: 4px 12px 10px 8px; width: 100%;
    box-sizing: border-box;
  }}
  /*
   * OR (XML Part O): left + right vertical buses sit on the branch edges (no padding
   * gap). Each row: arm → contacts → wire-grow → arm, so short rows still meet both
   * buses. After the OR block, .pin-out runs into the box/coil EN at wire height.
   */
  .rail {{
    width: 2px; background: #111; flex: none; margin-top: 27px; align-self: flex-start;
  }}
  .branches {{
    flex: none; display: flex; flex-direction: column; align-items: stretch; position: relative;
  }}
  .branch {{
    display: flex; align-items: flex-start; min-height: 96px; height: 96px; position: relative;
    box-sizing: border-box;
  }}
  .branches.multi {{
    padding: 0;
  }}
  .branches.multi .or-v {{
    position: absolute; top: 27px; width: 2px; background: #111; z-index: 2;
    /* height set inline: 2px + (rows-1)*96 */
  }}
  .branches.multi .or-v.left {{ left: 0; }}
  .branches.multi .or-v.right {{ right: 0; }}
  .arm {{
    width: 14px; height: 2px; background: #111; margin-top: 27px; flex: none; z-index: 1;
  }}
  .wire-grow {{
    flex: 1 1 auto; height: 2px; background: #111; margin-top: 27px; min-width: 8px;
  }}
  .lead, .gap {{ width: 18px; height: 2px; background: #111; margin-top: 27px; flex: none; }}
  .pin-in {{ width: 14px; height: 2px; background: #111; margin-top: 27px; flex: none; }}
  .fb-link {{
    width: 36px; height: 2px; background: #111; margin-top: 27px; flex: none;
    margin-left: -12px; margin-right: -2px; position: relative; z-index: 3;
  }}
  .pin-out {{
    width: 28px; height: 2px; background: #111; margin-top: 27px; flex: none; align-self: flex-start;
    /* Bleed 2px under the box border so EN never shows a hairline gap. */
    margin-right: -2px; position: relative; z-index: 3;
  }}
  .tail {{
    flex: 1 1 auto; height: 2px; background: #111; margin-top: 27px; min-width: 64px;
    margin-left: -2px; position: relative; z-index: 3;
  }}
  .contact, .compare, .coil {{ position: relative; text-align: center; color: #111; padding: 0 2px; }}
  .contact::after, .compare::after, .coil::after {{
    content: ""; position: absolute; left: 0; right: 0; top: 27px; height: 2px; background: #111; z-index: 0;
  }}
  .compare {{ min-width: 120px; }}
  .contact {{ min-width: 108px; }}
  .coil {{ min-width: 72px; }}
  .addr {{ height: 16px; font-size: 11px; color: #333; white-space: nowrap; }}
  .glyph {{ height: 24px; color: #222; position: relative; z-index: 1; }}
  .glyph svg {{ display: block; margin: 0 auto; background: #fff; }}
  /* Text coil ( ) / (S) / (R) — never crescent paths */
  .coil-glyph {{
    display: inline-block; min-width: 36px; height: 24px; line-height: 24px;
    font-family: "Segoe UI", "Consolas", monospace; font-size: 22px; font-weight: 600;
    letter-spacing: 0.02em; background: #fff; position: relative; z-index: 1;
  }}
  .coil-glyph .mark {{
    display: inline-block; min-width: 0.7em; font-size: 13px; font-weight: 700;
    vertical-align: 1px;
  }}
  .op {{ font-size: 12px; line-height: 1.15; white-space: nowrap; }}
  .op-type {{ font-size: 11px; color: #555; line-height: 1; }}
  .mon {{ font-size: 12px; font-weight: 700; white-space: nowrap; }}
  /* Power / compare result colors the symbol; monitor text uses val-* when set */
  .on .glyph, .on .coil-glyph {{ color: #128a3e; }}
  .off .glyph, .off .coil-glyph {{ color: #c8102e; }}
  .unk .glyph, .unk .coil-glyph {{ color: #c8102e; }}
  .on .mon {{ color: #128a3e; }}
  .off .mon, .unk .mon {{ color: #c8102e; }}
  .mon.val-true {{ color: #128a3e !important; }}
  .mon.val-false {{ color: #c8102e !important; }}
  .tia {{
    border: 1px solid #4d4d4d; background: #f7f7f7; min-width: 230px; margin: 0;
    font-size: 12px; color: #111; flex: none;
    position: relative; z-index: 2;
  }}
  /* No inset stub — powered state colors the EN wire instead. */
  .tia-name {{ height: 16px; text-align: center; font-weight: 700; }}
  .tia-power {{
    height: 24px; display: flex; align-items: center; justify-content: space-between;
    padding: 0 8px 0 10px; font-size: 11px; background: #f7f7f7; position: relative; z-index: 1;
  }}
  /* Stems from EN/ENO so the box border never looks cut from pin-out/tail. */
  .tia-power::before, .tia-power::after {{
    content: ""; position: absolute; top: 11px; width: 12px; height: 2px; background: #111; z-index: 2;
  }}
  .tia-power::before {{ left: -12px; }}
  .tia-power::after {{ right: -12px; }}
  .tia.powered .tia-power::before, .tia.powered .tia-power::after {{ background: #128a3e; }}
  .canvas:has(.tia.powered) .pin-out,
  .canvas:has(.tia.powered) .pin-in {{ background: #128a3e; }}
  .tia-power .eno-off {{ color: #aaa; }}
  .tia.powered .tia-power > span:first-child {{ color: #128a3e; font-weight: 700; }}
  .tia-row {{ display: flex; gap: 8px; align-items: baseline; padding: 0 8px 2px; white-space: nowrap; }}
  .pin {{ color: #333; min-width: 34px; }}
  .pval {{ font-weight: 700; }}
  .calc-line {{ padding: 0 8px 2px; white-space: nowrap; }}
  .calc-line .mon {{ color: #8a5a00; }}
  .rung-no {{
    width: 22px; flex: none; margin-top: 20px; font-size: 13px; color: #333; text-align: right;
    padding-right: 6px;
  }}
  .pme-call {{
    border: 1px solid #2a4a9a; background: #fff; min-width: 188px; min-height: 54px;
    margin-top: 6px; flex: none; position: relative; z-index: 2;
  }}
  .pme-call-name {{
    color: #1a3a8a; font-weight: 700; font-size: 12px; padding: 3px 8px 0; white-space: nowrap;
  }}
  .pme-call-body {{ height: 28px; }}
  .pme-sheet {{
    position: relative; background-color: #f7f7f7;
    background-image: radial-gradient(#c4c4c4 1px, transparent 1px);
    background-size: 11px 11px; border: 1px solid #b0b0b0;
    padding: 10px 16px 18px 4px; min-width: 640px;
  }}
  .pme-rungs {{ position: relative; }}
  .pme-rungs::before {{
    content: ""; position: absolute; left: 34px; top: 22px; bottom: 22px;
    width: 3px; background: #2a4fd0; z-index: 1;
  }}
  .pme-sheet .network {{
    background: transparent; border: 0; margin: 0; min-width: 0;
  }}
  .pme-sheet .nethead, .pme-sheet .netnote {{ display: none; }}
  .pme-sheet .pme-comment {{
    padding: 2px 0 0 48px; color: #333; font-size: 12px;
  }}
  .pme-sheet .canvas {{ padding: 0 4px 0 0; align-items: flex-start; width: auto; }}
  .pme-sheet .rail {{ display: none; }}
  .pme-sheet .rung-no {{
    width: 28px; margin-top: 18px; text-align: right; padding-right: 16px;
    font-size: 14px; color: #222; position: relative; z-index: 2;
  }}
  .pme-sheet .lead {{
    width: 22px; background: #2a4fd0; margin-top: 27px;
  }}
  .pme-sheet .pin-in, .pme-sheet .pin-out, .pme-sheet .gap, .pme-sheet .arm,
  .pme-sheet .wire-grow {{ background: #2a4fd0; }}
  .pme-sheet .branches.multi .or-v {{ background: #2a4fd0; }}
  .pme-sheet .pme-call {{
    margin-top: 0; border: 1.5px solid #2a4fd0; background: #fff;
    min-width: 196px; min-height: 56px;
  }}
  .pme-sheet .pme-call-name {{
    color: #1a3a8a; font-weight: 700; font-size: 12px; padding: 4px 8px 0;
  }}
  .pme-sheet .tail {{
    flex: none; width: 26px; min-width: 26px; background: #2a4fd0;
    margin-top: 27px; margin-left: -1px;
  }}
  .pme-sheet .branch {{ min-height: 68px; height: 68px; }}
  .pme-note {{ padding: 8px 0 2px 48px; }}
  .pme-fb-wrap {{ display: flex; align-items: flex-end; flex: none; margin-top: 4px; margin-left: 10px; }}
  .pme-fb-ins {{ display: flex; flex-direction: column; justify-content: flex-end; padding-bottom: 4px; }}
  .pme-fb-in {{
    min-width: 108px; text-align: right; color: #1a3a8a; font-weight: 700;
    font-size: 12px; padding: 3px 8px 3px 0; height: 22px; box-sizing: border-box;
  }}
  .pme-fb {{
    border: 1.5px solid #2a4fd0; background: #fff; min-width: 210px;
    margin-top: 0; flex: none; position: relative; z-index: 2;
  }}
  .pme-fb-title {{
    color: #1a3a8a; font-weight: 700; font-size: 12px; text-align: center;
    padding: 3px 8px 2px;
  }}
  .pme-fb-row {{
    display: flex; align-items: center; gap: 8px; padding: 3px 8px; font-size: 12px;
  }}
  .pme-fb-pin {{ color: #1a3a8a; min-width: 78px; }}
  .pme-fb-pin.out {{ text-align: right; min-width: 58px; }}
  .pme-fb-out {{ min-width: 12px; }}
  .pme-sheet .contact .op {{ color: #1a3a8a; font-weight: 700; }}
  .fb-wrap {{ display: flex; align-items: flex-start; flex: none; }}
  .fb-ins, .fb-outs {{ display: flex; flex-direction: column; padding-top: 40px; position: relative; min-width: 18px; }}
  .fb-power-in, .fb-power-out {{
    position: absolute; top: 27px; left: -2px; right: -2px; height: 2px; background: #111; z-index: 1;
  }}
  .fb-wrap:has(.powered) .fb-power-in {{ background: #128a3e; }}
  .fb-in, .fb-out {{ display: flex; align-items: center; box-sizing: border-box; }}
  .fb-tag {{ font-size: 12px; font-weight: 700; white-space: nowrap; padding: 0 6px; }}
  .fb-wire {{ width: 28px; height: 2px; background: #111; flex: none; }}
  .fb-wire.short {{ width: 16px; }}
  .fb-box {{
    border: 1px solid #4d4d4d; background: #f7f7f7; min-width: 168px;
    position: relative; z-index: 2; font-size: 12px; color: #111;
  }}
  .fb-pinrow {{
    display: flex; justify-content: space-between; align-items: center;
    padding: 0 8px; box-sizing: border-box; gap: 16px;
  }}
  .fb-pinrow .pin {{ color: #333; }}
  .fb-out .coil {{ min-width: 88px; }}
  .st-text {{ margin: 8px 0 0 12px; padding-left: 18px; font: 13px/1.35 Consolas, monospace; color: {_MUTED}; }}
  .approx-note {{
    margin: 0 0 8px; padding: 6px 10px; background: #fff6e0; border: 1px solid #e0c070;
    color: #6a4b00; font-size: 13px;
  }}
  .grid-sheet {{
    position: relative; background: #f4f6f8; border: 1px solid #b0b0b0;
    padding: 6px 8px 10px; overflow-x: auto;
  }}
  .grid-rung {{ position: relative; margin: 0 0 4px; }}
  .grid-no {{
    position: absolute; left: 0; top: 10px; width: 22px; text-align: right;
    font-size: 12px; color: #222; z-index: 4;
  }}
  .grid-comment-rung {{
    position: relative; margin-left: 28px; height: 28px;
  }}
  .grid-comment-line {{
    position: absolute; left: 18px; right: 8px; top: 12px; height: 0;
    border-top: 2px dotted #7b3fa0;
  }}
  .grid-comment-icon {{
    position: absolute; left: 20px; top: 4px; width: 14px; height: 14px;
    background: #f5d76e; border: 1px solid #c9a227; border-radius: 2px; z-index: 2;
  }}
  .grid-comment-text {{
    position: absolute; left: 40px; right: 16px; top: 4px; text-align: center;
    color: #7b3fa0; font-size: 12px; font-weight: 600; white-space: nowrap;
    overflow: hidden; text-overflow: ellipsis; z-index: 2;
  }}
  .grid-canvas {{ position: relative; margin-left: 28px; background-image:
    radial-gradient(circle, #9db4c9 0.7px, transparent 0.8px);
    background-size: var(--cell-w) var(--cell-h); background-position: 0 0;
  }}
  .grid-rail {{
    position: absolute; top: 0; bottom: 0; width: 3px; background: #2a4fd0; z-index: 1;
  }}
  .grid-wire {{ position: absolute; background: #2a4fd0; z-index: 1; }}
  .grid-box {{
    position: absolute; border: 1.5px solid #2a4fd0; background: #fff; z-index: 2;
    box-sizing: border-box; overflow: visible;
  }}
  .grid-box-name {{
    color: #1a3a8a; font-weight: 700; font-size: 11px; text-align: center;
    white-space: normal; word-break: break-word; padding: 2px 2px 0; line-height: 1.1;
  }}
  .grid-box-param {{
    color: #222; font-size: 11px; text-align: center; white-space: nowrap; line-height: 1.1;
  }}
  .grid-pin-name {{
    position: absolute; font-size: 10px; color: #1a3a8a; font-weight: 600; line-height: 1;
  }}
  .grid-pin-name.in {{ left: 3px; text-align: left; }}
  .grid-pin-name.out {{ right: 3px; text-align: right; }}
  .grid-op {{
    position: absolute; z-index: 3; max-width: calc(var(--cell-w) - 8px);
    line-height: 1.1;
  }}
  .grid-op.in {{ text-align: right; }}
  .grid-op.out {{ text-align: left; }}
  .grid-tag {{
    display: block; color: #1a3a8a; font-weight: 700; font-size: 11px;
    white-space: normal; word-break: break-word; line-height: 1.1;
  }}
  .grid-addr {{ display: block; color: #8a8a8a; font-size: 10px; white-space: nowrap; line-height: 1.05; }}
  .grid-live {{ display: block; font-size: 10px; font-weight: 700; white-space: nowrap; color: #128a3e; }}
  .grid-contact, .grid-coil {{
    position: absolute; z-index: 2; width: var(--cell-w); text-align: center;
  }}
  .grid-sym-svg {{ display: block; margin: 0 auto; }}
  .grid-unsupported {{
    position: absolute; color: #8a1c1c; font-size: 11px; white-space: nowrap; z-index: 2;
  }}
  a.grid-call-link {{ color: inherit; text-decoration: none; }}
  a.grid-call-link:hover .grid-box-name {{ text-decoration: underline; }}
</style></head>
<body>{body}{_VIEW_JS}</body></html>"""


# PME-like fixed cell size. Function boxes are exactly one cell wide.
_GRID_W = 100
_GRID_H = 56
_GRID_RAIL = 0
_GRID_WIRE_Y = 30
_GRID_PIN_H = 18
_GRID_BOX_TOP = 4
_GRID_TITLE_H = 14
_GRID_OP_GAP = 6


def _operand_bits(operand: dict, values: dict) -> str:
    tag = operand.get("tag") or operand.get("literal")
    if tag is None or tag == "":
        return ""
    address = operand.get("address") or ""
    live = ""
    key = str(tag)
    if key in values:
        raw = values[key]
        if isinstance(raw, bool):
            live = ("On" if raw else "Off") if _CREW_LABELS else ("True" if raw else "False")
        elif raw is not None and str(raw) not in {"", "NA", "N/A"}:
            live = str(raw)
    bits = [f'<span class="grid-tag" data-label="{html.escape(key)}">{html.escape(key)}</span>']
    if address:
        bits.append(
            f'<span class="grid-addr" data-address="{html.escape(str(address))}">{html.escape(str(address))}</span>'
        )
    if live:
        bits.append(f'<span class="grid-live">{html.escape(live)}</span>')
    return "".join(bits)


def _instruction_title(name: str) -> str:
    text = str(name or "FUNCTION").replace("_", " ")
    return text


def _contact_svg(kind: str) -> str:
    """Drawn contact symbol (not ASCII text)."""
    if kind == "NC":
        path = (
            '<line x1="2" y1="12" x2="10" y2="12" stroke="#1a1a1a" stroke-width="2"/>'
            '<line x1="10" y1="4" x2="10" y2="20" stroke="#1a1a1a" stroke-width="2"/>'
            '<line x1="22" y1="4" x2="22" y2="20" stroke="#1a1a1a" stroke-width="2"/>'
            '<line x1="22" y1="12" x2="30" y2="12" stroke="#1a1a1a" stroke-width="2"/>'
            '<line x1="8" y1="20" x2="24" y2="4" stroke="#1a1a1a" stroke-width="2"/>'
        )
    elif kind == "P":
        path = (
            '<line x1="2" y1="12" x2="10" y2="12" stroke="#1a1a1a" stroke-width="2"/>'
            '<line x1="10" y1="4" x2="10" y2="20" stroke="#1a1a1a" stroke-width="2"/>'
            '<line x1="22" y1="4" x2="22" y2="20" stroke="#1a1a1a" stroke-width="2"/>'
            '<line x1="22" y1="12" x2="30" y2="12" stroke="#1a1a1a" stroke-width="2"/>'
            '<polyline points="14,16 16,8 18,16" fill="none" stroke="#1a1a1a" stroke-width="1.5"/>'
        )
    elif kind == "N":
        path = (
            '<line x1="2" y1="12" x2="10" y2="12" stroke="#1a1a1a" stroke-width="2"/>'
            '<line x1="10" y1="4" x2="10" y2="20" stroke="#1a1a1a" stroke-width="2"/>'
            '<line x1="22" y1="4" x2="22" y2="20" stroke="#1a1a1a" stroke-width="2"/>'
            '<line x1="22" y1="12" x2="30" y2="12" stroke="#1a1a1a" stroke-width="2"/>'
            '<polyline points="14,8 16,16 18,8" fill="none" stroke="#1a1a1a" stroke-width="1.5"/>'
        )
    else:
        path = (
            '<line x1="2" y1="12" x2="10" y2="12" stroke="#1a1a1a" stroke-width="2"/>'
            '<line x1="10" y1="4" x2="10" y2="20" stroke="#1a1a1a" stroke-width="2"/>'
            '<line x1="22" y1="4" x2="22" y2="20" stroke="#1a1a1a" stroke-width="2"/>'
            '<line x1="22" y1="12" x2="30" y2="12" stroke="#1a1a1a" stroke-width="2"/>'
        )
    return (
        f'<svg class="grid-sym-svg" data-symbol="contact" width="32" height="24" viewBox="0 0 32 24">'
        f"{path}</svg>"
    )


def _coil_svg(kind: str) -> str:
    mark = {"set": "S", "reset": "R", "nc": "/", "p": "↑", "n": "↓", "pos": "P", "neg": "/"}.get(kind or "", "")
    label = f'<text x="16" y="16" text-anchor="middle" font-size="11" fill="#1a1a1a">{html.escape(mark)}</text>' if mark else ""
    return (
        f'<svg class="grid-sym-svg" data-symbol="coil" width="36" height="24" viewBox="0 0 36 24">'
        f'<line x1="2" y1="12" x2="8" y2="12" stroke="#1a1a1a" stroke-width="2"/>'
        f'<circle cx="18" cy="12" r="8" fill="none" stroke="#1a1a1a" stroke-width="2"/>'
        f'<line x1="28" y1="12" x2="34" y2="12" stroke="#1a1a1a" stroke-width="2"/>'
        f"{label}</svg>"
    )


def _draw_col(col: int) -> int:
    return _GRID_RAIL + col * _GRID_W


def _normalize_call_col(elements: list[dict]) -> list[dict]:
    """PME shows one CALL per rung in the first logic column after the rail."""
    logic = [e for e in elements if e.get("type") not in {"wire", None}]
    if len(logic) == 1 and logic[0].get("type") == "call":
        fixed = dict(logic[0])
        fixed["col"] = 1
        return [fixed]
    return elements


def _function_box_metrics(element: dict) -> tuple[int, int, list[dict], list[dict]]:
    from slicbot.pin_names import named_pins

    pins = [p for p in (element.get("pins") or []) if isinstance(p, dict)]
    pins = named_pins(str(element.get("instruction") or ""), pins)
    ins = [p for p in pins if p.get("dir") != "out"]
    outs = [p for p in pins if p.get("dir") == "out"]
    rows = max([int(p.get("index") or 0) + 1 for p in ins + outs] or [1])
    height = _GRID_BOX_TOP + _GRID_TITLE_H + rows * _GRID_PIN_H + 4
    if (element.get("params") or {}).get("length") is not None:
        height += 12
    return height, rows, ins, outs


def _h_wire(x: int, y: int, width: int) -> str:
    if width <= 0:
        return ""
    return f'<i class="grid-wire" style="left:{x}px;top:{y}px;width:{width}px;height:2px"></i>'


def _v_wire(x: int, y: int, height: int) -> str:
    if height <= 0:
        return ""
    return f'<i class="grid-wire" style="left:{x}px;top:{y}px;width:2px;height:{height}px"></i>'


def _grid_element(element: dict, origin_row: int, values: dict, *, draw_col: int | None = None) -> str:
    row = int(element.get("row") or 0) - origin_row
    col = int(draw_col if draw_col is not None else element.get("col") or 0)
    left = _draw_col(col)
    top = row * _GRID_H
    kind = element.get("type") or ""
    mid_y = top + _GRID_WIRE_Y
    parts: list[str] = []

    if kind == "wire":
        mask = int(element.get("connect") or 0)
        if mask & 0x01 or mask & 0x04 or mask == 0:
            parts.append(_h_wire(left, mid_y, _GRID_W))
        cx = left + _GRID_W // 2
        if mask & 0x02:
            parts.append(_v_wire(cx, top, _GRID_WIRE_Y + 1))
        if mask & 0x08:
            parts.append(_v_wire(cx, mid_y, _GRID_H - _GRID_WIRE_Y))
        return "".join(parts)

    if kind == "contact":
        parts.append(_h_wire(left, mid_y, _GRID_W))
        label = {
            "tag": element.get("tag") or element.get("name") or "",
            "address": element.get("address") or "",
        }
        parts.append(
            f'<div class="grid-contact" data-col="{col}" data-type="contact" '
            f'style="left:{left}px;top:{top}px;height:{_GRID_H}px">'
            f'<div style="padding-top:2px">{_operand_bits(label, values)}</div>'
            f'{_contact_svg(str(element.get("kind") or "NO"))}</div>'
        )
        return "".join(parts)

    if kind == "coil":
        parts.append(_h_wire(left, mid_y, _GRID_W))
        label = {
            "tag": element.get("tag") or element.get("name") or "",
            "address": element.get("address") or "",
        }
        parts.append(
            f'<div class="grid-coil" data-col="{col}" data-type="coil" '
            f'style="left:{left}px;top:{top}px;height:{_GRID_H}px">'
            f'<div style="padding-top:2px">{_operand_bits(label, values)}</div>'
            f'{_coil_svg(str(element.get("kind") or ""))}</div>'
        )
        return "".join(parts)

    if kind == "function":
        box_h, rows, ins, outs = _function_box_metrics(element)
        box_w = _GRID_W
        # Power rail through the first pin row (EN / ENO height).
        pin0_y = top + _GRID_BOX_TOP + _GRID_TITLE_H + (
            12 if (element.get("params") or {}).get("length") is not None else 0
        ) + _GRID_PIN_H // 2
        parts.append(_h_wire(left - _GRID_OP_GAP, pin0_y, box_w + 2 * _GRID_OP_GAP))
        # Fill claimed cells to the right so a multi-cell head still carries power.
        owned = max(1, int(element.get("width") or 1))
        if owned > 1:
            parts.append(_h_wire(left + box_w, pin0_y, (owned - 1) * _GRID_W))
        params = element.get("params") or {}
        param_html = ""
        if params.get("length") is not None:
            param_html = (
                f'<div class="grid-box-param">{html.escape(str(params.get("length")))}</div>'
            )
        pin_html = []
        ins_at = {int(p.get("index") or 0): p for p in ins}
        outs_at = {int(p.get("index") or 0): p for p in outs}
        from slicbot.pin_names import PIN_TABLE
        table = PIN_TABLE.get(str(element.get("instruction") or ""))
        for index in range(rows):
            y = _GRID_BOX_TOP + _GRID_TITLE_H + (12 if param_html else 0) + index * _GRID_PIN_H + 2
            in_name = (ins_at.get(index) or {}).get("pin") or (
                table[0][index] if table and index < len(table[0]) else ""
            )
            if in_name:
                pin_html.append(
                    f'<span class="grid-pin-name in" style="top:{y}px">{html.escape(str(in_name))}</span>'
                )
            if index in outs_at:
                pin_html.append(
                    f'<span class="grid-pin-name out" style="top:{y}px">'
                    f'{html.escape(str(outs_at[index].get("pin") or "Q"))}</span>'
                )
        instr = _instruction_title(str(element.get("instruction") or "FUNCTION"))
        parts.append(
            f'<div class="grid-box" data-col="{col}" data-type="function" data-instruction="{html.escape(str(element.get("instruction") or ""))}" '
            f'style="left:{left}px;top:{top + _GRID_BOX_TOP}px;width:{box_w}px;height:{box_h}px">'
            f'<div class="grid-box-name">{html.escape(instr)}</div>{param_html}'
            f'{"".join(pin_html)}</div>'
        )
        for pin in ins:
            index = int(pin.get("index") or 0)
            op = pin.get("operand") or {}
            y = top + _GRID_BOX_TOP + _GRID_TITLE_H + (12 if param_html else 0) + index * _GRID_PIN_H
            wire_y = y + _GRID_PIN_H // 2
            op_w = _GRID_W - 12
            op_right = left - _GRID_OP_GAP
            op_left = op_right - op_w
            parts.append(_h_wire(op_right - 18, wire_y, 18))
            parts.append(
                f'<div class="grid-op in" data-pin="{html.escape(str(pin.get("pin") or "IN"))}" '
                f'data-side="in" style="left:{op_left}px;top:{y}px;width:{op_w}px">'
                f'{_operand_bits(op, values)}</div>'
            )
        for pin in outs:
            index = int(pin.get("index") or 0)
            op = pin.get("operand") or {}
            y = top + _GRID_BOX_TOP + _GRID_TITLE_H + (12 if param_html else 0) + index * _GRID_PIN_H
            wire_y = y + _GRID_PIN_H // 2
            op_w = _GRID_W - 12
            op_left = left + box_w + _GRID_OP_GAP
            parts.append(_h_wire(left + box_w, wire_y, 18))
            parts.append(
                f'<div class="grid-op out" data-pin="{html.escape(str(pin.get("pin") or "Q"))}" '
                f'data-side="out" style="left:{op_left}px;top:{y}px;width:{op_w}px">'
                f'{_operand_bits(op, values)}</div>'
            )
        mask = int(element.get("connect") or 0)
        cx = left + box_w // 2
        if mask & 0x02:
            parts.append(_v_wire(cx, top, pin0_y - top))
        if mask & 0x08:
            parts.append(_v_wire(cx, pin0_y, top + max(box_h, _GRID_H) - pin0_y))
        return "".join(parts)

    if kind == "call":
        target = str(element.get("target") or "")
        box_h = 40
        parts.append(_h_wire(_GRID_RAIL, mid_y, left - _GRID_RAIL + _GRID_W))
        parts.append(
            f'<a class="grid-call-link" href="?block={html.escape(target)}" data-block="{html.escape(target)}">'
            f'<div class="grid-box" data-col="{col}" data-type="call" '
            f'style="left:{left}px;top:{top + 8}px;width:{_GRID_W}px;height:{box_h}px">'
            f'<div class="grid-box-name">CALL {html.escape(target)}</div></div></a>'
        )
        return "".join(parts)

    if kind == "comment":
        return ""

    if kind == "operand":
        # Linked operands are drawn on the function pins; skip storage cells.
        return ""

    if kind in {"reference", "unsupported"} or not kind:
        label = element.get("instruction") or kind or "unsupported"
        return (
            f'<div class="grid-unsupported" style="left:{left}px;top:{top + 16}px">'
            f'unsupported: {html.escape(str(label))}</div>'
        )

    return (
        f'<div class="grid-unsupported" style="left:{left}px;top:{top + 16}px">'
        f'unsupported: {html.escape(str(kind))}</div>'
    )


def _grid_rung(rung: dict) -> tuple[str, int]:
    number = html.escape(str(rung.get("net") or ""))
    kind = rung.get("kind") or "logic"
    if kind == "comment":
        text = html.escape(str(rung.get("text") or ""))
        return (
            f'<section class="grid-rung" data-rung="{number}" data-kind="comment">'
            f'<div class="grid-no">{number}</div>'
            f'<div class="grid-comment-rung">'
            f'<i class="grid-comment-icon" title="Comment"></i>'
            f'<i class="grid-comment-line"></i>'
            f'<div class="grid-comment-text">{text}</div></div></section>',
            30,
        )
    elements = [e for e in (rung.get("elements") or []) if isinstance(e, dict)]
    elements = _normalize_call_col(elements)
    rows = [int(e.get("row") or 0) for e in elements] or [0]
    origin = min(rows)
    span_rows = max(1, max(rows) - origin + 1)
    # Tall functions (many pins) stretch the rung beyond one cell row.
    extra = 0
    for element in elements:
        if element.get("type") == "function":
            box_h, _, _, _ = _function_box_metrics(element)
            local_row = int(element.get("row") or 0) - origin
            extra = max(extra, local_row * _GRID_H + box_h - span_rows * _GRID_H)
    cols = int((rung.get("grid") or {}).get("cols") or 12)
    values = rung.get("values") or {}
    cells = "".join(_grid_element(e, origin, values) for e in elements)
    height = span_rows * _GRID_H + max(0, extra) + 4
    width = max(cols, 1) * _GRID_W + 8
    # Lead-in from the rail to the first used column.
    used_cols = [int(e.get("col") or 0) for e in elements if e.get("type") != "operand"]
    first_col = min(used_cols) if used_cols else 1
    lead = _h_wire(_GRID_RAIL, _GRID_WIRE_Y, max(0, _draw_col(first_col) - _GRID_RAIL))
    html_row = (
        f'<section class="grid-rung" data-rung="{number}" data-kind="logic" '
        f'data-rows="{span_rows}" data-height="{height}" '
        f'style="min-height:{height}px;--cell-w:{_GRID_W}px;--cell-h:{_GRID_H}px">'
        f'<div class="grid-no">{number}</div>'
        f'<div class="grid-canvas" style="height:{height}px;width:{width}px">'
        f'<i class="grid-rail" style="left:{_GRID_RAIL}px"></i>'
        f'{lead}{cells}</div></section>'
    )
    return html_row, height + 2


def _render_data_block(block: dict) -> tuple[str, int]:
    """A data block: its fields (name : type, comment) or, from exported source, name := start value."""
    name = str(block.get("name") or block.get("key") or "data block")
    key = str(block.get("key") or "")
    lines: list[str] = []
    for net in block.get("networks") or []:
        if isinstance(net, dict):
            lines += [str(x) for x in net.get("data") or []]
    head = f"<h2>{html.escape(key)} {html.escape(name)}</h2>" if key and key != name else f"<h2>{html.escape(name)}</h2>"
    note = ""
    if block.get("layout_verified") is False:
        note = '<div class="approx-note">Addresses not verified for this data block (its size does not match the stored size).</div>'
    rows = []
    for line in lines:
        text, _, comment = line.partition("//")
        rows.append(f"<tr><td class=\"st-field\">{html.escape(text.strip())}</td>"
                    f"<td class=\"st-comment\">{html.escape(comment.strip())}</td></tr>")
    table = ('<table class="st-data" style="border-collapse:collapse;font-family:monospace;font-size:13px">'
             + "".join(rows) + "</table>")
    return head + note + table, 80 + 22 * len(lines)



_LIVE_CSS = """
<style>
  #lv-bar { display:none; margin:0 0 8px; padding:5px 10px; border-radius:6px; font-size:12px; background:#eef2ff; color:#1e3a8a; border:1px solid #c7d2fe; }
  #lv-bar.lv-bad { background:#fef2f2; color:#991b1b; border-color:#fecaca; }
  #lv-bar.lv-stale { background:#fffbeb; color:#92400e; border-color:#fde68a; }
  #lv-bar .lg { display:inline-block; margin-left:14px; }
  #lv-bar .dot { display:inline-block; width:10px; height:10px; border-radius:3px; vertical-align:-1px; margin-right:4px; }
  .lt-el .lv-bg { transition: fill .25s, stroke .25s; }
  .lv-on .lv-bg { fill: rgba(34,197,94,.22); }
  .lv-off .lv-bg { fill: rgba(239,68,68,.13); }
  .lv-on line, .lv-on circle { stroke:#15803d; }
  .lv-off line, .lv-off circle { stroke:#b91c1c; }
  .lv-flash .lv-bg { stroke:#2563eb; stroke-width:3.2; animation: lvpulse .7s ease-in-out 5; }
  .lv-blink .lv-bg { stroke:#f59e0b; stroke-width:3.8; animation: lvblink .8s ease-in-out infinite; }
  .lt-pin.lv-on line, .lt-pin.lv-off line { stroke-width:3.2; }
  text.lv-num { font:700 10px sans-serif; fill:#1d4ed8; }
  .lt-pin.lv-on text { fill:#15803d; }
  .lt-pin.lv-off text { fill:#b91c1c; }
  .lv-stale-data .lt-el.lv-on, .lv-stale-data .lt-el.lv-off { opacity:.5; }
  @keyframes lvpulse { 0%,100% { stroke-opacity:1; } 50% { stroke-opacity:.2; } }
  @keyframes lvblink { 0%,100% { stroke-opacity:1; } 50% { stroke-opacity:.15; } }
</style>
"""

_LIVE_BAR = (
    '<div id="lv-bar"><span id="lv-msg"></span>'
    '<span class="lg"><i class="dot" style="background:#86efac"></i>ON / passing</span>'
    '<span class="lg"><i class="dot" style="background:#fca5a5"></i>OFF / open</span>'
    '<span class="lg"><i class="dot" style="background:#fff;border:2px solid #2563eb"></i>just changed</span>'
    '<span class="lg"><i class="dot" style="background:#fff;border:2px solid #f59e0b"></i>changing repeatedly</span>'
    '<span class="lg">no colour = not logged</span></div>'
)


# Zoom and "find this address" for the ladder page.  The portal posts messages into the iframe:
#   {type:'slic-zoom', zoom:1.6}                      1 = fitted to the width of the panel (the default view)
#   {type:'slic-find', addresses:['M200.3'], names:['ICS_AlarmStop'], scroll:true}   [] clears
# The page answers {type:'slic-find-result', count:n}.  Nothing here reads or writes a PLC.
_VIEW_JS = """
<style>
  .lt-find-box { fill: rgba(250,204,21,.38); stroke: #f59e0b; stroke-width: 3; rx: 5; pointer-events: none;
                 animation: ltfind 1.1s ease-in-out infinite; }
  @keyframes ltfind { 0%,100% { stroke-opacity: 1; } 50% { stroke-opacity: .25; } }
  @media (prefers-reduced-motion: reduce) { .lt-find-box { animation: none; } }
</style>
<script>
(function () {
  var Z = 1, SVG = 'http://www.w3.org/2000/svg';
  function svgs() { return document.querySelectorAll('svg.lt-svg'); }
  function norm(a) {
    a = String(a || '').replace(/\\s+/g, '').toUpperCase();
    a = a.replace(/^E(?=\\d)/, 'I').replace(/^A(?=\\d)/, 'Q');
    return a.replace(/^DI(?=\\d+\\.DB)/, 'DB');
  }
  function layout() {  // fitted width first (what 100% means), then scale it by Z
    var list = svgs(), i, s, base = [];
    for (i = 0; i < list.length; i++) { list[i].style.width = ''; list[i].style.flex = ''; list[i].style.maxWidth = ''; }
    for (i = 0; i < list.length; i++) base.push(list[i].getBoundingClientRect().width);
    for (i = 0; i < list.length; i++) {
      s = list[i];
      s.style.flex = 'none';
      s.style.maxWidth = 'none';
      s.style.width = (base[i] * Z) + 'px';
      s.style.height = 'auto';
    }
  }
  function clearFind() {
    var boxes = document.querySelectorAll('rect.lt-find-box'), i;
    for (i = 0; i < boxes.length; i++) boxes[i].parentNode.removeChild(boxes[i]);
  }
  function find(m) {
    clearFind();
    var addr = {}, names = {}, i, j, a = m.addresses || [], n = m.names || [];
    for (i = 0; i < a.length; i++) if (a[i]) addr[norm(a[i])] = 1;
    for (i = 0; i < n.length; i++) if (n[i]) names[String(n[i]).trim().toLowerCase()] = 1;
    var els = document.querySelectorAll('.lt-el'), hits = [];
    for (i = 0; i < els.length; i++) {
      var el = els[i], hit = !!addr[norm(el.getAttribute('data-operand'))];
      if (!hit && n.length) {
        var ts = el.querySelectorAll('text');
        for (j = 0; j < ts.length && !hit; j++) hit = !!names[(ts[j].textContent || '').trim().toLowerCase()];
      }
      if (!hit) continue;
      var b;
      try { b = el.getBBox(); } catch (x) { continue; }
      var r = document.createElementNS(SVG, 'rect');
      r.setAttribute('class', 'lt-find-box');
      r.setAttribute('x', b.x - 4); r.setAttribute('y', b.y - 4);
      r.setAttribute('width', b.width + 8); r.setAttribute('height', b.height + 8);
      el.insertBefore(r, el.firstChild);
      hits.push(r);
    }
    if (hits.length && m.scroll !== false) hits[0].scrollIntoView({ block: 'center', inline: 'center', behavior: 'smooth' });
    try { parent.postMessage({ type: 'slic-find-result', count: hits.length }, '*'); } catch (x) {}
  }
  window.addEventListener('message', function (e) {
    var d = e.data;
    if (!d) return;
    if (d.type === 'slic-zoom') { Z = Math.max(0.35, Math.min(3, Number(d.zoom) || 1)); layout(); }
    else if (d.type === 'slic-find') find(d);
  });
  window.addEventListener('resize', function () { if (Z !== 1) layout(); });
})();
</script>
"""

_LIVE_JS = """
<script>
(function () {
  var FLASH_MS = 3500, BLINK_N = 3, BLINK_WIN = 30000;
  var prev = {}, hist = {}, lastTime = null;
  var bar = document.getElementById('lv-bar'), msg = document.getElementById('lv-msg');
  function norm(a) {
    a = String(a || '').replace(/\\s+/g, '').toUpperCase();
    return a.replace(/^E(?=\\d)/, 'I').replace(/^A(?=\\d)/, 'Q');
  }
  function clock(ms) {
    var d = new Date(ms), p = function (n) { return (n < 10 ? '0' : '') + n; };
    return p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
  }
  function status(m) {
    if (!bar) return;
    bar.style.display = 'block';
    bar.className = '';
    if (!m.ok) { bar.className = 'lv-bad'; msg.textContent = 'Live data unavailable: ' + (m.error || 'no answer'); return; }
    if (m.no_data) { bar.className = 'lv-stale'; msg.textContent = 'No live data in the last 2 minutes.'; return; }
    var age = Math.round(m.age_s || 0);
    if (m.stale) { bar.className = 'lv-stale'; msg.textContent = 'STALE data from ' + clock(m.time_ms) + ' (' + age + ' s old)'; }
    else { msg.textContent = 'Live \\u00b7 ' + clock(m.time_ms) + ' (' + age + ' s ago)'; }
  }
  function apply(m) {
    var vals = (m && m.values) || {}, now = Date.now();
    status(m || {});
    document.body.classList.toggle('lv-stale-data', !!(m && (m.stale || !m.ok)));
    var fresh = m && m.ok && !m.no_data && m.time_ms !== lastTime;
    if (m && m.ok && !m.no_data) lastTime = m.time_ms;
    var els = document.querySelectorAll('.lt-contact[data-operand], .lt-coil[data-operand], .lt-pin[data-operand]');
    for (var i = 0; i < els.length; i++) {
      var el = els[i], op = norm(el.getAttribute('data-operand'));
      el.classList.remove('lv-on', 'lv-off', 'lv-flash', 'lv-blink');
      var v = vals[op];
      if (!m || !m.ok || v === undefined || v === null) { setTip(el, op, null, m); continue; }
      if (el.classList.contains('lt-num')) { numLabel(el, v, op, m); continue; }
      var raw = v !== 0, neg = el.getAttribute('data-neg') === '1';
      var on = neg ? !raw : raw;
      if (fresh) {
        if (prev[op] !== undefined && prev[op] !== raw) { (hist[op] = hist[op] || []).push(now); }
        prev[op] = raw;
      }
      var h = hist[op] = (hist[op] || []).filter(function (t) { return now - t < BLINK_WIN; });
      el.classList.add(on ? 'lv-on' : 'lv-off');
      if (h.length >= BLINK_N) el.classList.add('lv-blink');
      else if (h.length && now - h[h.length - 1] < FLASH_MS) el.classList.add('lv-flash');
      setTip(el, op, v, m);
    }
  }
  function numLabel(el, v, op, m) {
    var t = el.querySelector('text.lv-num'), ref = el.querySelector('text:not(.lv-num)');
    if (!t && ref) {
      var b = ref.getBBox();
      t = document.createElementNS('http://www.w3.org/2000/svg', 'text');
      t.setAttribute('class', 'lv-num');
      t.setAttribute('x', ref.getAttribute('text-anchor') === 'end' ? b.x + b.width : b.x);
      t.setAttribute('text-anchor', ref.getAttribute('text-anchor') || 'start');
      t.setAttribute('y', b.y + b.height + 12);
      el.appendChild(t);
    }
    if (t) {
      var x = Number(v), isInt = el.getAttribute('data-fmt') === 'int';
      t.textContent = isInt ? String(Math.round(x)) : String(Math.round(x * 1000) / 1000);
    }
    setTip(el, op, v, m);
  }
  function setTip(el, op, v, m) {
    var t = el.querySelector('title');
    if (!t) { t = document.createElementNS('http://www.w3.org/2000/svg', 'title'); el.insertBefore(t, el.firstChild); }
    var num = el.classList.contains('lt-num');
    t.textContent = v === null ? (op + ': not logged in battleship') : num ? (op + ' = ' + v) : (op + ' = ' + (v === 0 ? '0 (OFF)' : v + ' (ON)'));
  }
  window.addEventListener('message', function (e) {
    var d = e.data;
    if (d && d.type === 'slic-live') apply(d);
  });
  try { parent.postMessage({ type: 'slic-live-ready' }, '*'); } catch (x) {}
})();
</script>
"""


def _render_step7_block(block: dict) -> tuple[str, int]:
    """STEP 7 block: every network as ladder when its STL converts exactly, else the STL listing."""
    from slicbot import ladder_draw, ladder_tree

    key = str(block.get("key") or "")
    name = str(block.get("name") or key)
    parts = [f"<h2>{html.escape(key)} {html.escape(name)}</h2>" if key and key != name else f"<h2>{html.escape(name)}</h2>",
             _LIVE_CSS, _LIVE_BAR]
    nets = [n for n in block.get("networks") or [] if isinstance(n, dict)]
    trees = {}
    for n in nets:
        if n.get("stl"):
            trees[id(n)] = ladder_tree.convert(n["stl"])
    width = max([ladder_draw.natural_width(t) for t in trees.values() if t] + [0.0])
    height = 40 + 34  # + the live-data bar
    src = block.get("layout_source")
    if src == "approximate" and (block.get("parse") or {}).get("error"):
        parts.append(f'<div class="approx-note">{html.escape(str(block["parse"]["error"]))}</div>')
        height += 30
    for n in nets:
        number, title = n.get("number"), str(n.get("title") or "")
        stl = n.get("stl") or []
        if not stl and n.get("data"):  # the block interface
            lines = "".join(f"<div>{html.escape(str(x))}</div>" for x in n["data"])
            parts.append(f'<div class="network"><div class="nethead">{html.escape(title or "Block interface")}</div>'
                         f'<div class="netnote" style="font-family:monospace;white-space:pre-wrap;max-height:180px;overflow:auto">{lines}</div></div>')
            height += 34 + min(17 * len(n["data"]), 180)
            continue
        head = f"Network {number}" + (f": {title}" if title else "")
        comment = str(n.get("comment") or "")
        tree = trees.get(id(n))
        if tree is not None:
            svg, h = ladder_draw.draw_network(tree, width)
            if not tree:
                svg, h = '<div class="netnote">(empty network)</div>', 24
            note = ""
        else:
            svg = ('<pre class="stl" style="margin:4px 12px;font-size:12px">'
                   + html.escape("\n".join((f"{x.get('label')}: " if x.get("label") else "") + f"{x['op']} "
                                           f"{x.get('name') or x.get('operand') or ''}".rstrip() for x in stl)) + "</pre>")
            h = 16 * len(stl) + 16
            note = '<div class="netnote">Shown as a statement list: this network has no ladder form (STEP 7 also shows such networks as STL).</div>'
        parts.append(f'<div class="network"><div class="nethead">{html.escape(head)}</div>'
                     + (f'<div class="netnote">{html.escape(comment)}</div>' if comment else "") + note
                     + f'<div class="canvas" style="overflow-x:auto">{svg}</div></div>')
        height += h + 44 + (22 if comment else 0) + (22 if note else 0)
    parts.append(_LIVE_JS)
    return "".join(parts), height


def _render_text_block(block: dict) -> tuple[str, int]:
    """Show a non-ladder block as text. Empty blocks stay visible as unsupported."""
    name = str(block.get("name") or block.get("key") or "block")
    lines = []
    for net in block.get("networks") or []:
        if not isinstance(net, dict):
            continue
        text = str(net.get("text") or net.get("title") or "").strip()
        if text:
            lines.append(text)
    if not lines:
        body = (
            f"<h2>{html.escape(name)}</h2>"
            f"<p>unsupported: {html.escape(str(block.get('kind') or 'block'))}</p>"
        )
        return body, 80
    items = "".join(f"<li>{html.escape(line)}</li>" for line in lines)
    body = f"<h2>{html.escape(name)}</h2><ol class=\"st-text\">{items}</ol>"
    return body, 48 + 18 * len(lines)


def _render_grid(heading: str, block: str, rungs: list[dict]) -> tuple[str, int]:
    parts = [f"<h2>{html.escape(heading)} {html.escape(block)}</h2>"]
    height = 48
    if any(rung.get("approx") for rung in rungs):
        parts.append(
            '<div class="approx-note">Approximate layout: some rungs could not be read exactly</div>'
        )
        height += 32
    warning = next((str(rung.get("warning") or "") for rung in rungs if rung.get("warning")), "")
    if warning:
        parts.append(f'<div class="approx-note xref-warning">{html.escape(warning)}</div>')
        height += 32
    parts.append('<div class="grid-sheet">')
    for rung in rungs:
        piece, extra = _grid_rung(rung)
        parts.append(piece)
        height += extra
    parts.append("</div>")
    return "".join(parts), height


def _render(heading: str, block: str, rungs: list[dict], *, style: str = "tia") -> str:
    if style == "pme":
        title = heading if heading == block.strip('"') else f"{heading} {block}"
        rows = "".join(_rung_html(rung, style=style) for rung in rungs)
        return (
            f"<h2>{html.escape(title)}</h2>"
            f'<div class="pme-sheet"><div class="pme-rungs">{rows}</div></div>'
        )
    parts = [f"<h2>{html.escape(heading)} {html.escape(block)}</h2>"]
    for rung in rungs:
        parts.append(_rung_html(rung, style=style))
    return "".join(parts)


def _rung_html(rung: dict, *, style: str = "tia") -> str:
    """Draw one network. Parallel branches = OR (XML Part O): shared left/right buses."""
    branches = rung["branches"]
    active = any(all(item["passes"] for item in branch) for branch in branches)
    outs = rung["out"](active)
    count = max(1, len(branches))
    multi = count > 1
    # Bus spans first wire through last wire (96px row pitch, wire at 27px).
    bus_h = 2 + (count - 1) * 96
    branch_html = []
    for branch in branches:
        if multi:
            # arm | contacts | wire-grow | arm — grow fills so short rows still hit the right bus
            slots = ['<i class="arm"></i>']
            if branch:
                for index, item in enumerate(branch):
                    slots.append(_contact_html(item))
                    if index < len(branch) - 1:
                        slots.append('<i class="gap"></i>')
            slots.append('<i class="wire-grow"></i>')
            slots.append('<i class="arm"></i>')
        elif not branch:
            slots = ['<i class="lead"></i>', '<i class="pin-in"></i>']
        else:
            slots = ['<i class="lead"></i>']
            for index, item in enumerate(branch):
                slots.append(_contact_html(item))
                if index < len(branch) - 1:
                    slots.append('<i class="gap"></i>')
            slots.append('<i class="pin-in"></i>')
        branch_html.append(f'<div class="branch">{"".join(slots)}</div>')
    title = rung["title"] or ""
    if style == "pme":
        head = f'Rung {rung["net"]}' + (f": {title}" if title and title != f'Rung {rung["net"]}' else "")
    else:
        head = f'Network {rung["net"]}' + (f": {title}" if title else "")
    note = _note(title)
    note_html = f'<div class="netnote">{html.escape(note)}</div>' if note else '<div class="netnote"></div>'
    if not outs and not any(branches):
        # Comment-only networks have no rung to wire.
        shown = title if title and title != f"Rung {rung['net']}" else ""
        note_html = f'<div class="netnote">{html.escape(shown)}</div>' if shown else note_html
        return (
            f'<section class="network"><div class="nethead">{html.escape(head)}</div>{note_html}</section>'
        )
    if multi:
        # Buses on the edges; pin-out bridges right bus → EN of MOVE/coil/calc.
        logic = (
            f'<div class="branches multi">'
            f'<i class="or-v left" style="height:{bus_h}px"></i>'
            f'<i class="or-v right" style="height:{bus_h}px"></i>'
            f'{"".join(branch_html)}</div>'
            f'<i class="pin-out"></i>'
        )
    else:
        logic = (
            f'<div class="rail" style="height:24px"></div>'
            f'<div class="branches single">{"".join(branch_html)}</div>'
        )
    rung_no = f'<div class="rung-no">{html.escape(str(rung["net"]))}</div>' if style == "pme" else ""
    comment = ""
    if style == "pme" and title and title != f"Rung {rung['net']}":
        comment = f'<div class="pme-comment">{html.escape(title)}</div>'
    empty = not outs and not any(branches)
    if style == "pme" and empty and comment:
        return f'<section class="network pme-note">{comment}</section>'
    return (
        f'<section class="network">{comment}<div class="nethead">{html.escape(head)}</div>{note_html}'
        f'<div class="canvas">{rung_no}{logic}'
        f'{_box_html(outs, active, style=style)}<i class="tail"></i></div></section>'
    )


def _contact_html(item: dict) -> str:
    state = _state(item)
    tip = html.escape(item.get("tip") or item["title"], quote=True)
    if item["kind"] == "cmp":
        left, op, right = _split_cmp(item["title"])
        # TIA shows compare as a contact-style box with type under the operator.
        return (
            f'<div class="compare {state}" title="{tip}">'
            f'<div class="addr">{_esc_name(left)}</div>'
            f'<div class="glyph">{_cmp_svg(op)}</div>'
            f'<div class="op-type">Int</div>'
            f'<div class="op">{_esc_name(right)}</div>'
            f'{_mon_html(item)}</div>'
        )
    slash = item["kind"] == "nc"
    addr = item.get("addr") or _address(item["title"])
    if _PME_STYLE:
        return (
            f'<div class="contact {state}" title="{tip}">'
            f'<div class="op">{html.escape(_shown_name(item["title"]))}</div>'
            f'<div class="glyph">{_tia_contact_svg(slash)}</div>'
            f'<div class="addr">{html.escape(addr)}</div>'
            f'</div>'
        )
    return (
        f'<div class="contact {state}" title="{tip}">'
        f'<div class="addr">{html.escape(addr)}</div>'
        f'<div class="glyph">{_tia_contact_svg(slash)}</div>'
        f'<div class="op">{html.escape(_shown_name(item["title"]))}</div>'
        f'{_mon_html(item)}</div>'
    )


def _box_html(outs: list[dict], active: bool, *, style: str = "tia") -> str:
    powered = " powered" if active else ""
    if len(outs) == 2 and outs[0]["kind"] == "calc" and outs[1]["kind"] in ("coil", "move"):
        calc, coil = outs
        if calc["title"] == "CALL":
            return _call_box(calc["detail"], powered, style=style)
        tag, _value = _split_assign(coil["title"])
        return _calc_box(calc["title"], tag, powered, calc)
    parts = []
    skip_coil = False
    for index, item in enumerate(outs):
        kind = item["kind"]
        if skip_coil and kind in ("coil", "scoil", "rcoil", "move"):
            skip_coil = False
            continue
        skip_coil = False
        if kind == "fb":
            block = dict(item)
            block["on"] = active
            follow = None
            outputs = item.get("outputs") or []
            open_out = next((out for out in outputs if not str(out.get("name") or "").strip()), None)
            nxt = outs[index + 1] if index + 1 < len(outs) else None
            if open_out is not None and nxt and nxt.get("kind") in ("coil", "scoil", "rcoil"):
                follow = nxt
                skip_coil = True
            block["follow"] = follow
            parts.append(_fb_box(block, style=style))
            continue
        if kind == "calc" and item["title"] == "CALL":
            parts.append(_call_box(item["detail"], powered, style=style))
            continue
        if kind == "move":
            tag, value = _split_assign(item["title"])
            parts.append(_move_box(tag, value or "NA", item["detail"], powered))
            continue
        if kind == "calc" and index + 1 < len(outs) and outs[index + 1]["kind"] in ("coil", "move") and item.get("title") != "CALL":
            tag, _value = _split_assign(outs[index + 1]["title"])
            parts.append(_calc_box(item["title"], tag, powered, item))
            skip_coil = outs[index + 1]["kind"] in ("coil", "scoil", "rcoil", "move")
            continue
        if kind in ("coil", "scoil", "rcoil"):
            tag, value = _split_assign(item["title"])
            if kind == "coil" and value and value.upper() not in ("TRUE", "FALSE"):
                # Numeric / typed assign → MOVE (TIA Move), not a coil.
                parts.append(_move_box(tag, value, item["detail"], powered))
            else:
                state = _state(item)
                addr = item.get("addr") or _address(tag)
                if style == "pme":
                    parts.append(
                        f'<div class="coil {state}"><div class="op">{html.escape(_shown_name(tag))}</div>'
                        f'<div class="glyph">{_coil_glyph(kind)}</div>'
                        f'<div class="addr">{html.escape(addr)}</div>'
                        f'</div>'
                    )
                else:
                    parts.append(
                        f'<div class="coil {state}"><div class="addr">{html.escape(addr)}</div>'
                        f'<div class="glyph">{_coil_glyph(kind)}</div>'
                        f'<div class="op">{html.escape(_shown_name(tag))}</div>'
                        f'{_mon_html(item)}</div>'
                    )
            continue
        if kind == "calc":
            title = str(item.get("title") or "")
            dest = ""
            expr = title
            if ":=" in title:
                dest, expr = [part.strip() for part in title.split(":=", 1)]
            parts.append(_calc_box(expr, dest, powered, item))
    return "".join(parts)


def _operand_label(text: str) -> str:
    raw = (text or "").strip()
    if not raw:
        return ""
    numeric = raw.replace(".", "", 1).replace("-", "", 1).isdigit()
    return html.escape(raw if numeric else _shown_name(raw))


def _move_box(tag: str, value: str, detail: str, powered: str) -> str:
    """MOVE with the source and destination connected from outside the box."""
    return (
        f'<div class="fb-wrap">'
        f'<div class="fb-ins"><i class="fb-power-in"></i>'
        f'<div class="fb-in" style="height:28px"><span class="fb-tag">{_operand_label(value)}</span>'
        f'<i class="fb-wire"></i></div></div>'
        f'<div class="fb-box tia{powered}"><div class="tia-name">MOVE</div>'
        f'<div class="tia-power"><span>EN</span><span class="eno-off">ENO</span></div>'
        f'<div class="fb-pinrow" style="height:28px"><span class="pin">IN</span><span class="pin">OUT1</span></div></div>'
        f'<div class="fb-outs"><i class="fb-power-out"></i>'
        f'<div class="fb-out" style="height:28px"><i class="fb-wire"></i>'
        f'<span class="fb-tag">{_operand_label(tag)}</span></div></div></div>'
    )


def _calc_box(expression: str, dest: str, powered: str, item: dict) -> str:
    """CALCULATE keeps the operation inside and connects the result tag from outside."""
    right = (
        f'<div class="fb-out" style="height:28px"><i class="fb-wire"></i>'
        f'<span class="fb-tag">{_operand_label(dest)}</span></div>'
        if dest else
        '<div class="fb-out" style="height:28px"><i class="fb-wire short"></i></div>'
    )
    return (
        f'<div class="fb-wrap">'
        f'<div class="fb-ins"><i class="fb-power-in"></i></div>'
        f'<div class="fb-box tia{powered}"><div class="tia-name">CALCULATE</div>'
        f'<div class="tia-power"><span>EN</span><span class="eno-off">ENO</span></div>'
        f'<div class="calc-line">{html.escape(expression)}</div>'
        f'<div class="calc-line">{_mon_html(item, span=True)}</div>'
        f'<div class="fb-pinrow" style="height:28px"><span class="pin"></span><span class="pin">OUT</span></div></div>'
        f'<div class="fb-outs"><i class="fb-power-out"></i>{right}</div></div>'
    )


def _fb_box(item: dict, *, style: str = "tia") -> str:
    """Function block with pin names inside and connected tags outside the box."""
    name = str(item.get("title") or "FUNCTION")
    inputs = item.get("inputs") or []
    outputs = list(item.get("outputs") or [])
    follow = item.get("follow")
    if follow is not None:
        tag, _value = _split_assign(str(follow.get("title") or ""))
        placed = False
        for out in outputs:
            if not str(out.get("name") or "").strip():
                out["name"] = tag
                out["coil"] = follow
                placed = True
                break
        if not placed:
            outputs.append({"name": tag, "pin": "OUT", "coil": follow})
    rows = max(len(inputs), len(outputs), 1)
    pins = []
    left = []
    right = []
    for i in range(rows):
        src = inputs[i] if i < len(inputs) else {}
        dst = outputs[i] if i < len(outputs) else {}
        coil = dst.get("coil")
        tall = coil is not None
        row_h = 64 if tall else 28
        left_name = str(src.get("name") or "")
        left_pin = html.escape(str(src.get("pin") or ("IN" if src else "")))
        right_pin = html.escape(str(dst.get("pin") or ("OUT" if dst else "")))
        right_name = str(dst.get("name") or "")
        if left_name:
            left.append(
                f'<div class="fb-in" style="height:{row_h}px">'
                f'<span class="fb-tag">{html.escape(_shown_name(left_name))}</span>'
                f'<i class="fb-wire"></i></div>'
            )
        else:
            left.append(f'<div class="fb-in" style="height:{row_h}px"></div>')
        pins.append(
            f'<div class="fb-pinrow" style="height:{row_h}px">'
            f'<span class="pin">{left_pin}</span><span class="pin">{right_pin}</span></div>'
        )
        if coil is not None:
            coil_tag, _coil_value = _split_assign(str(coil.get("title") or right_name))
            state = _state(coil)
            addr = coil.get("addr") or _address(coil_tag)
            right.append(
                f'<div class="fb-out" style="height:{row_h}px"><i class="fb-wire"></i>'
                f'<div class="coil {state}"><div class="addr">{html.escape(addr)}</div>'
                f'<div class="glyph">{_coil_glyph(coil.get("kind") or "coil")}</div>'
                f'<div class="op">{html.escape(_shown_name(coil_tag))}</div>'
                f'{_mon_html(coil)}</div></div>'
            )
        elif right_name:
            right.append(
                f'<div class="fb-out" style="height:{row_h}px"><i class="fb-wire"></i>'
                f'<span class="fb-tag">{html.escape(_shown_name(right_name))}</span></div>'
            )
        elif dst:
            right.append(
                f'<div class="fb-out" style="height:{row_h}px"><i class="fb-wire short"></i></div>'
            )
        else:
            right.append(f'<div class="fb-out" style="height:{row_h}px"></div>')
    powered = " powered" if item.get("on") else ""
    return (
        f'<div class="fb-wrap"><div class="fb-ins"><i class="fb-power-in"></i>{"".join(left)}</div>'
        f'<div class="fb-box tia{powered}"><div class="tia-name">{html.escape(name)}</div>'
        f'<div class="tia-power"><span>EN</span><span>ENO</span></div>'
        f'{"".join(pins)}</div>'
        f'<div class="fb-outs"><i class="fb-power-out"></i>{"".join(right)}</div></div>'
    )


def _call_box(block: str, powered: str, *, style: str = "tia") -> str:
    """Block call. Proficy Machine Edition draws CALL Name; TIA uses EN/ENO."""
    if style == "pme":
        return (
            f'<div class="pme-call{powered}">'
            f'<div class="pme-call-name">CALL {html.escape(block)}</div>'
            f'<div class="pme-call-body"></div></div>'
        )
    return (
        f'<div class="tia{powered}"><div class="tia-name">Call {html.escape(block)}</div>'
        f'<div class="tia-power"><span>EN</span><span>ENO</span></div>'
        f'<div class="calc-line">{html.escape(block)}</div></div>'
    )


def _state(item: dict) -> str:
    if item.get("on") is True:
        return "on"
    if item.get("on") is False:
        return "off"
    return "unk"


_ABSOLUTE_ADDR = re.compile(r"^(?:PI|PQ|I|Q|M|L|T|C)[BWD]?\d+(?:\.\d+)?$|^DB\d+\.DB[XBWD]\d+(?:\.\d+)?$")


def _tia_name(tag: str) -> str:
    if _ABSOLUTE_ADDR.match(tag):  # STEP 7 absolute address, not a symbol
        return tag
    if "." in tag:
        db, member = tag.split(".", 1)
        return f'"{db}".{member}'
    return f'"{tag}"'


def _shown_name(tag: str) -> str:
    """Machine Edition prints the tag as stored; TIA wraps symbols in quotes."""
    if _PME_STYLE:
        return tag
    return _tia_name(tag)


def _esc_name(text: str) -> str:
    if text.replace(".", "").replace("_", "").isalnum() and any(ch.isalpha() for ch in text):
        return html.escape(_shown_name(text))
    return html.escape(text)


def _address(tag: str) -> str:
    return _ADDR.get(tag) or _ADDR.get(tag.split(".")[-1], "")


def _split_cmp(title: str) -> tuple[str, str, str]:
    for op in ("<>", "<=", ">=", "=", ">", "<"):
        token = f" {op} "
        if token in title:
            left, right = title.split(token, 1)
            return left.strip(), op, right.strip()
    return title, "", ""


def _split_assign(title: str) -> tuple[str, str]:
    if " := " in title:
        left, right = title.split(" := ", 1)
        return left.strip(), right.strip()
    if title.endswith(" :="):
        return title[:-3].strip(), ""
    return title, ""


def _tia_contact_svg(nc: bool) -> str:
    slash = '<line x1="11" y1="20" x2="33" y2="4" stroke="currentColor" stroke-width="1.6"/>' if nc else ""
    return (
        '<svg viewBox="0 0 44 24" width="44" height="24" aria-hidden="true">'
        '<rect x="12" y="1" width="20" height="22" fill="#fff"/>'
        '<line x1="14" y1="4" x2="14" y2="20" stroke="currentColor" stroke-width="1.8"/>'
        f'{slash}'
        '<line x1="30" y1="4" x2="30" y2="20" stroke="currentColor" stroke-width="1.8"/>'
        "</svg>"
    )


def _cmp_svg(op: str) -> str:
    return (
        '<svg viewBox="0 0 64 24" width="64" height="24" aria-hidden="true">'
        '<line x1="0" y1="12" x2="8" y2="12" stroke="#111" stroke-width="2"/>'
        '<rect x="8" y="2" width="48" height="20" fill="#f7f7f7" stroke="currentColor" stroke-width="1.4"/>'
        f'<text x="32" y="16" text-anchor="middle" font-size="12" font-family="Segoe UI, sans-serif" fill="currentColor">{html.escape(op)}</text>'
        '<line x1="56" y1="12" x2="64" y2="12" stroke="#111" stroke-width="2"/>'
        "</svg>"
    )


def _coil_glyph(kind: str = "coil") -> str:
    """Coil as TIA ( ) / (S) / (R) using text — never crescent SVG paths."""
    mark = {"scoil": "S", "rcoil": "R"}.get(kind, "")
    inner = f'<span class="mark">{mark}</span>' if mark else "\u00a0"
    return f'<span class="coil-glyph">({inner})</span>'


def _note(title: str) -> str:
    notes = (
        ("Mode 0", "Mode 0 = LOCAL SWITCHES when the VFD is not ready (CLICK rung 5)"),
        ("Mode 1", "Mode 1 = DH PLC when the DH PLC switch input is on (CLICK rung 6)"),
        ("Mode 2", "Mode 2 = LOCAL PLC when the PLC switch input is on (CLICK rung 7)"),
        ("Cancel On", "Not in LOCAL PLC (mode <> 2) -> cancel On (CLICK rung 8)"),
        ("VFD run output", "VFD run output: closed only in LOCAL PLC (mode = 2) (CLICK rungs 9 and 11)"),
        ("Speed ref = 0", "Speed ref = 0 % when not in PLC mode, or pump Off, or level control is waiting (CLICK rung 10)"),
        ("Manual speed", "Manual speed: speed ref % = set speed RPM * 100 / 1800 (CLICK rung 12)"),
        ("Level control run latch", "Level control latch: SET above the start level, RESET at or below the stop level (CLICK rung 13)"),
        ("Clear level latch", "Clear the level latch when level control is not active"),
        ("Level speed", "Level speed: speed ref % = 47 + level error x 10/3 (CLICK rung 14)"),
        ("Tank Level %", "Tank level %: Level_Probe * 100 / 53.334, rounded to a whole percent"),
        ("Start Level", "Start level = set level + 5"),
        ("Stop Level", "Stop level = set level - 3"),
        ("Level Error - above", "Level error = level - set level when the tank is above the set level"),
        ("Level Error = 1", "Level error = 1 when the tank is at or below the set level"),
        ("Scale Analog Inputs", "Call AI_Scaling"),
        ("Tank level and limits", "Call TANK"),
        ("Transfer Pump 1 Control", "Call TP1_CNTRL"),
        ("Transfer Pump 2 Control", "Call TP2_CNTRL"),
        ("TP1 Speed - raw", "TP1 speed: raw 0-27648 -> 0-1800 RPM"),
        ("TP2 Speed - raw", "TP2 speed: raw 0-27648 -> 0-1800 RPM"),
        ("Level Probe", "Level probe: raw 0-27648 -> 0-100"),
        ("TP1 Current", "TP1 current: raw 0-27648 -> 0-90 A"),
        ("TP2 Current", "TP2 current network writes TP2_Speed_Fbk from AI_TP2_Speed * 90 / 27648"),
        ("TP1 Speed RPM", "TP1_Speed_RPM = ROUND(TP1_Speed_Fbk)"),
        ("TP1 Amps", "TP1_Amps = ROUND(TP1_Current_Fbk)"),
        ("TP2 Speed RPM", "TP2_Speed_RPM = ROUND(TP2_Speed_Fbk)"),
        ("TP2 Amps", "TP2_Amps = ROUND(TP2_Current_Fbk)"),
    )
    for key, text in notes:
        if key in title:
            return text
    return ""


def _bit(values: dict, key: str):
    if key not in values or values.get(key) in (None, "NOT FOUND"):
        return None
    return explain._yes(values.get(key))


def _num(values: dict, key: str):
    if key not in values or values.get(key) in (None, "NOT FOUND"):
        return None
    try:
        return float(values.get(key))
    except (TypeError, ValueError):
        return None


def _fmt(number) -> str:
    if number is None:
        return "NA"
    if abs(number - round(number)) < 0.05:
        return str(int(round(number)))
    return f"{number:.1f}"


def _bool_label(flag) -> str:
    """Crew (driller/manager): On/Off. Tech: True/False. Empty/unknown: NA (red)."""
    if flag is True:
        return "On" if _CREW_LABELS else "True"
    if flag is False:
        return "Off" if _CREW_LABELS else "False"
    return "NA"


# Back-compat alias used by older call sites / hot reload leftovers.
_on_off = _bool_label


def _mon_kind(detail: str, value=None) -> str:
    """val-true / val-false for monitor text coloring (false/empty/NA → red)."""
    text = str(detail or "").strip().lower()
    if text.startswith("holds "):
        text = text[6:].strip()
    if text in ("on", "true"):
        return "val-true"
    if text in ("off", "false", "na", "n/a", "—", "-", "–", "", "none", "not found", "null", "?"):
        return "val-false"
    # Leave numeric / expression monitors alone (parent .on/.off still applies).
    if text and (text[0].isdigit() or text[0] == "-" or "=" in text or "." in text):
        return ""
    if value is True:
        return "val-true"
    if value is False:
        return "val-false"
    if value is None and text in ("", "na", "n/a", "—"):
        return "val-false"
    return ""


def _mon_html(item: dict, *, span: bool = False) -> str:
    detail = item.get("detail", "")
    if detail in (None, "", "—", "-", "–", "?"):
        detail = "NA"
    if isinstance(detail, str) and detail.startswith("holds ") and detail[6:].strip() in {"", "—", "-", "–", "NA", "?"}:
        detail = "holds NA"
    if "value" in item:
        value = item.get("value")
    elif item.get("kind") in ("no", "nc", "cmp", "coil"):
        value = item.get("on")
    else:
        value = None
    kind = _mon_kind(detail, value)
    if not kind and str(detail).strip().upper() in {"NA", "N/A"}:
        kind = "val-false"
    cls = f"mon {kind}".strip() if kind else "mon"
    tag = "span" if span else "div"
    if _PME_STYLE and str(detail).strip().upper() in {"NA", "N/A"}:
        return ""
    return f'<{tag} class="{cls}">{html.escape(str(detail))}</{tag}>'


def _contact(title: str, flag, tip: str, nc: bool = False) -> dict:
    passes = (flag is False) if nc else (flag is True)
    return {
        "kind": "nc" if nc else "no",
        "title": title,
        "detail": _bool_label(flag),
        "on": flag,
        "value": flag,
        "passes": passes,
        "tip": tip,
    }


def _cmp(title: str, detail: str, passed, tip: str) -> dict:
    return {
        "kind": "cmp",
        "title": title,
        "detail": detail,
        "on": passed,
        "value": passed,
        "passes": passed is True,
        "tip": tip,
    }


def _calc(title: str, detail: str, tip: str) -> dict:
    return {"kind": "calc", "title": title, "detail": detail, "on": None, "value": None, "passes": True, "tip": tip}


def _coil(title: str, detail: str, state, tip: str) -> dict:
    # state is the live bit for boolean coils, or writing/power for numeric assigns.
    value = state if isinstance(state, bool) or state is None else None
    if value is None:
        value = True if _mon_kind(detail) == "val-true" else False if _mon_kind(detail) == "val-false" else None
    return {
        "kind": "coil",
        "title": title,
        "detail": detail,
        "on": state,
        "value": value,
        "passes": True,
        "tip": tip,
    }


def _move(tag: str, const: str, live: str, writing: bool) -> dict:
    """XML Part Move — numeric/typed assign to a tag."""
    detail = live if writing else f"holds {live}"
    return {
        "kind": "move",
        "title": f"{tag} := {const}",
        "detail": detail,
        "on": writing,
        "value": None,
        "passes": True,
        "tip": f"{tag} := {const}",
    }


def _scoil(tag: str, live: str, writing: bool, *, bit=None) -> dict:
    """XML Part SCoil — set / latch."""
    detail = live if writing else f"holds {live}"
    value = bit if bit is not None else (
        True if _mon_kind(live) == "val-true" else False if _mon_kind(live) == "val-false" else None
    )
    return {
        "kind": "scoil",
        "title": f"{tag} := TRUE",
        "detail": detail,
        "on": writing,
        "value": value,
        "passes": True,
        "tip": f"SET {tag}",
    }


def _rcoil(tag: str, live: str, writing: bool, *, bit=None) -> dict:
    """XML Part RCoil — reset / unlatch."""
    detail = live if writing else f"holds {live}"
    value = bit if bit is not None else (
        True if _mon_kind(live) == "val-true" else False if _mon_kind(live) == "val-false" else None
    )
    return {
        "kind": "rcoil",
        "title": f"{tag} := FALSE",
        "detail": detail,
        "on": writing,
        "value": value,
        "passes": True,
        "tip": f"RESET {tag}",
    }


def _eq(tag: str, value, number) -> dict:
    title = f"{tag} = {number}"
    if value is None:
        return _cmp(title, "NA", None, title)
    return _cmp(title, _fmt(value), int(value) == number, f"{tag} = {_fmt(value)}")


def _ne(tag: str, value, number) -> dict:
    title = f"{tag} <> {number}"
    if value is None:
        return _cmp(title, "NA", None, title)
    return _cmp(title, _fmt(value), int(value) != number, f"{tag} = {_fmt(value)}")


def _gt(left_name: str, left, right_name: str, right) -> dict:
    title = f"{left_name} > {right_name}"
    if left is None or right is None:
        return _cmp(title, "NA", None, title)
    return _cmp(title, f"{_fmt(left)} > {_fmt(right)}", left > right, title)


def _le(left_name: str, left, right_name: str, right) -> dict:
    title = f"{left_name} <= {right_name}"
    if left is None or right is None:
        return _cmp(title, "NA", None, title)
    return _cmp(title, f"{_fmt(left)} <= {_fmt(right)}", left <= right, title)


def _math(expression: str, detail: str) -> dict:
    return _calc(expression, detail, expression)


def _assign(instruction: str, live: str, writing: bool) -> dict:
    """Map SCL-style assigns to TIA Parts: Move, SCoil, RCoil, or Coil."""
    tag, value = _split_assign(instruction)
    upper = value.upper()
    if upper == "TRUE":
        return _scoil(tag, live, writing)
    if upper == "FALSE":
        return _rcoil(tag, live, writing)
    if value:
        return _move(tag, value, live, writing)
    return _coil(instruction, live if writing else f"holds {live}", writing, instruction)


def _main(_values: dict) -> list[dict]:
    """OB1 networks, in scan order."""
    calls = [
        ("1", "Scale Analog Inputs", "AI_Scaling"),
        ("2", "Tank level and limits", "TANK"),
        ("3", "Transfer Pump 1 Control", "TP1_CNTRL"),
        ("4", "Transfer Pump 2 Control", "TP2_CNTRL"),
    ]
    rungs = []
    for net, title, block in calls:
        rungs.append({
            "net": net,
            "title": title,
            "branches": [[]],
            "out": lambda _writing, block=block: [_calc("CALL", block, block)],
        })
    rungs.append({
        "net": "5",
        "title": "",
        "branches": [[]],
        "out": lambda _writing: [_calc("CALL", "non-ladder network", "OB1 network 5 has no ladder")],
    })
    return rungs


def _scaling(values: dict) -> list[dict]:
    """FB1 networks. Network 5 is the instruction in the block, including the copied tag."""
    def move(net, title, source_tag, gain, full_scale, target_tag):
        raw = _num(values, source_tag)
        stored = _num(values, target_tag)
        result = None if raw is None else raw * gain / full_scale
        expression = f"{source_tag} * {gain:g} / {full_scale:g}"
        detail = "NA" if result is None else f"{_fmt(raw)} * {gain:g} / {full_scale:g} = {_fmt(result)}"
        return {
            "net": net,
            "title": title,
            "branches": [[]],
            "out": lambda _writing, expression=expression, detail=detail, target_tag=target_tag, stored=stored: [
                _math(expression, detail),
                _coil(f"{target_tag} :=", _fmt(stored), True, f"{target_tag} = {_fmt(stored)}"),
            ],
        }

    def rounded(net, title, source_tag, target_tag):
        raw = _num(values, source_tag)
        stored = _num(values, target_tag)
        result = None if raw is None else float(round(raw))
        expression = f"ROUND({source_tag})"
        detail = "NA" if result is None else f"ROUND({_fmt(raw)}) = {_fmt(result)}"
        return {
            "net": net,
            "title": title,
            "branches": [[]],
            "out": lambda _writing, expression=expression, detail=detail, target_tag=target_tag, stored=stored: [
                _math(expression, detail),
                _coil(f"{target_tag} :=", _fmt(stored), True, f"{target_tag} = {_fmt(stored)}"),
            ],
        }

    return [
        move("1", "TP1 Speed - raw to RPM", "AI_TP1_Speed", 1800.0, 27648.0, "TPC_Data.TP1_Speed_Fbk"),
        move("2", "TP2 Speed - raw to RPM", "AI_TP2_Speed", 1800.0, 27648.0, "TPC_Data.TP2_Speed_Fbk"),
        move("3", "Level Probe - raw to 0-100", "AI_Level_Probe", 100.0, 27648.0, "TPC_Data.Level_Probe"),
        move("4", "TP1 Current - raw to Amps", "AI_TP1_Current", 90.0, 27648.0, "TPC_Data.TP1_Current_Fbk"),
        move("5", "TP2 Current - raw to Amps", "AI_TP2_Speed", 90.0, 27648.0, "TPC_Data.TP2_Speed_Fbk"),
        rounded("6", "TP1 Speed RPM for HMI", "TPC_Data.TP1_Speed_Fbk", "TPC_Data.TP1_Speed_RPM"),
        rounded("7", "TP1 Amps for HMI", "TPC_Data.TP1_Current_Fbk", "TPC_Data.TP1_Amps"),
        rounded("8", "TP2 Speed RPM for HMI", "TPC_Data.TP2_Speed_Fbk", "TPC_Data.TP2_Speed_RPM"),
        rounded("9", "TP2 Amps for HMI", "TPC_Data.TP2_Current_Fbk", "TPC_Data.TP2_Amps"),
    ]


def _pump(values: dict, pump: str) -> list[dict]:
    """FC2 / FC3 networks, one rung per instruction in the block."""
    ready = _bit(values, f"{pump}_VFD_Ready")
    house = _bit(values, f"{pump}_DH_PLC")
    local = _bit(values, f"{pump}_Local_PLC")
    run = _bit(values, f"{pump}_VFD_Run")
    on = _bit(values, f"TPC_Data.{pump}_On")
    auto = _bit(values, f"TPC_Data.{pump}_Auto")
    level_run = _bit(values, f"TPC_Data.{pump}_Level_Run")
    mode_tag = f"TPC_Data.{pump}_Mode"
    on_tag = f"TPC_Data.{pump}_On"
    auto_tag = f"TPC_Data.{pump}_Auto"
    run_tag = f"TPC_Data.{pump}_Level_Run"
    speed_tag = f"TPC_Data.{pump}_Speed_Ref"
    rpm_tag = f"TPC_Data.{pump}_Set_Speed_RPM"
    mode = _num(values, mode_tag)
    rpm = _num(values, rpm_tag)
    speed = _num(values, speed_tag)
    level = _num(values, "TPC_Data.Tank_Level")
    start = _num(values, "TPC_Data.Tank_Start_Level")
    stop = _num(values, "TPC_Data.Tank_Stop_Level")
    error = _num(values, "TPC_Data.Tank_Level_Error")
    manual = None if rpm is None else rpm * 100.0 / 1800.0
    level_speed = None if error is None else 47.0 + error * 10.0 / 3.0
    manual_expr = f"{rpm_tag} * 100.0 / 1800.0"
    manual_text = "NA" if manual is None else f"{_fmt(rpm)} * 100.0 / 1800.0 = {_fmt(manual)}"
    level_expr = "47.0 + TPC_Data.Tank_Level_Error * 10.0 / 3.0"
    level_text = "NA" if level_speed is None else f"47.0 + {_fmt(error)} * 10.0 / 3.0 = {_fmt(level_speed)}"

    def speed_out(writing: bool, written) -> dict:
        # Paired with CALCULATE: empty RHS keeps CALCULATE+OUT layout.
        shown = _fmt(written) if writing else f"holds {_fmt(speed)}"
        return _coil(f"{speed_tag} :=", shown, writing, f"{speed_tag} = {_fmt(speed)}")

    return [
        {
            "net": "1",
            "title": f"{pump} Mode 0 - VFD not ready (LOCAL SWITCHES)",
            "branches": [[_contact(f"{pump}_VFD_Ready", ready, f"{pump}_VFD_Ready = {_on_off(ready)}", nc=True)]],
            "out": lambda writing: [_move(mode_tag, "0", _fmt(mode), writing)],
        },
        {
            "net": "2",
            "title": f"{pump} Mode 1 - DH PLC switch",
            "branches": [[_contact(f"{pump}_DH_PLC", house, f"{pump}_DH_PLC = {_on_off(house)}")]],
            "out": lambda writing: [_move(mode_tag, "1", _fmt(mode), writing)],
        },
        {
            "net": "3",
            "title": f"{pump} Mode 2 - LOCAL PLC switch",
            "branches": [[_contact(f"{pump}_Local_PLC", local, f"{pump}_Local_PLC = {_on_off(local)}")]],
            "out": lambda writing: [_move(mode_tag, "2", _fmt(mode), writing)],
        },
        {
            "net": "4",
            "title": f"{pump} Cancel On outside PLC mode",
            "branches": [[_ne(mode_tag, mode, 2)]],
            "out": lambda writing: [_rcoil(on_tag, _bool_label(on), writing, bit=on)],
        },
        {
            "net": "5",
            "title": f"{pump} VFD run output",
            "branches": [[_eq(mode_tag, mode, 2)]],
            "out": lambda _writing: [_coil(f"{pump}_VFD_Run :=", _bool_label(run), run, f"{pump}_VFD_Run = {_bool_label(run)}")],
        },
        {
            "net": "6",
            "title": f"{pump} Speed ref = 0 when not running",
            "branches": [
                [_ne(mode_tag, mode, 2)],
                [_contact(on_tag, on, f"{on_tag} = {_on_off(on)}", nc=True)],
                [
                    _contact(auto_tag, auto, f"{auto_tag} = {_on_off(auto)}"),
                    _contact(run_tag, level_run, f"{run_tag} = {_on_off(level_run)}", nc=True),
                ],
            ],
            "out": lambda writing: [_move(speed_tag, "0.0", _fmt(speed), writing)],
        },
        {
            "net": "7",
            "title": f"{pump} Manual speed",
            "branches": [[
                _eq(mode_tag, mode, 2),
                _contact(on_tag, on, f"{on_tag} = {_on_off(on)}"),
                _contact(auto_tag, auto, f"{auto_tag} = {_on_off(auto)}", nc=True),
            ]],
            "out": lambda writing: [
                _math(manual_expr, manual_text),
                speed_out(writing, manual if manual is not None else 0),
            ],
        },
        {
            "net": "8",
            "title": f"{pump} Level control run latch",
            "branches": [[
                _eq(mode_tag, mode, 2),
                _contact(on_tag, on, f"{on_tag} = {_on_off(on)}"),
                _contact(auto_tag, auto, f"{auto_tag} = {_on_off(auto)}"),
                _gt("TPC_Data.Tank_Level", level, "TPC_Data.Tank_Start_Level", start),
            ]],
            "out": lambda writing: [_scoil(run_tag, _bool_label(level_run), writing, bit=level_run)],
        },
        {
            "net": "8",
            "title": f"{pump} Level control run latch",
            "branches": [[
                _eq(mode_tag, mode, 2),
                _contact(on_tag, on, f"{on_tag} = {_on_off(on)}"),
                _contact(auto_tag, auto, f"{auto_tag} = {_on_off(auto)}"),
                _le("TPC_Data.Tank_Level", level, "TPC_Data.Tank_Stop_Level", stop),
            ]],
            "out": lambda writing: [_rcoil(run_tag, _bool_label(level_run), writing, bit=level_run)],
        },
        {
            "net": "9",
            "title": f"{pump} Clear level latch (fix)",
            "branches": [
                [_ne(mode_tag, mode, 2)],
                [_contact(on_tag, on, f"{on_tag} = {_on_off(on)}", nc=True)],
                [_contact(auto_tag, auto, f"{auto_tag} = {_on_off(auto)}", nc=True)],
            ],
            "out": lambda writing: [_rcoil(run_tag, _bool_label(level_run), writing, bit=level_run)],
        },
        {
            "net": "10",
            "title": f"{pump} Level speed",
            "branches": [[
                _eq(mode_tag, mode, 2),
                _contact(on_tag, on, f"{on_tag} = {_on_off(on)}"),
                _contact(auto_tag, auto, f"{auto_tag} = {_on_off(auto)}"),
                _contact(run_tag, level_run, f"{run_tag} = {_on_off(level_run)}"),
            ]],
            "out": lambda writing: [
                _math(level_expr, level_text),
                speed_out(writing, level_speed if level_speed is not None else 0),
            ],
        },
    ]


def _tank(values: dict) -> list[dict]:
    probe = _num(values, "TPC_Data.Level_Probe")
    level = _num(values, "TPC_Data.Tank_Level")
    setpoint = _num(values, "TPC_Data.Tank_Level_SP")
    start = _num(values, "TPC_Data.Tank_Start_Level")
    stop = _num(values, "TPC_Data.Tank_Stop_Level")
    error = _num(values, "TPC_Data.Tank_Level_Error")
    scaled = None if probe is None else probe * 100.0 / 53.334
    rounded = None if scaled is None else float(round(scaled))
    scale_text = "NA" if scaled is None else f"{_fmt(probe)} * 100.0 / 53.334 = {_fmt(scaled)}"
    start_math = None if setpoint is None else setpoint + 5
    stop_math = None if setpoint is None else setpoint - 3
    start_text = "NA" if start_math is None else f"{_fmt(setpoint)} + 5 = {_fmt(start_math)}"
    stop_text = "NA" if stop_math is None else f"{_fmt(setpoint)} - 3 = {_fmt(stop_math)}"
    above = level is not None and setpoint is not None and level > setpoint
    at_or_below = level is not None and setpoint is not None and level <= setpoint
    error_math = None if level is None or setpoint is None else level - setpoint
    error_text = "NA" if error_math is None else f"{_fmt(level)} - {_fmt(setpoint)} = {_fmt(error_math)}"
    return [
        {
            "net": "1",
            "title": "Tank Level %",
            "branches": [[]],
            "out": lambda _writing: [
                _math("TPC_Data.Level_Probe * 100.0 / 53.334", scale_text),
                _coil("TPC_Data.Tank_Level := ROUND", _fmt(level if rounded is None else level), True, f"ROUND = {_fmt(rounded)}"),
            ],
        },
        {
            "net": "2",
            "title": "Start Level = set + 5",
            "branches": [[]],
            "out": lambda _writing: [
                _math("TPC_Data.Tank_Level_SP + 5", start_text),
                _coil("TPC_Data.Tank_Start_Level :=", _fmt(start), True, f"Tank_Start_Level = {_fmt(start)}"),
            ],
        },
        {
            "net": "3",
            "title": "Stop Level = set - 3",
            "branches": [[]],
            "out": lambda _writing: [
                _math("TPC_Data.Tank_Level_SP - 3", stop_text),
                _coil("TPC_Data.Tank_Stop_Level :=", _fmt(stop), True, f"Tank_Stop_Level = {_fmt(stop)}"),
            ],
        },
        {
            "net": "4",
            "title": "Level Error - above set level",
            "branches": [[_gt("TPC_Data.Tank_Level", level, "TPC_Data.Tank_Level_SP", setpoint)]],
            "out": lambda writing: [
                _math("TPC_Data.Tank_Level - TPC_Data.Tank_Level_SP", error_text),
                _assign("TPC_Data.Tank_Level_Error :=", _fmt(error), writing and above),
            ],
        },
        {
            "net": "5",
            "title": "Level Error = 1 - at or below set level",
            "branches": [[_le("TPC_Data.Tank_Level", level, "TPC_Data.Tank_Level_SP", setpoint)]],
            "out": lambda writing: [
                _math("1", "1"),
                _assign("TPC_Data.Tank_Level_Error := 1", _fmt(error), writing and at_or_below),
            ],
        },
    ]
