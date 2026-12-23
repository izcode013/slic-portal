"""Draw a ``ladder_tree`` network as SVG (our own template: readable ladder, exact logic).

Layout is a classic series / parallel box model.  Every element is wrapped in
``<g class="lt-el" data-operand="..">`` so the viewer can colour it from live values later.
Read-only: pure string building, no I/O.
"""
from __future__ import annotations

import html
import re

CELL = 108      # width of a contact / coil cell
ROW = 62        # height of a contact row
WIRE = 42       # y of the power wire inside a row
PIN = 34        # row height of a plain text pin on a box
BOXW = 168
INK = "#1f2937"
WIRE_C = "#111"

_TITLES = {"+R": "ADD_R", "-R": "SUB_R", "*R": "MUL_R", "/R": "DIV_R", "+I": "ADD_I", "-I": "SUB_I", "*I": "MUL_I",
           "/I": "DIV_I", "+D": "ADD_DI", "-D": "SUB_DI", "*D": "MUL_DI", "/D": "DIV_DI", "MOD": "MOD_DI",
           "ITD": "I_DI", "DTR": "DI_R", "DTB": "DI_BCD", "ABS": "ABS", "SQR": "SQR", "SQRT": "SQRT", "RND": "ROUND",
           "TRUNC": "TRUNC", "RND+": "CEIL", "RND-": "FLOOR", "NEGR": "NEG_R", "NEGI": "NEG_I", "NEGD": "NEG_DI",
           "LN": "LN", "EXP": "EXP", "SIN": "SIN", "COS": "COS", "TAN": "TAN", "ITB": "I_BCD", "BTI": "BCD_I"}
_CMP_TXT = {"==": "=", "<>": "≠", ">=": "≥", "<=": "≤", ">": ">", "<": "<"}
_POWER = "\0power"  # pin that only carries the power wire in
_TIMER = {"SD": "S_ODT", "SE": "S_ODTS", "SP": "S_PEXT", "SF": "S_OFFDT", "SS": "S_ODTS"}


def _t(x: float, y: float, text: str, size: int = 10, anchor: str = "middle", bold: bool = False, fill: str = INK) -> str:
    weight = ' font-weight="600"' if bold else ""
    return (f'<text x="{x:.0f}" y="{y:.0f}" font-size="{size}" text-anchor="{anchor}" fill="{fill}" '
            f'font-family="Segoe UI, sans-serif"{weight}>{html.escape(text)}</text>')


def _clip(text: str, n: int) -> str:
    text = str(text or "")
    return text if len(text) <= n else text[: n - 1] + "…"


def _line(x1, y1, x2, y2, w: float = 1.6, c: str = WIRE_C) -> str:
    return f'<line x1="{x1:.0f}" y1="{y1:.0f}" x2="{x2:.0f}" y2="{y2:.0f}" stroke="{c}" stroke-width="{w}"/>'


class Lay:
    """A laid-out element: size, y of its input wire, y of its output wire, svg parts."""

    def __init__(self, w: float, h: float, yin: float, yout: float | None = None, parts: list[str] | None = None):
        self.extra_out: list[float] = []  # more output wires (fan-out coils) that must reach the right rail
        self.split = None                 # (expression Lay, coil Lay) when the coils sit against the right rail
        self.w, self.h, self.yin = w, h, yin
        self.yout = yin if yout is None else yout
        self.parts = parts or []

    def shift(self, dx: float, dy: float) -> list[str]:
        return [f'<g transform="translate({dx:.0f},{dy:.0f})">' + "".join(self.parts) + "</g>"]


def _wrap(operand: str, kind: str, inner: str, neg: bool = False) -> str:
    flag = ' data-neg="1"' if neg else ""
    return f'<g class="lt-el lt-{kind}" data-operand="{html.escape(str(operand or ""))}"{flag}>{inner}</g>'


def _live_bg() -> str:
    """Invisible frame behind a contact / coil; the live view fills it and draws the change border on it."""
    return f'<rect class="lv-bg" x="3" y="3" width="{CELL - 6}" height="{ROW - 6}" rx="7" fill="none" stroke="none"/>'


