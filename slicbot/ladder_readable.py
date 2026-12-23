"""SLIC readable ladder: draws each rung from its connection graph.

Machine Edition's grid is only used to learn what is connected to what. The
drawing lays the rung out again: series left to right, parallel branches as
lanes, function boxes with real pin names, operands outside the box on a short
wire at the pin they belong to, and data feeds between boxes drawn as wires.

Nothing here is vendor specific. It reads the IR (elements, wires, pins) through
`ladder_graph`, so any future project that imports into that IR is drawn the same
way. A rung that cannot be laid out falls back to the vendor grid (caller).
"""
from __future__ import annotations

import html
from dataclasses import dataclass, field

from slicbot import ladder_graph as G
from slicbot.pin_names import named_pins

WIRE = "#2a4fd0"
TEXT = "#1a1a1a"
SUB = "#555"
BOX_FILL = "#f7f7f7"
BOX_LINE = "#4d4d4d"
ON = "#128a3e"
OFF = "#c8102e"
WARN_FILL = "#fff3f3"

RAIL_X = 16
LEFT_PAD = 28          # from rail to first node
GAP = 44               # between layers
LANE_GAP = 14
CHAR = 6.7             # average glyph width at 12px
HEAD_H = 26
EN_H = 22
PIN_H = 38
MIN_BOX_W = 112
TOP_PAD = 10


@dataclass
class _Node:
    nid: str
    kind: str
    element: dict
    w: int = 0
    h: int = 0
    port_in: int = 0
    port_out: int = 0
    gl: int = 0            # function: left gutter (operand labels)
    gr: int = 0            # function: right gutter
    box_w: int = 0
    pins_in: dict = field(default_factory=dict)
    pins_out: dict = field(default_factory=dict)
    rows: int = 0
    layer: int = 0
    lane: int = 0
    x: int = 0
    y: int = 0
    placed: bool = False


def _tw(text: str, size: float = 12) -> int:
    return int(len(str(text)) * CHAR * size / 12) + 2


def _esc(value) -> str:
    return html.escape(str(value if value is not None else ""))


# --------------------------------------------------------------------- sizes
def _measure(node: _Node) -> None:
    el = node.element
    kind = node.kind
    if kind in ("contact", "coil"):
        tag = str(el.get("tag") or "?")
        addr = str(el.get("address") or "")
        node.w = max(64, _tw(tag) + 12, _tw(addr, 10) + 12)
        node.h = 62
        node.port_in = node.port_out = 34
        return
    if kind == "call":
        name = str(el.get("target") or el.get("name") or "CALL")
        node.w = max(110, int(_tw(name, 13) * 1.2) + 32)
        node.h = 46
        node.port_in = node.port_out = 23
        return
    if kind == "function":
        pins = named_pins(str(el.get("instruction") or ""), el.get("pins") or [])
        node.pins_in = {p["index"]: p for p in pins if p.get("dir") != "out"}
        node.pins_out = {p["index"]: p for p in pins if p.get("dir") == "out"}
        from slicbot.pin_names import PIN_TABLE
        table = PIN_TABLE.get(str(el.get("instruction") or ""))
        top_idx = max(list(node.pins_in) + list(node.pins_out) + [(len(table[0]) - 1) if table else 0])
        node.rows = top_idx + 1
        title = str(el.get("instruction") or "FUNCTION").replace("_", " ")
        node.box_w = max(MIN_BOX_W, int(_tw(title, 13) * 1.2) + 24)

        def label_w(pin: dict) -> int:
            op = pin.get("operand") or {}
            text = str(op.get("tag") or op.get("literal") or "")
            addr = str(op.get("address") or "")
            return max(_tw(text), _tw(addr, 10), 58 if addr else 0)

        node.gl = max([label_w(p) for p in node.pins_in.values()] + [0]) + 26
        node.gr = max([label_w(p) for p in node.pins_out.values()] + [0]) + (26 if node.pins_out else 0)
        node.gl = max(node.gl, 34)
        node.gr = max(node.gr, 30)
        node.w = node.gl + node.box_w + node.gr
        node.h = HEAD_H + EN_H + node.rows * PIN_H + 8
        node.port_in = HEAD_H + EN_H // 2
        node.port_out = HEAD_H + EN_H // 2
        return
    node.w, node.h, node.port_in, node.port_out = 150, 40, 20, 20


