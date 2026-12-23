"""Siemens STEP 7 Classic *project folder* (SIMATIC Manager archive: ombstx / YDBs / hOmSave7 ...).

The project database is plain dBase (``.DBF`` + ``.DBT`` memo files). Read-only. What it gives:

* the **symbol table** (``YDBs/<n>/SYMLIST.DBF``): every symbol with its address, type and comment;
* the **block list** (``ombstx/offline/<n>/BAUSTEIN.DBF`` + ``SUBBLK.DBF/.DBT``): OB / FB / FC / DB /
  UDT with their symbolic names;
* every block's **declaration text** (inputs, outputs, static, temp, with comments) and each
  data block's **layout** (name, type and absolute address such as ``DB375.DBD16``), so live
  values can be matched to names;
* block code is stored as MC7 machine code. It is NOT decoded here (see ``logic_decoded``):
  those blocks are flagged "approximate" and the bot is told so. Exporting the sources
  (Generate Source, ``.awl``) gives the full logic through ``step7.py``.
"""
from __future__ import annotations

import re
import struct
from pathlib import Path

from slicbot import logic_ir
from slicbot.importers import mc7, step7 as _step7
from slicbot.importers.base import Detection, ImportResult

IMPORTER_VERSION = "5"

KEEP = ("baustein.dbf", "baustein.dbt", "subblk.dbf", "subblk.dbt", "symlist.dbf", "bstcntof.dbf")

# Instance data of the standard timer / counter blocks (interface as in the generated instance DBs).
_SYSTEM_FBS = {
    "SFB0": "CU:BOOL;R:BOOL;PV:INT;Q:BOOL;CV:INT;CUO:BOOL",
    "SFB1": "CD:BOOL;LD:BOOL;PV:INT;Q:BOOL;CV:INT;CDO:BOOL",
    "SFB2": "CU:BOOL;CD:BOOL;R:BOOL;LD:BOOL;PV:INT;QU:BOOL;QD:BOOL;CV:INT;CUO:BOOL;CDO:BOOL",
    "SFB3": "IN:BOOL;PT:TIME;Q:BOOL;ET:TIME;STATE:BYTE;STIME:TIME;ATIME:TIME",
    "SFB4": "IN:BOOL;PT:TIME;Q:BOOL;ET:TIME;STATE:BYTE;STIME:TIME;ATIME:TIME",
    "SFB5": "IN:BOOL;PT:TIME;Q:BOOL;ET:TIME;STATE:BYTE;STIME:TIME;ATIME:TIME",
}


def _system_fb_items() -> dict[str, list[dict]]:
    out = {}
    for key, spec in _SYSTEM_FBS.items():
        out[key] = [{"section": "VAR", "name": f.split(":")[0], "type": f.split(":")[1], "comment": ""}
                    for f in spec.split(";")]
    return out


# BAUSTEIN.TYP -> (label, text sub-block type)
_TYPES = {
    8: ("OB", 3),
    14: ("FB", 4),
    12: ("FC", 5),
    10: ("DB", 6),
    0: ("UDT", 1),
    13: ("SFC", None),
    15: ("SFB", None),
    27: ("VAT", None),
}

_SIZES = {
    "BYTE": 1, "CHAR": 1, "INT": 2, "WORD": 2, "S5TIME": 2, "DATE": 2,
    "DINT": 4, "DWORD": 4, "REAL": 4, "TIME": 4, "TIME_OF_DAY": 4, "TOD": 4,
    "DATE_AND_TIME": 8, "DT": 8,
}
_SUFFIX = {1: "B", 2: "W", 4: "D"}


# ------------------------------------------------------------------ dBase

def read_dbf(data: bytes) -> list[dict[str, bytes]]:
    if len(data) < 32:
        return []
    count = struct.unpack("<I", data[4:8])[0]
    header_len, rec_len = struct.unpack("<HH", data[8:12])
    fields: list[tuple[str, int]] = []
    pos = 32
    while pos < len(data) and data[pos] != 0x0D:
        fields.append((data[pos : pos + 11].split(b"\0")[0].decode("latin-1"), data[pos + 16]))
        pos += 32
    rows: list[dict[str, bytes]] = []
    for i in range(count):
        rec = data[header_len + i * rec_len : header_len + (i + 1) * rec_len]
        if len(rec) < rec_len:
            break
        if rec[:1] == b"*":
            continue
        row: dict[str, bytes] = {}
        at = 1
        for name, length in fields:
            row[name] = rec[at : at + length]
            at += length
        rows.append(row)
    return rows


