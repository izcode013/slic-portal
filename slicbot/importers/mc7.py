"""STEP 7 MC7 machine-code decoder (read-only).

Turns the compiled code stored in a classic STEP 7 project back into STL
statements. Every rule here was derived by lining up compiled blocks with the
source SIMATIC Manager generates for the same blocks, and is covered by tests.
Whatever is not understood is kept as raw bytes (``??``) and the block is
marked partial, so the bot never presents guessed logic as fact.

Instruction words are 16 bit. Families (first byte, second byte, operands):

* ``00 <n|area|bit> <addr16>``  A / AN on an absolute bit (long form), ``01`` = O / ON, ``41`` = ``=``
* ``8x/9x/ax/bx <byte>``        short A / S / AN / R on M<byte>.<x>
* ``fb <op> 00 <pp>``           block parameter access (A, AN, S, R, L, T ...)
* ``79 <op> <bitaddr16>``       static (instance DB) bit access in an FB
* ``be <5x> <bitaddr16>``       static load / transfer in an FB
* ``7e <area|size> <addr16>``   load / transfer on I, Q, M, L, DB, DI, peripheral bytes
* ``38 01`` / ``38 03`` / ``30 0c`` / ``30 03``   32 / 16 bit constants
* ``ff <jump> <offset>``        jumps
"""
from __future__ import annotations

import re
import struct

IMPORTER_VERSION = "3"

# --------------------------------------------------------------------------- tables
# words without operands: (mnemonic, verified against a printout/source)
_T2 = {
    0x0000: "NOP 0", 0x0500: "BEC", 0x6500: "BE", 0x6501: "BEU", 0x7002: "TAK",
    0xBF00: ")", 0xBA00: "A(", 0xBB00: "O(", 0xFB00: "O",
    0x681D: "SET", 0x682C: "SAVE",
    0x6003: "/R", 0x6007: "*R", 0x600B: "-R", 0x600F: "+R",
    0x6001: "MOD", 0x6005: "*D", 0x6009: "-D", 0x600D: "+D",
    0x6002: "ABS", 0x601C: "SQR", 0x6014: "SQRT", 0x6013: "LN",
    0x6806: "DTR", 0x681E: "ITD", 0x685C: "RND", 0x685E: "RND+", 0x685F: "TRUNC",
    0xFF11: "AN OV", 0x682D: "NOT",
    0x3980: "==D", 0x3920: ">D", 0x3940: "<D", 0x3960: "<>D", 0x39A0: ">=D", 0x39C0: "<=D",
    0x681C: "CLR", 0xFFE0: "A BR", 0x7900: "+I", 0x0900: "NEGI", 0x7006: "L STW", 0x5900: "-I",
    0x2180: "==I", 0x2120: ">I", 0x2140: "<I", 0x2160: "<>I", 0x21A0: ">=I", 0x21C0: "<=I",
    0x3180: "==R", 0x3120: ">R", 0x3140: "<R", 0x3160: "<>R", 0x31A0: ">=R", 0x31C0: "<=R",
}
_T2 = {k: v for k, v in _T2.items() if v}

# area nibble of the long bit / 7e forms
_AREA = {0x0: "P", 0x1: "I", 0x2: "Q", 0x3: "M", 0x4: "DB", 0x5: "DI", 0x6: "L"}
_SIZE = {1: "B", 2: "W", 3: "D"}
_JUMPS = {0xF8: "JC", 0xD8: "JCB", 0x98: "JNB", 0xB8: "JCN", 0xA8: "JPZ"}
_PARAM_BIT = {0x80: "A", 0x81: "AN", 0x82: "O", 0x83: "ON", 0x84: "X", 0x85: "XN",
              0x90: "S", 0x91: "R", 0x92: "=", 0x94: "FP", 0x95: "FN"}
