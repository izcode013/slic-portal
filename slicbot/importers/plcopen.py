"""IEC 61131-3 PLCopen XML ladder (vendor-neutral LD export)."""
from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from slicbot import logic_ir

IMPORTER_VERSION = "13"
from slicbot.importers.base import Detection, ImportResult


def _local(tag: str) -> str:
    return tag.split("}")[-1] if tag else ""


def _plcopen_datatype(var: ET.Element) -> str:
    """PLCopen stores the type as the first child element under type."""
    for child in var:
        if _local(child.tag) != "type":
            continue
        for kind in child:
            name = _local(kind.tag)
            if name in {"derived", "array", "string", "wstring"}:
                return _attr(kind, "name") or name.upper()
            if name:
                return name
        text = (child.text or "").strip()
        if text:
            return text
    return _attr(var, "type", "datatype")


def _attr(el: ET.Element, *names: str) -> str:
    for name in names:
        if el.get(name):
            return el.get(name) or ""
        for key, val in el.attrib.items():
            if key.split("}")[-1] == name and val:
                return val
    return ""


def looks_like_plcopen(name: str, data: bytes) -> bool:
    lower = name.lower()
    if not (lower.endswith(".xml") or lower.endswith(".plcopen")):
        head = data[:400].lower()
        if b"plcopen" not in head and b"www.plcopen.org" not in data[:4000].lower():
            return False
    head = data[:8000].lower()
    return (
        b"plcopen.org" in head
        or b"<pous" in head
        or (b"<pou " in head and (b"<ld" in head or b"<ld>" in head or b"leftpowerrail" in head))
    )


def import_files(members: list[tuple[str, bytes]], detection: Detection) -> ImportResult:
    files: dict[str, dict[str, bytes]] = {"xml": {}, "pack": {}, "project": {}}
    skipped: list[str] = []
    xmls: dict[str, bytes] = {}
    for name, data in members:
        base = Path(name.replace("\\", "/")).name
        if not base or base.startswith("."):
            continue
        if looks_like_plcopen(base, data) or base.lower().endswith((".xml", ".plcopen")):
            xmls[base] = data
            files["project"][base] = data
        else:
            skipped.append(base)
    if not xmls:
        return ImportResult(
            ok=False,
            detection=detection,
            skipped=skipped,
            message="No PLCopen XML ladder found in that upload.",
        )
    try:
        ir = ir_from_plcopen(xmls)
    except Exception as exc:  # noqa: BLE001
        return ImportResult(
            ok=False,
            detection=detection,
            files=files,
            skipped=skipped,
            message=f"PLCopen XML could not be parsed ({exc}).",
        )
    n_blocks = len(ir.get("blocks") or [])
    n_nets = sum(len(b.get("networks") or []) for b in (ir.get("blocks") or []))
    return ImportResult(
        ok=True,
        detection=detection,
        files=files,
        ir=ir,
        skipped=skipped,
        message=f"PLCopen ladder imported ({n_blocks} POUs, {n_nets} networks).",
    )


def ir_from_plcopen(files: dict[str, bytes]) -> dict:
    ir = logic_ir.empty_ir(vendor="plcopen", format="plcopen_xml", source="plcopen")
    blocks = []
    tags = []
    seen_tags: set[str] = set()
    for name, data in sorted(files.items()):
        root = ET.fromstring(data)
        for var in root.iter():
            if _local(var.tag) not in {"variable", "Variable"}:
                continue
            vname = _attr(var, "name") or (var.text or "").strip()
            if vname and vname not in seen_tags:
                seen_tags.add(vname)
                tags.append({
                    "name": vname,
                    "address": _attr(var, "address") or "",
                    "datatype": _plcopen_datatype(var),
                    "comment": "",
                })
        pous = [el for el in root.iter() if _local(el.tag) == "pou"]
        if not pous and _local(root.tag) == "pou":
            pous = [root]
        for pou in pous:
            pname = _attr(pou, "name") or Path(name).stem
            kind = (_attr(pou, "pouType") or "program").upper()
            networks = _pou_networks(pou)
            if not networks:
                # ST / FBD / IL body: keep a readable placeholder so the POU still lists.
                body_txt = " ".join(t.strip() for t in pou.itertext() if t and t.strip())[:400]
                networks = [{
                    "index": 1,
                    "title": body_txt or pname,
                    "branches": [[]],
                    "output": [],
                }]
            blocks.append({
                "key": pname,
                "name": pname,
                "kind": kind[:8] or "LD",
                "file": name,
                "networks": networks,
            })
    ir["blocks"] = blocks
    ir["tags"] = tags[:8000]
    return ir


def _pou_networks(pou: ET.Element) -> list[dict]:
    networks: list[dict] = []
    index = 1
    for ld in pou.iter():
        if _local(ld.tag) != "LD":
            continue
        contacts: list[dict] = []
        outputs: list[dict] = []

        def flush() -> None:
            nonlocal index, contacts, outputs
            if contacts or outputs:
                networks.append({
                    "index": index,
                    "title": f"Network {index}",
                    "branches": [contacts or []],
                    "output": outputs,
                })
                index += 1
            contacts, outputs = [], []

        for child in list(ld):
            kind = _local(child.tag)
            if kind in {"leftPowerRail", "comment"}:
                if kind == "leftPowerRail" and (contacts or outputs):
                    flush()
                if kind == "comment":
                    text = " ".join(t.strip() for t in child.itertext() if t and t.strip())
                    if text and networks:
                        networks[-1]["title"] = text[:120]
                continue
            if kind == "contact":
                var = _variable(child)
                negated = _attr(child, "negated").lower() in {"true", "1"}
                contacts.append({"op": "contact", "name": var or "?", "nc": negated})
            elif kind == "coil":
                var = _variable(child)
                storage = (_attr(child, "storage") or "").lower()
                op = "coil"
                if storage in {"set", "s"}:
                    op = "scoil"
                elif storage in {"reset", "r"}:
                    op = "rcoil"
                outputs.append({"op": op, "name": var or "?", "tag": var or "?"})
            elif kind == "block":
                bname = _attr(child, "typeName") or _attr(child, "instanceName") or "BLOCK"
                ins = [_variable(v) for v in child.iter() if _local(v.tag) in {"variable", "inVariable"}]
                ins = [x for x in ins if x]
                if bname.upper() in {"MOVE", "MOVE_INT", "MOVE_BOOL"}:
                    src = ins[0] if ins else "?"
                    dst = ins[1] if len(ins) > 1 else bname
                    outputs.append({"op": "move", "name": dst, "dst": dst, "src": src})
                else:
                    outputs.append({
                        "op": "calc",
                        "name": bname,
                        "block": bname,
                        "detail": f"{bname}({', '.join(ins)})" if ins else bname,
                    })
            elif kind in {"inVariable", "outVariable"}:
                var = _variable(child)
                if kind == "inVariable":
                    contacts.append({"op": "contact", "name": var or "?", "nc": False})
                else:
                    outputs.append({"op": "coil", "name": var or "?", "tag": var or "?"})
            elif kind == "rightPowerRail":
                flush()
        flush()
    return networks


def _variable(el: ET.Element) -> str:
    direct = _attr(el, "variable", "name")
    if direct:
        return direct
    for child in el.iter():
        if child is el:
            continue
        if _local(child.tag) in {"variable", "expression"}:
            return _attr(child, "name") or (child.text or "").strip()
        if child.text and child.text.strip() and _local(child.tag) in {"variable"}:
            return child.text.strip()
    text = (el.text or "").strip()
    return text
