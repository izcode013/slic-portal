"""Parse TIA Openness SimaticML LAD into SLICBOT ladder rungs."""
from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from slicbot import config

SAMPLES = config.BASE_DIR / "docs" / "samples"

# Logic radio key → export file stem
BLOCK_FILES = {
    "OB1": "Main",
    "AI": "AI_Scaling",
    "TANK": "TANK",
    "TP1": "TP1_CNTRL",
    "TP2": "TP2_CNTRL",
}

TAG_TABLE_FILES = ("Inputs", "Outputs", "Analog", "Default tag table", "HMI")

_NS = {
    "flg": "http://www.siemens.com/automation/Openness/SW/NetworkSource/FlgNet/v5",
}

_COMPARE = {"Eq": "==", "Ne": "<>", "Gt": ">", "Lt": "<", "Ge": ">=", "Le": "<="}
_OUT_PARTS = {
    "Coil", "SCoil", "RCoil", "Move", "Calc", "Round", "Add", "Sub", "Mul", "Div", "Call",
}


def samples_dir() -> Path:
    custom = (config.BASE_DIR / "docs" / "samples")
    env = getattr(config, "OPENNESS_EXPORT_DIR", "") or ""
    if env:
        path = Path(env)
        if path.is_dir():
            return path
    return custom


def _text(el: ET.Element | None) -> str:
    if el is None or el.text is None:
        return ""
    return el.text.strip()


def _attr_list(node: ET.Element) -> dict[str, str]:
    out = {}
    attrs = node.find("AttributeList")
    if attrs is None:
        return out
    for child in attrs:
        tag = child.tag.split("}")[-1]
        out[tag] = (child.text or "").strip()
    return out


def _ml_text(unit: ET.Element, composition: str) -> str:
    for mt in unit.findall("ObjectList/MultilingualText"):
        if mt.get("CompositionName") != composition:
            continue
        for item in mt.findall("ObjectList/MultilingualTextItem"):
            culture = item.find("AttributeList/Culture")
            text = item.find("AttributeList/Text")
            if culture is not None and (culture.text or "").startswith("en"):
                return _text(text)
        texts = unit.findall(".//MultilingualTextItem/AttributeList/Text")
        if texts:
            return _text(texts[0])
    return ""


def _child(el: ET.Element, local: str) -> ET.Element | None:
    for child in el:
        if child.tag == local or child.tag.endswith("}" + local):
            return child
    return None


def _children(el: ET.Element, local: str):
    for child in el:
        if child.tag == local or child.tag.endswith("}" + local):
            yield child


def operand_text(access: ET.Element) -> str:
    scope = access.get("Scope") or ""
    if scope in ("LiteralConstant", "TypedConstant"):
        const = _child(access, "Constant")
        if const is None:
            return "?"
        return _text(_child(const, "ConstantValue")) or _text(_child(const, "ConstantType")) or "?"
    symbol = _child(access, "Symbol")
    comps = []
    if symbol is not None:
        comps = [c.get("Name") or "" for c in _children(symbol, "Component")]
    comps = [c for c in comps if c]
    if not comps:
        return "?"
    if scope == "LocalVariable":
        return "#" + comps[0]
    if len(comps) == 1:
        return comps[0]
    return ".".join(comps)


def watch_key(name: str) -> str:
    """Normalize Openness / display names to plc.WATCH keys."""
    clean = name.strip().replace('"', "")
    if clean.startswith("#"):
        return clean
    return clean


def load_tag_tables(folder: Path | None = None) -> dict[str, dict]:
    """tag → {address, datatype, table, comment}."""
    folder = folder or samples_dir()
    tags: dict[str, dict] = {}
    for stem in TAG_TABLE_FILES:
        path = folder / f"{stem}.xml"
        if not path.exists():
            continue
        root = ET.parse(path).getroot()
        for tag in root.findall(".//SW.Tags.PlcTag"):
            attrs = _attr_list(tag)
            name = attrs.get("Name")
            if not name:
                continue
            comment = ""
            for text in tag.findall(".//MultilingualTextItem/AttributeList/Text"):
                comment = _text(text) or comment
            tags[name] = {
                "address": attrs.get("LogicalAddress", ""),
                "datatype": attrs.get("DataTypeName", ""),
                "table": stem,
                "comment": comment,
            }
    return tags