_COUNTER = {0x6C: "CU", 0x7C: "R", 0x5C: "S", 0x42: "L", 0xB8: "A"}  # seen in FB80 / FB85, checked against source
_STATIC_BIT = {0x58: "A", 0x59: "AN", 0x5A: "O", 0x5B: "ON", 0xD8: "S", 0xD9: "R", 0xDA: "=", 0xDC: "FP", 0xDD: "FN", 0xCA: "=", 0x5C: "X", 0x5D: "XN"}
_LONG_BIT = {0x00: "A", 0x01: "O", 0x02: "X", 0x05: "X", 0x41: "=", 0x09: "S", 0x49: "FP"}  # 05: X / XN, 09: S / R, 49: FP / FN (neg flips)
_OPEN = {0x1001: 1, 0x1003: 3, 0x100E: 14, 0x1010: 16}
_CLOSE = {1: b"\x10\x02", 3: b"\x10\x04", 14: b"\x10\x0f", 16: b"\x10\x11"}
_TIMER = {0x14: "SF", 0x24: "SD", 0x2C: "SS", 0x34: "SP", 0x3C: "R", 0xF8: "A"}
_TIMER_LONG = {0xE0: "A", 0xEA: "SF", 0xEC: "SD"}
_SHORT_M = {0x11: ("L", "B"), 0x12: ("L", "W"), 0x1A: ("L", "D"), 0x13: ("T", "W"), 0x19: ("T", "B"), 0x1B: ("T", "D")}


def _u16(code: bytes, pos: int) -> int:
    return (code[pos] << 8) | code[pos + 1]