def _int(value: bytes) -> int:
    value = value.strip()
    return int(value) if value.isdigit() else 0


def _txt(value: bytes) -> str:
    return value.decode("latin-1", "ignore").replace("\0", "").strip()


def _memo_text(dbt: bytes, pointer: bytes, length: int) -> str:
    ptr = _int(pointer)
    if not ptr or length <= 0:
        return ""
    chunk = dbt[ptr * 512 : ptr * 512 + length + 8]
    if len(chunk) < 8 or chunk[:2] != b"\xff\xff":
        return ""
    total = struct.unpack("<I", chunk[4:8])[0]
    return chunk[8:total].decode("latin-1", "ignore").replace("\r\n", "\n").replace("\x00", "")


def _memo_bytes(dbt: bytes, pointer: bytes, length: int) -> bytes:
    ptr = _int(pointer)
    if not ptr or length <= 0:
        return b""
    chunk = dbt[ptr * 512 : ptr * 512 + length + 8]
    if len(chunk) < 8 or chunk[:2] != b"\xff\xff":
        return b""
    return chunk[8 : 8 + length]


_CODE_SUBBLOCK = {"OB": 8, "FB": 14, "FC": 12}
_COMMENT_SUBBLOCK = {"OB": 17, "FB": 18, "FC": 19}  # network titles/comments, one record per network


def _arg_text(arg: dict, sym_addr: dict, sym_by_block: dict) -> str:
    symbol = re.sub(r"^DI(\d+\.)", r"DB\1", arg.get("symbol", ""))
    sym = sym_addr.get(symbol)
    if not sym:
        return arg["operand"]
    name = sym["name"]
    m = re.match(r"^DB(\d+)\.(.+)$", name)
    if m and f"DB{m.group(1)}" in sym_by_block:
        return f'"{sym_by_block[f"DB{m.group(1)}"]}".{m.group(2)}'
    return name if re.search(r"[.\"#]", name) else f'"{name}"'


def _stl_from_decode(res: dict, sym_addr: dict, sym_by_block: dict, only_calls: bool = False,
                     with_offsets: bool = False) -> list[dict]:
    labels = res["labels"]
    out: list[dict] = []
    for st in res["statements"]:
        op = st["op"]
        if only_calls and op != "CALL":
            continue
        operand, name, address = st["operand"], "", ""
        if op == "CALL":
            blk = f"{st['call']}{st['number']}"
            parts = [sym_by_block.get(blk, blk)]
            if st["call"] == "FB" and "instance" in st:
                parts.append(sym_by_block.get(f"DB{st['instance']}", f"DB{st['instance']}"))
            name = ", ".join(f'"{p}"' if not re.match(r"^(FB|FC|DB)\d+$", p) else p for p in parts)
            address = operand
            if st.get("multi"):
                operand = st["operand"]
            if st.get("args"):
                operand = f"{operand} (" + ", ".join(
                    f"{a['param']} := {_arg_text(a, sym_addr, sym_by_block)}" for a in st["args"]) + ")"
        elif st.get("symbol"):
            address = st["symbol"]
            sym = sym_addr.get(st["symbol"])
            name = sym["name"] if sym else ""
            m = re.match(r"^DB(\d+)\.(.+)$", name)
            if m and f"DB{m.group(1)}" in sym_by_block:
                name = f'"{sym_by_block[f"DB{m.group(1)}"]}".{m.group(2)}'
        elif op == "??":
            name = ""
        out.append({"op": op, "operand": operand, "name": name, "address": address,
                    "comment": "", "label": labels.get(st["offset"], "")})
        if op == "CALL" and st.get("args"):
            out[-1]["args"] = [{"param": a["param"], "dir": a["dir"], "value": _arg_text(a, sym_addr, sym_by_block),
                                "operand": a["operand"]} for a in st["args"]]
        if with_offsets:
            out[-1]["_off"] = st["offset"]
    return out