def _contact(node: dict) -> Lay:
    cx = CELL / 2
    inner = _live_bg() + _line(0, WIRE, cx - 7, WIRE) + _line(cx + 7, WIRE, CELL, WIRE)
    inner += _line(cx - 7, WIRE - 14, cx - 7, WIRE + 14, 2) + _line(cx + 7, WIRE - 14, cx + 7, WIRE + 14, 2)
    if node["neg"]:
        inner += _line(cx - 9, WIRE + 14, cx + 9, WIRE - 14, 1.6)
    inner += _t(cx, 11, _clip(node["operand"], 16), 10, bold=True) + _t(cx, 23, _clip(node["name"], 17), 9, fill="#555")
    return Lay(CELL, ROW, WIRE, parts=[_wrap(node["operand"], "contact", inner, neg=bool(node["neg"]))])


def _small_box(label: str, sub: str, operand: str, kind: str) -> Lay:
    cx = CELL / 2
    inner = _line(0, WIRE, cx - 16, WIRE) + _line(cx + 16, WIRE, CELL, WIRE)
    inner += (f'<rect x="{cx - 16:.0f}" y="{WIRE - 14}" width="32" height="28" fill="#fff" stroke="{INK}" stroke-width="1.6"/>'
              + _t(cx, WIRE + 4, label, 12, bold=True) + _t(cx, 14, _clip(sub, 18), 9, fill="#555"))
    return Lay(CELL, ROW, WIRE, parts=[_wrap(operand, kind, inner)])


def layout(node: dict) -> Lay:
    t = node["t"]
    if t == "contact":
        return _contact(node)
    if t == "const":
        return _small_box("1" if node["value"] else "0", "constant", "", "const")
    if t == "and":
        return _series([layout(i) for i in node["items"]])
    if t == "or":
        return _parallel([layout(i) for i in node["items"]])
    if t == "not":
        return _series([layout(node["item"]), _small_box("NOT", "", "", "not")])
    if t == "edge":
        mark = "P" if node["kind"] == "P" else "N"
        return _series([layout(node["item"]), _small_box(mark, node["mem"], node["mem"], "edge")])
    if t == "cmp":
        return _cmp(node)
    if t == "timer":
        return _timer(node)
    if t == "counter":
        return _counter(node)
    if t == "calc":
        return _calc(node)
    if t == "call":
        return _call(node)
    if t == "midcoil":
        return _series([layout(node["item"]), _coil({"t": "midcoil", "name": node["name"], "operand": node["operand"]})])
    if t == "flipflop":
        return _flipflop(node)
    raise ValueError(t)


def _series(items: list[Lay]) -> Lay:
    if len(items) == 1:
        return items[0]
    y = max(i.yin for i in items)
    x, parts, h = 0.0, [], 0.0
    prev_out: float | None = None
    for it in items:
        dy = y - it.yin
        if prev_out is not None and abs(prev_out - (it.yin + dy)) > 0.5:
            parts.append(_line(x, prev_out, x, it.yin + dy))
        parts += it.shift(x, dy)
        h = max(h, dy + it.h)
        x += it.w
        prev_out = it.yout + dy
    return Lay(x, h, y, prev_out if prev_out is not None else y, parts)


def _parallel(items: list[Lay]) -> Lay:
    w = max(i.w for i in items)
    parts, y, ys = [], 0.0, []
    for it in items:
        parts += it.shift(0, y)
        ys.append(y + it.yin)
        parts.append(_line(it.w, y + it.yout, w, y + it.yout) if it.w < w else "")
        y += it.h
    parts.append(_line(0, ys[0], 0, ys[-1]) + _line(w, ys[0], w, ys[-1]))
    return Lay(w, y, ys[0], ys[0], parts)


_BIT_ADDR = re.compile(r"^[IEQAM]\s*\d+\.[0-7]$")
_DB_ADDR = re.compile(r"^D[BI](\d+)\.(DB[BWD])\s*(\d+)$")


def _pin_wrap(addr, inner: str, symbolic: bool = False) -> str:
    """Wrap a box pin's wire + label so the live view can colour it (bit addresses) or label it with
    the number (data-block values reached by a global symbol such as "Value_AQ_HMI".os[1].Value)."""
    a = str(addr or "").strip()
    if _BIT_ADDR.match(a):
        return _wrap(a, "pin", inner)
    m = _DB_ADDR.match(a)
    if m and symbolic:  # the importer prints these as DI<n>; the symbol makes them the global DB<n>
        key = f"DB{m[1]}.{m[2]}{m[3]}"
        flag = "int" if m[2] != "DBD" else "real"
        return (f'<g class="lt-el lt-pin lt-num" data-operand="{key}" data-fmt="{flag}">{inner}</g>')
    return inner