def decode(code: bytes, params: list[str] | None = None, temps: dict[int, tuple[str, int]] | None = None,
           statics: dict[int, tuple[str, int]] | None = None, callees: dict | None = None,
           _opened: dict | None = None) -> dict:
    """Decode ``code``.

    ``params``  ordered parameter names of an FC (IN, OUT, IN_OUT);
    ``temps``   local-data byte offset -> (name, size in bytes);
    ``statics`` instance-data byte offset -> (name, size in bytes) for an FB;
    ``callees`` "FC93" / "FB11" / "SFB4" -> {"order": [(name, section, type)], "statics": {...}} so call
    parameters can be named.
    """
    params = params or []
    temps = temps or {}
    statics = statics or {}
    stmts: list[dict] = []
    undecoded = 0
    pos, n = 0, len(code)
    jump_from: dict[int, int] = {}  # statement offset -> target offset
    inferred: set[str] = set()
    size_bytes = {"B": 1, "W": 2, "D": 4}
    opened = {"DB": None, "DI": None}  # data block opened implicitly by the compiler (no OPN line in source)
    if _opened:
        opened.update(_opened)
    callees = callees or {}

    def sub_decode(part: bytes) -> dict:
        return decode(part, params, temps, statics, callees, {**opened, "DI": None})

    def add(offset: int, op: str, operand: str = "", size: int = 2, **extra) -> None:
        stmts.append({"offset": offset, "op": op, "operand": operand, "size": size, **extra})

    def bit_text(area: str, byte: int, bit: int) -> tuple[str, dict]:
        if area == "L" and (byte, bit) in temps:
            return f"#{temps[(byte, bit)][0]}", {"area": "L", "byte": byte, "bit": bit}
        if area == "L":
            return f"L {byte}.{bit}", {"area": "L", "symbol": f"L{byte}.{bit}", "byte": byte, "bit": bit}
        if area in ("M", "I", "Q"):
            return f"{area}{byte}.{bit}", {"area": area, "symbol": f"{area}{byte}.{bit}"}
        return f"{area} {byte}.{bit}", {"area": area}

    while pos < n:
        word = code[pos:pos + 2]
        if len(word) < 2:
            add(pos, "??", code[pos:].hex(" "), size=len(word), raw=True)
            undecoded += len(word)
            break
        b0, b1 = word
        w = (b0 << 8) | b1
        have4 = pos + 4 <= n
        # --- call envelopes: BLD 1 ... BLD 2 (FC) and BLD 3 ... BLD 4 (FB) ----------
        if w in _OPEN and (w in (0x1001, 0x1003) or code[pos + 2:pos + 4] == b"\x41\x60"):
            kind = _OPEN[w]
            end = code.find(_CLOSE[kind], pos + 2)
            seg = code[pos:end + 2] if end > 0 else b""
            plain = _call(seg, kind == 1) if kind in (1, 3) and seg else None
            if plain and len(seg) <= plain["plain_len"]:
                add(pos, "CALL", plain["operand"], size=len(seg), call=plain["call"], number=plain["number"],
                    **({"instance": plain["instance"]} if "instance" in plain else {}), inner_extra=False)
                pos += len(seg)
                continue
            rich = _frame(seg, kind, sub_decode, temps, statics, callees, opened) if seg else None
            if rich:
                extra = {k: v for k, v in rich.items() if k not in ("operand",)}
                add(pos, "CALL", rich["operand"], size=len(seg), **extra)
                pos += len(seg)
                continue
            if plain:
                add(pos, "CALL", plain["operand"], size=len(seg), call=plain["call"], number=plain["number"],
                    **({"instance": plain["instance"]} if "instance" in plain else {}), inner_extra=True)
                pos += len(seg)
                continue
        if w in _T2:
            op = _T2[w]
            head, _, tail = op.partition(" ")
            if head in ("A", "AN", "NOP", "RND", "L") and tail:
                add(pos, head, tail)
            elif op == "RND+":
                add(pos, "RND", "+")
            else:
                add(pos, op)
            pos += 2
            continue
        if b0 == 0x10:
            add(pos, "BLD", str(b1))
            pos += 2
            continue
        # --- short bit logic on M (byte address 0..255); bits 8..15 select O / ON / = --------
        hi, lo = b0 & 0xF0, b0 & 0x0F
        if hi in (0x80, 0x90, 0xA0):
            op = {(0x80, 0): "A", (0x80, 1): "O", (0x90, 0): "S", (0x90, 1): "=", (0xA0, 0): "AN", (0xA0, 1): "ON"}[(hi, lo >> 3)]
            text, extra = bit_text("M", b1, lo & 7)
            add(pos, op, text, **extra)
            pos += 2
            continue
        if hi == 0xB0 and lo < 8:
            text, extra = bit_text("M", b1, lo)
            add(pos, "R", text, **extra)
            pos += 2
            continue
        # --- short load / transfer on MB / MW / MD ------------------------------------------------
        if b0 in _SHORT_M:
            op, size = _SHORT_M[b0]
            add(pos, op, f"M{size} {b1}", area="M", width=size, addr=b1, symbol=f"M{size}{b1}")
            pos += 2
            continue
        if b0 in _TIMER:
            add(pos, _TIMER[b0], f"T {b1}", area="T", number=b1, symbol=f"T{b1}")
            pos += 2
            continue
        if b0 == 0x20:  # short OPN DB: folded into the next DB access
            opened["DB"] = b1
            pos += 2
            continue
        if b0 == 0x22:  # short OPN DI
            opened["DI"] = b1
            pos += 2
            continue
        if have4:
            w2 = _u16(code, pos + 2)
            # --- long bit: 00/01/02/41 <neg|area|bit> <addr16> ---------------------
            if b0 in _LONG_BIT and (b1 & 0x70) >> 4 in (1, 2, 3, 4, 5, 6) and w != 0:
                area = _AREA[(b1 & 0x70) >> 4]
                neg = bool(b1 & 0x80) and b0 != 0x41
                op = _LONG_BIT[b0] + ("N" if neg and b0 == 0x01 else "")
                if b0 == 0x00 and neg:
                    op = "AN"
                if b0 in (0x02, 0x05) and neg:
                    op = "XN"
                if b0 == 0x09 and neg:
                    op = "R"
                if b0 == 0x49 and neg:
                    op = "FN"
                if area in ("DB", "DI"):
                    bit = b1 & 0x07
                    if opened[area] is not None:
                        text = f"{area}{opened[area]}.DBX{w2}.{bit}"
                        extra = {"area": area, "symbol": text, "byte": w2, "bit": bit}
                    else:
                        nm = statics.get((w2, bit), (None,))[0] if area == "DI" else None
                        text = f"#{nm}" if nm else f"{area} {w2}.{bit}"
                        extra = {"area": area, "byte": w2, "bit": bit}
                else:
                    text, extra = bit_text(area, w2, b1 & 0x07)
                add(pos, op, text, size=4, **extra)
                pos += 4
                continue
            if b0 == 0xFB and b1 == 0x69 and code[pos + 2] == 0:  # DI register restored after a parameter copy
                opened["DI"] = None
                pos += 4
                continue
            if b0 == 0xFB and b1 in (0x78, 0x79):
                opened["DB" if b1 == 0x78 else "DI"] = w2
                pos += 4
                continue
            if b0 == 0xFB and b1 in _TIMER_LONG:
                add(pos, _TIMER_LONG[b1], f"T {w2}", size=4, area="T", number=w2, symbol=f"T{w2}")
                pos += 4
                continue
            # --- block parameter access --------------------------------------------
            if b0 == 0xFB and code[pos + 2] == 0:
                pp = code[pos + 3]
                idx = pp // 2 - 1
                name = params[idx] if 0 <= idx < len(params) else f"param{idx + 1}"
                if b1 in _PARAM_BIT:
                    add(pos, _PARAM_BIT[b1], f"#{name}", size=4, param=idx)
                    pos += 4
                    continue
                if (b1 & 0xF8) == 0xC0 and (b1 & 0x07) in (1, 2, 3, 5, 6, 7):
                    sub = b1 & 0x07
                    op = "L" if sub < 4 else "T"
                    add(pos, op, f"#{name}", size=4, param=idx)
                    pos += 4
                    continue
            # --- static (instance DB) bit access -------------------------------------
            if b0 == 0x79 and b1 in _STATIC_BIT:
                byte, bit = w2 // 8, w2 % 8
                name = statics.get((byte, bit), (None,))[0]
                text = f"#{name}" if name else f"DI {byte}.{bit}"
                add(pos, _STATIC_BIT[b1], text, size=4, area="DI", byte=byte, bit=bit)
                pos += 4
                continue
            # --- static load / transfer ------------------------------------------------
            if b0 == 0xBE and (b1 & 0xF0) in (0x40, 0x50) and (b1 & 0x0F) in (9, 0xA, 0xB, 0xD, 0xE, 0xF):
                low = b1 & 0x0F
                op = "L" if low < 0xC else "T"
                size = {9: "B", 0xA: "W", 0xB: "D", 0xD: "B", 0xE: "W", 0xF: "D"}[low]
                byte = w2 // 8
                tv = statics.get(byte)
                text = f"#{tv[0]}" if tv and tv[1] in (size_bytes[size], -1) else f"DI{size} {byte}"
                add(pos, op, text, size=4, area="DI", width=size, addr=byte)
                pos += 4
                continue
            # --- 7e: load / transfer on absolute addresses ---------------------------------
            if b0 == 0x7E:
                area, sub = b1 >> 4, b1 & 0x0F
                if area in _AREA and (sub in (1, 2, 3, 5, 6, 7)):
                    size = _SIZE[sub & 3]
                    op = "L" if sub < 4 else "T"
                    name = _AREA[area]
                    extra = {"area": name, "width": size, "addr": w2}
                    if name == "L":
                        tv = temps.get(w2)
                        operand = f"#{tv[0]}" if tv and tv[1] == size_bytes[size] else f"L{size} {w2}"
                    elif name == "P":
                        operand = f"P{'I' if op == 'L' else 'Q'}{size} {w2}"
                        extra["symbol"] = f"P{'I' if op == 'L' else 'Q'}{size}{w2}"
                    elif name in ("DB", "DI") and opened[name] is not None:
                        operand = f"{name}{opened[name]}.DB{size}{w2}"
                        extra["symbol"] = operand
                    else:
                        operand = f"{name}{size} {w2}"
                        extra["symbol"] = f"{name}{size}{w2}"
                    add(pos, op, operand, size=4, **extra)
                    pos += 4
                    continue
            # --- jumps ----------------------------------------------------------------------
            if w == 0x700B:  # long unconditional jump
                add(pos, "JU", "", size=4, target=pos + 4 + (w2 - 2) * 2)
                jump_from[pos] = pos + 4 + (w2 - 2) * 2
                pos += 4
                continue
            if b0 == 0xFF and b1 in _JUMPS:
                add(pos, _JUMPS[b1], "", size=4, target=pos + 4 + (w2 - 2) * 2)
                jump_from[pos] = pos + 4 + (w2 - 2) * 2
                pos += 4
                continue
            # --- 16 bit constants -----------------------------------------------------------------
            if b0 == 0x30 and b1 in (0x03, 0x0C):
                if b1 == 0x03:
                    value = struct.unpack(">h", code[pos + 2:pos + 4])[0]
                    add(pos, "L", str(value), size=4, const=value)
                else:
                    add(pos, "L", f"W#16#{w2:04X}", size=4, const=w2, hexconst=True)
                pos += 4
                continue
        # --- 32 bit constants ----------------------------------------------------------------------
        if b0 == 0x38 and b1 in (0x01, 0x03) and pos + 6 <= n:
            raw = code[pos + 2:pos + 6]
            add(pos, "L", f"DW#16#{raw.hex().upper()}", size=6, const32=raw.hex(), kind="real" if b1 == 0x01 else "dint")
            pos += 6
            continue
        if b0 in _COUNTER and have4 is not None:  # counters: <op> <counter number>
            add(pos, _COUNTER[b0], f"C {b1}")
            pos += 2
            continue
        if w == 0x3008 and have4:  # L C#nn (BCD preset)
            add(pos, "L", f"C#{_u16(code, pos + 2):x}", size=4)
            pos += 4
            continue
        add(pos, "??", word.hex(" "), raw=True)
        undecoded += 2
        pos += 2
    # --- labels -----------------------------------------------------------------------------------------
    jump_targets: dict[int, str] = {}
    for src in sorted(jump_from):
        jump_targets.setdefault(jump_from[src], f"_{len(jump_targets) + 1:03d}")
    for s in stmts:
        if "target" in s:
            s["operand"] = jump_targets.get(s["target"], "?")
    _type_constants(stmts)
    return {
        "statements": stmts, "labels": jump_targets, "undecoded_bytes": undecoded,
        "complete": undecoded == 0 and not any(s.get("inner_extra") for s in stmts),
        "inferred": sorted(inferred), "length": n,
    }


