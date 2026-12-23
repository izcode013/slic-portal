"""Siemens STEP 7 Classic (SIMATIC Manager) sources: ``.awl`` block sources + symbol table.

Export in SIMATIC Manager:
  * Blocks folder, select all blocks > Insert > External Source > (or) right-click > *Generate Source* -> ``.awl``
  * Symbol table: open it, Table > Export -> ``.sdf`` / ``.asc`` / ``.seq``

Read-only: parses text files only; never talks to a PLC. Every network keeps its full
statement list (``stl``). Plain Boolean networks (A / AN / O / ON ... = / S / R) are also
converted to contacts and coils so the ladder view and the bot see the logic.
"""
from __future__ import annotations

import csv
import io
import re
from pathlib import Path

from slicbot import logic_ir
from slicbot.importers.base import Detection, ImportResult

IMPORTER_VERSION = "1"

_BLOCK_RE = re.compile(
    r"^(ORGANIZATION_BLOCK|FUNCTION_BLOCK|FUNCTION|DATA_BLOCK|TYPE)\s+(.*?)\s*(?::\s*(\w+))?\s*$", re.I
)
_END_RE = re.compile(r"^END_(ORGANIZATION_BLOCK|FUNCTION_BLOCK|FUNCTION|DATA_BLOCK|TYPE)\b", re.I)
_BLOCK_NUM_RE = re.compile(r"^(OB|FB|FC|DB|SFB|SFC|UDT)\s*(\d+)$", re.I)
_ABS_RE = re.compile(r"^(?P<area>PI|PQ|PE|PA|I|E|Q|A|M|L|T|C|Z)\s*(?P<num>\d+(?:\.\d+)?)$", re.I)
_OP_RE = re.compile(r"^(A\(|AN\(|O\(|ON\(|X\(|XN\(|==[IDR]|<>[IDR]|>=[IDR]|<=[IDR]|>[IDR]|<[IDR]|[+\-*/][IDR]?|[A-Za-z]+|=|\))\s*(.*)$")

_BOOL_IN = {"A": False, "AN": True, "O": False, "ON": True}
_BOOL_OUT = {"=": "coil", "S": "scoil", "R": "rcoil"}
_GERMAN = {"U": "A", "UN": "AN", "UC": "UC", "SPA": "JU", "E": "I", "AW": "AW"}


def looks_like_awl(name: str, data: bytes) -> bool:
    lower = name.lower()
    if lower.endswith(".awl"):
        return True
    head = data[:3000].decode("latin-1", "ignore").upper()
    return lower.endswith((".txt", ".src")) and any(
        k in head for k in ("ORGANIZATION_BLOCK", "FUNCTION_BLOCK", "DATA_BLOCK", "\nNETWORK")
    )


def looks_like_symbols(name: str, data: bytes) -> bool:
    return name.lower().endswith((".sdf", ".asc", ".seq", ".sym"))