def _box(title: str, sub: str, pins_in: list[tuple], pins_out: list[tuple], operand: str, kind: str,
         flow_out: int | None = 0, pin_ops: dict | None = None, pin_sym: set | None = None) -> Lay:
    """Generic function box.  pins_in: (label, Lay|str|None); pins_out: (label, text).

    A pin given as a Lay is wired logic (drawn to the left); a str is a value written on the wire.
    flow_out is the index of the output pin that continues the power wire (None = none)."""
    rows = []
    for label, src in pins_in:
        if src == _POWER:
            rows.append((label, src, PIN, PIN / 2 + 2))
        elif isinstance(src, Lay):
            rows.append((label, src, max(src.h, PIN), src.yin))
        else:
            rows.append((label, src, PIN, PIN / 2 + 2))
    lw = max([r[1].w if isinstance(r[1], Lay) else (min(len(r[1]), 18) * 6.2 + 12 if r[1] and r[1] != _POWER else 10)
              for r in rows] + [10])
    top = 20
    pin_y, y = [], top
    for _l, _s, rh, yc in rows:
        pin_y.append(y + yc)
        y += rh
    height = max(y, top + PIN * max(len(pins_out), 1)) + 4
    parts = []
    y = top
    for (label, src, rh, yc), py in zip(rows, pin_y):
        if isinstance(src, Lay):
            # like STEP 7: the logic starts at the left rail and a wire runs on to the pin
            parts += src.shift(0, py - src.yin)
            parts.append(_line(src.w, py, lw + 14, py))
        elif src == _POWER:
            parts.append(_line(0, py, lw + 14, py))
        else:
            seg = ""
            if src:
                seg += _t(lw - 4, py - 4, _clip(src, 22), 9, "end")
            seg += _line(lw - (min(len(src or ""), 18) * 6.2 + 8 if src else 0), py, lw + 14, py)
            parts.append(_pin_wrap((pin_ops or {}).get(label), seg, label in (pin_sym or ())))
        y += rh
    bx = lw + 14
    parts.append(f'<rect x="{bx:.0f}" y="{top - 14}" width="{BOXW}" height="{height - top + 12:.0f}" fill="#fff" '
                 f'stroke="{INK}" stroke-width="1.8"/>')
    parts.append(_t(bx + BOXW / 2, top - 2, title, 11, bold=True))
    if sub:
        parts.append(_t(bx + BOXW / 2, top + 10, _clip(sub, 24), 9, fill="#555"))
    for (label, _s, _rh, _yc), py in zip(rows, pin_y):
        parts.append(_t(bx + 6, py + 4, label, 10, "start", fill="#374151"))
    oy = []
    for k, (label, text) in enumerate(pins_out):
        py = pin_y[min(k, len(pin_y) - 1)] if pin_y else top + 17 + k * PIN
        py = pin_y[k] if k < len(pin_y) else py + PIN * (k - len(pin_y) + 1)
        oy.append(py)
        parts.append(_t(bx + BOXW - 6, py + 4, label, 10, "end", fill="#374151"))
        seg = _line(bx + BOXW, py, bx + BOXW + 14, py)
        if text:
            seg += _t(bx + BOXW + 18, py + 4, _clip(text, 20), 9, "start", bold=True)
        parts.append(_pin_wrap((pin_ops or {}).get(label), seg, label in (pin_sym or ())))
    w = bx + BOXW + 14 + (110 if any(t for _l, t in pins_out) else 0)
    if flow_out is not None and pins_out:
        yo = oy[flow_out]
        w = bx + BOXW + 14 + (110 if any(t for _l, t in pins_out) else 0)
    else:
        yo = pin_y[0] if pin_y else top + 17
    if flow_out is not None and pins_out:
        parts.append(_line(bx + BOXW + 14, yo, w, yo))
    return Lay(w, height, pin_y[0] if pin_y else top + 17, yo, [_wrap(operand, kind, "".join(parts))])


