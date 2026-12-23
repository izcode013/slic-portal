"""Symbol search and "where used" for an imported program (read-only, works on the stored logic IR).

The technician's routine: look a name up in the symbol table, read its address (e.g. M 4.1), then find the
logic that uses that address.  ``search`` does both steps.  It only reads the IR; it never touches a PLC.

Honesty rules: a use is reported only when a decoded statement names exactly that address or symbol.  Blocks
whose logic is not (fully) available - know-how protected, or only partly decoded - are listed separately so
the result is never mistaken for a complete cross-reference.
"""
from __future__ import annotations

import re

_WRITE_OPS = {"=", "S", "R", "T", "FP", "FN", "SP", "SF", "SD", "SS", "SE", "CU", "CD"}
_AREA_ALIASES = {"E": "I", "A": "Q", "PE": "PI", "PA": "PQ"}
_ADDR = re.compile(r"^(DB\d+\.DB[XBWD]|DI[XBWD]|[A-Z]{1,2}[XBWD]?)\s*(\d+)(?:\.(\d))?$")
MAX_SYMBOLS = 25
MAX_USES_PER_SYMBOL = 300


def norm_address(text: str) -> str:
    """'M 4.1' / 'm4.1' / 'Q 251.5' -> 'M4.1' / 'Q251.5' (German E/A mapped to I/Q); '' if not an address."""
    t = re.sub(r"\s+", "", str(text or "")).upper()
    if not t:
        return ""
    if t.startswith("DI") and "." in t and t[2:3].isdigit() and "DB" in t[2:]:
        t = "DB" + t[2:]  # DI495.DBB5 (the same data block opened as instance DB) is DB495.DBB5
    if t.startswith("DB") and "." in t and "DB" in t[2:]:  # DB30.DBX0.0 keeps its form
        return t
    m = re.match(r"^([A-Z]+?)(\d.*)$", t)
    if not m:
        return t
    area, rest = m.groups()
    prefix = area
    for ger, eng in _AREA_ALIASES.items():
        if area == ger:
            prefix = eng
    return prefix + rest


def _blocks(ir: dict) -> list[dict]:
    return [b for b in (ir or {}).get("blocks") or [] if isinstance(b, dict)]


def _block_state(block: dict) -> str:
    """'full' | 'partial' | 'protected' - how much of this block's logic is available to search."""
    if block.get("protected"):
        return "protected"
    if block.get("kind") != "STL":
        return "full"
    parse = block.get("parse") or {}
    if block.get("layout_source") == "decoded_mc7" or parse.get("complete") is True:
        return "full"
    if block.get("layout_source") == "approximate":
        return "partial"
    return "full"


def find_symbols(ir: dict, query: str, limit: int = MAX_SYMBOLS) -> list[dict]:
    q = (query or "").strip()
    if not q:
        return []
    ql = q.lower()
    addr_q = norm_address(q)
    exact, partial = [], []
    for tag in (ir or {}).get("tags") or []:
        if not isinstance(tag, dict):
            continue
        name = str(tag.get("name") or "")
        addr = norm_address(tag.get("address") or "")
        row = {"name": name, "address": tag.get("address") or "", "datatype": tag.get("datatype") or "",
               "comment": tag.get("comment") or ""}
        if name.lower() == ql or (addr and addr == addr_q):
            exact.append(row)
        elif ql in name.lower() or ql in str(row["comment"]).lower():
            partial.append(row)
    return (exact + partial)[:limit]


def _uses(ir: dict, address: str, name: str) -> list[dict]:
    want = norm_address(address)
    uses: list[dict] = []
    for block in _blocks(ir):
        for net in block.get("networks") or []:
            for st in net.get("stl") or []:
                st_addr = norm_address(st.get("address") or st.get("operand") or "")
                hit = (want and st_addr == want) or (name and st.get("name") == name)
                if not hit:
                    # call parameters: CALL FB20 (DW_OnOut := "DW_On")
                    for arg in st.get("args") or []:
                        a_op = str(arg.get("operand") or arg.get("value") or "")
                        a_addr = norm_address(a_op.strip('"'))
                        if (want and a_addr == want) or (name and a_op.strip('"') == name):
                            uses.append({
                                "block": block.get("key") or block.get("name") or "",
                                "block_name": block.get("name") or "",
                                "network": net.get("number"), "title": net.get("title") or "",
                                "op": "CALL", "access": "write" if str(arg.get("dir")).upper() in ("OUT", "IN_OUT") else "read",
                                "text": f"CALL {str(st.get('operand') or '').split(' (')[0]} ({arg.get('param')} := {a_op})",
                            })
                    continue
                op = str(st.get("op") or "")
                uses.append({
                    "block": block.get("key") or block.get("name") or "",
                    "block_name": block.get("name") or "",
                    "network": net.get("number"),
                    "title": net.get("title") or "",
                    "op": op,
                    "access": "write" if op in _WRITE_OPS else "read",
                    "text": f"{op} {st.get('operand') or ''}".strip(),
                })
                if len(uses) >= MAX_USES_PER_SYMBOL:
                    return uses
    return uses