def _text(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", "ignore")


def norm_address(raw: str) -> str:
    """``I      0.0`` -> ``I0.0``; ``E 0.0`` (German) -> ``I0.0``; DB accesses are kept."""
    text = re.sub(r"\s+", "", raw or "").upper()
    if not text:
        return ""
    m = _ABS_RE.match(text)
    if m:
        area = {"E": "I", "A": "Q", "PE": "PI", "PA": "PQ", "Z": "C"}.get(m["area"].upper(), m["area"].upper())
        return f"{area}{m['num']}"
    return text


# ---------------------------------------------------------------- symbol table

def parse_symbols(files: dict[str, bytes]) -> list[dict]:
    out: dict[str, dict] = {}
    for name, data in files.items():
        for row in _symbol_rows(_text(data)):
            sym = row["name"]
            if sym and sym not in out:
                out[sym] = row
    return list(out.values())


_FIXED_OPERAND = re.compile(r"^\s*[A-Za-z]{1,4}\s+[\d.]+\s*$")


def _symbol_rows(text: str) -> list[dict]:
    rows: list[dict] = []
    for raw in text.splitlines():
        line = raw.rstrip("\r\n")
        if not line.strip():
            continue
        if line.startswith("126,") and _FIXED_OPERAND.match(line[28:40]):
            # SIMATIC Manager .asc/.sdf export is fixed width: name 24, operand 12, data type 10, comment
            parts = [line[4:28].strip(), line[28:40].strip(), line[40:50].strip(), line[50:].strip()]
            if len(line) <= 50:
                parts = parts[:3]
        elif line.startswith("126,"):  # comma separated variant: 126,name,address,type,..., comment
            parts = [p.strip() for p in next(csv.reader([line[4:]], skipinitialspace=True), [])]
        elif "\t" in line:
            parts = [p.strip().strip('"') for p in line.split("\t")]
        else:
            try:
                parts = [p.strip() for p in next(csv.reader([line], skipinitialspace=True), [])]
            except csv.Error:
                continue
        if len(parts) < 2:
            continue
        name, address = parts[0], parts[1]
        if name.lower() in {"symbol", "name"} and address.lower() in {"address", "operand", "adresse"}:
            continue
        rows.append({
            "name": name,
            "address": norm_address(address),
            "datatype": parts[2].upper() if len(parts) > 2 else "",
            "comment": (parts[-1] if len(parts) > 3 else "").strip(),
        })
    return [r for r in rows if r["name"] and r["address"]]


# ---------------------------------------------------------------- AWL parsing

def _split_comment(line: str) -> tuple[str, str]:
    in_str = False
    for i, ch in enumerate(line):
        if ch == '"':
            in_str = not in_str
        elif ch == "/" and not in_str and line[i : i + 2] == "//":
            return line[:i].rstrip(), line[i + 2 :].strip()
    return line.rstrip(), ""


class _Symbols:
    def __init__(self, rows: list[dict]):
        self.by_name = {r["name"]: r for r in rows}
        self.by_addr = {r["address"]: r for r in rows}

    def resolve(self, operand: str) -> dict:
        """Operand text -> {name, address, comment}."""
        raw = operand.strip().rstrip(";").strip()
        if not raw:
            return {"name": "", "address": "", "comment": ""}
        if raw.startswith('"'):
            end = raw.find('"', 1)
            sym = raw[1:end] if end > 0 else raw.strip('"')
            tail = raw[end + 1 :] if end > 0 else ""
            row = self.by_name.get(sym)
            if row and not tail:
                return {"name": sym, "address": row["address"], "comment": row["comment"]}
            return {"name": sym + tail, "address": "", "comment": ""}
        address = norm_address(raw)
        row = self.by_addr.get(address)
        if row:
            return {"name": row["name"], "address": address, "comment": row["comment"]}
        return {"name": raw if raw.startswith("#") else address or raw, "address": address if _ABS_RE.match(address) or address.startswith("DB") else "", "comment": ""}


def _parse_op(text: str) -> tuple[str, str] | None:
    text = text.strip()
    if not text:
        return None
    m = _OP_RE.match(text)
    if not m:
        return None
    op = m.group(1).upper()
    return _GERMAN.get(op, op), m.group(2).strip()


def parse_awl(text: str, symbols: _Symbols) -> list[dict]:
    """AWL source text -> IR blocks."""
    blocks: list[dict] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        head, _ = _split_comment(lines[i].strip())
        m = _BLOCK_RE.match(head)
        if not m:
            i += 1
            continue
        kind_word, ident = m.group(1).upper(), m.group(2).strip()
        body: list[str] = []
        i += 1
        while i < len(lines) and not _END_RE.match(lines[i].strip()):
            body.append(lines[i])
            i += 1
        i += 1
        block = _build_block(kind_word, ident, body, symbols)
        if block:
            blocks.append(block)
    return blocks


def _block_identity(kind_word: str, ident: str, symbols: "_Symbols | None" = None) -> tuple[str, str]:
    ident = ident.strip()
    if ident.startswith('"'):
        end = ident.find('"', 1)
        sym = ident[1:end] if end > 0 else ident.strip('"')
        row = symbols.by_name.get(sym) if symbols else None
        if row and re.match(r"^(OB|FB|FC|DB|UDT|SFB|SFC)\d+$", row["address"]):
            return row["address"], sym  # symbolic source: take the block number from the symbol table
        return sym, sym
    m = _BLOCK_NUM_RE.match(ident.split(":")[0].strip())
    if m:
        key = f"{m.group(1).upper()}{m.group(2)}"
        return key, key
    return ident, ident


def _build_block(kind_word: str, ident: str, body: list[str], symbols: _Symbols) -> dict | None:
    key, name = _block_identity(kind_word, ident, symbols)
    title = ""
    interface: list[str] = []
    net_lines: list[str] = []
    in_code = False
    in_iface = False
    for raw in body:
        stripped = raw.strip()
        code, _ = _split_comment(stripped)
        up = code.upper()
        if not in_code:
            if up == "BEGIN":
                in_code = True
                continue
            if up.startswith("TITLE") and "=" in code:
                title = code.split("=", 1)[1].strip().strip('"')
                continue
            if re.match(r"^(VAR_INPUT|VAR_OUTPUT|VAR_IN_OUT|VAR_TEMP|VAR|STRUCT)\b", up):
                in_iface = True
            if in_iface and code:
                interface.append(code)
            if re.match(r"^END_(VAR|STRUCT)\b", up):
                in_iface = False
            continue
        net_lines.append(raw)
    kind = "DB" if kind_word == "DATA_BLOCK" else "STL"
    block = {
        "key": key,
        "name": name,
        "kind": kind,
        "title": title,
        "layout_source": "exact",
        "interface": interface,
        "networks": [],
    }
    if kind == "DB":
        block["networks"] = [_db_network(interface, net_lines)]
        return block
    block["networks"] = _parse_networks(net_lines, symbols)
    if not block["networks"]:
        block["networks"] = [{"index": 1, "number": 1, "title": title or name, "kind": "empty", "branches": [[]], "output": []}]
    return block


def _db_network(interface: list[str], net_lines: list[str]) -> dict:
    text = [ln.strip() for ln in interface if ln.strip()] + [ln.strip() for ln in net_lines if ln.strip()]
    return {"index": 1, "number": 1, "title": "Data block", "kind": "logic", "stl": [], "data": text[:200],
            "branches": [[]], "output": []}


def _parse_networks(lines: list[str], symbols: _Symbols) -> list[dict]:
    nets: list[dict] = []
    cur: dict | None = None
    pending: dict | None = None
    for raw in lines:
        stripped = raw.strip()
        if not stripped:
            continue
        if re.match(r"^NETWORK\b", stripped, re.I):
            cur = {"index": len(nets) + 1, "number": len(nets) + 1, "title": "", "comment": "", "stl": []}
            nets.append(cur)
            continue
        if cur is None:
            cur = {"index": 1, "number": 1, "title": "", "comment": "", "stl": []}
            nets.append(cur)
        if re.match(r"^TITLE\s*=", stripped, re.I):
            cur["title"] = stripped.split("=", 1)[1].strip()
            continue
        code, comment = _split_comment(stripped)
        if not code:
            if comment and not cur["stl"]:
                cur["comment"] = (cur["comment"] + " " + comment).strip()
            continue
        if pending is not None:  # continuation lines of CALL FC n ( IN := x, ... )
            pending["operand"] += " " + code
            if pending["operand"].count("(") <= pending["operand"].count(")"):
                pending = None
            continue
        label = ""
        m = re.match(r"^([A-Za-z_]\w{0,3}):\s*(.*)$", code)
        if m and not code.upper().startswith(("A:", "O:")):
            label, code = m.group(1), m.group(2)
        for part in [p for p in code.split(";") if p.strip()]:
            parsed = _parse_op(part)
            if not parsed:
                continue
            op, operand = parsed
            res = symbols.resolve(operand) if operand else {"name": "", "address": "", "comment": ""}
            cur["stl"].append({
                "op": op,
                "operand": operand,
                "name": res["name"],
                "address": res["address"],
                "comment": comment or res["comment"],
                "label": label,
            })
            comment = ""
            label = ""
            last = cur["stl"][-1]
            if op in {"CALL", "UC", "CC"} and last["operand"].count("(") > last["operand"].count(")"):
                pending = last
    for net in nets:
        _convert(net)
        net["kind"] = "logic" if net["stl"] else ("comment" if net["comment"] or net["title"] else "empty")
        if net["kind"] == "comment":
            net["text"] = (net["title"] + " " + net["comment"]).strip()
        net.setdefault("title", "")
    return nets


# ---------------------------------------------------------------- boolean conversion

def _contact(stmt: dict) -> dict:
    return {
        "op": "contact",
        "name": stmt["name"] or stmt["operand"],
        "tag": stmt["name"] or stmt["operand"],
        "address": stmt["address"],
        "nc": _BOOL_IN[stmt["op"]],
        "description": stmt["comment"],
    }


def _convert(net: dict) -> None:
    stl = net["stl"]
    net["branches"] = [[]]
    net["output"] = []
    net["summary"] = []
    if not stl:
        return
    chains: list[list[dict]] = []
    outputs: list[dict] = []
    ok = True
    for st in stl:
        op = st["op"]
        if op in _BOOL_IN:
            if outputs:  # logic after an assignment = a second expression; keep as text only
                ok = False
                break
            if op in {"O", "ON"} and not st["operand"]:
                chains.append([])
                continue
            if op in {"O", "ON"} or not chains:
                chains.append([])
            chains[-1].append(_contact(st))
        elif op in _BOOL_OUT:
            if not any(chains):
                ok = False
                break
            outputs.append({
                "op": _BOOL_OUT[op],
                "name": st["name"] or st["operand"],
                "tag": st["name"] or st["operand"],
                "address": st["address"],
                "description": st["comment"],
            })
        else:
            ok = False
            break
    if ok and outputs:
        net["branches"] = [c for c in chains if c] or [[]]
        net["output"] = outputs
        cond = " OR ".join(
            "(" + " AND ".join(("NOT " if c["nc"] else "") + c["name"] for c in chain) + ")"
            if len(chain) > 1 else (("NOT " if chain[0]["nc"] else "") + chain[0]["name"])
            for chain in net["branches"]
        )
        for out in outputs:
            verb = {"coil": "=", "scoil": "is set when", "rcoil": "is reset when"}[out["op"]]
            net["summary"].append(f"{out['name']} {verb} {cond}" if out["op"] != "coil" else f"{out['name']} = {cond}")
        net["layout"] = "boolean"
        return
    # Not a plain Boolean expression: keep a readable statement list.
    net["layout"] = "stl"
    net["output"] = [
        {"op": "call", "name": st["operand"], "block": st["operand"]} if st["op"] in {"CALL", "UC", "CC"} else
        {"op": "calc", "name": _fmt(st), "block": _fmt(st)}
        for st in stl if st["op"] in {"=", "S", "R", "T", "CALL", "UC", "CC"}
    ]
    net["summary"] = [_fmt(st) for st in stl]


def _fmt(st: dict) -> str:
    label = st["name"] or st["operand"]
    addr = f" ({st['address']})" if st["address"] and st["address"] != label else ""
    text = f"{st['op']} {label}{addr}".strip()
    return text + (f"  // {st['comment']}" if st["comment"] else "")


# ---------------------------------------------------------------- entry points

def ir_from_step7(awl_files: dict[str, bytes], symbol_files: dict[str, bytes]) -> dict:
    rows = parse_symbols(symbol_files)
    symbols = _Symbols(rows)
    ir = logic_ir.empty_ir(vendor="step7", format="step7_source", source="step7_awl")
    blocks: list[dict] = []
    for name, data in sorted(awl_files.items()):
        for block in parse_awl(_text(data), symbols):
            block["file"] = name
            blocks.append(block)
    ir["blocks"] = blocks
    ir["tags"] = rows[:8000]
    return ir


def import_files(members: list[tuple[str, bytes]], detection: Detection) -> ImportResult:
    files: dict[str, dict[str, bytes]] = {"xml": {}, "pack": {}, "project": {}}
    awl: dict[str, bytes] = {}
    syms: dict[str, bytes] = {}
    skipped: list[str] = []
    for name, data in members:
        base = Path(name.replace("\\", "/")).name
        if not base or base.startswith("."):
            continue
        if looks_like_awl(base, data):
            awl[base] = data
            files["project"][base] = data
        elif looks_like_symbols(base, data):
            syms[base] = data
            files["project"][base] = data
        else:
            skipped.append(base)
    if not awl:
        return ImportResult(
            ok=False,
            detection=detection,
            skipped=skipped,
            message=(
                "No STEP 7 block source (.awl) found. In SIMATIC Manager select the blocks, "
                "choose Generate Source, and export the symbol table (.sdf or .asc)."
            ),
        )
    try:
        ir = ir_from_step7(awl, syms)
    except Exception as exc:  # noqa: BLE001
        return ImportResult(ok=False, detection=detection, files=files, skipped=skipped,
                            message=f"STEP 7 source could not be read ({exc}).")
    n_blocks = len(ir["blocks"])
    n_nets = sum(len(b["networks"]) for b in ir["blocks"])
    note = "" if syms else " No symbol table was included, so operands show absolute addresses only."
    return ImportResult(
        ok=n_blocks > 0,
        detection=detection,
        files=files,
        ir=ir,
        skipped=skipped,
        message=f"STEP 7 source imported ({n_blocks} blocks, {n_nets} networks, {len(ir['tags'])} symbols).{note}"
        if n_blocks else "The .awl file holds no blocks.",
    )