def _cmp(node: dict) -> Lay:
    op = node["op"]
    sym = _CMP_TXT.get(op[:-1] if op[-1] in "RID" and op[:-1] in _CMP_TXT else op[:2] if op[:2] in _CMP_TXT else op[0], op[:-1])
    typ = op[-1]
    a, b = node["a"], node["b"]
    return _box(f"CMP {sym}{typ}", "", [("", _POWER), ("IN1", a["name"]), ("IN2", b["name"])], [("OUT", "")],
                f'{a["operand"]} {b["operand"]}', "cmp", flow_out=0)


def _timer(node: dict) -> Lay:
    en = layout(node["en"])
    return _box(_TIMER.get(node["kind"], node["kind"]), node["n"], [("S", en), ("TV", node["tv"]), ("R", None)],
                [("Q", "")], node["n"], "timer", flow_out=0)


def _counter(node: dict) -> Lay:
    has_u, has_d = "cu" in node, "cd" in node
    title = "S_CUD" if has_u and has_d else ("S_CU" if has_u else "S_CD")
    pins: list[tuple] = []
    if has_u:
        pins.append(("CU", layout(node["cu"])))
    if has_d:
        pins.append(("CD", layout(node["cd"])))
    pins.append(("S", layout(node["s"]) if "s" in node else None))
    pins.append(("PV", node.get("pv", "")))
    pins.append(("R", layout(node["r"]) if "r" in node else None))
    cv = node.get("cv")
    outs = [("Q", ""), ("CV", cv["name"] if cv else ""), ("CV_BCD", "")]
    return _box(title, node["n"], pins, outs, node["n"], "counter", flow_out=0)


def _flipflop(node: dict) -> Lay:
    s_pin, r_pin = ("S", layout(node["s"])), ("R", layout(node["r"]))
    pins = [s_pin, r_pin] if node["kind"] == "SR" else [r_pin, s_pin]
    return _box(node["kind"], _clip(node["name"], 24), pins, [("Q", "")], node["operand"], "flipflop", flow_out=0)


def _calc(node: dict) -> Lay:
    expr = node["expr"]
    en = layout(node["en"]) if node.get("en") else _POWER
    pins: list[tuple] = [("EN", en)]
    if isinstance(expr, dict) and "op" in expr:
        title = _TITLES.get(expr["op"], expr["op"])
        for k, arg in enumerate(expr["args"]):
            label = "IN" if len(expr["args"]) == 1 else f"IN{k + 1}"
            pins.append((label, _arg_text(arg)))
    else:
        title = "MOVE"
        pins.append(("IN", _arg_text(expr)))
    outs = [("ENO", ""), ("OUT", node["dest"])]
    return _box(title, "", pins, outs, node.get("dest_operand", ""), "calc", flow_out=0)


def _arg_text(arg) -> str:
    if isinstance(arg, dict) and "op" in arg:
        return "(" + f" {arg['op']} ".join(_arg_text(a) for a in arg["args"]) + ")"
    return str(arg["name"]) if isinstance(arg, dict) else str(arg)


def _call(node: dict) -> Lay:
    en = layout(node["en"]) if node.get("en") else _POWER
    pins: list[tuple] = [("EN", en)]
    outs: list[tuple] = []
    pin_ops: dict = {}
    pin_sym: set = set()
    for a in node.get("args", []):
        param = a["param"]
        if a.get("operand"):
            pin_ops[param] = a["operand"]
            if str(a.get("value", "")).lstrip().startswith('"'):
                pin_sym.add(param)
        is_out = (a["dir"] == "out" if a.get("dir") else param.startswith(("Q_", "IQ_", "O_"))) and "expr" not in a
        if is_out:
            outs.append((param, a["value"]))
        elif "expr" in a:
            pins.append((param, layout(a["expr"])))
        else:
            pins.append((param, a["value"]))
    outs = [("ENO", "")] + outs
    callee = (node.get("title") or "").split(",")[0].strip().strip('"') or node["callee"].split(",")[0].strip()
    return _box(callee, _clip(node["callee"], 26), pins, outs, node["callee"], "call", flow_out=0, pin_ops=pin_ops, pin_sym=pin_sym)