def _iter_by_local(root: ET.Element, local: str):
    for el in root.iter():
        if el.tag == local or el.tag.endswith("}" + local):
            yield el


def collect_program_symbols(folder: Path | None = None) -> set[str]:
    """Global variable names referenced in exported blocks."""
    folder = folder or samples_dir()
    found: set[str] = set()
    for stem in BLOCK_FILES.values():
        path = folder / f"{stem}.xml"
        if not path.exists():
            continue
        root = ET.parse(path).getroot()
        for access in _iter_by_local(root, "Access"):
            if access.get("Scope") != "GlobalVariable":
                continue
            found.add(watch_key(operand_text(access)))
    return {s for s in found if s}


def _parse_flgnet(flg: ET.Element) -> tuple[dict, dict, list]:
    """Return accesses, parts, wires from a FlgNet element."""
    # FlgNet may use default ns
    parts_el = flg.find("Parts")
    wires_el = flg.find("Wires")
    if parts_el is None:
        parts_el = flg.find("flg:Parts", _NS)
    if wires_el is None:
        wires_el = flg.find("flg:Wires", _NS)

    accesses: dict[int, dict] = {}
    parts: dict[int, dict] = {}
    if parts_el is not None:
        for child in parts_el:
            tag = child.tag.split("}")[-1]
            uid = int(child.get("UId"))
            if tag == "Access":
                accesses[uid] = {"text": operand_text(child), "scope": child.get("Scope") or ""}
            elif tag == "Part":
                name = child.get("Name") or ""
                negated = {
                    n.get("Name")
                    for n in list(_children(child, "Negated"))
                    if n.get("Name")
                }
                equation = _text(_child(child, "Equation"))
                parts[uid] = {"kind": "part", "name": name, "negated": negated, "equation": equation}
            elif tag == "Call":
                info = _child(child, "CallInfo")
                block = (info.get("Name") if info is not None else None) or "CALL"
                parts[uid] = {"kind": "call", "name": "Call", "block": block, "negated": set(), "equation": ""}

    wires: list[dict] = []
    if wires_el is not None:
        for wire in wires_el:
            cons = []
            for con in wire:
                ctag = con.tag.split("}")[-1]
                if ctag == "Powerrail":
                    cons.append({"type": "power"})
                elif ctag == "IdentCon":
                    cons.append({"type": "ident", "uid": int(con.get("UId"))})
                elif ctag == "NameCon":
                    cons.append({"type": "name", "uid": int(con.get("UId")), "pin": con.get("Name") or ""})
                elif ctag == "OpenCon":
                    cons.append({"type": "open", "uid": int(con.get("UId")) if con.get("UId") else None})
            if cons:
                wires.append({"src": cons[0], "sinks": cons[1:]})
    return accesses, parts, wires


def _pin_map(wires: list[dict]) -> dict[tuple[int, str], list]:
    """(part_uid, pin) → list of sources that feed this pin."""
    feeds: dict[tuple[int, str], list] = {}
    for wire in wires:
        src = wire["src"]
        for sink in wire["sinks"]:
            if sink["type"] != "name":
                continue
            key = (sink["uid"], sink["pin"])
            feeds.setdefault(key, []).append(src)
    return feeds


def _operand_for(feeds, accesses, uid: int, pin: str) -> str:
    for src in feeds.get((uid, pin), []):
        if src["type"] == "ident":
            acc = accesses.get(src["uid"])
            if acc:
                return acc["text"]
    return ""