_REAL_OPS = {"+R", "-R", "*R", "/R", "==R", ">R", "<R", "<>R", ">=R", "<=R", "ABS", "SQR", "SQRT", "LN", "RND", "RND+", "TRUNC"}


def _type_constants(stmts: list[dict]) -> None:
    """A 32 bit constant is a REAL when the following arithmetic is REAL, otherwise a DINT."""
    for i, s in enumerate(stmts):
        if s.get("hexconst") and i + 1 < len(stmts) and stmts[i + 1]["op"] in ("SS", "SD", "SF", "SP", "SE"):
            s["operand"] = _s5t(s["const"])
        if "const32" not in s:
            continue
        raw = bytes.fromhex(s["const32"])
        real = s["kind"] == "real"
        if not real:
            # L#-constant stored with the DINT prefix: always a double integer
            s["operand"] = f"L#{struct.unpack('>i', raw)[0]}"
            continue
        nxt = [t["op"] for t in stmts[i + 1:i + 4]]
        if any(o in _REAL_OPS for o in nxt):
            s["operand"] = _real_text(struct.unpack(">f", raw)[0])
        else:
            s["operand"] = _real_text(struct.unpack(">f", raw)[0])


def _s5t(word: int) -> str:
    base, value = (word >> 12) & 3, word & 0xFFF
    value = int(f"{value:03X}")  # BCD
    ms = value * (10, 100, 1000, 10000)[base]
    if ms % 3600000 == 0 and ms >= 3600000:
        return f"S5T#{ms // 3600000}H"
    parts, rest = [], ms
    for unit, size in (("H", 3600000), ("M", 60000), ("S", 1000), ("MS", 1)):
        if rest >= size:
            parts.append(f"{rest // size}{unit}")
            rest %= size
    return "S5T#" + ("".join(parts) or "0MS")