def block_context(items: list[dict], layout: "_Layout", is_fb: bool = False) -> tuple[list, dict, dict]:
    """Parameter names, temp-variable and static-variable offsets of a code block (names for the decoder)."""
    params = [i["name"] for i in items
              if i["section"] in ("VAR_INPUT", "VAR_OUTPUT", "VAR_IN_OUT") and "." not in i["name"]]
    temps: dict[int, tuple[str, int]] = {}
    laid, _ = layout.layout([i for i in items if i["section"] == "VAR_TEMP"])
    for it in laid:
        if it.get("bit") is not None:
            temps[(it["offset"], it["bit"])] = (it["name"], 0)
        elif it["size"]:
            temps[it["offset"]] = (it["name"], it["size"])
    statics: dict = {}
    if is_fb:
        order = {"VAR_INPUT": 0, "VAR_OUTPUT": 1, "VAR_IN_OUT": 2, "VAR": 3}
        inst = sorted((i for i in items if i["section"] in order), key=lambda i: order[i["section"]])
        laid_fb, _ = layout.layout(inst)
        for it in laid_fb:
            if it.get("bit") is not None:
                statics[(it["offset"], it["bit"])] = (it["name"], 0)
            elif it["section"] == "VAR_IN_OUT" and it["size"] == 6:  # pointer slot: the access width is that of the pointed-to value
                statics[it["offset"]] = (it["name"], -1)
                statics[(it["offset"], 0)] = (it["name"], 0)
            elif it["size"]:
                statics[it["offset"]] = (it["name"], it["size"])
            m = re.match(r"^(FB|SFB)\s*(\d+)$", it["type"].strip(), re.I)
            if m:  # members of a multi-instance: #ton0.Q (the instance itself stays reachable as ("inst", offset))
                statics[("inst", it["offset"])] = (it["name"], it["size"])
                members = sorted((i for i in layout.members_of(f"{m.group(1).upper()}{m.group(2)}") if "." not in i["name"]),
                                 key=lambda i: order.get(i.get("section", "VAR"), 3))
                inner, _ = layout.layout(members, start=it["offset"])
                for mem in inner:
                    nm = f"{it['name']}.{mem['name']}"
                    if mem.get("bit") is not None:
                        statics[(mem["offset"], mem["bit"])] = (nm, 0)
                    elif mem["size"]:
                        statics[mem["offset"]] = (nm, mem["size"])
    return params, temps, statics


def callee_info(items: list[dict], layout: "_Layout", is_fb: bool) -> dict:
    """What a caller needs to name call parameters: declaration order, types and instance offsets."""
    order = [(i["name"], i["section"], i["type"]) for i in items
             if i["section"] in ("VAR_INPUT", "VAR_OUTPUT", "VAR_IN_OUT") and "." not in i["name"]]
    if is_fb and not order:  # system blocks list every member as VAR
        order = [(i["name"], i["section"], i["type"]) for i in items if "." not in i["name"]]
    info = {"order": order, "statics": {}}
    if is_fb:
        info["statics"] = block_context(items, layout, True)[2]
    return info


def _u16_table(blob: bytes) -> list[int] | None:
    """``<count:u16> <count x u16>`` little-endian table used in the ADDINFO memos; None if malformed."""
    if len(blob) < 2:
        return None
    n = int.from_bytes(blob[:2], "little")
    if n == 0 or len(blob) < 2 + 2 * n:
        return None
    return [int.from_bytes(blob[2 + 2 * i:4 + 2 * i], "little") for i in range(n)]


def network_table(code_len: int, code_addinfo: bytes, cmt_data: bytes, cmt_info: bytes) -> list[dict] | None:
    """Network layout of a compiled block, from the project's own tables.

    The code sub-block's ADDINFO holds the byte length of every network; the comment sub-block holds one
    record per network (``06 <comment offset> 00 <len16> 06 <title>\0 <comment>\0``).  Returns
    ``[{"start","end","title","comment"}]`` or None when the tables are missing or inconsistent
    (the caller then keeps a single network - never a guess).
    """
    lens = _u16_table(code_addinfo)
    if not lens or sum(lens) not in (code_len, code_len - 2, code_len - 1):
        return None
    sizes = _u16_table(cmt_info) if cmt_info else None
    recs: list[bytes] = []
    if sizes and len(sizes) == len(lens) and sum(sizes) <= len(cmt_data):
        pos = 0
        for size in sizes:
            recs.append(cmt_data[pos:pos + size])
            pos += size
    nets, pos = [], 0
    for i, ln in enumerate(lens):
        title = comment = ""
        rec = recs[i] if i < len(recs) else b""
        if len(rec) >= 8 and rec[0] == 6 and 7 <= rec[1] <= len(rec):
            title = rec[6:rec[1]].split(b"\0")[0].decode("latin-1")
            comment = rec[rec[1]:].split(b"\0")[0].decode("latin-1").replace("\r", "")
        nets.append({"start": pos, "end": pos + ln, "title": title.strip(), "comment": comment.strip()})
        pos += ln
    nets[-1]["end"] = 1 << 30
    return nets