def _resolve_equation(name: str, equation: str, term: int, feeds, accesses) -> str:
    """Replace INn placeholders (and bare Add/Sub/…) with wired operand names."""
    import re

    eq = (equation or "").strip() or name.upper()
    inputs = []
    for i in range(1, 10):
        operand = _operand_for(feeds, accesses, term, f"in{i}")
        if not operand:
            break
        inputs.append(operand)
        eq = re.sub(rf"\bIN{i}\b", operand, eq, flags=re.IGNORECASE)
    if name == "Round":
        src = inputs[0] if inputs else (_operand_for(feeds, accesses, term, "in") or "?")
        if not inputs:
            single = _operand_for(feeds, accesses, term, "in")
            if single:
                src = single
        return f"ROUND({src})"
    if name in {"Add", "Sub", "Mul", "Div"} and eq.upper() == name.upper():
        ops = {"Add": "+", "Sub": "-", "Mul": "*", "Div": "/"}
        if len(inputs) >= 2:
            return f"{inputs[0]} {ops[name]} {inputs[1]}"
    return eq


def _math_outs(name: str, part: dict, term: int, feeds, accesses, out_map: dict, values: dict,
               parts: dict | None = None) -> list:
    """CALCULATE / ROUND / ADD… with substituted operands and OUT tag (matches built-in sheets)."""
    from slicbot import ladder

    eq = _resolve_equation(name, part.get("equation") or "", term, feeds, accesses)
    dst = out_map.get((term, "out")) or out_map.get((term, "out1")) or ""
    detail = eq
    inputs = []
    for i in range(1, 10):
        operand = _operand_for(feeds, accesses, term, f"in{i}")
        if not operand:
            break
        inputs.append(operand)
    if name == "Round":
        src = inputs[0] if inputs else _operand_for(feeds, accesses, term, "in")
        # Calc → temp → Round(out): show the Calc equation instead of ROUND(#temp).
        if src.startswith("#") and parts and out_map is not None:
            for uid, other in parts.items():
                if other.get("name") != "Calc":
                    continue
                calc_out = out_map.get((uid, "out")) or out_map.get((uid, "out1"))
                if calc_out == src:
                    eq = _resolve_equation("Calc", other.get("equation") or "", uid, feeds, accesses)
                    detail = eq
                    break
        else:
            raw = _live_num(values, src) if src else None
            if raw is not None:
                detail = f"ROUND({_fmt(raw)}) = {_fmt(float(round(raw)))}"
    elif name == "Calc" and len(inputs) >= 3 and "*" in eq and "/" in eq:
        a = _live_num(values, inputs[0])
        b = _as_num(inputs[1]) if _is_literal(inputs[1]) else _live_num(values, inputs[1])
        c = _as_num(inputs[2]) if _is_literal(inputs[2]) else _live_num(values, inputs[2])
        if None not in (a, b, c) and c:
            detail = f"{_fmt(a)} * {_fmt(b)} / {_fmt(c)} = {_fmt(a * b / c)}"
    outs = [ladder._math(eq, detail)]
    if dst:
        live = _live_num(values, dst)
        outs.append(ladder._coil(
            f"{dst} :=",
            _fmt(live),
            True,
            f"{dst} = {_fmt(live)}",
        ))
    return outs


def _live_bit(values: dict, name: str):
    key = watch_key(name)
    if key in values:
        return values[key]
    if key.startswith("SLIC_"):
        return values.get(key[5:])
    return values.get(f"SLIC_{key}")


def _live_num(values: dict, name: str):
    raw = _live_bit(values, name)
    if raw is None or isinstance(raw, bool):
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _fmt(number) -> str:
    if number is None:
        return "NA"
    if isinstance(number, float) and number.is_integer():
        return str(int(number))
    return f"{number:.4g}" if isinstance(number, float) else str(number)


def _contact_item(title: str, nc: bool, values: dict) -> dict:
    from slicbot import ladder
    flag = _live_bit(values, title)
    return ladder._contact(title, flag, title, nc=nc)


def _cmp_item(op: str, left: str, right: str, values: dict) -> dict:
    from slicbot import ladder
    lv = _live_num(values, left) if not _is_literal(left) else _as_num(left)
    rv = _live_num(values, right) if not _is_literal(right) else _as_num(right)
    title = f"{left} {op} {right}"
    passed = None
    if lv is not None and rv is not None:
        ops = {"==": lv == rv, "<>": lv != rv, ">": lv > rv, "<": lv < rv, ">=": lv >= rv, "<=": lv <= rv}
        passed = ops.get(op)
    detail = f"{_fmt(lv)} {op} {_fmt(rv)}"
    return ladder._cmp(title, detail, passed, title)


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