def _real_text(value: float) -> str:
    text = f"{value:.6e}"
    mant, _, exp = text.partition("e")
    return f"{mant}e{exp[0]}{int(exp[1:]):03d}"


# ----------------------------------------------------------------------- call parameters

def _time_text(ms: int) -> str:
    if ms == 0:
        return "T#0MS"
    parts, rest = [], ms
    for unit, size in (("D", 86400000), ("H", 3600000), ("M", 60000), ("S", 1000), ("MS", 1)):
        if rest >= size:
            parts.append(f"{rest // size}{unit}")
            rest %= size
    return "T#" + "".join(parts)


def _pairs(stmts: list[dict]) -> list[tuple[dict, dict]] | None:
    """(value, store) pairs of a parameter copy sequence; None when it is anything else."""
    out: list[tuple[dict, dict]] = []
    cur = None
    for st in stmts:
        op = st["op"]
        if op in ("L", "A", "SET", "CLR"):
            if cur is not None:
                return None
            cur = st
        elif op in ("T", "="):
            if cur is None:
                return None
            out.append((cur, st))
            cur = None
        else:
            return None
    return None if cur is not None else out


def _value(st: dict, ptype: str) -> dict | None:
    """The call-argument text for the value statement ``st`` of a parameter of type ``ptype``."""
    ptype = (ptype or "").upper()
    if st["op"] == "SET":
        return {"operand": "TRUE"}
    if st["op"] == "CLR":
        return {"operand": "FALSE"}
    if st["op"] == "A" and st.get("operand", "").startswith("AN"):
        return None
    out = {"operand": st["operand"]}
    if st.get("symbol"):
        out["symbol"] = st["symbol"]
    if "const32" in st:
        raw = bytes.fromhex(st["const32"])
        if ptype == "REAL":
            out["operand"] = _real_text(struct.unpack(">f", raw)[0])
        elif ptype == "TIME":
            out["operand"] = _time_text(struct.unpack(">i", raw)[0])
        elif ptype in ("DINT", ""):
            out["operand"] = f"L#{struct.unpack('>i', raw)[0]}"
        elif ptype in ("DWORD",):
            out["operand"] = f"DW#16#{raw.hex().upper()}"
        else:
            return None
    return out


