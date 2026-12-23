"""Validation gates from docs/LADDER_IMPORT_SPEC.md section 4.

Run on every uploaded program. Results stay with the program version.
"""
from __future__ import annotations

import re
from typing import Any

GATE_NAMES = {
    1: "Byte accounting",
    2: "Grid accounting",
    3: "Rung starts",
    4: "Operand links",
    5: "Cross-check",
    6: "No silent loss",
    7: "Connectivity",
}

_INT = re.compile(r"^-?\d+(?:\.\d+)?$")

STALE_XREF = "cross-reference out of date: validate the project in Machine Edition"


def _gate(number: int, passed: bool, detail: str) -> dict[str, Any]:
    return {"id": number, "name": GATE_NAMES[number], "pass": bool(passed), "detail": detail}


def _elements(block: dict) -> list[dict]:
    found = []
    for network in block.get("networks") or []:
        if isinstance(network, dict):
            found.extend(e for e in (network.get("elements") or []) if isinstance(e, dict))
    return found


def _strip_idx(name: str) -> str:
    """Machine Edition prints array element 0 as ``R0596[0]``; the cross-reference and
    timer/counter instances may carry it or not. Compare without trailing ``[0]``."""
    text = str(name)
    while text.endswith("[0]"):
        text = text[:-3]
    return text


def _operand_tids(network: dict) -> dict[str, str]:
    """Tag name -> tag id for every operand drawn on the rung (when known)."""
    out: dict[str, str] = {}
    for element in network.get("elements") or []:
        if not isinstance(element, dict):
            continue
        holders = [element.get("operand") or {}, element.get("instance") or {}]
        holders += [pin.get("operand") or {} for pin in element.get("pins") or []]
        for holder in holders:
            if holder.get("tag") and holder.get("tid") is not None:
                out[_strip_idx(holder["tag"])] = str(holder["tid"])
    return out


def _imported_sets(network: dict) -> tuple[set[str], set[str]]:
    opcodes: set[str] = set()
    operands: set[str] = set()
    for element in network.get("elements") or []:
        if not isinstance(element, dict):
            continue
        kind = element.get("type")
        if kind in {"contact", "coil", "function", "call"}:
            opcodes.add(str(element.get("instruction") or ""))
        if kind == "call":
            target = element.get("target")
            if target:
                operands.add(str(target))
        if kind in {"contact", "coil"} and element.get("tag"):
            operands.add(str(element["tag"]))
        instance = element.get("instance") or {}
        if instance.get("tag"):
            operands.add(str(instance["tag"]))
        for pin in element.get("pins") or []:
            operand = pin.get("operand") or {}
            if operand.get("preset"):
                continue  # timer/counter presets are not cross-referenced
            name = operand.get("tag") or operand.get("literal")
            if name not in (None, ""):
                operands.add(str(name))
        operand = element.get("operand") or {}
        name = operand.get("tag") or operand.get("literal")
        if name not in (None, ""):
            operands.add(str(name))
    opcodes.discard("")
    return opcodes, {_strip_idx(o) for o in operands}


def _xref_sets(items: list) -> tuple[set[str], set[str], set[str]]:
    opcodes: set[str] = set()
    names: set[str] = set()
    literals: set[str] = set()
    for item in items or []:
        if not isinstance(item, dict):
            continue
        if item.get("op"):
            opcodes.add(str(item["op"]))
        for arg in item.get("args") or []:
            text = str(arg)
            if _INT.match(text):
                literals.add(text)
            elif text:
                names.add(_strip_idx(text))
    return opcodes, names, literals


def _known_drawing_instruction(network: dict, opcode: str) -> bool:
    """True when every drawing box with this opcode has a known instruction ID."""
    found = [
        element
        for element in (network.get("elements") or [])
        if isinstance(element, dict)
        and element.get("type") == "function"
        and str(element.get("instruction") or "") == opcode
    ]
    if not found:
        return False
    return all(
        element.get("instruction_known") and element.get("instruction_id") is not None
        for element in found
    )


