"""Allen-Bradley / Rockwell L5X ladder export (RLL routines)."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

from slicbot import logic_ir

IMPORTER_VERSION = "13"
from slicbot.importers.base import Detection, ImportResult

_INSTR = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]*)\)")
_CONTACT = {
    "XIC": ("contact", False),
    "XIO": ("contact", True),
    "ONS": ("contact", False),
    "OSR": ("contact", False),
    "OSF": ("contact", False),
}
_COIL = {"OTE": "coil", "OTL": "scoil", "OTU": "rcoil"}
_CMP = {
    "EQU": "==", "EQ": "==", "NEQ": "<>", "NE": "<>",
    "GRT": ">", "GT": ">", "LES": "<", "LT": "<",
    "GEQ": ">=", "GE": ">=", "LEQ": "<=", "LE": "<=",
}
_MOVE = {"MOV", "MOVE", "COP", "CPS"}
_MATH = {"ADD", "SUB", "MUL", "DIV", "MOD", "SQR", "CPT"}


def looks_like_l5x(name: str, data: bytes) -> bool:
    lower = name.lower()
    head = data[:4000]
    return lower.endswith(".l5x") or b"RSLogix5000Content" in head or b"<RLLContent" in head


def import_files(members: list[tuple[str, bytes]], detection: Detection) -> ImportResult:
    files: dict[str, dict[str, bytes]] = {"xml": {}, "pack": {}, "project": {}}
    skipped: list[str] = []
    found: dict[str, bytes] = {}
    for name, data in members:
        base = Path(name.replace("\\", "/")).name
        if not base or base.startswith("."):
            continue
        if looks_like_l5x(base, data):
            found[base] = data
            files["project"][base] = data
        else:
            skipped.append(base)
    if not found:
        return ImportResult(
            ok=False,
            detection=detection,
            skipped=skipped,
            message="No Rockwell L5X ladder export found.",
        )
    try:
        ir = ir_from_l5x(found)
    except Exception as exc:  # noqa: BLE001
        return ImportResult(
            ok=False,
            detection=detection,
            files=files,
            skipped=skipped,
            message=f"L5X could not be parsed ({exc}).",
        )
    n_blocks = len(ir.get("blocks") or [])
    n_nets = sum(len(b.get("networks") or []) for b in (ir.get("blocks") or []))
    return ImportResult(
        ok=True,
        detection=detection,
        files=files,
        ir=ir,
        skipped=skipped,
        message=f"Rockwell L5X imported ({n_blocks} routines, {n_nets} rungs).",
    )


def ir_from_l5x(files: dict[str, bytes]) -> dict:
    ir = logic_ir.empty_ir(vendor="rockwell", format="l5x", source="l5x")
    blocks = []
    tags = []
    seen: set[str] = set()
    for name, data in sorted(files.items()):
        root = ET.fromstring(data)
        for tag in root.iter():
            if tag.tag.split("}")[-1] != "Tag":
                continue
            tname = tag.get("Name") or ""
            if tname and tname not in seen:
                seen.add(tname)
                tags.append({
                    "name": tname,
                    "address": tag.get("AliasFor") or "",
                    "datatype": tag.get("DataType") or "",
                    "comment": "",
                })
        for routine in root.iter():
            if routine.tag.split("}")[-1] != "Routine":
                continue
            rname = routine.get("Name") or "Routine"
            rtype = (routine.get("Type") or "RLL").upper()
            networks = []
            if rtype == "RLL":
                for rung in routine.iter():
                    if rung.tag.split("}")[-1] != "Rung":
                        continue
                    num = int(rung.get("Number") or len(networks)) + 1
                    text_el = None
                    comment = ""
                    for child in rung:
                        local = child.tag.split("}")[-1]
                        if local == "Text":
                            text_el = child
                        elif local == "Comment":
                            comment = (child.text or "").strip()
                    text = (text_el.text or "").strip() if text_el is not None else ""
                    net = _parse_rung(text)
                    net["index"] = num
                    net["title"] = comment[:120] or f"Rung {num}"
                    networks.append(net)
            else:
                body = " ".join(t.strip() for t in routine.itertext() if t and t.strip())[:400]
                networks = [{
                    "index": 1,
                    "title": body or rname,
                    "branches": [[]],
                    "output": [{"op": "calc", "name": rtype, "block": rtype}],
                }]
            if not networks:
                networks = [{"index": 1, "title": rname, "branches": [[]], "output": []}]
            blocks.append({
                "key": rname,
                "name": rname,
                "kind": rtype,
                "file": name,
                "networks": networks,
            })
    ir["blocks"] = blocks
    ir["tags"] = tags[:8000]
    return ir


def _parse_rung(text: str) -> dict:
    contacts: list[dict] = []
    branches: list[list[dict]] = []
    outputs: list[dict] = []
    current = contacts
    stack: list[list[dict]] = []

    for m in re.finditer(r"BST|NXB|BND|[A-Za-z_][A-Za-z0-9_]*\s*\([^)]*\)", text or ""):
        tok = m.group(0)
        if tok == "BST":
            stack.append(current)
            current = []
            branches.append(current)
            continue
        if tok == "NXB":
            current = []
            branches.append(current)
            continue
        if tok == "BND":
            current = stack.pop() if stack else contacts
            continue
        im = _INSTR.match(tok)
        if not im:
            continue
        op = im.group(1).upper()
        args = [a.strip() for a in im.group(2).split(",") if a.strip()]
        label = args[0] if args else op
        if op in _CONTACT:
            kind, nc = _CONTACT[op]
            current.append({"op": kind, "name": label, "nc": nc})
        elif op in _CMP:
            left = args[0] if args else "?"
            right = args[1] if len(args) > 1 else "?"
            current.append({
                "op": "cmp",
                "name": f"{left} {_CMP[op]} {right}",
                "left": left,
                "cmp": _CMP[op],
                "right": right,
            })
        elif op in _COIL:
            outputs.append({"op": _COIL[op], "name": label, "tag": label})
        elif op in {"JSR", "SBR", "RET", "JXR"}:
            outputs.append({"op": "call", "name": label, "block": label})
        elif op in _MOVE:
            src = args[0] if args else "?"
            dst = args[1] if len(args) > 1 else label
            outputs.append({"op": "move", "name": dst, "dst": dst, "src": src})
        elif op in _MATH:
            eq = f"{op}({', '.join(args)})"
            outputs.append({"op": "math", "name": eq, "equation": eq, "detail": eq})
        else:
            outputs.append({"op": "calc", "name": op, "block": f"{op}({', '.join(args)})"})

    if branches:
        series = [c for c in contacts]
        packed = [series + br for br in branches] if series else branches
    else:
        packed = [contacts] if contacts else [[]]
    return {
        "index": 1,
        "title": "",
        "branches": packed or [[]],
        "output": outputs,
    }