def _pin_y(node: _Node, index: int) -> int:
    return HEAD_H + EN_H + index * PIN_H + PIN_H // 2


# --------------------------------------------------------------- graph shape
def _connections(graph: G.RungGraph, nodes: dict):
    """Nets -> (sources, sinks, rail). Sources/sinks are (node id, pin|None)."""
    out = []
    for net in graph.nets:
        rail = any(t[0] == "RAIL" for t in net["sources"])
        srcs = [(t[0], t[2]) for t in net["sources"] if t[0] in nodes]
        snks = [(t[0], t[2]) for t in net["sinks"] if t[0] in nodes]
        # A node's own output terminal is not one of its sinks (joint cells).
        snks = [t for t in snks if t[0] not in {s[0] for s in srcs}] or snks
        srcs = [t for t in srcs if t[0] not in {s[0] for s in snks}] or srcs
        if (srcs or rail) and snks:
            out.append({"srcs": srcs, "rail": rail, "snks": snks})
    return out


def _layout(graph: G.RungGraph, target_width: int = 0):
    nodes: dict[str, _Node] = {}
    for nid, n in graph.nodes.items():
        if nid == "RAIL" or n.element is None:
            continue
        nodes[nid] = _Node(nid=nid, kind=n.kind, element=n.element)
        _measure(nodes[nid])
    conns = _connections(graph, nodes)
    preds: dict[str, set[str]] = {nid: set() for nid in nodes}
    for c in conns:
        for sid, _ in c["snks"]:
            for src, _ in c["srcs"]:
                if src != sid:
                    preds[sid].add(src)

    sinks_of: dict[str, set[str]] = {}
    for nid, ps in preds.items():
        for p in ps:
            sinks_of.setdefault(p, set()).add(nid)
    order = sorted(nodes, key=lambda n: (graph.nodes[n].col, graph.nodes[n].row))
    layer: dict[str, int] = {}
    for _ in range(len(nodes) + 2):
        changed = False
        for nid in order:
            want = 1 + max([layer.get(p, 0) for p in preds[nid]] + [0])
            if layer.get(nid) != want:
                layer[nid] = want
                changed = True
        if not changed:
            break
    for nid, n in nodes.items():
        n.layer = layer.get(nid, 1)
    # Coils sit together at the right edge of the network (as in TIA); the space
    # between the rail and the coils is for contacts and operations.
    coils = [nid for nid, n in nodes.items() if n.kind == "coil" and not sinks_of.get(nid)]
    if coils:
        rest = [n.layer for nid, n in nodes.items() if nid not in coils]
        right = max(rest + [0]) + 1
        for nid in coils:
            nodes[nid].layer = right

    occupied: dict[int, set[int]] = {}
    by_layer = sorted(nodes, key=lambda n: (nodes[n].layer, graph.nodes[n].row, graph.nodes[n].col))
    for nid in by_layer:
        n = nodes[nid]
        lanes_of = [nodes[p].lane for p in preds[nid] if nodes[p].layer < n.layer and nodes[p].nid in nodes and nodes[p].placed]
        first = min([nodes[p].layer for p in preds[nid]] + [n.layer - 1]) + 1
        lane = min(lanes_of) if lanes_of else 0
        while any(l in occupied.get(lane, ()) for l in range(first, n.layer + 1)):
            lane += 1
        occupied.setdefault(lane, set()).update(range(first, n.layer + 1))
        n.lane = lane
        n.placed = True
        # Its wire runs along this lane up to the bus before its farthest sink.
        reach = max([nodes[t].layer for t in sinks_of.get(nid, ())] + [n.layer])
        if reach > n.layer + 1:
            occupied[lane].update(range(n.layer + 1, reach))

    max_layer = max([n.layer for n in nodes.values()] + [1])
    layer_w = {l: 0 for l in range(1, max_layer + 1)}
    for n in nodes.values():
        layer_w[n.layer] = max(layer_w[n.layer], n.w)
    layer_x: dict[int, int] = {}
    x = RAIL_X + LEFT_PAD
    for l in range(1, max_layer + 1):
        layer_x[l] = x
        x += layer_w[l] + GAP
    width = x
    if coils and target_width:
        # Push the coil column to the right edge of the (block-wide) network.
        want = target_width - 40 - layer_w[right] - 24
        if want > layer_x[right]:
            layer_x[right] = want
            width = want + layer_w[right] + GAP

    lanes = sorted({n.lane for n in nodes.values()})
    above: dict[int, int] = {}
    below: dict[int, int] = {}
    for n in nodes.values():
        above[n.lane] = max(above.get(n.lane, 0), n.port_in)
        below[n.lane] = max(below.get(n.lane, 0), n.h - n.port_in)
    lane_port_y: dict[int, int] = {}
    y = TOP_PAD
    for lane in lanes:
        lane_port_y[lane] = y + above[lane]
        y += above[lane] + below[lane] + LANE_GAP
    height = y
    for n in nodes.values():
        n.x = layer_x[n.layer]
        n.y = lane_port_y[n.lane] - n.port_in
    return nodes, conns, width, height