def _check_xref(block: dict) -> tuple[bool, str, str]:
    block["warning"] = ""
    xref = block.get("xref")
    if not xref:
        return True, "No cross-reference for this block.", ""
    mismatches = []
    stale_only = True
    stale_seen = False
    by_number = {}
    for network in block.get("networks") or []:
        if isinstance(network, dict):
            by_number[int(network.get("number") or network.get("index") or 0)] = network
    for key, items in xref.items():
        number = int(key)
        network = by_number.get(number)
        if network is None:
            mismatches.append(f"rung {number} missing")
            stale_only = False
            continue
        opcodes, operands = _imported_sets(network)
        tids = _operand_tids(network)
        x_ops, x_names, x_lits = _xref_sets(items)
        extra_ops = opcodes - x_ops
        absent_ops = x_ops - opcodes
        if absent_ops:
            mismatches.append(
                f"rung {number} opcodes {sorted(opcodes)} != {sorted(x_ops)}"
            )
            stale_only = False
        elif extra_ops:
            if all(_known_drawing_instruction(network, opcode) for opcode in extra_ops):
                stale_seen = True
                mismatches.append(
                    f"rung {number} drawing instructions missing from cross-reference {sorted(extra_ops)}"
                )
            else:
                mismatches.append(
                    f"rung {number} opcodes {sorted(opcodes)} != {sorted(x_ops)}"
                )
                stale_only = False
        bases = {name.split("[", 1)[0] for name in operands}
        if not x_names <= operands and not x_names <= bases:
            missing = sorted(name for name in x_names if name not in operands and name not in bases)
            mismatches.append(f"rung {number} missing operands {missing[:6]}")
            stale_only = False
        imported_names = {name for name in operands if not _INT.match(name)}
        extra = sorted(
            name for name in imported_names
            if name not in x_names and name.split("[", 1)[0] not in x_names
            # An unnamed tag shows as "#id"; the cross-reference lists the bare id.
            and not (name.startswith("#") and name[1:] in x_lits)
            # A tag the cross-reference lists only by its bare id is the same tag.
            and tids.get(name) not in x_lits
        )
        if extra:
            mismatches.append(f"rung {number} operands not in cross-reference {extra[:6]}")
            stale_only = False
        imported_lits = {name for name in operands if _INT.match(name)}
        if imported_lits and not imported_lits <= x_lits:
            missing_lits = sorted(imported_lits - x_lits)
            mismatches.append(f"rung {number} literals not in cross-reference {missing_lits[:6]}")
            stale_only = False
    if mismatches and stale_only and stale_seen:
        return True, STALE_XREF + "; " + "; ".join(mismatches[:8]), STALE_XREF
    if mismatches:
        return False, "; ".join(mismatches[:8]), ""
    return True, f"{len(xref)} cross-reference rungs match.", ""


def _rung_starts(block: dict) -> tuple[bool, str]:
    parse = block.get("parse") or {}
    if parse and parse.get("column0"):
        return False, f"column 0 holds {parse.get('column0')} elements"
    problems = []
    for network in block.get("networks") or []:
        if not isinstance(network, dict) or network.get("kind") != "logic":
            continue
        elements = [e for e in (network.get("elements") or []) if isinstance(e, dict) and e.get("col") is not None]
        if not elements:
            continue
        cols = [int(e.get("col") or 0) for e in elements]
        if any(col == 0 for col in cols):
            problems.append(f"rung {network.get('number')} uses column 0")
            continue
        left = min(cols)
        # Column 0 is the rail. The drawing starts logic at column 1.
        # A stored first contact at column 2, or a CALL kept at its own column,
        # still starts beside the rail when column 1 of that rung is empty.
        if left != 1 and 1 in cols:
            problems.append(f"rung {network.get('number')} starts at column {left}")
        if left < 1:
            problems.append(f"rung {network.get('number')} starts at column {left}")
    if problems:
        return False, "; ".join(problems[:8])
    return True, "Logic rungs start beside the left rail."


def _operand_links(block: dict) -> tuple[bool, str]:
    parse = block.get("parse") or {}
    links = parse.get("links") if parse else None
    if links is not None and not links.get("ok"):
        return False, f"{links.get('linked')} of {links.get('inputs')} inputs link to a block"
    owners: dict[tuple, int] = {}
    for element in _elements(block):
        if element.get("type") != "function":
            continue
        pins = element.get("pins") or []
        instr = str(element.get("instruction") or "")
        if instr.startswith("MOVE"):
            dirs = {pin.get("dir") for pin in pins}
            if "in" not in dirs or "out" not in dirs:
                return False, f"{instr} at column {element.get('col')} is missing a pin operand"
        for pin in pins:
            operand = pin.get("operand") or {}
            key = (
                operand.get("tag") or operand.get("literal") or "",
                operand.get("row"),
                operand.get("col"),
                pin.get("segment"),
            )
            owners[key] = owners.get(key, 0) + 1
            if owners[key] > 1:
                return False, f"operand {key[0]} is linked to more than one pin"
            if not (operand.get("tag") or operand.get("literal") not in (None, "")):
                return False, f"pin {pin.get('pin')} has no operand"
    for element in _elements(block):
        if element.get("type") == "operand":
            return False, "an operand is not linked to a block pin"
    if links is None and not any(e.get("type") == "function" for e in _elements(block)):
        return True, "No function operands in this block."
    return True, "Function operands are linked to one pin."


