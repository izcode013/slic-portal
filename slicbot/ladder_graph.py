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


@dataclass
class RungGraph:
    number: int
    kind: str
    nodes: dict[str, Node] = field(default_factory=dict)
    edges: list[Edge] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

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
        for c in range(col, col + width):
            # Prefer the head cell; don't overwrite with a later element.
            cells.setdefault((row, c), element)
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

    def add_edge(a: str, b: str, kind: str = "wire") -> None:
        if a == b:
            return
        key = (tuple(sorted((a, b)))[0], tuple(sorted((a, b)))[1], kind)
        if key in linked:
            return
        linked.add(key)
        graph.edges.append(Edge(a=a, b=b, kind=kind))

    # Occupancy grid for BFS: every power footprint cell and every wire cell.
    occupied: dict[tuple[int, int], str] = {}
    for element in power:
        nid = id_of[id(element)]
        row = int(element.get("row") or 0)
        col = int(element.get("col") or 0)
        width = max(1, int(element.get("width") or 1))
        for c in range(col, col + width):
            occupied.setdefault((row, c), nid)
    for wire in wires:
        key = (int(wire["row"]), int(wire["col"]))
        occupied.setdefault(key, f"w{key[0]}_{key[1]}")

    # BFS through cells: from each power node, walk adjacent linked cells through
    # wires until another power node (or the rail) is reached.
    def reach_from(start_nid: str) -> None:
        start = graph.nodes[start_nid]
        seeds = [
            (start.row, c)
            for c in range(start.col, start.col + start.width)
        ]
        seen_cells = set(seeds)
        queue = list(seeds)
        while queue:
            row, col = queue.pop(0)
            here = _cell_record(row, col, footprint, wire_map)
            for bit, drow, dcol, opposite in _DIRS:
                nr, nc = row + drow, col + dcol
                if nc < 1:
                    if bit == LINK_LEFT or (_mask(here) & LINK_LEFT):
                        add_edge("RAIL", start_nid)
                    continue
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
                if target_nid and not target_nid.startswith("w") and target_nid != start_nid:
                    edge_kind = "branch" if drow != 0 else "wire"
                    add_edge(start_nid, target_nid, edge_kind)
                    continue
                queue.append((nr, nc))

    for element in power:
        reach_from(id_of[id(element)])

    # Column-1 power with a left claim, or wires that feed it, also join the rail.
    for element in power:
        if int(element.get("col") or 0) == 1 and (_mask(element) & LINK_LEFT or True):
            # First logic column is beside the rail.
            add_edge("RAIL", id_of[id(element)])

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