def split_networks(stl: list[dict], table: list[dict]) -> list[dict]:
    """Group decoded statements into the project's networks (numbered from 1)."""
    out = []
    for i, nw in enumerate(table):
        rows = [{k: v for k, v in st.items() if k != "_off"} for st in stl if nw["start"] <= st["_off"] < nw["end"]]
        if i == len(table) - 1 and rows and rows[-1]["op"] == "BE":
            rows.pop()  # block end is not part of any network in STEP 7
        out.append({"number": i + 1, "title": nw["title"], "comment": nw["comment"], "stl": rows})
    return out


def _decode_code_block(code: bytes, items: list[dict], layout: "_Layout", sym_addr: dict, sym_by_block: dict,
                       is_fb: bool = False, callees: dict | None = None) -> dict:
    params, temps, statics = block_context(items, layout, is_fb)
    res = mc7.decode(code, params, temps, statics, callees)
    full = _stl_from_decode(res, sym_addr, sym_by_block, with_offsets=True)
    calls = _stl_from_decode(res, sym_addr, sym_by_block, only_calls=True)
    return {"res": res, "stl": full, "calls": calls}


DEBUG_KEEP: dict | None = None  # tests/tools: collect every decoded block here


# ------------------------------------------------------------------ files

def _norm(name: str) -> str:
    return name.replace("\\", "/")


def pick_files(members: list[tuple[str, bytes]]) -> dict[str, bytes]:
    """Choose the offline block database with the most blocks and the biggest symbol list."""
    offline: dict[str, dict[str, bytes]] = {}
    symlists: dict[str, bytes] = {}
    for name, data in members:
        path = _norm(name)
        low = path.lower()
        base = low.rsplit("/", 1)[-1]
        if base not in KEEP:
            continue
        parts = low.split("/")
        if "ombstx" in parts and "offline" in parts and base in KEEP[:4]:
            key = "/".join(parts[:-1])
            offline.setdefault(key, {})[base] = data
        elif base == "symlist.dbf":
            symlists[path] = data
    best: dict[str, bytes] = {}
    if offline:
        key = max(offline, key=lambda k: len(offline[k].get("baustein.dbf", b"")))
        best = {f"offline_{n.upper()}": d for n, d in offline[key].items()}
    if symlists:
        best["SYMLIST.DBF"] = symlists[max(symlists, key=lambda p: len(symlists[p]))]
    return best


def looks_like_project(members: list[tuple[str, bytes]]) -> bool:
    lows = [_norm(n).lower() for n, _ in members]
    return any("ombstx/offline/" in p and p.endswith("baustein.dbf") for p in lows)


# ------------------------------------------------------------------ symbols

_AREA = {"E": "I", "A": "Q"}


def norm_symbol_address(raw: str) -> str:
    text = re.sub(r"\s+", "", raw or "").upper()
    m = re.match(r"^([A-Z]+)(.*)$", text)
    if not m:
        return text
    area = _AREA.get(m.group(1), m.group(1))
    return f"{area}{m.group(2)}"


def parse_symbols(data: bytes) -> list[dict]:
    out = []
    for row in read_dbf(data):
        name = _txt(row.get("_SKZ", b""))
        addr = norm_symbol_address(_txt(row.get("_OPIEC", b"")))
        if name and addr:
            out.append({
                "name": name,
                "address": addr,
                "datatype": _txt(row.get("_DATATYP", b"")).upper(),
                "comment": _txt(row.get("_COMMENT", b"")),
            })
    return out


# ------------------------------------------------------------------ declarations

_SECTIONS = ("VAR_INPUT", "VAR_OUTPUT", "VAR_IN_OUT", "VAR", "VAR_TEMP")
_DECL_RE = re.compile(r"^\s*([A-Za-z_]\w*)\s*:\s*(.*?)\s*(?::=\s*[^;]*)?;\s*(?://(.*))?$")