def _dest(st: dict) -> dict:
    out = {"operand": st["operand"]}
    if st.get("symbol"):
        out["symbol"] = st["symbol"]
    return out


def _is_inst(st: dict, idb: int | None = None) -> bool:
    """A parameter slot of the callee's instance data: DI access without an explicit DB number
    (or, for a call with its own instance DB ``idb``, one that names that DB)."""
    if st.get("area") != "DI":
        return False
    m = re.match(r"^DI(\d+)\.", st.get("symbol") or "")
    return m is None or (idb is not None and int(m.group(1)) == idb)


def _rel(st: dict, base: int):
    if "bit" in st:
        return (st["byte"] - base, st["bit"])
    return st["addr"] - base


def _frame(seg: bytes, kind: int, sub, temps: dict, statics: dict, callees: dict, opened: dict) -> dict | None:
    """Call with parameters. Returns the call description (with ``args`` when every parameter is understood)."""
    if len(seg) < 14 or seg[2:4] != b"\x41\x60":
        return None
    if kind == 1:
        return _frame_fc(seg, sub, temps, callees, opened)
    if kind in (14, 16):
        m = re.search(rb"\xfe\x0a(..)(\x75.|\xfb\x76\x00.|\xfb\x72..)\xfe\x6b..", seg, re.S)
        f6 = seg.find(b"\xfe\x6f")
        if not m or f6 < 0 or seg[-4:-2] != b"\xfb\x7c":
            return None
        base = _u16(m.group(1), 0) // 8
        op = m.group(2)
        if op[0] == 0x75:
            call, number = "FB", op[1]
        elif op[1] == 0x76:
            call, number = "SFB", op[3]
        else:
            call, number = "FB", _u16(op, 2)
        pre, post = seg[f6 + 4:m.start()], seg[m.end():-4]
        inst = (statics.get(("inst", base)) or statics.get(base) or (None,))[0]
        operand = f"#{inst}" if inst else f"DI {base}"
        info = {"call": call, "number": number, "operand": operand, "multi": True, "instance_name": inst}
        return _frame_fb(info, pre, post, base, sub, callees, seg[f6 + 3])
    if kind == 3:
        f6 = seg.find(b"\xfe\x6f")
        m = re.search(rb"\xfe\x0b\x84\x00\x00\x00(\x75.|\xfb\x72..)\xfe\x6b..", seg, re.S)
        h = _head(seg)
        if f6 < 0 or not m or seg[-4:-2] != b"\xfb\x7c" or seg[h:h + 2] != b"\xfb\x7c" or seg[h + 2:h + 4] != b"\xfb\x79":
            return None
        di = _u16(seg, h + 4)
        op = m.group(1)
        number = op[1] if op[0] == 0x75 else _u16(op, 2)
        info = {"call": "FB", "number": number, "instance": di, "operand": f"FB{number}, DB{di}", "multi": False}
        return _frame_fb(info, seg[f6 + 4:m.start()], seg[m.end():-4], 0, sub, callees, seg[f6 + 3], di)
    return None


