"""Vendor-neutral logic intermediate representation (IR) for ladder + AI.

Stored as logic.json on each program version. Ladder prefers IR when it has
networks; otherwise falls back to Openness XML in the version's xml/ folder.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

IR_VERSION = 1
IMPORTER_VERSION = 21

VENDORS = ("tia", "step7", "click", "proficy", "omron", "plcopen", "rockwell", "unknown")
FORMATS = (
    "tia_openness_xml",
    "tia_project",
    "step7_project",
    "step7_source",
    "click_project",
    "proficy_project",
    "omron_project",
    "plcopen_xml",
    "l5x",
    "pack_only",
    "unknown",
)


class LogicIrError(ValueError):
    """IR is missing or not usable."""


def empty_ir(*, vendor: str = "unknown", format: str = "unknown", **extra: Any) -> dict:
    """A valid empty IR document."""
    return {
        "version": IR_VERSION,
        "vendor": vendor if vendor in VENDORS else "unknown",
        "format": format if format in FORMATS else "unknown",
        "importer_version": IMPORTER_VERSION,
        "blocks": [],
        "tags": [],
        **extra,
    }


def validate(ir: dict) -> list[str]:
    """Human-readable problems; empty list means OK for storage."""
    errors: list[str] = []
    if not isinstance(ir, dict):
        return ["Logic IR must be an object."]
    if ir.get("version") != IR_VERSION:
        errors.append(f"Unsupported logic IR version {ir.get('version')!r}.")
    if ir.get("vendor") not in VENDORS:
        errors.append(f"Unknown vendor {ir.get('vendor')!r}.")
    if ir.get("format") not in FORMATS:
        errors.append(f"Unknown format {ir.get('format')!r}.")
    if not isinstance(ir.get("blocks"), list):
        errors.append("Logic IR blocks must be a list.")
    if not isinstance(ir.get("tags"), list):
        errors.append("Logic IR tags must be a list.")
    return errors


def write(path: Path, ir: dict) -> None:
    problems = validate(ir)
    if problems:
        raise LogicIrError("; ".join(problems))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(ir, indent=2), encoding="utf-8")
    tmp.replace(path)
    # Every import and refresh leaves an import report beside logic.json.
    if path.name == "logic.json":
        from slicbot import import_report

        import_report.write_beside(path.parent, ir)
        from slicbot import logic_pack

        logic_pack.write_beside(path.parent, ir)


def read(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) and not validate(data) else None


def has_networks(ir: dict | None) -> bool:
    if not ir:
        return False
    return any(isinstance(b, dict) and b.get("networks") for b in ir.get("blocks") or [])


def block_for_sheet(ir: dict, which: str) -> dict | None:
    for block in ir.get("blocks") or []:
        if isinstance(block, dict) and block.get("key") == which:
            return block
    return None


def _live_bit(values: dict, name: str):
    if name in values:
        return values[name]
    clean = name.strip().replace('"', "")
    if clean in values:
        return values[clean]
    return None


def _live_num(values: dict, name: str):
    raw = _live_bit(values, name)
    if isinstance(raw, (int, float)):
        return float(raw)
    try:
        return float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _hydrate_item(op: dict, values: dict) -> dict:
    from slicbot import ladder

    kind = op.get("op") or op.get("kind") or "contact"
    name = op.get("name") or "?"
    if kind in {"contact", "no", "nc"}:
        nc = bool(op.get("nc") or kind == "nc")
        flag = _live_bit(values, name)
        item = ladder._contact(name, flag, name, nc=nc)
        if op.get("address"):
            item["addr"] = op["address"]
        return item
    if kind in {"cmp", "compare"}:
        left = op.get("left") or name
        right = op.get("right") or ""
        cmp_op = op.get("cmp") or "=="
        title = f"{left} {cmp_op} {right}"
        lv = _live_num(values, left) if not _is_literal(left) else _as_num(left)
        rv = _live_num(values, right) if not _is_literal(right) else _as_num(right)
        passed = None
        if lv is not None and rv is not None:
            passed = {
                "==": lv == rv, "<>": lv != rv, ">": lv > rv, "<": lv < rv,
                ">=": lv >= rv, "<=": lv <= rv,
            }.get(cmp_op)
        detail = f"{_fmt(lv)} {cmp_op} {_fmt(rv)}"
        return ladder._cmp(title, detail, passed, title)
    return ladder._calc(name, name, name)


def _hydrate_out(op: dict, values: dict, writing: bool) -> dict:
    from slicbot import ladder

    kind = op.get("op") or op.get("kind") or "coil"
    name = op.get("name") or "?"
    if kind in {"coil", "scoil", "rcoil"}:
        tag = op.get("tag") or (name.split(":=", 1)[0].strip() if ":=" in name else name)
        num = _live_num(values, tag)
        bit = _live_bit(values, tag) if num is None else None
        if num is not None:
            detail = _fmt(num)
        elif isinstance(bit, bool):
            detail = ladder._bool_label(bit)
        else:
            detail = "NA"
        title = name if ":=" in name else tag
        if kind == "scoil":
            return ladder._scoil(tag, detail, bool(writing), bit=bit if isinstance(bit, bool) else None)
        if kind == "rcoil":
            return ladder._rcoil(tag, detail, bool(writing), bit=bit if isinstance(bit, bool) else None)
        item = ladder._coil(title, detail, bool(writing), f"{tag} = {detail}")
        if op.get("address"):
            item["addr"] = op["address"]
        return item
    if kind == "move":
        src = op.get("src") or "?"
        dst = op.get("dst") or name
        return ladder._move(dst, src, src, True)
    if kind == "assign":
        return ladder._assign(op.get("text") or name, op.get("detail") or name, True)
    if kind == "math":
        eq = op.get("equation") or name
        return ladder._math(eq, op.get("detail") or eq)
    if kind == "fb":
        return {
            "kind": "fb",
            "title": name,
            "detail": name,
            "inputs": op.get("inputs") or [],
            "outputs": op.get("outputs") or [],
            "on": None,
            "value": None,
            "passes": True,
            "tip": name,
        }
    if kind == "call" or (kind == "calc" and name == "CALL"):
        block = op.get("block") or op.get("detail") or name
        if block in {"", "CALL", "?"}:
            block = op.get("name") if op.get("name") not in {"", "CALL", "?"} else "CALL"
        return ladder._calc("CALL", block, block)
    return ladder._calc(name, op.get("detail") or name, name)


def _is_literal(text: str) -> bool:
    try:
        float(text)
        return True
    except (TypeError, ValueError):
        return False


def _as_num(text: str):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def _fmt(number) -> str:
    if number is None:
        return "NA"
    if isinstance(number, float) and number.is_integer():
        return str(int(number))
    return f"{number:.4g}" if isinstance(number, float) else str(number)


def sheet_rungs(ir: dict, which: str, values: dict | None = None) -> list[dict] | None:
    """Ladder-compatible rungs from IR, or None when this sheet is not in the IR."""
    block = block_for_sheet(ir, which)
    if not block or not block.get("networks"):
        return None
    values = values or {}
    rungs = []
    for net in block["networks"]:
        if not isinstance(net, dict):
            continue
        branches = [
            [_hydrate_item(op, values) for op in (branch or []) if isinstance(op, dict)]
            for branch in (net.get("branches") or [[]])
        ] or [[]]
        outputs = [o for o in (net.get("output") or []) if isinstance(o, dict)]

        def make_out(writing, outputs=outputs, values=values):
            return [_hydrate_out(o, values, writing) for o in outputs]

        rung = {
            "net": str(net.get("number") or net.get("index") or len(rungs) + 1),
            "title": net.get("title") or "",
            "branches": branches,
            "out": make_out,
        }
        # Grid drawings (Proficy) keep elements and wires for the sheet renderer.
        # TIA and L5X networks have no elements, so they stay on branches/output.
        if isinstance(net.get("elements"), list) and block.get("grid"):
            rung["kind"] = net.get("kind") or "logic"
            rung["text"] = net.get("text") or net.get("title") or ""
            rung["elements"] = net.get("elements") or []
            rung["wires"] = net.get("wires") or []
            rung["terminals"] = net.get("terminals") or []
            rung["grid"] = block.get("grid") or {}
            rung["layout_source"] = block.get("layout_source") or "exact"
            rung["grid_draw"] = True
            rung["approx"] = block.get("layout_source") == "approximate"
            rung["warning"] = block.get("warning") or ""
            rung["values"] = values
        rungs.append(rung)
    return rungs or None


def from_openness_folder(folder: Path, *, format: str = "tia_openness_xml") -> dict:
    """Build IR from a folder of TIA Openness SimaticML exports."""
    from slicbot import tia_xml

    ir = empty_ir(vendor="tia", format=format)
    tags = []
    for name, info in tia_xml.load_tag_tables(folder).items():
        tags.append({
            "name": name,
            "address": info.get("address") or "",
            "datatype": info.get("datatype") or "",
            "table": info.get("table") or "",
            "comment": info.get("comment") or "",
        })
    ir["tags"] = tags

    key_by_stem = {stem: key for key, stem in tia_xml.BLOCK_FILES.items()}
    blocks = []
    for path in sorted(folder.glob("*.xml")):
        if path.stem in tia_xml.TAG_TABLE_FILES:
            continue
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        if b"SW.Blocks." not in raw:
            continue
        key = key_by_stem.get(path.stem)
        name, rungs = tia_xml.parse_block(path, {})
        if not rungs:
            continue
        kind = "OB" if path.stem == "Main" else "FC"
        if "FB" in path.stem or path.stem == "AI_Scaling":
            kind = "FB"
        networks = [_rung_to_network(r) for r in rungs]
        blocks.append({
            "key": key or path.stem,
            "name": name,
            "kind": kind,
            "file": path.name,
            "networks": networks,
        })
    # Prefer known sheet order for ladder keys.
    order = {k: i for i, k in enumerate(tia_xml.BLOCK_FILES)}
    blocks.sort(key=lambda b: (order.get(b["key"], 999), b["name"]))
    ir["blocks"] = blocks
    return ir


def _rung_to_network(rung: dict) -> dict:
    branches = []
    for branch in rung.get("branches") or []:
        ops = []
        for item in branch:
            if not isinstance(item, dict):
                continue
            kind = item.get("kind") or "no"
            if kind in {"no", "nc"}:
                ops.append({"op": "contact", "name": item.get("title") or "?", "nc": kind == "nc"})
            elif kind == "cmp":
                title = item.get("title") or ""
                parts = title.split(" ", 2)
                ops.append({
                    "op": "cmp",
                    "name": title,
                    "left": parts[0] if parts else "?",
                    "cmp": parts[1] if len(parts) > 1 else "==",
                    "right": parts[2] if len(parts) > 2 else "",
                })
            else:
                ops.append({"op": "calc", "name": item.get("title") or "?"})
        branches.append(ops)
    output = []
    try:
        for item in (rung.get("out") or (lambda _w: []))(False):
            if not isinstance(item, dict):
                continue
            kind = item.get("kind") or "coil"
            name = item.get("title") or "?"
            if kind in {"coil", "scoil", "rcoil"}:
                # OUT from CALCULATE uses "tag :="; keep the := so render shows OUT pin.
                tag = name.split(":=", 1)[0].strip() if ":=" in name else name
                output.append({"op": kind, "name": name, "tag": tag})
            elif kind == "move":
                # title is "dst := src" from ladder._move / _assign
                left, _, right = name.partition(":=")
                dst = left.strip() or name
                src = right.strip() or (item.get("detail") or "?")
                output.append({"op": "move", "name": dst, "dst": dst, "src": src})
            elif kind == "math":
                output.append({
                    "op": "math",
                    "name": name,
                    "equation": name,
                    "detail": item.get("detail") or name,
                })
            elif kind == "calc" and name == "CALL":
                # ladder._calc("CALL", block, block) stores the FB/FC name in detail/tip.
                block = item.get("detail") or item.get("tip") or "?"
                output.append({"op": "call", "name": block, "block": block})
            elif kind == "calc":
                # _math() returns kind=calc with the equation in title.
                output.append({
                    "op": "math",
                    "name": name,
                    "equation": name,
                    "detail": item.get("detail") or name,
                })
            else:
                output.append({
                    "op": "calc",
                    "name": name,
                    "block": item.get("detail") or name,
                })
    except Exception:  # noqa: BLE001 - IR still stores the network title
        pass
    return {
        "index": int(rung.get("net") or 0) or 1,
        "title": rung.get("title") or "",
        "branches": branches or [[]],
        "output": output,
    }