# ------------------------------------------------------------------ drawing
def _line(pts, cls="w") -> str:
    d = " ".join(f"{x},{y}" for x, y in pts)
    return f'<polyline class="{cls}" points="{d}"/>'


def _in_port(n: _Node, pin: int | None = None):
    if n.kind == "function":
        if pin is not None and pin >= 0:
            return (n.x + n.gl, n.y + _pin_y(n, pin))
        return (n.x + n.gl, n.y + n.port_in)
    return (n.x, n.y + n.port_in)


def _out_port(n: _Node, pin: int | None):
    if n.kind == "function":
        right = n.x + n.gl + n.box_w
        if pin is not None and pin >= 0:
            return (right, n.y + _pin_y(n, pin))
        return (right, n.y + n.port_out)
    return (n.x + n.w, n.y + n.port_out)


def _symbol(n: _Node, values: dict) -> str:
    el = n.element
    tag = str(el.get("tag") or "")
    live = values.get(tag) if tag else None
    on = live is True or (isinstance(live, (int, float)) and not isinstance(live, bool) and live)
    cx = n.x + n.w // 2
    cy = n.y + n.port_in
    color = ON if (live is not None and on) else (OFF if live is not None and not on else TEXT)
    parts = [f'<text class="tag" x="{cx}" y="{n.y + 14}" text-anchor="middle">{_esc(tag or "?")}</text>']
    parts.append(f'<rect class="lv-bg" x="{cx - 15}" y="{cy - 16}" width="30" height="32" rx="3" fill="none"/>')
    if n.kind == "contact":
        k = str(el.get("kind") or "NO")
        parts.append(f'<line x1="{cx - 9}" y1="{cy - 12}" x2="{cx - 9}" y2="{cy + 12}" stroke="{color}" stroke-width="2"/>')
        parts.append(f'<line x1="{cx + 9}" y1="{cy - 12}" x2="{cx + 9}" y2="{cy + 12}" stroke="{color}" stroke-width="2"/>')
        if k == "NC":
            parts.append(f'<line x1="{cx - 12}" y1="{cy + 11}" x2="{cx + 12}" y2="{cy - 11}" stroke="{color}" stroke-width="1.6"/>')
        elif k in ("P", "N"):
            parts.append(f'<text x="{cx}" y="{cy + 4}" text-anchor="middle" font-size="11" fill="{color}">{"P" if k == "P" else "N"}</text>')
        parts.append(f'<line x1="{n.x}" y1="{cy}" x2="{cx - 9}" y2="{cy}" class="w"/>')
        parts.append(f'<line x1="{cx + 9}" y1="{cy}" x2="{n.x + n.w}" y2="{cy}" class="w"/>')
    else:
        k = str(el.get("kind") or "")
        mark = {"set": "S", "reset": "R", "pos": "P", "neg": "/"}.get(k, "")
        parts.append(f'<line x1="{n.x}" y1="{cy}" x2="{cx - 11}" y2="{cy}" class="w"/>')
        parts.append(f'<line x1="{cx + 11}" y1="{cy}" x2="{n.x + n.w}" y2="{cy}" class="w"/>')
        parts.append(f'<circle cx="{cx}" cy="{cy}" r="11" fill="#fff" stroke="{color}" stroke-width="2"/>')
        if mark:
            parts.append(f'<text x="{cx}" y="{cy + 4}" text-anchor="middle" font-size="11" fill="{color}">{mark}</text>')
    addr = str(el.get("address") or "")
    if addr:
        parts.append(f'<text class="addr" x="{cx}" y="{n.y + 56}" text-anchor="middle">{_esc(addr)}</text>')
    if live is not None:
        parts.append(f'<text class="live" x="{cx}" y="{n.y + 58 if not addr else n.y + 68}" text-anchor="middle" fill="{color}">{_esc(live)}</text>')
    if addr:
        neg = "1" if (n.kind == "contact" and str(el.get("kind") or "") == "NC") or (n.kind == "coil" and str(el.get("kind") or "") == "neg") else "0"
        cls = "lt-contact" if n.kind == "contact" else "lt-coil"
        return f'<g class="lt-el {cls}" data-operand="{_esc(addr)}" data-neg="{neg}">' + "".join(parts) + "</g>"
    return "".join(parts)