def _by_block(uses: list[dict]) -> list[dict]:
    """[{block, block_name, networks:[3, 10], count}] in first-use order, for filtering a block list."""
    order: dict[str, dict] = {}
    for u in uses:
        row = order.setdefault(u["block"], {"block": u["block"], "block_name": u["block_name"], "networks": [], "count": 0})
        row["count"] += 1
        if u["network"] not in row["networks"]:
            row["networks"].append(u["network"])
    return list(order.values())


def search(ir: dict | None, query: str) -> dict:
    ir = ir or {}
    blocks = _blocks(ir)
    states = {b.get("key") or b.get("name") or "": _block_state(b) for b in blocks}
    limited = sorted(k for k, v in states.items() if v != "full" and k)
    results = []
    for sym in find_symbols(ir, query):
        uses = _uses(ir, sym["address"], sym["name"])
        results.append({**sym, "uses": uses, "use_count": len(uses), "blocks": _by_block(uses),
                        "truncated": len(uses) >= MAX_USES_PER_SYMBOL})
    # a bare address typed in (e.g. "M 4.1") that is not in the symbol table still gets its uses
    addr_q = norm_address(query)
    if not results and _ADDR.match(addr_q):
        uses = _uses(ir, addr_q, "")
        results.append({"name": "", "address": addr_q, "datatype": "", "comment": "(no symbol)",
                        "uses": uses, "use_count": len(uses), "truncated": False})
    return {
        "query": query,
        "results": results,
        "matching_blocks": _by_block([u for r in results for u in r["uses"]]),
        "blocks_total": len(blocks),
        "blocks_searchable": sum(1 for v in states.values() if v == "full"),
        "blocks_limited": [{"block": k, "state": states[k]} for k in limited],
        "complete": not limited,
        "note": ("" if not limited else
                 "Some blocks are protected or only partly decoded, so their logic is not searched. "
                 "A symbol can be used there even if it is not listed here."),
    }


def usage_index(ir: dict | None) -> dict:
    """Where every address / symbol name is used, built in ONE pass over the program (for the Program tags list).

    {"a": {normalised address: {block_key: [network numbers]}}, "n": {symbol name: {...}}, "names": {block_key: block name}}
    Same matching rules as _uses (statement operand, statement name, call arguments), without the per-symbol cap."""
    addr: dict[str, dict] = {}
    name: dict[str, dict] = {}
    names: dict[str, str] = {}

    def add(table: dict, key: str, bkey: str, num) -> None:
        nets = table.setdefault(key, {}).setdefault(bkey, [])
        if num not in nets:
            nets.append(num)

    for block in _blocks(ir or {}):
        bkey = block.get("key") or block.get("name") or ""
        names[bkey] = block.get("name") or ""
        for net in block.get("networks") or []:
            num = net.get("number")
            for st in net.get("stl") or []:
                a = norm_address(st.get("address") or st.get("operand") or "")
                if a:
                    add(addr, a, bkey, num)
                if st.get("name"):
                    add(name, st["name"], bkey, num)
                for arg in st.get("args") or []:
                    op = str(arg.get("operand") or arg.get("value") or "").strip('"')
                    if op:
                        a2 = norm_address(op)
                        if a2:
                            add(addr, a2, bkey, num)
                        add(name, op, bkey, num)
    return {"a": addr, "n": name, "names": names}


def used_in(index: dict, address: str, name: str, max_blocks: int = 6, max_nets: int = 8) -> dict | None:
    """Compact where-used for one tag from usage_index: {count, blocks:[{block, block_name, networks, more}], more_blocks}."""
    merged: dict[str, list] = {}
    a = norm_address(address)
    for table, key in ((index["a"], a), (index["n"], name)):
        if not key:
            continue
        for bkey, nets in (table.get(key) or {}).items():
            cur = merged.setdefault(bkey, [])
            cur.extend(n for n in nets if n not in cur)
    if not merged:
        return None
    blocks = []
    for bkey, nets in list(merged.items())[:max_blocks]:
        nets = sorted(n for n in nets if n is not None) or nets
        blocks.append({"block": bkey, "block_name": index["names"].get(bkey, ""), "networks": nets[:max_nets],
                       "more": max(0, len(nets) - max_nets)})
    return {"count": len(merged), "blocks": blocks, "more_blocks": max(0, len(merged) - max_blocks)}