def _unwrap(part: bytes, frame_len: int) -> bytes:
    """Large blocks wrap every parameter copy in ``fe 0a 7f d0 .. fe 6b 00 <n>`` (AR2 moved and restored)."""
    return part.replace(b"\xfe\x0a\x7f\xd0", b"").replace(b"\xfe\x6b\x00" + bytes([frame_len]), b"")


def _frame_fb(info: dict, pre: bytes, post: bytes, base: int, sub, callees: dict, frame_len: int = -1,
              idb: int | None = None) -> dict:
    if frame_len >= 0:
        pre, post = _unwrap(pre, frame_len), _unwrap(post, frame_len)
    key = f"{info['call']}{info['number']}"
    callee = callees.get(key)
    info["inner_extra"] = True
    if not callee:
        return info
    pre_r, post_r = sub(pre), sub(post)
    if pre_r["undecoded_bytes"] or post_r["undecoded_bytes"]:
        return info
    pp, qp = _pairs(pre_r["statements"]), _pairs(post_r["statements"])
    if pp is None or qp is None:
        return info
    order = [n for n, _s, _t in callee["order"]]
    types = {n: t for n, _s, t in callee["order"]}
    layout = callee["statics"]
    args = []
    for src, dst in pp:
        if not _is_inst(dst, idb) or dst["op"] not in ("T", "="):
            return info
        name = (layout.get(_rel(dst, base)) or (None,))[0]
        val = _value(src, types.get(name, "")) if name else None
        if not val:
            return info
        args.append({"param": name, "dir": "in", **val})
    for src, dst in qp:
        if not _is_inst(src, idb) or src["op"] not in ("L", "A"):
            return info
        name = (layout.get(_rel(src, base)) or (None,))[0]
        if not name:
            return info
        args.append({"param": name, "dir": "out", **_dest(dst)})
    args.sort(key=lambda a: order.index(a["param"]) if a["param"] in order else 999)
    info["args"] = args
    info["inner_extra"] = False
    return info


_SIZE_OF = {"BYTE": "B", "CHAR": "B", "INT": "W", "WORD": "W", "S5TIME": "W", "DATE": "W",
            "DINT": "D", "DWORD": "D", "REAL": "D", "TIME": "D", "TOD": "D", "TIME_OF_DAY": "D"}