def _call(n: _Node) -> str:
    name = str(n.element.get("target") or n.element.get("name") or "CALL")
    cy = n.y + n.port_in
    return (
        f'<line x1="{n.x}" y1="{cy}" x2="{n.x + 8}" y2="{cy}" class="w"/>'
        f'<rect x="{n.x + 8}" y="{n.y}" width="{n.w - 16}" height="{n.h}" rx="3" class="box"/>'
        f'<text class="sub" x="{n.x + n.w // 2}" y="{n.y + 14}" text-anchor="middle">CALL</text>'
        f'<text class="name" x="{n.x + n.w // 2}" y="{n.y + 34}" text-anchor="middle">{_esc(name)}</text>'
        f'<line x1="{n.x + n.w - 8}" y1="{cy}" x2="{n.x + n.w}" y2="{cy}" class="w"/>'
    )


def _operand_text(op: dict) -> tuple[str, str]:
    return str(op.get("tag") or op.get("literal") or ""), str(op.get("address") or "")


def _operand_label(text: str, addr: str, x: int, py: int, anchor: str) -> str:
    """Name, address and (live) value of a pin operand, stacked beside its wire.

    An operand with an address becomes a live element: the page script fills the
    empty `lv-num` text with the value read from the PLC logger.
    """
    a = f' text-anchor="{anchor}"'
    if not addr:
        return f'<text class="op" x="{x}" y="{py + 4}"{a}>{_esc(text)}</text>'
    return (
        f'<g class="lt-el lt-pin lt-num" data-operand="{_esc(addr)}">'
        f'<text class="op" x="{x}" y="{py - 9}"{a}>{_esc(text)}</text>'
        f'<text class="addr" x="{x}" y="{py + 3}"{a}>{_esc(addr)}</text>'
        f'<text class="lv-num" x="{x}" y="{py + 15}"{a}></text></g>'
    )


