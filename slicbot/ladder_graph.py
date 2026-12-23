"""Connection graph (netlist) for one ladder rung.

Turns IR elements + Proficy connection bits into nodes and edges so the
readable template can lay out series/parallel structure, and so gate 7 can
catch dangling wires and unreachable elements.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from slicbot.pin_names import format_pin_operands

LINK_LEFT = 0x01
LINK_RIGHT = 0x04
LINK_UP = 0x02
LINK_DOWN = 0x08

POWER_TYPES = {"contact", "coil", "function", "call", "unsupported"}

# (bit on this cell, drow, dcol, opposite bit on neighbour)
_DIRS = (
    (LINK_LEFT, 0, -1, LINK_RIGHT),
    (LINK_RIGHT, 0, 1, LINK_LEFT),
    (LINK_UP, -1, 0, LINK_DOWN),
    (LINK_DOWN, 1, 0, LINK_UP),
)


@dataclass
class Node:
    id: str
    kind: str  # rail | contact | coil | function | call | unsupported | junction
    label: str = ""
    element: dict | None = None
    row: int = 0
    col: int = 0
    width: int = 1


@dataclass
class Edge:
    a: str
    b: str
    kind: str = "wire"  # wire | branch
    # Which cell of a function box each end touches: -1 = head (power in), k >= 0 = pin row k.
    # None when the end is not a function box.
    a_pin: int | None = None
    b_pin: int | None = None


@dataclass
class RungGraph:
    number: int
    kind: str
    nodes: dict[str, Node] = field(default_factory=dict)
    edges: list[Edge] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    # Electrical nets: every terminal wired together. A terminal is
    # (node id, side 'L'|'R', pin) with pin -1 = box head, k = pin row, None = not a box.
    # sources = outputs ('R') and the rail, sinks = inputs ('L').
    nets: list[dict] = field(default_factory=list)

    def neighbors(self, node_id: str) -> list[str]:
        out = []
        for edge in self.edges:
            if edge.a == node_id:
                out.append(edge.b)
            elif edge.b == node_id:
                out.append(edge.a)
        return out


def _mask(element: dict | None) -> int:
    if not element:
        return 0
    raw = element.get("connect")
    return int(raw) if raw is not None else 0


def _power_elements(network: dict) -> list[dict]:
    return [
        e for e in (network.get("elements") or [])
        if isinstance(e, dict) and e.get("type") in POWER_TYPES
    ]


def _wire_cells(network: dict) -> list[dict]:
    return [
        e for e in (network.get("elements") or [])
        if isinstance(e, dict) and e.get("type") == "wire"
    ]


def _footprint(elements: list[dict]) -> dict[tuple[int, int], dict]:
    """Map every occupied power cell to its owning element (function spans width)."""
    cells: dict[tuple[int, int], dict] = {}
    for element in elements:
        row = int(element.get("row") or 0)
        col = int(element.get("col") or 0)
        width = max(1, int(element.get("width") or 1))
        box_cells = element.get("cells")
        if box_cells:
            # A function box: each real cell keeps its own connection bits.
            for cell in box_cells:
                cells.setdefault((int(cell["row"]), int(cell["col"])), {**cell, "_owner": element})
            continue
        height = max(1, int(element.get("height") or 1))
        for r in range(row, row + height):
            for c in range(col, col + width):
                cells.setdefault((r, c), element)
    return cells


def _element_id(element: dict, index: int) -> str:
    obj = element.get("object")
    if obj is not None:
        return f"e{obj}"
    return f"e{index}_{element.get('type')}_{element.get('row')}_{element.get('col')}"


def _element_label(element: dict) -> str:
    kind = element.get("type")
    if kind == "contact":
        prefix = {"NC": "NC", "P": "P", "N": "N"}.get(str(element.get("kind") or ""), "NO")
        return f"{prefix} {element.get('tag') or '?'}"
    if kind == "coil":
        mark = {"set": "S", "reset": "R"}.get(str(element.get("kind") or ""), "")
        name = element.get("tag") or "?"
        return f"({mark}) {name}" if mark else f"( ) {name}"
    if kind == "call":
        return f"CALL {element.get('target') or '?'}"
    if kind == "function":
        instr = str(element.get("instruction") or "FUNCTION")
        args = format_pin_operands(instr, element.get("pins") or [])
        return f"{instr}({args})" if args else instr
    return str(element.get("instruction") or kind or "element")


def _cell_record(
    row: int,
    col: int,
    footprint: dict[tuple[int, int], dict],
    wire_map: dict[tuple[int, int], dict],
) -> dict | None:
    if (row, col) in footprint:
        return footprint[(row, col)]
    if (row, col) in wire_map:
        return wire_map[(row, col)]
    return None


def _linked(a: dict | None, b: dict | None, bit: int, opposite: int) -> bool:
    """True when either side's connection bit claims this adjacency."""
    return bool((_mask(a) & bit) or (_mask(b) & opposite))


