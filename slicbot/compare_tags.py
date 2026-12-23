"""Compare the addresses battleship logs for a PLC with the tags named in its uploaded program.  Read-only.

Each logged address ends up in one group:
  matched       a program tag has exactly this address
  inside_tag    the address is part of a bigger program tag (a REAL or DINT covers two registers, e.g. %R00796-797)
  not_in_program  the program neither names nor uses this address (an HMI, drive or system register, or unused)
Program tags with no logged address are 'offline' (battleship is not sending them)."""
from __future__ import annotations

import re

from slicbot.xref import norm_address

_WIDE = {"REAL": 2, "DINT": 2, "UDINT": 2, "DWORD": 2, "TIME": 2, "LREAL": 4, "LINT": 4}
_REG = re.compile(r"^(%[A-Z]+)0*(\d+)$")


def _split(addr: str) -> tuple[str, int] | None:
    m = _REG.match(addr or "")
    return (m.group(1), int(m.group(2))) if m else None


def width(tag: dict) -> int:
    dt = str(tag.get("datatype") or tag.get("type") or "").upper().split()[0:1]
    return _WIDE.get(dt[0] if dt else "", 1)


def area_of(addr: str) -> str:
    s = _split(addr)
    if s:
        return s[0]
    m = re.match(r"^([A-Z]+)", addr or "")
    return m.group(1) if m else "?"


def compare(logged: dict[str, float | None], tags: list[dict]) -> dict:
    """logged: normalised address -> last value.  tags: the program's tag list (name, address, datatype)."""
    by_addr: dict[str, dict] = {}
    spans: dict[tuple[str, int], dict] = {}
    for t in tags:
        a = norm_address(t.get("address") or "")
        if not a:
            continue
        by_addr.setdefault(a, t)
        s = _split(a)
        if s:
            for k in range(1, width(t)):
                spans.setdefault((s[0], s[1] + k), t)
    rows, seen = [], set()
    for addr in sorted(logged):
        val = logged[addr]
        t = by_addr.get(addr)
        if t:
            seen.add(addr)
            rows.append({"address": addr, "value": val, "group": "matched", "program_tag": t.get("name") or "", "note": ""})
            continue
        s = _split(addr)
        inside = spans.get((s[0], s[1])) if s else None
        if inside:
            rows.append({"address": addr, "value": val, "group": "inside_tag", "program_tag": inside.get("name") or "",
                         "note": f"part of {inside.get('address')} ({inside.get('datatype') or 'multi-register'})"})
        else:
            rows.append({"address": addr, "value": val, "group": "not_in_program", "program_tag": "", "note": ""})
    offline = [t for t in tags if norm_address(t.get("address") or "") and norm_address(t["address"]) not in logged]
    areas: dict[str, dict] = {}
    for r in rows:
        a = areas.setdefault(area_of(r["address"]), {"logged": 0, "matched": 0, "inside_tag": 0, "not_in_program": 0, "program_tags": 0, "offline": 0})
        a["logged"] += 1
        a[r["group"]] += 1
    for t in tags:
        a = areas.setdefault(area_of(norm_address(t.get("address") or "")), {"logged": 0, "matched": 0, "inside_tag": 0, "not_in_program": 0, "program_tags": 0, "offline": 0})
        a["program_tags"] += 1
    for t in offline:
        areas[area_of(norm_address(t["address"]))]["offline"] += 1
    return {"rows": rows, "areas": areas, "offline": offline,
            "totals": {"logged": len(rows), "program_tags": len(tags),
                       **{g: sum(1 for r in rows if r["group"] == g) for g in ("matched", "inside_tag", "not_in_program")},
                       "offline": len(offline)}}