def _function(n: _Node, feed_in: dict[int, bool], values: dict, eno_used: bool = True, out_x: int | None = None) -> str:
    el = n.element
    bx = n.x + n.gl
    parts = [
        f'<rect x="{bx}" y="{n.y}" width="{n.box_w}" height="{n.h}" rx="3" class="box"/>',
        f'<text class="title" x="{bx + n.box_w // 2}" y="{n.y + 17}" text-anchor="middle">'
        f'{_esc(str(el.get("instruction") or "FUNCTION").replace("_", " "))}</text>',
        f'<line x1="{bx}" y1="{n.y + HEAD_H}" x2="{bx + n.box_w}" y2="{n.y + HEAD_H}" class="hr"/>',
    ]
    from slicbot.pin_names import PIN_TABLE
    table = PIN_TABLE.get(str(el.get("instruction") or ""))
    for idx in range(n.rows):
        py = n.y + _pin_y(n, idx)
        name_in = (n.pins_in.get(idx) or {}).get("pin") or (table[0][idx] if table and idx < len(table[0]) else "")
        if name_in:
            parts.append(f'<text class="pin" x="{bx + 6}" y="{py + 4}">{_esc(name_in)}</text>')
        pin = n.pins_in.get(idx)
        if pin and (pin.get("operand") or {}):
            text, addr = _operand_text(pin["operand"])
            if text:
                ex = bx - 22
                parts.append(f'<line x1="{ex}" y1="{py}" x2="{bx}" y2="{py}" class="w"/>')
                parts.append(_operand_label(text, addr, ex - 4, py, "end"))
        elif feed_in.get(idx):
            pass  # wire drawn with the feed
        pout = n.pins_out.get(idx)
        if pout:
            parts.append(f'<text class="pin" x="{bx + n.box_w - 6}" y="{py + 4}" text-anchor="end">{_esc(pout.get("pin") or "Q")}</text>')
            text, addr = _operand_text(pout.get("operand") or {})
            if text:
                ex = max(bx + n.box_w + 22, out_x or 0)
                parts.append(f'<line x1="{bx + n.box_w}" y1="{py}" x2="{ex}" y2="{py}" class="w"/>')
                parts.append(_operand_label(text, addr, ex + 4, py, "start"))
    # Power row inside the box, as TIA shows it.
    hy = n.y + n.port_in
    parts.append(f'<text class="en" x="{bx + 6}" y="{hy + 4}">EN</text>')
    parts.append(f'<text class="eno" x="{bx + n.box_w - 6}" y="{hy + 4}" text-anchor="end">ENO</text>')
    if not eno_used:
        # ENO is not wired to anything: a short open line after it, as TIA draws it.
        parts.append(f'<line x1="{bx + n.box_w}" y1="{hy}" x2="{bx + n.box_w + 24}" y2="{hy}" class="w"/>')
    return "".join(parts)


def _unsupported(n: _Node) -> str:
    label = str(n.element.get("instruction") or "unsupported")
    return (
        f'<rect x="{n.x}" y="{n.y}" width="{n.w}" height="{n.h}" rx="3" fill="{WARN_FILL}" stroke="{OFF}" stroke-dasharray="4 3"/>'
        f'<text class="name" x="{n.x + n.w // 2}" y="{n.y + 24}" text-anchor="middle">{_esc(label[:24])}</text>'
    )