def build_rung_graph(network: dict, *, number: int | None = None) -> RungGraph:
    """Build the netlist for one IR network (logic or comment)."""
    num = int(number if number is not None else network.get("number") or network.get("index") or 0)
    kind = str(network.get("kind") or "logic")
    graph = RungGraph(number=num, kind=kind)
    if kind == "comment":
        graph.nodes["comment"] = Node(
            id="comment",
            kind="comment",
            label=str(network.get("text") or network.get("title") or ""),
        )
        return graph

    power = _power_elements(network)
    wires = _wire_cells(network)
    footprint = _footprint(power)
    wire_map = {(int(w["row"]), int(w["col"])): w for w in wires}

    graph.nodes["RAIL"] = Node(id="RAIL", kind="rail", label="RAIL", col=0)
    id_of: dict[int, str] = {}
    for index, element in enumerate(power):
        nid = _element_id(element, index)
        id_of[id(element)] = nid
        graph.nodes[nid] = Node(
            id=nid,
            kind=str(element.get("type") or "unsupported"),
            label=_element_label(element),
            element=element,
            row=int(element.get("row") or 0),
            col=int(element.get("col") or 0),
            width=max(1, int(element.get("width") or 1)),
        )

    linked: set[tuple[str, str, str]] = set()

    def add_edge(a: str, b: str, kind: str = "wire", a_pin: int | None = None, b_pin: int | None = None) -> None:
        if a == b:
            return
        key = (frozenset({(a, a_pin), (b, b_pin)}), kind)
        if key in linked:
            return
        linked.add(key)
        graph.edges.append(Edge(a=a, b=b, kind=kind, a_pin=a_pin, b_pin=b_pin))

    def pin_of(nid: str, cell: tuple[int, int]) -> int | None:
        node = graph.nodes.get(nid)
        element = node.element if node else None
        if not element or element.get("type") != "function":
            return None
        for rec in element.get("cells") or []:
            if (int(rec["row"]), int(rec["col"])) == cell:
                return -1 if rec.get("role") == "head" else int(rec.get("pin") or 1) - 1
        return -1

    # Occupancy grid for BFS: every power footprint cell and every wire cell.
    occupied: dict[tuple[int, int], str] = {}
    cells_of: dict[str, list[tuple[int, int]]] = {}
    for pos, rec in footprint.items():
        owner = rec.get("_owner", rec)
        nid = id_of.get(id(owner))
        if nid:
            occupied.setdefault(pos, nid)
            cells_of.setdefault(nid, []).append(pos)
    terminals = {(int(t["row"]), int(t["col"])): t for t in (network.get("terminals") or [])}
    for wire in wires:
        key = (int(wire["row"]), int(wire["col"]))
        occupied.setdefault(key, f"w{key[0]}_{key[1]}")

    # Terminal union-find (nets).
    term_parent: dict[tuple, tuple] = {}

    def t_find(t: tuple) -> tuple:
        term_parent.setdefault(t, t)
        while term_parent[t] != t:
            term_parent[t] = term_parent[term_parent[t]]
            t = term_parent[t]
        return t

    def t_link(a: tuple, b: tuple) -> None:
        ra, rb = t_find(a), t_find(b)
        if ra != rb:
            term_parent[rb] = ra

    def term_for(nid: str, cell: tuple[int, int], face: int) -> tuple | None:
        node = graph.nodes.get(nid)
        element = node.element if node else None
        if element is None:
            return None
        if element.get("type") == "function":
            rec = next((r for r in (element.get("cells") or []) if (int(r["row"]), int(r["col"])) == cell), None)
            pin = -1 if rec is None or rec.get("role") == "head" else int(rec.get("pin") or 1) - 1
            if face == LINK_LEFT:
                return (nid, "L", pin)
            if face == LINK_RIGHT:
                return (nid, "R", pin)
            return (nid, "L", pin) if pin == -1 else None
        mask = _mask(element)
        if face == LINK_LEFT:
            return (nid, "L", None)
        if face == LINK_RIGHT:
            return (nid, "R", None)
        col = int(element.get("col") or 0)
        if mask & LINK_RIGHT and not mask & LINK_LEFT and col > 1:
            return (nid, "L", None)
        return (nid, "R", None)

    RAIL_T = ("RAIL", "R", None)

    # BFS through cells: from each power node, walk adjacent linked cells through
    # wires until another power node (or the rail) is reached.
    def reach_from(start_nid: str) -> None:
        start = graph.nodes[start_nid]
        seeds = cells_of.get(start_nid) or [(start.row, start.col)]
        seen_cells = set(seeds)
        queue = [(r, c, (r, c), 0) for r, c in seeds]
        while queue:
            row, col, origin, first = queue.pop(0)
            here = _cell_record(row, col, footprint, wire_map)
            for bit, drow, dcol, opposite in _DIRS:
                nr, nc = row + drow, col + dcol
                if nc < 1:
                    if bit == LINK_LEFT or (_mask(here) & LINK_LEFT):
                        add_edge("RAIL", start_nid)
                        hm = _mask(here)
                        if hm & LINK_LEFT or not hm & (LINK_UP | LINK_DOWN):
                            t = term_for(start_nid, origin, first or LINK_LEFT)
                            if t:
                                t_link(t, RAIL_T)
                    continue
                if (nr, nc) in terminals and (nr, nc) not in occupied:
                    continue  # wire ends at a variable or constant: not dangling
                neighbour = _cell_record(nr, nc, footprint, wire_map)
                if neighbour is None:
                    # Claimed link into empty space = dangling.
                    if _mask(here) & bit:
                        owner = occupied.get((row, col), "")
                        if owner.startswith("w") or owner == start_nid:
                            graph.problems.append(
                                f"dangling wire end at ({row},{col}) → ({nr},{nc})"
                            )
                    continue
                if not _linked(here, neighbour, bit, opposite):
                    continue
                if (nr, nc) in seen_cells:
                    continue
                seen_cells.add((nr, nc))
                target_nid = occupied.get((nr, nc))
                if target_nid == start_nid:
                    continue
                step_bit = first or bit
                if target_nid and not target_nid.startswith("w"):
                    edge_kind = "branch" if drow != 0 else "wire"
                    add_edge(start_nid, target_nid, edge_kind, pin_of(start_nid, origin), pin_of(target_nid, (nr, nc)))
                    ta = term_for(start_nid, origin, step_bit)
                    tb = term_for(target_nid, (nr, nc), opposite)
                    if ta and tb:
                        t_link(ta, tb)
                    continue
                queue.append((nr, nc, origin, step_bit))

    for element in power:
        reach_from(id_of[id(element)])

    # An unconditional CALL (no connection bits) is fed straight from the rail.
    for element in power:
        if element.get("type") == "call" and not _mask(element):
            add_edge("RAIL", id_of[id(element)])
            t_link((id_of[id(element)], "L", None), RAIL_T)

    # Column-1 power with a left claim, or wires that feed it, also join the rail.
    for element in power:
        if int(element.get("col") or 0) == 1 and (_mask(element) & LINK_LEFT or True):
            # First logic column is beside the rail.
            add_edge("RAIL", id_of[id(element)])
            t_link((id_of[id(element)], "L", -1 if element.get("type") == "function" else None), RAIL_T)

    # A chain that starts further right than column 1 (calls laid out after a
    # run of unconditional CALLs) has no left link and no left neighbour:
    # it still starts at the rail.
    for element in power:
        col = int(element.get("col") or 0)
        if col > 1 and not (_mask(element) & LINK_LEFT):
            left = _cell_record(int(element.get("row") or 0), col - 1, footprint, wire_map)
            if left is None and _mask(element) & LINK_RIGHT:
                add_edge("RAIL", id_of[id(element)])
                t_link((id_of[id(element)], "L", -1 if element.get("type") == "function" else None), RAIL_T)

    # The same holds for a run of plain wires that starts right of column 1 with
    # a right link only: it is fed from the rail and leads to the first element.
    for (wrow, wcol), wire in sorted(wire_map.items()):
        if wcol <= 1 or _mask(wire) & LINK_LEFT or not _mask(wire) & LINK_RIGHT:
            continue
        if _cell_record(wrow, wcol - 1, footprint, wire_map) is not None:
            continue
        col = wcol + 1
        while True:
            rec = _cell_record(wrow, col, footprint, wire_map)
            owner = occupied.get((wrow, col), "")
            if rec is None:
                break
            if owner and not owner.startswith("w"):
                add_edge("RAIL", owner)
                tt = term_for(owner, (wrow, col), LINK_LEFT)
                if tt:
                    t_link(tt, RAIL_T)
                break
            if not _mask(rec) & LINK_RIGHT:
                break
            col += 1

    groups: dict[tuple, list[tuple]] = {}
    for t in list(term_parent):
        groups.setdefault(t_find(t), []).append(t)
    for members in groups.values():
        srcs = sorted({t for t in members if t[1] == "R"}, key=str)
        snks = sorted({t for t in members if t[1] == "L"}, key=str)
        graph.nets.append({"sources": srcs, "sinks": snks})

    # Reachability from the rail.
    seen = {"RAIL"}
    stack = ["RAIL"]
    while stack:
        cur = stack.pop()
        for nxt in graph.neighbors(cur):
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    for nid, node in graph.nodes.items():
        if node.kind in POWER_TYPES and nid not in seen:
            graph.problems.append(f"unreachable from rail: {node.label}")

    for nid, node in graph.nodes.items():
        if node.kind not in {"contact", "coil", "call", "function"}:
            continue
        if nid in seen and not graph.neighbors(nid):
            graph.problems.append(f"unconnected power-flow: {node.label}")

    for nid, node in graph.nodes.items():
        if node.kind != "function" or not node.element:
            continue
        for pin in node.element.get("pins") or []:
            if not isinstance(pin, dict):
                continue
            op = pin.get("operand") or {}
            if op.get("tag") in (None, "") and op.get("literal") in (None, ""):
                graph.problems.append(
                    f"function pin without operand: {node.label} {pin.get('pin')}"
                )

    seen_p: set[str] = set()
    unique = []
    for problem in graph.problems:
        if problem not in seen_p:
            seen_p.add(problem)
            unique.append(problem)
    graph.problems = unique
    return graph