def _branch_ending_at(feeds, accesses, parts, uid: int, values: dict) -> list:
    """Series contacts/compares from power rail up to and including part `uid`."""
    chain: list[dict] = []
    cur = uid
    seen: set[int] = set()
    while cur is not None and cur not in seen:
        seen.add(cur)
        part = parts.get(cur)
        if not part or part["name"] == "O":
            break
        name = part["name"]
        if name == "Contact":
            operand = _operand_for(feeds, accesses, cur, "operand")
            nc = "operand" in part.get("negated", set())
            chain.append(_contact_item(operand, nc, values))
            pin = "in"
        elif name in _COMPARE:
            left = _operand_for(feeds, accesses, cur, "in1")
            right = _operand_for(feeds, accesses, cur, "in2")
            chain.append(_cmp_item(_COMPARE[name], left, right, values))
            pin = "pre"
        else:
            break
        srcs = feeds.get((cur, pin), [])
        if not srcs or srcs[0]["type"] == "power":
            break
        if srcs[0]["type"] == "name":
            cur = srcs[0]["uid"]
        else:
            break
    chain.reverse()
    return chain


def _or_branches(feeds, accesses, parts, or_uid: int, values: dict) -> list[list]:
    n = 1
    while (or_uid, f"in{n}") in feeds:
        n += 1
    card = max(1, n - 1)
    branches = []
    for i in range(1, card + 1):
        srcs = feeds.get((or_uid, f"in{i}"), [])
        if not srcs or srcs[0]["type"] == "power":
            branches.append([])
        elif srcs[0]["type"] == "name":
            branches.append(_branch_ending_at(feeds, accesses, parts, srcs[0]["uid"], values))
        else:
            branches.append([])
    return branches or [[]]


def _build_out_map(wires: list[dict], accesses: dict) -> dict[tuple[int, str], str]:
    """(part_uid, pin) → operand text when pin drives an Access."""
    out: dict[tuple[int, str], str] = {}
    for wire in wires:
        src = wire["src"]
        if src["type"] != "name":
            continue
        for sink in wire["sinks"]:
            if sink["type"] == "ident":
                acc = accesses.get(sink["uid"])
                if acc:
                    out[(src["uid"], src["pin"])] = acc["text"]
    return out