def _statements(text: str):
    """Yield (line_text, comment) with continuation lines joined up to the ';'."""
    buf = ""
    comment = ""
    for raw in text.splitlines():
        code, _, cm = raw.partition("//")
        code = code.strip()
        cm = cm.strip()
        if not code:
            if cm and not buf:
                comment = ""
            elif cm:
                comment = comment or cm
            continue
        up = code.upper()
        if not buf and (up in _SECTIONS or up.startswith("END_") or up.rstrip(" ;\t") == "STRUCT"):
            yield code, ""
            continue
        buf = (buf + " " + code).strip()
        comment = comment or cm
        if buf.endswith(";"):
            yield buf, comment
            buf, comment = "", ""
    if buf:
        yield buf, comment


def parse_declarations(text: str) -> list[dict]:
    """Declaration text -> [{section, name, type, comment}] (STRUCT nests with dotted names)."""
    items: list[dict] = []
    section = "VAR"
    stack: list[str] = []
    for line, comment in _statements(text):
        up = line.upper().rstrip(" ;\t")
        if up in _SECTIONS:
            section = up
            continue
        if up.startswith("END_VAR"):
            continue
        if up.startswith("END_STRUCT"):
            if stack:
                stack.pop()
            continue
        if up == "STRUCT":
            continue
        m = re.match(r"^([A-Za-z_]\w*)\s*:\s*(.*?)\s*(?::=.*)?;$", line)
        if not m:
            continue
        name, typ = m.group(1), re.sub(r"\s+", " ", m.group(2)).strip()
        typ = re.sub(r"\[\s*", "[", typ)
        typ = re.sub(r"\s*\]", "]", typ)
        full = ".".join(stack + [name])
        if typ.upper() == "STRUCT":
            items.append({"section": section, "name": full, "type": "STRUCT", "comment": comment})
            stack.append(name)
            continue
        items.append({"section": section, "name": full, "type": typ, "comment": comment})
    return items


def _array_info(typ: str) -> tuple[int, str] | None:
    m = re.match(r"^ARRAY\s*\[\s*(-?\d+)\s*\.\.\s*(-?\d+)\s*\]\s*OF\s+(.*)$", typ, re.I)
    if not m:
        return None
    return int(m.group(2)) - int(m.group(1)) + 1, m.group(3).strip()