def _frame_fc(seg: bytes, sub, temps: dict, callees: dict, opened: dict) -> dict | None:
    h = _head(seg)
    start = h + 4 if seg[h:h + 2] == b"\xfe\x6f" else h
    m = re.search(rb"(\x3d(.)|\xfb\x70(..))\x70\x0b\x00(.)", seg[start:], re.S)
    if not m:
        return None
    number = m.group(2)[0] if m.group(2) else _u16(m.group(3), 0)
    info = {"call": "FC", "number": number, "operand": f"FC{number}", "inner_extra": True}
    n = (m.group(4)[0] - 2) // 2
    d0 = start + m.end()
    desc = seg[d0:d0 + 4 * n]
    k = d0 + 4 * n
    post = b""
    if seg[k:k + 2] == b"\xfe\x6b":
        post = seg[k + 4:-2]
    elif k != len(seg) - 2:
        return info
    callee = callees.get(f"FC{number}")
    if not callee or len(callee["order"]) != n or len(desc) != 4 * n:
        return info
    pre_r, post_r = sub(seg[start:start + m.start()]), sub(post)
    if pre_r["undecoded_bytes"] or post_r["undecoded_bytes"]:
        return info
    pp, qp = _pairs(pre_r["statements"]), _pairs(post_r["statements"])
    if pp is None or qp is None:
        return info
    pre_map, post_map = {}, {}
    for src, dst in pp:
        if dst.get("area") != "L":
            return info
        pre_map[(dst["byte"], dst["bit"]) if "bit" in dst else dst["addr"]] = src
    for src, dst in qp:
        if src.get("area") != "L":
            return info
        post_map[(src["byte"], src["bit"]) if "bit" in src else src["addr"]] = dst
    args = []
    for i, (pname, _sect, ptype) in enumerate(callee["order"]):
        d = desc[4 * i:4 * i + 4]
        area, bitaddr = d[0] & 0x0F, int.from_bytes(d[1:4], "big")
        byte, bit = bitaddr >> 3, bitaddr & 7
        isbool = ptype.upper() == "BOOL"
        key = (byte, bit) if isbool else byte
        if d[0] & 0x80 == 0:
            return info
        if area == 7:
            if key in pre_map:
                val = _value(pre_map[key], ptype)
                if not val:
                    return info
                args.append({"param": pname, "dir": "in", **val})
            elif key in post_map:
                args.append({"param": pname, "dir": "out", **_dest(post_map[key])})
            elif isbool:
                tv = temps.get((byte, bit))
                args.append({"param": pname, "dir": "in", "operand": f"#{tv[0]}" if tv else f"L {byte}.{bit}",
                             **({} if tv else {"symbol": f"L{byte}.{bit}"})})
            else:
                tv = temps.get(byte)
                width = _SIZE_OF.get(ptype.upper())
                if not tv or not width or tv[1] != {"B": 1, "W": 2, "D": 4}[width]:
                    return info
                args.append({"param": pname, "dir": "in", "operand": f"#{tv[0]}"})
        elif area in (1, 2, 3):
            letter = "IQM"[area - 1]
            if isbool:
                args.append({"param": pname, "dir": "in", "operand": f"{letter}{byte}.{bit}", "symbol": f"{letter}{byte}.{bit}"})
            else:
                width = _SIZE_OF.get(ptype.upper())
                if not width or bit:
                    return info
                args.append({"param": pname, "dir": "in", "operand": f"{letter}{width} {byte}", "symbol": f"{letter}{width}{byte}"})
        else:
            return info
    info["args"] = args
    info["inner_extra"] = False
    return info


def _head(seg: bytes) -> int:
    """Offset of the call body: 6 after ``10 0n 41 60 00 xx`` (``= L x.0`` saves the RLO), 2 for an unconditional call."""
    return 6 if seg[2:4] == b"\x41\x60" else 2


def _call(seg: bytes, is_fc: bool) -> dict | None:
    """BLD 1 .. BLD 2 = CALL FCn, BLD 3 .. BLD 4 = CALL FBn, DBm. Parameter wiring is not decoded."""
    h = _head(seg)
    cut = 6 - h  # an unconditional call is 4 bytes shorter
    if is_fc:
        if len(seg) >= 12 - cut and seg[h] == 0x3D:
            return {"call": "FC", "number": seg[h + 1], "operand": f"FC{seg[h + 1]}", "plain_len": 16 - cut}
        if len(seg) >= 12 - cut and seg[h:h + 2] == b"\xfb\x70":
            num = _u16(seg, h + 2)
            return {"call": "FC", "number": num, "operand": f"FC{num}", "plain_len": 16 - cut}
        return None
    if len(seg) >= 20 - cut and seg[h:h + 2] == b"\xfb\x7c" and seg[h + 2:h + 4] == b"\xfb\x79":
        di = _u16(seg, h + 4)
        k = seg.find(b"\xfe\x0b\x84\x00\x00\x00")
        if k > 0:
            if seg[k + 6] == 0x75:
                fbn = seg[k + 7]
            elif seg[k + 6:k + 8] == b"\xfb\x72":
                fbn = _u16(seg, k + 8)
            else:
                return None
            return {"call": "FB", "number": fbn, "instance": di, "operand": f"FB{fbn}, DB{di}", "plain_len": 38 - cut}
    return None


def to_text(result: dict) -> list[str]:
    lines: list[str] = []
    labels = result["labels"]
    for s in result["statements"]:
        label = labels.get(s["offset"])
        text = s["op"] + (f" {s['operand']}" if s["operand"] else "")
        lines.append((f"{label}: " if label else "") + text)
    return lines