def rung_svg(network: dict, values: dict, target_width: int = 0) -> tuple[str, int, int, list[str]]:
    """(svg body, width, height, problems) for one logic rung.

    `target_width` is the block-wide network width: coils are right-aligned to it.
    """
    graph = G.build_rung_graph(network)
    nodes, conns, width, height = _layout(graph, target_width)
    if not nodes:
        raise ValueError("rung has no drawable elements")
    # Name the output pins that something is wired from.
    from slicbot.pin_names import PIN_TABLE
    for c in conns:
        for sid, pin in c["srcs"]:
            n = nodes[sid]
            if n.kind == "function" and pin is not None and pin >= 0 and pin not in n.pins_out:
                tb = PIN_TABLE.get(str(n.element.get("instruction") or ""))
                nm = tb[1][pin] if tb and pin < len(tb[1]) else ("OUT" if pin else "Q")
                n.pins_out[pin] = {"pin": nm, "index": pin, "dir": "out"}
    wires: list[str] = []
    rail_ys: list[int] = []
    feed_in: dict[str, dict[int, bool]] = {}
    for c in conns:
        ends_in = []
        for sid, pin in c["snks"]:
            nb = nodes[sid]
            ends_in.append(_in_port(nb, pin))
            if nb.kind == "function" and pin is not None and pin >= 0:
                feed_in.setdefault(sid, {})[pin] = True
        ends_out = [_out_port(nodes[sid], pin) for sid, pin in c["srcs"]]
        if c["rail"]:
            for (tx, ty) in ends_in if not ends_out else []:
                rail_ys.append(ty)
                wires.append(_line([(RAIL_X, ty), (tx, ty)]))
            if ends_out:
                # A net holding the rail and box outputs: rail feeds each sink.
                for (tx, ty) in ends_in:
                    rail_ys.append(ty)
                    wires.append(_line([(RAIL_X, ty), (tx, ty)]))
            continue
        bus_x = min(nodes[sid].x for sid, _ in c["snks"]) - 14
        if len(ends_out) == 1 and len(ends_in) == 1:
            (sx, sy), (tx, ty) = ends_out[0], ends_in[0]
            if sy == ty:
                wires.append(_line([(sx, sy), (tx, ty)]))
            else:
                xs = sx + 16 if tx - sx > 40 else (sx + tx) // 2
                wires.append(_line([(sx, sy), (xs, sy), (xs, ty), (tx, ty)]))
            continue
        ys = [y for _, y in ends_out] + [y for _, y in ends_in]
        bus_x = max(bus_x, max(x for x, _ in ends_out) + 14)
        # Boxes whose wire leaves from a pin on the right keep clear of their own gutter.
        for (sx, sy) in ends_out:
            wires.append(_line([(sx, sy), (bus_x, sy)]))
        for (tx, ty) in ends_in:
            wires.append(_line([(bus_x, ty), (tx, ty)]))
        wires.append(_line([(bus_x, min(ys)), (bus_x, max(ys))]))
    if rail_ys:
        wires.insert(0, f'<line x1="{RAIL_X}" y1="{min(rail_ys) - 12}" x2="{RAIL_X}" y2="{max(rail_ys) + 12}" class="rail"/>')
    shapes: list[str] = []
    # Boxes whose power-out (ENO) feeds something, and the column where output
    # operands end so they line up with the coils.
    eno_sources = {sid for c in conns for sid, pin in c["srcs"] if pin is None or pin < 0}
    coil_xs = [m.x for m in nodes.values() if m.kind == "coil"]
    out_x = max(coil_xs) if coil_xs else (target_width - 240 if target_width else None)
    if out_x:
        # Output operand labels hang right of the aligned column: keep them inside the SVG.
        label_r = 0
        for n in nodes.values():
            if n.kind == "function" and not any(m.kind == "coil" and m.lane == n.lane for m in nodes.values()):
                for pout in n.pins_out.values():
                    text, addr = _operand_text(pout.get("operand") or {})
                    label_r = max(label_r, _tw(text, 12), _tw(addr, 10), 58 if addr else 0)
        if label_r:
            width = max(width, out_x + 8 + label_r + 16)
    for n in nodes.values():
        if n.kind in ("contact", "coil"):
            shapes.append(_symbol(n, values))
        elif n.kind == "call":
            shapes.append(_call(n))
        elif n.kind == "function":
            lane_has_coil = any(m.kind == "coil" and m.lane == n.lane for m in nodes.values())
            shapes.append(_function(
                n, feed_in.get(n.nid, {}), values,
                eno_used=n.nid in eno_sources,
                out_x=None if (lane_has_coil or any(
                    m.kind == "function" and m.lane == n.lane and m.layer > n.layer for m in nodes.values())) else out_x,
            ))
        else:
            shapes.append(_unsupported(n))
    body = "".join(wires) + "".join(shapes)
    return body, int(width + 40), int(height + 6), list(graph.problems)


CSS = """
.rd-sheet{display:flex;flex-direction:column}
.rd-sheet .network{min-width:0}
.rd-scroll{overflow-x:auto;padding:2px 4px 6px 0}
.network svg{display:block;font-family:"Segoe UI",sans-serif}
.network svg .w{fill:none;stroke:#111;stroke-width:2}
.network svg .rail{stroke:#111;stroke-width:2}
.network svg .box{fill:#f7f7f7;stroke:#4d4d4d;stroke-width:1.2}
.network svg .hr{stroke:#c8c8c8;stroke-width:1}
.network svg .title{font-size:13px;font-weight:700;fill:#1a1a1a}
.network svg .pin{font-size:11px;fill:#333}
.network svg .en{font-size:11px;font-weight:700;fill:#128a3e}
.network svg .eno{font-size:11px;fill:#aaa}
.network svg .op,.network svg .tag{font-size:12px;fill:#1a1a1a;font-weight:600}
.network svg .name{font-size:13px;font-weight:700;fill:#1a1a1a}
.network svg .addr,.network svg .sub{font-size:10px;fill:#555}
.network svg .live{font-size:11px;font-weight:700}
.rd-fallback{font:11px "Segoe UI",sans-serif;color:#8a5a00;padding:2px 8px}
"""