class _Layout:
    """Byte layout of a declaration list (Siemens rules: bits packed, others word-aligned)."""

    def __init__(self, udts: dict[str, list[dict]]):
        self.udts = udts
        self._udt_sizes: dict[str, int] = {}

    def size_of(self, typ: str) -> tuple[int, bool]:
        """(bytes, bit?) for a scalar/array/udt/string type; unknown -> (0, False)."""
        t = typ.strip().upper()
        if t == "BOOL":
            return 0, True
        if t in _SIZES:
            return _SIZES[t], False
        m = re.match(r"^STRING\s*\[\s*(\d+)\s*\]$", t)
        if m:
            return int(m.group(1)) + 2, False
        if t == "STRING":
            return 256, False
        arr = _array_info(typ)
        if arr:
            n, elem = arr
            size, bit = self.size_of(elem)
            if bit:
                return ((n + 7) // 8 + 1) // 2 * 2, False
            return n * size, False
        m = re.match(r"^(UDT|FB|SFB)\s*(\d+)$", t)
        if m:
            return self.udt_size(f"{m.group(1)}{m.group(2)}"), False
        return 0, False

    def udt_size(self, key: str) -> int:
        if key in self._udt_sizes:
            return self._udt_sizes[key]
        self._udt_sizes[key] = 0
        items = self.udts.get(key)
        size = self.layout(items)[1] if items else 0
        self._udt_sizes[key] = size
        return size

    def members_of(self, typ: str) -> list[dict]:
        m = re.match(r"^(UDT|FB|SFB)\s*(\d+)$", typ.strip(), re.I)
        if not m:
            return []
        return self.layout(self.udts.get(f"{m.group(1).upper()}{m.group(2)}") or [])[0]

    def layout(self, items: list[dict], start: int = 0) -> tuple[list[dict], int]:
        out: list[dict] = []
        byte, bit = start, 0
        section = None
        for it in items:
            typ = it["type"]
            if section is not None and it.get("section") != section:  # every declaration section starts on a word
                if bit:
                    byte, bit = byte + 1, 0
                byte += byte % 2
            section = it.get("section")
            if typ == "STRUCT":
                if bit:
                    byte, bit = byte + 1, 0
                byte += byte % 2
                continue
            size, is_bit = self.size_of(typ)
            if it.get("section") == "VAR_IN_OUT":
                # elementary in/out parameters are copied in and out (stored by value, BOOL as a bit);
                # structured ones are stored as a 6 byte pointer
                complex_type = bool(_array_info(typ)) or typ.upper().startswith(("UDT", "FB", "SFB", "STRING", "STRUCT", "DATE_AND_TIME", "DT"))
                if complex_type:
                    size, is_bit = 6, False
            if is_bit:
                out.append({**it, "offset": byte, "bit": bit, "size": 0})
                bit += 1
                if bit == 8:
                    byte, bit = byte + 1, 0
                continue
            if bit:
                byte, bit = byte + 1, 0
            if size != 1 or _array_info(typ) or typ.upper().startswith(("UDT", "FB", "STRING")):
                byte += byte % 2
            out.append({**it, "offset": byte, "bit": None, "size": size})
            byte += size
        if bit:
            byte += 1
        byte += byte % 2
        return out, byte


def db_addresses(number: str, laid: list[dict], layout: "_Layout", limit: int = 4000) -> list[dict]:
    rows: list[dict] = []

    def add(name: str, offset: int, bit, typ: str, size: int, comment: str) -> None:
        if len(rows) >= limit:
            return
        if bit is not None:
            addr = f"DB{number}.DBX{offset}.{bit}"
        else:
            addr = f"DB{number}.DB{_SUFFIX.get(size, 'B')}{offset}"
        rows.append({"name": f"DB{number}.{name}", "address": addr, "datatype": typ.upper(), "comment": comment})

    def walk(items: list[dict], base: int, prefix: str) -> None:
        for it in items:
            if len(rows) >= limit:
                return
            typ = it["type"]
            if typ == "STRUCT" or typ.upper().startswith("STRING"):
                continue
            name = prefix + it["name"]
            off = base + it["offset"]
            arr = _array_info(typ)
            if arr:
                n, elem = arr
                esize, ebit = layout.size_of(elem)
                m = re.match(r"^(UDT|FB)\s*(\d+)$", elem, re.I)
                low = _array_low(typ)
                for k in range(n):
                    if ebit or len(rows) >= limit:
                        break
                    idx = low + k
                    if m:
                        walk(layout.members_of(elem), off + k * esize, f"{name}[{idx}].")
                    else:
                        add(f"{name}[{idx}]", off + k * esize, None, elem, esize, it["comment"])
                continue
            if re.match(r"^(UDT|FB)\s*\d+$", typ, re.I):
                walk(layout.members_of(typ), off, name + ".")
                continue
            add(name, off, it["bit"], typ, it["size"], it["comment"])

    walk(laid, 0, "")
    return rows


def _array_low(typ: str) -> int:
    m = re.match(r"^ARRAY\s*\[\s*(-?\d+)", typ, re.I)
    return int(m.group(1)) if m else 0


# ------------------------------------------------------------------ build

def ir_from_step7_project(files: dict[str, bytes]) -> dict:
    ir = logic_ir.empty_ir(vendor="step7", format="step7_project", source="step7_dbf")
    symbols = parse_symbols(files.get("SYMLIST.DBF", b""))
    sym_by_block: dict[str, str] = {}
    for s in symbols:
        m = re.match(r"^(OB|FB|FC|DB|UDT|SFB|SFC|VAT)(\d+)$", s["address"])
        if m:
            sym_by_block[f"{m.group(1)}{int(m.group(2))}"] = s["name"]
    blocks_dbf = read_dbf(files.get("offline_BAUSTEIN.DBF", b""))
    sub_rows = read_dbf(files.get("offline_SUBBLK.DBF", b""))
    dbt = files.get("offline_SUBBLK.DBT", b"")
    subs: dict[int, dict[int, dict]] = {}
    for row in sub_rows:
        subs.setdefault(_int(row["OBJECTID"]), {})[_int(row["SUBBLKTYP"])] = row

    def decl_text(oid: int, typ: int | None) -> str:
        row = subs.get(oid, {}).get(typ) if typ else None
        if not row:
            return ""
        return _memo_text(dbt, row["MC5CODE"], _int(row["MC5LEN"]))

    udt_items: dict[str, list[dict]] = {}
    plain: list[tuple[str, str, int, str]] = []
    for b in blocks_dbf:
        typ = _int(b["TYP"])
        if typ not in _TYPES or _TYPES[typ][0] in {"SFC", "SFB", "VAT"}:
            continue
        label, text_type = _TYPES[typ]
        number = str(_int(b["NUMMER"]))
        text = decl_text(_int(b["ID"]), text_type)
        plain.append((label, number, _int(b["ID"]), text))
        if label == "UDT":
            udt_items[f"UDT{number}"] = parse_declarations(text)
        elif label == "FB":  # multi-instance layout: everything except temporary variables
            udt_items[f"FB{number}"] = [i for i in parse_declarations(text) if i["section"] != "VAR_TEMP"]

    udt_items.update(_system_fb_items())
    layout = _Layout(udt_items)
    blocks: list[dict] = []
    tags = list(symbols)
    for label, number, _oid, text in plain:  # data-block addresses first: the code blocks name DB accesses with them
        if label != "DB":
            continue
        items = [it for it in parse_declarations(text) if it["section"] != "VAR_TEMP"]
        laid, size = layout.layout(items)
        stored = subs.get(_oid, {}).get(10)
        if stored and _int(stored["MC5LEN"]) == size:
            tags.extend(db_addresses(number, laid, layout))
    sym_addr = {sy["address"]: sy for sy in tags}
    callees: dict[str, dict] = {}
    for label, number, _oid, text in plain:
        if label in ("FB", "FC"):
            callees[f"{label}{number}"] = callee_info(parse_declarations(text), layout, label == "FB")
    for key, sys_items in _system_fb_items().items():
        callees[key] = callee_info(sys_items, layout, True)
    order = {"OB": 0, "FB": 1, "FC": 2, "DB": 3, "UDT": 4}
    for label, number, _oid, text in sorted(plain, key=lambda t: (order[t[0]], int(t[1]))):
        key = f"{label}{number}"
        name = sym_by_block.get(key, key)
        items = parse_declarations(text)
        if label == "DB":
            items = [it for it in items if it["section"] != "VAR_TEMP"]
            laid, size = layout.layout(items)
            stored = subs.get(_oid, {}).get(10)
            stored_size = _int(stored["MC5LEN"]) if stored else 0
            verified = bool(stored_size) and stored_size == size
            body = [f"{it['name']} : {it['type']}" + (f"  // {it['comment']}" if it["comment"] else "") for it in items]
            blocks.append({
                "key": key, "name": name, "kind": "DB", "title": "", "layout_source": "exact",
                "interface": body[:300], "size": size, "stored_size": stored_size,
                "layout_verified": verified,
                "networks": [{"index": 1, "number": 1, "title": "Data block layout" + ("" if verified else " (addresses not verified)"), "kind": "logic",
                              "stl": [], "data": body[:300], "branches": [[]], "output": [], "summary": []}],
            })
            continue
        if label == "UDT":
            continue
        lines = []
        for it in items:
            lines.append(f"{it['section']}: {it['name']} : {it['type']}" + (f"  // {it['comment']}" if it["comment"] else ""))
        code_row = subs.get(_oid, {}).get(_CODE_SUBBLOCK.get(label, -1))
        code = _memo_bytes(dbt, code_row["MC5CODE"], _int(code_row["MC5LEN"])) if code_row else b""
        # Know-how protection (PASSWORD != 0 on the code sub-block): the owner hid this logic. We do not decode,
        # show or summarise it - only its declarations, exactly what STEP 7 itself shows for such a block.
        protected = bool(code_row) and _int(code_row.get("PASSWORD", b"0")) != 0
        if protected:
            code = b""
        decoded = _decode_code_block(code, items, layout, sym_addr, sym_by_block, label == "FB", callees) if code else None
        if DEBUG_KEEP is not None and decoded:
            _ai = subs.get(_oid, {}).get(_CODE_SUBBLOCK.get(label, -1))
            _cm = subs.get(_oid, {}).get(_COMMENT_SUBBLOCK.get(label, -1))
            DEBUG_KEEP[key] = {**decoded, "addinfo": _memo_bytes(dbt, _ai["ADDINFO"], _int(_ai["ADDLEN"])) if _ai else b"", "cmt": _memo_bytes(dbt, _cm["MC5CODE"], _int(_cm["MC5LEN"])) if _cm else b"", "cmtinfo": _memo_bytes(dbt, _cm["ADDINFO"], _int(_cm["ADDLEN"])) if _cm else b"", "code": code, "ctx": block_context(items, layout, label == "FB"), "callees": callees}
        iface = {
            "index": 1, "number": 1, "title": "Block interface", "kind": "logic",
            "stl": [], "data": lines[:300], "branches": [[]], "output": [], "summary": [], "layout": "stl",
        }
        block = {"key": key, "name": name, "kind": "STL", "title": "", "interface": lines[:300]}
        if decoded and decoded["res"]["complete"]:
            table = None
            if code_row is not None and code_row.get("ADDINFO") is not None:
                _cm = subs.get(_oid, {}).get(_COMMENT_SUBBLOCK.get(label, -1))
                table = network_table(
                    len(code), _memo_bytes(dbt, code_row["ADDINFO"], _int(code_row["ADDLEN"])),
                    _memo_bytes(dbt, _cm["MC5CODE"], _int(_cm["MC5LEN"])) if _cm else b"",
                    _memo_bytes(dbt, _cm["ADDINFO"], _int(_cm["ADDLEN"])) if _cm else b"")
            nets = [iface]
            if table:
                for nw in split_networks(decoded["stl"], table):
                    if not nw["stl"] and not nw["title"] and not nw["comment"]:
                        continue
                    net = {"index": len(nets) + 1, "number": nw["number"], "title": nw["title"],
                           "comment": nw["comment"], "kind": "logic", "stl": nw["stl"]}
                    _step7._convert(net)
                    nets.append(net)
                block["networks_source"] = "project_tables"
            else:
                stl = [{k: v for k, v in st.items() if k != "_off"} for st in decoded["stl"]]
                net = {"index": 2, "number": 1, "title": "Logic (decoded from machine code)", "comment": "",
                       "kind": "logic", "stl": stl}
                _step7._convert(net)
                nets.append(net)
                block["networks_source"] = "single"
            block.update({"layout_source": "decoded_mc7", "networks": nets,
                          "parse": {"complete": True, "error": ""}})
        else:
            res = decoded["res"] if decoded else None
            pct = 100 - round(100 * res["undecoded_bytes"] / max(res["length"], 1)) if res else 0
            if protected:
                note = ("This block is know-how protected: its owner has hidden the logic, so only its "
                        "declarations are shown.")
            elif res:
                note = (f"Only part of this block's machine code is decoded ({pct}% of bytes). "
                        "The calls below are decoded and checked; the rest of the logic is not shown. "
                        "Export the block as source (Generate Source, .awl) for the full logic.")
            else:
                note = "This block has no code stored."
            nets = [iface]
            if decoded and decoded["calls"]:
                cnet = {"index": 2, "number": 1, "title": "Calls found in the machine code", "comment": "",
                        "kind": "logic", "stl": decoded["calls"]}
                _step7._convert(cnet)
                cnet["layout"] = "stl"
                nets.append(cnet)
            if protected:
                block["protected"] = True
            block.update({"layout_source": "approximate", "networks": nets,
                          "parse": {"complete": False, "error": note}})
        if decoded:
            block["mc7"] = {"bytes": decoded["res"]["length"], "undecoded": decoded["res"]["undecoded_bytes"],
                            "calls": len(decoded["calls"])}
        blocks.append(block)
    ir["blocks"] = blocks
    ir["tags"] = tags[:60000]
    ir["logic_decoded"] = any(b.get("layout_source") == "decoded_mc7" for b in blocks)
    return ir


def import_files(members: list[tuple[str, bytes]], detection: Detection) -> ImportResult:
    picked = pick_files(members)
    if "offline_BAUSTEIN.DBF" not in picked or "offline_SUBBLK.DBF" not in picked:
        return ImportResult(ok=False, detection=detection,
                            message="No STEP 7 block database (ombstx/offline/.../BAUSTEIN.DBF) found in the archive.")
    try:
        ir = ir_from_step7_project(picked)
    except Exception as exc:  # noqa: BLE001
        return ImportResult(ok=False, detection=detection, message=f"STEP 7 project could not be read ({exc}).")
    files = {"xml": {}, "pack": {}, "project": picked}
    blocks = ir["blocks"]
    logic = [b for b in blocks if b["kind"] == "STL"]
    full = sum(1 for b in logic if b.get("layout_source") == "decoded_mc7")
    calls = sum(b.get("mc7", {}).get("calls", 0) for b in logic)
    return ImportResult(
        ok=bool(blocks), detection=detection, files=files, ir=ir,
        message=(f"STEP 7 project read: {len(logic)} code blocks, "
                 f"{sum(1 for b in blocks if b['kind'] == 'DB')} data blocks, {len(ir['tags'])} symbols and "
                 f"data addresses. Machine code: {calls} block calls decoded and checked, {full} blocks decoded "
                 f"completely; the rest of the logic is only partly decoded. For full logic export the blocks "
                 f"as source (.awl)."),
    )