def check_block(block: dict) -> list[dict[str, Any]]:
    """Run the six section 4 gates on one block."""
    parse = block.get("parse")
    has_grid = bool(block.get("grid")) and parse is not None

    if has_grid:
        byte_ok = (
            parse.get("complete")
            and parse.get("consumed") == parse.get("bytes")
            and not parse.get("error")
        )
        byte_detail = (
            f"consumed {parse.get('consumed')} of {parse.get('bytes')} bytes"
            + (f"; {parse.get('error')}" if parse.get("error") else "")
        )
        count = parse.get("count") or 0
        rows = parse.get("rows") or 0
        cols = parse.get("cols") or 0
        grid_ok = parse.get("walked") == count and count == rows * cols
        grid_detail = f"walked {parse.get('walked')} of {count} slots ({rows} x {cols})"
        records = parse.get("records") or 0
        decoded = parse.get("decoded") or 0
        unsupported = parse.get("unsupported") or 0
        loss_ok = decoded + unsupported == records and bool(parse.get("complete"))
        loss_detail = f"decoded {decoded} + unsupported {unsupported} of {records} records"
    else:
        byte_ok, byte_detail = True, "No drawing stream byte count for this block."
        networks = [n for n in (block.get("networks") or []) if isinstance(n, dict)]
        grid_ok, grid_detail = True, f"{len(networks)} networks stored."
        elements = _elements(block)
        unsupported = sum(1 for e in elements if e.get("type") == "unsupported")
        loss_ok = True
        loss_detail = f"{len(elements)} elements, {unsupported} unsupported."
        if block.get("layout_source") == "approximate" and not networks:
            loss_ok = False
            loss_detail = "Block has no networks."
        parse = block.get("parse") or {}
        if parse.get("complete") is False:  # the importer itself says it could not read all of this block
            loss_ok = False
            loss_detail = str(parse.get("error") or "Only part of this block could be read.")

    start_ok, start_detail = _rung_starts(block) if has_grid else (True, "No grid columns for this block.")
    link_ok, link_detail = _operand_links(block)
    xref_ok, xref_detail, xref_warning = _check_xref(block)
    from slicbot.ladder_graph import check_connectivity

    conn_ok, conn_detail = check_connectivity(block) if has_grid else (True, "No Proficy grid; connectivity skipped.")
    others_pass = byte_ok and grid_ok and start_ok and link_ok and loss_ok and conn_ok
    if xref_warning and not others_pass:
        xref_ok = False
        xref_warning = ""
        xref_detail = xref_detail.replace(STALE_XREF + "; ", "")
    block["warning"] = xref_warning if xref_ok and others_pass else ""
    gate5 = _gate(5, xref_ok, xref_detail)
    if block["warning"]:
        gate5["warning"] = block["warning"]
    return [
        _gate(1, byte_ok, byte_detail),
        _gate(2, grid_ok, grid_detail),
        _gate(3, start_ok, start_detail),
        _gate(4, link_ok, link_detail),
        gate5,
        _gate(6, loss_ok, loss_detail),
        _gate(7, conn_ok, conn_detail),
    ]


def apply_gates(ir: dict, previous: dict | None = None) -> dict:
    """Run gates on every block, set layout_source, and return the upload summary."""
    unsupported: dict[str, int] = {}
    failed = []
    warnings = []
    exact = 0
    approximate = 0
    decoded = 0
    results = []
    for block in ir.get("blocks") or []:
        if not isinstance(block, dict):
            continue
        decoded_mc7 = block.get("layout_source") == "decoded_mc7"
        gates = check_block(block)
        block["gates"] = gates
        if all(g["pass"] for g in gates):
            # Logic decoded from compiled machine code is complete, but it has no network numbers or comments
            # of its own, so it never claims the "exact" label (the bot may not quote network numbers from it).
            block["layout_source"] = "decoded_mc7" if decoded_mc7 else "exact"
            if decoded_mc7:
                decoded += 1
            else:
                exact += 1
            if block.get("warning"):
                warnings.append({
                    "block": block.get("name") or block.get("key") or "",
                    "warning": block["warning"],
                })
        else:
            block["layout_source"] = "approximate"
            block["warning"] = ""
            approximate += 1
            failed.append({
                "block": block.get("name") or block.get("key") or "",
                "checks": [f"{g['name']}: {g['detail']}" for g in gates if not g["pass"]],
            })
        for element in _elements(block):
            if element.get("type") == "unsupported":
                label = str(element.get("instruction") or "unsupported")
                unsupported[label] = unsupported.get(label, 0) + 1
        results.append({
            "block": block.get("name") or block.get("key") or "",
            "layout_source": block.get("layout_source"),
            "warning": block.get("warning") or "",
            "gates": gates,
        })

    changed_blocks, changed_rungs, changed_tags = _changes(ir, previous)
    summary = {
        "blocks": exact + approximate + decoded,
        "exact": exact,
        "decoded_mc7": decoded,
        "approximate": approximate,
        "unsupported": unsupported,
        "changed_blocks": changed_blocks,
        "changed_rungs": changed_rungs,
        "changed_tags": changed_tags,
        "failed": failed,
        "warnings": warnings,
    }
    ir["import_summary"] = summary
    ir["gate_results"] = results
    ir["layout_source"] = "approximate" if approximate else "exact"
    return summary


