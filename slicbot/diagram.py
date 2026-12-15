"""Live schematic of the transfer-pump skid.

Crew wording stays in rig language. The technician view adds the raw tags.
"""
import html

from slicbot import explain

_W = 1080
_H = 420
_PUMP_Y = (128, 272)


def system_html(values: dict | None, technical: bool = False) -> str:
    """A full HTML document for an embedded live schematic."""
    svg = _svg(values, technical)
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8">
<style>
  html, body {{ margin: 0; padding: 0; background: #1B242C; overflow: hidden; }}
  svg {{ width: 100%; height: 100%; display: block; }}
</style></head>
<body>{svg}</body></html>"""


def _svg(values: dict | None, technical: bool) -> str:
    live = bool(values)
    values = values or {}
    tank = _tank(values, technical, live)
    pump_1 = _pump(values, "TP1", _PUMP_Y[0], technical, live)
    pump_2 = _pump(values, "TP2", _PUMP_Y[1], technical, live)
    footer = "Tag names stay on the drawing." if technical else "A red drive light means it was not made ready."
    return f"""<svg viewBox="0 0 {_W} {_H}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Transfer pump model">
  <rect x="1" y="1" width="{_W - 2}" height="{_H - 2}" rx="16" fill="#24313B" stroke="#3A4C5A"/>
  <text x="36" y="34" fill="#E7EEF2" font-family="Segoe UI, sans-serif" font-size="18" font-weight="700">Transfer pumps</text>
  <text x="{_W - 36}" y="34" text-anchor="end" fill="#A9B8C4" font-family="Segoe UI, sans-serif" font-size="13">Neutron Electric · SLICBOT</text>
  {tank}
  {_header_pipe()}
  {pump_1}
  {pump_2}
  <text x="36" y="402" fill="#A9B8C4" font-family="Segoe UI, sans-serif" font-size="12">{html.escape(footer)}</text>
</svg>"""


def _tank(values: dict, technical: bool, live: bool) -> str:
    x, y, w, h = 36, 64, 168, 272
    level = _pct(values.get("TPC_Data.Tank_Level")) if live else None
    setpoint = _pct(values.get("TPC_Data.Tank_Level_SP")) if live else None
    fraction = 0.0 if level is None else max(0.0, min(100.0, level)) / 100.0
    inner_x, inner_y = x + 6, y + 6
    inner_w, inner_h = w - 12, h - 12
    fill_h = inner_h * fraction
    fill_y = inner_y + inner_h - fill_h
    if not live or level is None:
        level_text = "No reading"
    elif not technical and level <= 0:
        level_text = "Empty"
    else:
        level_text = f"{level:.0f}%"
    tag = ""
    if technical and live:
        tag = f'<text x="{x + w / 2}" y="{y + h + 36}" text-anchor="middle" fill="#A9B8C4" font-family="Segoe UI, sans-serif" font-size="11">Tank_Level</text>'
    mark = ""
    if setpoint is not None:
        clamped = max(0.0, min(100.0, setpoint))
        mark_y = inner_y + inner_h - (inner_h * clamped / 100.0)
        sp_label = f"SP {setpoint:.0f}%" if technical else f"Setpoint {setpoint:.0f}%"
        mark = (
            f'<line x1="{inner_x}" y1="{mark_y:.1f}" x2="{inner_x + inner_w}" y2="{mark_y:.1f}" '
            f'stroke="#E0A84A" stroke-width="2" stroke-dasharray="5 4"/>'
            f'<text x="{inner_x + 8}" y="{mark_y - 6:.1f}" fill="#E0A84A" '
            f'font-family="Segoe UI, sans-serif" font-size="11">{html.escape(sp_label)}</text>'
        )
    return f"""<g>
  <text x="{x + w / 2}" y="{y - 10}" text-anchor="middle" fill="#E7EEF2" font-family="Segoe UI, sans-serif" font-size="14" font-weight="700">Tank</text>
  <defs><clipPath id="tankFill"><rect x="{inner_x}" y="{inner_y}" width="{inner_w}" height="{inner_h}" rx="12"/></clipPath></defs>
  <rect x="{x}" y="{y}" width="{w}" height="{h}" rx="16" fill="#152833" stroke="#1A8FCB" stroke-width="3"/>
  <rect x="{inner_x}" y="{fill_y:.1f}" width="{inner_w}" height="{fill_h:.1f}" fill="#1A8FCB" clip-path="url(#tankFill)"/>
  {mark}
  <text x="{x + w / 2}" y="{y + h / 2 + 8}" text-anchor="middle" fill="#E7EEF2" font-family="Segoe UI, sans-serif" font-size="26" font-weight="700" stroke="#152833" stroke-width="4" paint-order="stroke">{html.escape(level_text)}</text>
  {tag}
</g>"""


def _header_pipe() -> str:
    y1, y2 = _PUMP_Y
    mid = (y1 + y2) / 2
    color = "#3A4C5A"
    return (
        f'<line x1="204" y1="{mid}" x2="250" y2="{mid}" stroke="{color}" stroke-width="10" stroke-linecap="round"/>'
        f'<line x1="250" y1="{y1}" x2="250" y2="{y2}" stroke="{color}" stroke-width="10" stroke-linecap="round"/>'
    )


def _pump(values: dict, pump: str, cy: float, technical: bool, live: bool) -> str:
    view = explain.pump_view(values, pump) if live else None
    state = view["state"] if view else "Stopped"
    mode = view["mode"] if view else None
    ready_known = live and values.get(f"{pump}_VFD_Ready") not in (None, "NOT FOUND")
    ready = explain._yes(values.get(f"{pump}_VFD_Ready")) if ready_known else False
    moving = live and state == "Running"
    commanded = live and state == "Commanded to run"
    if not live:
        ink, fill, stroke = "#A9B8C4", "#1B2832", "#6E7E8A"
    elif moving:
        ink, fill, stroke = "#8EE0B4", "#12352A", "#3DDC97"
    elif commanded:
        ink, fill, stroke = "#E0A84A", "#3A2C12", "#E0A84A"
    else:
        ink, fill, stroke = "#C5D0D6", "#1B2832", "#7D8C98"
    lamp = "#3DDC97" if ready else "#E06A6A"
    if not ready_known:
        lamp = "#6E7E8A"
    name = pump if technical else ("Pump 1" if pump == "TP1" else "Pump 2")
    if not live:
        state_text, switch_text, speed_text, ready_text = "No reading", "No reading", "No reading", "No reading"
    elif technical:
        state_text = state
        switch_text = f"Mode {mode if mode is not None else '—'} · {view['mode_label']}"
        run_flag = _flag(values, f"{pump}_VFD_Run")
        speed_text = f"VFD_Run {run_flag} · Speed_Ref {view['speed_ref']:.0f} · Speed_Fbk {view['speed_fbk']:.0f}"
        ready_text = _flag(values, f"{pump}_VFD_Ready")
    else:
        marks = explain.crew_marks(values, pump)
        state_text = "Running" if moving else "Not running"
        switch_text = marks[0] if marks else "Nothing missed"
        speed_text = marks[1] if len(marks) > 1 else ""
        ready_text = "Ready" if ready else "Not ready"
    cx = 360
    spin = ""
    if moving:
        spin = (
            f'<animateTransform attributeName="transform" type="rotate" '
            f'from="0 {cx} {cy}" to="360 {cx} {cy}" dur="1.1s" repeatCount="indefinite"/>'
        )
    pipe = _flow_line(250, cy, cx - 46, cy, stroke if (moving or commanded) else "#6E7E8A", moving or commanded)
    discharge = _flow_line(cx + 46, cy, 500, cy, stroke if (moving or commanded) else "#6E7E8A", moving or commanded)
    box_x, box_y, box_w, box_h = 508, cy - 42, 150, 84
    switch = _switch(678, cy + 44, mode if live else None) if technical else ""
    return f"""<g>
  {pipe}{discharge}
  <rect x="{cx + 40}" y="{cy - 16}" width="22" height="32" rx="4" fill="{fill}" stroke="{stroke}" stroke-width="3"/>
  <circle cx="{cx}" cy="{cy}" r="42" fill="{fill}" stroke="{stroke}" stroke-width="3"/>
  <g>{spin}
    <line x1="{cx}" y1="{cy}" x2="{cx}" y2="{cy - 24}" stroke="{stroke}" stroke-width="3" stroke-linecap="round"/>
    <line x1="{cx}" y1="{cy}" x2="{cx + 20}" y2="{cy + 14}" stroke="{stroke}" stroke-width="3" stroke-linecap="round"/>
    <line x1="{cx}" y1="{cy}" x2="{cx - 20}" y2="{cy + 14}" stroke="{stroke}" stroke-width="3" stroke-linecap="round"/>
  </g>
  <circle cx="{cx}" cy="{cy}" r="5" fill="{stroke}"/>
  <text x="{cx}" y="{cy + 62}" text-anchor="middle" fill="{ink}" font-family="Segoe UI, sans-serif" font-size="13" font-weight="700">{html.escape(name)}</text>
  <rect x="{box_x}" y="{box_y}" width="{box_w}" height="{box_h}" rx="12" fill="#1B2832" stroke="{lamp}" stroke-width="2"/>
  <circle cx="{box_x + 28}" cy="{cy}" r="12" fill="{lamp}"/>
  <text x="{box_x + 50}" y="{cy - 6}" fill="#E7EEF2" font-family="Segoe UI, sans-serif" font-size="14" font-weight="700">Drive</text>
  <text x="{box_x + 50}" y="{cy + 16}" fill="{lamp}" font-family="Segoe UI, sans-serif" font-size="14" font-weight="700">{html.escape(ready_text)}</text>
  <text x="678" y="{cy - 34}" fill="#E7EEF2" font-family="Segoe UI, sans-serif" font-size="16" font-weight="700">{html.escape(name)}</text>
  <text x="678" y="{cy - 12}" fill="{ink}" font-family="Segoe UI, sans-serif" font-size="15" font-weight="700">{html.escape(state_text)}</text>
  <text x="678" y="{cy + 10}" fill="#A9B8C4" font-family="Segoe UI, sans-serif" font-size="14">{html.escape(switch_text)}</text>
  <text x="678" y="{cy + 30}" fill="#A9B8C4" font-family="Segoe UI, sans-serif" font-size="14">{html.escape(speed_text)}</text>
  {switch}
</g>"""


def _switch(x: float, y: float, mode: int | None) -> str:
    labels = ("Local", "House", "PLC")
    width, height, gap = 86, 24, 6
    parts = []
    for index, label in enumerate(labels):
        on = mode == index
        fill = "#1A8FCB" if on else "#31404C"
        color = "#FFFFFF" if on else "#A9B8C4"
        sx = x + index * (width + gap)
        parts.append(
            f'<rect x="{sx}" y="{y}" width="{width}" height="{height}" rx="6" fill="{fill}"/>'
            f'<text x="{sx + width / 2}" y="{y + 16}" text-anchor="middle" fill="{color}" '
            f'font-family="Segoe UI, sans-serif" font-size="12" font-weight="700">{label}</text>'
        )
    return "".join(parts)


def _flow_line(x1, y1, x2, y2, color: str, moving: bool) -> str:
    base = (
        f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="#31404C" '
        f'stroke-width="10" stroke-linecap="round"/>'
    )
    if not moving:
        return base + (
            f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" '
            f'stroke-width="4" stroke-linecap="round"/>'
        )
    return base + (
        f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="4" '
        f'stroke-linecap="round" stroke-dasharray="10 8">'
        f'<animate attributeName="stroke-dashoffset" from="0" to="-36" dur="0.7s" repeatCount="indefinite"/>'
        f'</line>'
    )


def _pct(value):
    if value is None or value == "NOT FOUND":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _flag(values: dict, key: str) -> str:
    if key not in values or values.get(key) in (None, "NOT FOUND"):
        return "—"
    return "True" if explain._yes(values.get(key)) else "False"