def network_to_rung(unit: ET.Element, index: int, values: dict) -> dict | None:
    flg = unit.find("AttributeList/NetworkSource/{http://www.siemens.com/automation/Openness/SW/NetworkSource/FlgNet/v5}FlgNet")
    if flg is None:
        flg = unit.find("AttributeList/NetworkSource/FlgNet")
    title = _ml_text(unit, "Title")
    if flg is None:
        return {
            "net": str(index),
            "title": title,
            "branches": [[]],
            "out": lambda _w: [],
        }
    accesses, parts, wires = _parse_flgnet(flg)
    feeds = _pin_map(wires)
    out_map = _build_out_map(wires, accesses)

    # Find terminal output parts: Coil/Move/Call/Calc with en/in fed
    terminals = []
    for uid, part in parts.items():
        name = part["name"]
        if part.get("kind") == "call":
            terminals.append(uid)
        elif name in _OUT_PARTS:
            terminals.append(uid)
    if not terminals:
        return {
            "net": str(index),
            "title": title,
            "branches": [[]],
            "out": lambda _w: [],
        }

    # Prefer the last terminal in document order (usually the coil/move)
    term = terminals[-1]
    part = parts[term]
    power_pin = "en" if (term, "en") in feeds else "in"
    if part["name"] in _COMPARE:
        power_pin = "pre"

    # Branches: if power comes from OR, expand OR inputs; else single series
    srcs = feeds.get((term, power_pin), [])
    branches: list[list] = [[]]
    if srcs and srcs[0]["type"] == "name" and parts.get(srcs[0]["uid"], {}).get("name") == "O":
        branches = _or_branches(feeds, accesses, parts, srcs[0]["uid"], values)
    elif srcs and srcs[0]["type"] == "power":
        branches = [[]]
    elif srcs and srcs[0]["type"] == "name":
        branches = [_branch_ending_at(feeds, accesses, parts, srcs[0]["uid"], values)]
    else:
        branch_list = []
        for src in srcs:
            if src["type"] == "power":
                branch_list.append([])
            elif src["type"] == "name":
                branch_list.append(_branch_ending_at(feeds, accesses, parts, src["uid"], values))
        if branch_list:
            branches = branch_list

    # Fix Move destination via out_map
    def make_out(writing, term=term, parts=parts, feeds=feeds, accesses=accesses, out_map=out_map, values=values):
        from slicbot import ladder
        part = parts[term]
        name = part["name"]
        if part.get("kind") == "call" or name == "Call":
            block = part.get("block") or "CALL"
            return [ladder._calc("CALL", block, block)]
        if name == "Coil":
            operand = _operand_for(feeds, accesses, term, "operand")
            live = _live_bit(values, operand)
            return [ladder._coil(operand, ladder._bool_label(live) if live is not None else "NA", bool(writing), operand)]
        if name == "SCoil":
            operand = _operand_for(feeds, accesses, term, "operand")
            live = _live_bit(values, operand)
            return [ladder._scoil(operand, ladder._bool_label(live) if live is not None else "NA", bool(writing), bit=live)]
        if name == "RCoil":
            operand = _operand_for(feeds, accesses, term, "operand")
            live = _live_bit(values, operand)
            return [ladder._rcoil(operand, ladder._bool_label(live) if live is not None else "NA", bool(writing), bit=live)]
        if name == "Move":
            src = _operand_for(feeds, accesses, term, "in")
            dst = out_map.get((term, "out1"), "?")
            live = _live_bit(values, dst)
            if live is None:
                live = _live_num(values, dst)
            if isinstance(live, bool):
                detail = ladder._bool_label(live)
            else:
                detail = _fmt(live)
            if _is_literal(src):
                return [ladder._move(dst, src, detail if detail != "NA" else src, True)]
            src_live = _live_num(values, src)
            detail2 = f"{_fmt(src_live)} → {_fmt(live) if not isinstance(live, bool) else ladder._bool_label(live)}"
            return [ladder._assign(f"{dst} := {src}", detail2, True)]
        if name in {"Calc", "Round", "Add", "Sub", "Mul", "Div"}:
            return _math_outs(name, part, term, feeds, accesses, out_map, values, parts)
        return [ladder._calc(name, name, name)]

    return {
        "net": str(index),
        "title": title,
        "branches": branches,
        "out": make_out,
    }


def parse_block(path: Path, values: dict | None = None) -> tuple[str, list[dict]]:
    """Return (block_name, rungs) from a SimaticML block export."""
    values = values or {}
    root = ET.parse(path).getroot()
    block = None
    for tag in ("SW.Blocks.FC", "SW.Blocks.FB", "SW.Blocks.OB"):
        block = root.find(tag)
        if block is not None:
            break
    if block is None:
        return path.stem, []
    name = _attr_list(block).get("Name", path.stem)
    rungs = []
    units = block.findall("ObjectList/SW.Blocks.CompileUnit")
    for i, unit in enumerate(units, start=1):
        rung = network_to_rung(unit, i, values)
        if rung is not None:
            rungs.append(rung)
    return name, rungs


def sheet_rungs(which: str, values: dict | None = None, folder: Path | None = None) -> list[dict] | None:
    """Rungs for a Logic sheet key, or None if the XML export is missing."""
    stem = BLOCK_FILES.get(which)
    if not stem:
        return None
    path = (folder or samples_dir()) / f"{stem}.xml"
    if not path.exists():
        return None
    _name, rungs = parse_block(path, values or {})
    return rungs


def addresses_from_tables(folder: Path | None = None) -> dict[str, str]:
    return {name: info["address"] for name, info in load_tag_tables(folder).items() if info.get("address")}