def _signature(block: dict) -> str:
    parts = []
    for network in block.get("networks") or []:
        if not isinstance(network, dict):
            continue
        parts.append(
            (
                network.get("number"),
                network.get("kind"),
                network.get("text") or network.get("title"),
                [
                    (
                        e.get("type"),
                        e.get("row"),
                        e.get("col"),
                        e.get("instruction"),
                        e.get("tag"),
                    )
                    for e in (network.get("elements") or [])
                    if isinstance(e, dict)
                ],
                network.get("branches"),
                network.get("output"),
            )
        )
    return repr(parts)


def _changes(ir: dict, previous: dict | None) -> tuple[list[str], list[str], list[str]]:
    if not previous:
        return [], [], []
    old_blocks = {
        (b.get("key") or b.get("name")): b
        for b in (previous.get("blocks") or [])
        if isinstance(b, dict)
    }
    new_blocks = {
        (b.get("key") or b.get("name")): b
        for b in (ir.get("blocks") or [])
        if isinstance(b, dict)
    }
    changed_blocks = sorted(
        str(name)
        for name in set(old_blocks) | set(new_blocks)
        if name not in old_blocks
        or name not in new_blocks
        or _signature(old_blocks[name]) != _signature(new_blocks[name])
    )
    changed_rungs = []
    for name in changed_blocks:
        new = new_blocks.get(name) or {}
        old = old_blocks.get(name) or {}
        old_nets = {
            n.get("number") or n.get("index"): n
            for n in (old.get("networks") or [])
            if isinstance(n, dict)
        }
        new_nets = {
            n.get("number") or n.get("index"): n
            for n in (new.get("networks") or [])
            if isinstance(n, dict)
        }
        for number in sorted(set(old_nets) | set(new_nets), key=lambda v: int(v or 0)):
            if old_nets.get(number) != new_nets.get(number):
                changed_rungs.append(f"{name} rung {number}")
    old_tags = {
        t.get("name"): (t.get("address"), t.get("datatype"), t.get("comment"))
        for t in (previous.get("tags") or [])
        if isinstance(t, dict)
    }
    new_tags = {
        t.get("name"): (t.get("address"), t.get("datatype"), t.get("comment"))
        for t in (ir.get("tags") or [])
        if isinstance(t, dict)
    }
    changed_tags = sorted(
        str(name)
        for name in set(old_tags) | set(new_tags)
        if old_tags.get(name) != new_tags.get(name)
    )
    return changed_blocks[:200], changed_rungs[:400], changed_tags[:200]


def approximate_note(ir: dict | None) -> str:
    """Pack text that flags approximate blocks for SlicBot."""
    if not ir:
        return ""
    lines = []
    for block in ir.get("blocks") or []:
        if isinstance(block, dict) and block.get("layout_source") == "approximate":
            name = block.get("name") or block.get("key") or "block"
            failed = [
                g.get("name")
                for g in (block.get("gates") or [])
                if isinstance(g, dict) and not g.get("pass")
            ]
            detail = f" ({', '.join(failed)})" if failed else ""
            lines.append(f"- {name}{detail}")
    notes = []
    if lines:
        notes.append(
            "Approximate layout blocks. Do not cite rung numbers from these blocks as exact:\n"
            + "\n".join(lines)
        )
    stale = []
    for block in ir.get("blocks") or []:
        if isinstance(block, dict) and block.get("warning"):
            name = block.get("name") or block.get("key") or "block"
            stale.append(f"- {name}: {block['warning']}")
    if stale:
        notes.append("Cross-reference warnings:\n" + "\n".join(stale))
    return "\n".join(notes)