def format_netlist(graph: RungGraph) -> str:
    """Human-readable netlist for one rung."""
    if graph.kind == "comment":
        label = graph.nodes.get("comment")
        return f"rung {graph.number} COMMENT: {(label.label if label else '')!r}"

    visited_edges: set[tuple[str, str]] = set()

    def edge_key(a: str, b: str) -> tuple[str, str]:
        return (a, b) if a <= b else (b, a)

    def walk(node_id: str, path: list[str]) -> list[list[str]]:
        choices = []
        for edge in graph.edges:
            other = edge.b if edge.a == node_id else edge.a if edge.b == node_id else None
            if other is None or other in path:
                continue
            key = edge_key(edge.a, edge.b)
            if key in visited_edges:
                continue
            choices.append((other, edge.kind, key))
        if not choices:
            return [path]
        choices.sort(
            key=lambda item: (
                0 if item[1] == "wire" else 1,
                graph.nodes[item[0]].row,
                graph.nodes[item[0]].col,
            )
        )
        if len(choices) == 1:
            other, _kind, key = choices[0]
            visited_edges.add(key)
            return walk(other, path + [other])
        out: list[list[str]] = []
        for index, (other, _kind, key) in enumerate(choices):
            visited_edges.add(key)
            sub = walk(other, path + [other])
            if index == 0:
                out = sub
            else:
                out.extend(sub)
        return out

    routes = walk("RAIL", ["RAIL"])

    def label_of(nid: str) -> str:
        return graph.nodes[nid].label if nid in graph.nodes else nid

    lines = []
    for index, route in enumerate(routes):
        text = " → ".join(label_of(n) for n in route)
        if index == 0:
            lines.append(text)
            continue
        main = routes[0]
        shared = 0
        while shared < len(main) and shared < len(route) and main[shared] == route[shared]:
            shared += 1
        split = label_of(route[shared - 1]) if shared else "RAIL"
        suffix = " → ".join(label_of(n) for n in route[shared:])
        lines.append(f"  branch at {split}: → {suffix}" if suffix else f"  branch at {split}")
    if graph.problems:
        lines.append("  PROBLEMS:")
        for problem in graph.problems:
            lines.append(f"    - {problem}")
    return "\n".join(lines)


def check_connectivity(block: dict) -> tuple[bool, str]:
    """Gate 7: every logic rung's graph must have no connectivity problems."""
    if not block.get("grid"):
        return True, "No Proficy grid; connectivity gate skipped."
    problems = []
    for network in block.get("networks") or []:
        if not isinstance(network, dict) or (network.get("kind") or "logic") == "comment":
            continue
        graph = build_rung_graph(network)
        for problem in graph.problems:
            problems.append(f"rung {graph.number}: {problem}")
    if problems:
        return False, "; ".join(problems[:8])
    return True, "All logic rungs are connected from the left rail."


def graphs_for_block(block: dict) -> list[RungGraph]:
    return [build_rung_graph(n) for n in (block.get("networks") or []) if isinstance(n, dict)]