def _coil(out: dict) -> Lay:
    cx = CELL / 2
    kind = out["t"]
    letter = {"coil": "", "set": "S", "reset": "R", "midcoil": "#"}[kind]
    inner = _live_bg() + _line(0, WIRE, cx - 13, WIRE) + _line(cx + 13, WIRE, CELL, WIRE)
    inner += (f'<circle cx="{cx:.0f}" cy="{WIRE}" r="13" fill="#fff" stroke="{INK}" stroke-width="1.8"/>'
              + _t(cx, WIRE + 4, letter, 12, bold=True))
    inner += _t(cx, 11, _clip(out["operand"], 16), 10, bold=True) + _t(cx, 23, _clip(out["name"], 17), 9, fill="#555")
    return Lay(CELL, ROW, WIRE, parts=[_wrap(out["operand"], "coil", inner)])


def _jump(out: dict) -> Lay:
    return _small_box("JMP", out["label"], out["label"], "jump")


def draw_network(outputs: list[dict], min_width: float = 0) -> tuple[str, int]:
    """SVG for one network and its pixel height.  Raises nothing for trees from ``ladder_tree.convert``."""
    if not outputs:
        return '<div class="netnote">(empty network)</div>', 24
    rows: list[Lay] = []
    groups: list[list[dict]] = []
    for o in outputs:
        if o["t"] in ("coil", "set", "reset", "jump") and groups and groups[-1][0]["t"] in ("coil", "set", "reset", "jump") \
                and groups[-1][0]["expr"] is o["expr"]:
            groups[-1].append(o)
        else:
            groups.append([o])
    for grp in groups:
        head = grp[0]
        if head["t"] in ("calc", "call", "timer", "counter", "flipflop"):
            rows.append(layout(head))
            continue
        expr = layout(head["expr"])
        coils = [(_jump if o["t"] == "jump" else _coil)(o) for o in grp]
        stack = _parallel_out(coils)
        both = _series([expr, stack])
        both.split = (expr, stack)  # the coils are placed against the right rail once the width is known
        rows.append(both)
    width = max(max(r.w for r in rows) + 24, min_width)
    parts = [_line(8, 0, 8, 0)]
    y = 6.0
    ys = []
    for r in rows:
        split = getattr(r, "split", None)
        if split:
            expr, stack = split
            yin = max(expr.yin, stack.yin)
            dy_e, dy_s = yin - expr.yin, yin - stack.yin
            sx = width - 8 - stack.w
            parts += expr.shift(8, y + dy_e)
            parts += stack.shift(sx, y + dy_s)
            parts.append(_line(8 + expr.w, y + yin, sx, y + yin))  # long wire to the coil column
        else:
            parts += r.shift(8, y)
            parts.append(_line(8 + r.w, y + r.yout, width - 8, y + r.yout))
            parts += [_line(8 + r.w, y + eo, width - 8, y + eo) for eo in r.extra_out]
        ys.append(y + r.yin)
        y += r.h + 6
    height = int(y + 4)
    parts.append(_line(8, 6, 8, height - 4, 2.4) + _line(width - 8, 6, width - 8, height - 4, 2.4))
    svg = (f'<svg class="lt-svg" xmlns="http://www.w3.org/2000/svg" width="{width:.0f}" height="{height}" '
           f'viewBox="0 0 {width:.0f} {height}">' + "".join(parts) + "</svg>")
    return svg, height


def natural_width(outputs: list[dict]) -> float:
    """Width the rungs of this network need (so a block can draw all right rails in one column)."""
    svg, _h = draw_network(outputs)
    import re
    m = re.search(r'width="(\d+)"', svg)
    return float(m.group(1)) if m else 0.0


def _parallel_out(coils: list[Lay]) -> Lay:
    """Coils fed from one expression: a short bus then each coil on its own row."""
    if len(coils) == 1:
        return coils[0]
    parts, y, ys = [], 0.0, []
    for c in coils:
        parts += c.shift(14, y)
        parts.append(_line(0, y + c.yin, 14, y + c.yin))
        ys.append(y + c.yin)
        y += c.h
    parts.append(_line(0, ys[0], 0, ys[-1]))
    lay = Lay(coils[0].w + 14, y, ys[0], ys[0], parts)
    lay.extra_out = ys[1:]
    return lay