def _title_of(text: str, limit: int = 72) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def render_block(heading: str, block: str, rungs: list[dict], fallback) -> tuple[str, int]:
    """Readable ladder for one block, in the same network cards as the TIA sheets.

    A comment rung directly above a logic rung becomes that network's title and
    comment line (Machine Edition puts comments above rungs, TIA inside them).
    `fallback(rung)` draws a rung the vendor way if the layout fails.
    """
    from slicbot.ladder import _LIVE_BAR, _LIVE_CSS, _LIVE_JS

    parts = [f"<style>{CSS}</style>", _LIVE_CSS, f"<h2>{_esc(heading)} {_esc(block)}</h2>", _LIVE_BAR]
    height = 48 + 34
    warning = next((str(r.get("warning") or "") for r in rungs if r.get("warning")), "")
    if any(r.get("approx") for r in rungs):
        parts.append('<div class="approx-note">Approximate layout: some rungs could not be read exactly</div>')
        height += 32
    if warning:
        parts.append(f'<div class="approx-note xref-warning">{_esc(warning)}</div>')
        height += 32
    parts.append('<div class="rd-sheet">')
    pending = ""  # comment waiting for the next logic rung
    pending_no = ""

    def flush_comment() -> None:
        nonlocal pending, pending_no, height
        if pending:
            parts.append(
                f'<section class="network" data-rung="{pending_no}" data-kind="comment">'
                f'<div class="nethead">Network {pending_no}: {_esc(_title_of(pending))}</div>'
                + (f'<div class="netnote">{_esc(pending)}</div>' if len(pending) > 72 else "")
                + "</section>"
            )
            height += 36
        pending = pending_no = ""

    # Block-wide width so every network's coils line up on the right edge.
    natural = [0]
    for rung in rungs:
        if (rung.get("kind") or "logic") == "logic":
            try:
                natural.append(rung_svg({
                    "elements": rung.get("elements") or [], "wires": rung.get("wires") or [],
                    "terminals": rung.get("terminals") or [], "kind": "logic",
                    "number": rung.get("net")}, {})[1])
            except Exception:
                pass
    target = min(max(max(natural), 1100), 1400)

    for rung in rungs:
        number = _esc(rung.get("net") or "")
        kind = rung.get("kind") or "logic"
        if kind == "empty":
            continue
        if kind == "comment":
            flush_comment()
            pending, pending_no = str(rung.get("text") or ""), number
            continue
        network = {
            "elements": rung.get("elements") or [],
            "wires": rung.get("wires") or [],
            "terminals": rung.get("terminals") or [],
            "kind": "logic",
            "number": rung.get("net"),
        }
        head = f"Network {number}" + (f": {_esc(_title_of(pending))}" if pending else "")
        note = f'<div class="netnote">{_esc(pending)}</div>' if pending else ""
        pending = pending_no = ""
        try:
            body, w, h, _problems = rung_svg(network, rung.get("values") or {}, target)
            parts.append(
                f'<section class="network" data-rung="{number}" data-kind="logic">'
                f'<div class="nethead">{head}</div>{note}'
                f'<div class="rd-scroll"><svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
                f'viewBox="0 0 {w} {h}">{body}</svg></div></section>'
            )
            height += h + 70
        except Exception as exc:  # never lose a rung: draw it the vendor way
            piece, extra = fallback(rung)
            parts.append(f'<div class="rd-fallback">Rung {number}: readable layout unavailable ({_esc(type(exc).__name__)}); vendor grid shown.</div>')
            parts.append(piece)
            height += extra + 20
    flush_comment()
    parts.append("</div>")
    parts.append(_LIVE_JS)
    return "".join(parts), height
