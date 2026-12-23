"""STL network -> logic tree (the model behind the ladder view).

Pure and read-only: it only reads the statement list of one network.  The result is a list of *outputs*
(coils, set/reset coils, boxes) each with the expression that drives it.  Expression nodes:

    {"t": "contact", "name", "operand", "neg"}        bit contact (A / AN / O / ON ... of an address)
    {"t": "and", "items": [...]}  {"t": "or", "items": [...]}  {"t": "not", "item": expr}
    {"t": "cmp", "op": ">R", "a", "b"}                 compare box (L a / L b / >R)
    {"t": "edge", "kind": "P"|"N", "mem", "item"}      FP / FN with its edge-memory bit
    {"t": "timer", "kind": "SD", "n", "tv", "en"}      timer box; its Q output is the node itself
    {"t": "const", "value": True|False}                SET / CLR
    {"t": "midcoil", "operand", "item"}                a coil in the middle of a rung ("= x" then "A x")
    outputs: coil / set / reset / jump / flipflop (SR or RS: "s" and "r" expressions) and the boxes

The converter returns ``None`` as soon as it meets anything it cannot model exactly, so the viewer then
keeps the STL listing.  It never guesses.
"""
from __future__ import annotations

_CMP = {f"{o}{s}": o for o in (">", "<", ">=", "<=", "==", "<>") for s in ("R", "I", "D")}
_TIMER_OPS = {"SD", "SE", "SP", "SF", "SS"}
_BIT_OPS = {"A": ("and", False), "AN": ("and", True), "O": ("or", False), "ON": ("or", True),
            "X": ("xor", False), "XN": ("xor", True)}
_PAREN = {"A(": ("and", False), "AN(": ("and", True), "O(": ("or", False), "ON(": ("or", True)}
_IGNORE = {"NOP", "BLD", "SAVE"}


def _ref(st: dict) -> dict:
    """A value operand (L / T): symbol for display, absolute operand for binding live values."""
    return {"name": st.get("name") or st["operand"], "operand": st["operand"]}


class _Fail(Exception):
    pass


def _contact(st: dict, neg: bool) -> dict:
    return {"t": "contact", "name": st.get("name") or st["operand"], "operand": st["operand"],
            "address": st.get("address", ""), "neg": neg}


class _Level:
    """One bracket level: OR of AND-chains (STL precedence: AND binds tighter)."""

    def __init__(self, join: str = "and", neg: bool = False):
        self.terms: list[list[dict]] = []
        self.cur: list[dict] = []
        self.join, self.neg = join, neg
        self.mid = False   # a mid-rung coil sits in this level: STEP 7 draws no OR branch after it

    def value(self) -> dict | None:
        chains = self.terms + ([self.cur] if self.cur else [])
        ands = [c[0] if len(c) == 1 else {"t": "and", "items": list(c)} for c in chains if c]
        if not ands:
            return None
        return ands[0] if len(ands) == 1 else {"t": "or", "items": ands}

    def add(self, join: str, node: dict) -> None:
        if join == "and" or not self.cur:
            self.cur.append(node)
        else:  # "or": close the running AND chain, start a new one
            self.terms.append(self.cur)
            self.cur = [node]


def _neg(node: dict) -> dict:
    return node["item"] if node["t"] == "not" else {"t": "not", "item": node}


def convert(stl: list[dict]) -> list[dict] | None:
    """Return the outputs of the network or None when the statements are not plain ladder logic."""
    try:
        return _convert(stl)
    except _Fail as exc:
        convert.last_error = str(exc)
        return None


def _convert(stl: list[dict]) -> list[dict]:
    stack: list[_Level] = []
    lvl = _Level()
    outputs: list[dict] = []
    loads: list[str] = []          # L operands waiting for a compare / timer preset
    timers: dict[str, dict] = {}   # "T 33" -> box node created by SD/SE/...
    counters: dict[str, dict] = {}  # "C 30" -> counter box built from CU / S / R / L C
    last: dict | None = None       # RLO expression kept after an output (for "= a / = b")
    fresh = True                   # next A/O starts a new logic string

    def rlo() -> dict:
        v = lvl.value()
        if v is None:
            if last is None:
                raise _Fail
            return last
        return v

    boxes: list[dict] = []         # every box created (calc / call / timer), in order
    used: set[int] = set()         # id() of boxes that feed another element
    pend_en: dict | None = None    # EN expression of the open JNB group
    pend_end: str | None = None    # label that closes the group
    pend_ff: dict | None = None    # first half (S or R) of a flip-flop written inside a bracket
    skip_q: str | None = None      # operand of the flip-flop Q that the next "A" re-reads
    i = -1
    while i + 1 < len(stl):
        i += 1
        st = stl[i]
        op, operand = st["op"], st.get("operand", "")
        if pend_end and st.get("label") == pend_end:
            # end of an EN group: "_n: A BR" passes ENO on, "_n: NOP 0" ends the rung branch
            if op == "A" and operand == "BR":
                grp = [b for b in boxes if b.get("_grp") == pend_end]
                if not grp:
                    raise _Fail
                lvl.add("and", grp[-1])
                fresh = False
                pend_en = pend_end = None
                continue
            if op == "NOP":
                pend_en = pend_end = None
                continue
            raise _Fail
        if op in _IGNORE:
            continue
        if skip_q is not None:
            q, skip_q = skip_q, None
            if op == "A" and operand == q:
                continue
        if op == "O" and not operand:  # bare O: OR the AND-strings written so far
            if lvl.mid:
                raise _Fail("or after mid coil")
            if lvl.cur:
                lvl.terms.append(lvl.cur)
                lvl.cur = []
            continue
        if op in ("JC", "JCN", "JU") and operand:
            if stack:
                raise _Fail
            cond = {"t": "const", "value": True} if op == "JU" else rlo()
            outputs.append({"t": "jump", "kind": op, "label": operand, "expr": cond})
            last = cond
            lvl.terms.clear()
            lvl.cur.clear()
            fresh = True
            continue
        if op == "JNB":
            if pend_end or not operand:
                raise _Fail
            en = lvl.value()
            if en is None:
                raise _Fail
            _mark_used(en, used)
            lvl.terms.clear()
            lvl.cur.clear()
            pend_en, pend_end = en, operand
            continue
        if op in ("A", "AN") and operand == "BR":  # ENO of the box just closed (no label)
            if not boxes:
                raise _Fail
            lvl.add("and", boxes[-1])
            continue
        if op == "L" and operand.startswith("C ") and operand in counters:
            nxt = stl[i + 1] if i + 1 < len(stl) else None
            if nxt is None or nxt["op"] != "T":
                raise _Fail("counter value")
            counters[operand]["cv"] = _ref(nxt)
            i += 1
            continue
        if op == "L" and _starts_calc(stl, i):
            node, i = _calc(stl, i)
            node["en"] = pend_en
            node["_grp"] = pend_end
            boxes.append(node)
            continue
        if op in _BIT_OPS and operand and operand.split()[0] != "T" and not operand.startswith("T "):
            join, neg = _BIT_OPS[op]
            if join == "xor":
                raise _Fail
            if join == "or" and lvl.mid:
                raise _Fail("or after mid coil")
            if fresh and lvl.cur == [] and not lvl.terms:
                join = "and"
            lvl.add(join, _contact(st, neg))
            fresh = False
            continue
        if op in _BIT_OPS and operand.startswith("T "):  # contact on a timer output
            box = timers.get(operand)
            if box is None or op not in ("A", "O"):
                raise _Fail
            lvl.add(_BIT_OPS[op][0], box)
            fresh = False
            continue
        if op in _PAREN:
            if _PAREN[op][0] == "or" and lvl.mid:
                raise _Fail("or after mid coil")
            stack.append(lvl)
            lvl = _Level(*_PAREN[op])
            continue
        if op == ")":
            if not stack:
                raise _Fail
            inner = lvl.value()
            join, neg = lvl.join, lvl.neg
            lvl = stack.pop()
            if inner is None:
                raise _Fail
            lvl.add(join, _neg(inner) if neg else inner)
            fresh = False
            continue
        if op == "L":
            loads.append(_ref(st))
            if len(loads) > 2:
                loads.pop(0)
            continue
        if op in _CMP:
            if len(loads) != 2 or lvl.cur or lvl.terms:
                raise _Fail  # compare must open its own bracket: A( L a L b >R )
            node = {"t": "cmp", "op": op, "a": loads[0], "b": loads[1]}
            loads.clear()
            lvl.cur.append(node)
            fresh = False
            continue
        if op in ("CU", "CD") and operand.startswith("C "):
            box = counters.get(operand)
            if box is None:
                box = {"t": "counter", "n": operand}
                counters[operand] = box
                boxes.append(box)
            box["cu" if op == "CU" else "cd"] = rlo()
            _mark_used(box["cu" if op == "CU" else "cd"], used)
            lvl.terms.clear()
            lvl.cur.clear()
            fresh = True
            continue
        if op in ("S", "R") and operand.startswith("C "):
            box = counters.get(operand)
            if box is None:
                box = {"t": "counter", "n": operand}
                counters[operand] = box
                boxes.append(box)
            box["s" if op == "S" else "r"] = rlo()
            _mark_used(box["s" if op == "S" else "r"], used)
            if op == "S":
                if not loads:
                    raise _Fail("counter preset")
                box["pv"] = loads[-1]["name"]
            loads.clear()
            lvl.terms.clear()
            lvl.cur.clear()
            fresh = True
            continue
        if op in ("A", "AN", "O", "ON") and operand.startswith("C ") and operand in counters:
            if op not in ("A", "O"):
                raise _Fail
            lvl.add(_BIT_OPS[op][0], counters[operand])
            fresh = False
            continue
        if op in _TIMER_OPS:
            if len(loads) < 1 or not operand.startswith("T "):
                raise _Fail
            box = {"t": "timer", "kind": op, "n": operand, "tv": loads[-1]["name"], "en": rlo()}
            _mark_used(box["en"], used)
            boxes.append(box)
            timers[operand] = box
            loads.clear()
            lvl.terms.clear()
            lvl.cur.clear()
            last = box["en"]
            fresh = True
            continue
        if op in ("FP", "FN"):
            lvl_val = lvl.value()
            if lvl_val is None:
                raise _Fail
            node = {"t": "edge", "kind": "P" if op == "FP" else "N", "mem": st.get("name") or operand, "item": lvl_val}
            lvl.terms.clear()
            lvl.cur[:] = [node]
            continue
        if op == "NOT":
            v = lvl.value()
            if v is None:
                raise _Fail
            lvl.terms.clear()
            lvl.cur[:] = [_neg(v)]
            continue
        if op == "CALL":
            node = dict(_parse_call(operand), t="call", en=pend_en, _grp=pend_end, title=(st.get("name") or "").strip('"'))
            dirs = {a["param"]: a.get("dir") for a in st.get("args", [])}
            ops = {a["param"]: a.get("operand") for a in st.get("args", [])}
            for a in node["args"]:
                if a["param"] in dirs:
                    a["dir"] = dirs[a["param"]]
                if ops.get(a["param"]):
                    a["operand"] = ops[a["param"]]  # the address behind the symbol, for the live view
            boxes.append(node)
            fresh = True
            continue
        if op in ("SET", "CLR"):
            lvl.terms.clear()
            lvl.cur[:] = [{"t": "const", "value": op == "SET"}]
            fresh = False
            continue
        if op == "=" and operand and not operand.startswith(("L ", "T ", "C ")):
            # a coil in the middle of a rung: STEP 7 writes "= X" followed by "A X" and the logic carries on from X
            nxt = stl[i + 1] if i + 1 < len(stl) else None
            val = lvl.value()
            if val is not None and nxt and nxt["op"] == "A" and nxt.get("operand") == operand and not nxt.get("label"):
                node = {"t": "midcoil", "name": st.get("name") or operand, "operand": operand,
                        "address": st.get("address", ""), "item": val}
                lvl.terms.clear()
                lvl.cur[:] = [node]
                lvl.mid = True
                fresh = False
                i += 1
                continue
        if op in ("S", "R") and stack and operand and not operand.startswith(("L ", "T ", "C ")):
            # set and reset of one bit inside a bracket: a flip-flop box whose Q feeds the rest of the rung
            if pend_ff is None:
                pend_ff = {"op": op, "operand": operand, "name": st.get("name") or operand,
                           "address": st.get("address", ""), "expr": rlo()}
                lvl.terms.clear()
                lvl.cur.clear()
                fresh = True
                continue
            if pend_ff["op"] == op or pend_ff["operand"] != operand:
                raise _Fail("flip-flop")
            mine = rlo()
            first_set = pend_ff["op"] == "S"
            node = {"t": "flipflop", "kind": "SR" if first_set else "RS", "name": pend_ff["name"],
                    "operand": operand, "address": pend_ff["address"],
                    "s": pend_ff["expr"] if first_set else mine, "r": mine if first_set else pend_ff["expr"]}
            pend_ff = None
            lvl.terms.clear()
            lvl.cur[:] = [node]
            skip_q = operand
            fresh = False
            continue
        if op in ("=", "S", "R"):
            if stack:
                raise _Fail
            outputs.append({"t": {"=": "coil", "S": "set", "R": "reset"}[op], "name": st.get("name") or operand,
                            "operand": operand, "address": st.get("address", ""), "expr": rlo()})
            last = outputs[-1]["expr"]
            lvl.terms.clear()
            lvl.cur.clear()
            fresh = True
            continue
        raise _Fail(op)  # anything else is not modelled yet
    if stack or pend_end or pend_ff:
        raise _Fail
    if not outputs and not boxes and all(x["op"] in ("SET", "CLR", "SAVE", "NOP", "BLD") for x in stl):
        return []  # an empty network (SET / SAVE only)
    _inline_temp_bits(outputs, boxes)
    outputs[:] = _merge_flipflops(outputs)
    for out in outputs:
        if out["t"] == "flipflop":
            _mark_used(out["s"], used)
            _mark_used(out["r"], used)
        else:
            _mark_used(out["expr"], used)
    for b in boxes:
        if id(b) not in used:
            outputs.append(b)
    if not outputs:
        raise _Fail("no output")
    for b in boxes:
        b.pop("_grp", None)
    return outputs


def _merge_flipflops(outputs: list[dict]) -> list[dict]:
    """Two neighbouring logic strings that set and reset the same bit are one flip-flop box in STEP 7:
    ``S x`` then ``R x`` is drawn as SR, ``R x`` then ``S x`` as RS (named by the order they run)."""
    merged: list[dict] = []
    k = 0
    while k < len(outputs):
        o = outputs[k]
        n = outputs[k + 1] if k + 1 < len(outputs) else None
        if (n is not None and {o["t"], n["t"]} == {"set", "reset"} and o["operand"] == n["operand"]
                and not o["operand"].startswith(("L ", "C ", "T "))):
            s_out, r_out = (o, n) if o["t"] == "set" else (n, o)
            merged.append({"t": "flipflop", "kind": "SR" if o["t"] == "set" else "RS", "name": o["name"],
                           "operand": o["operand"], "address": o.get("address", ""),
                           "s": s_out["expr"], "r": r_out["expr"]})
            k += 2
        else:
            merged.append(o)
            k += 1
    return merged


def _split_top(text: str) -> list[str]:
    parts, depth, quote, cur = [], 0, False, ""
    for ch in text:
        if ch == '"':
            quote = not quote
        if not quote:
            if ch in "([":
                depth += 1
            elif ch in ")]":
                depth -= 1
            elif ch == "," and depth == 0:
                parts.append(cur.strip())
                cur = ""
                continue
        cur += ch
    if cur.strip():
        parts.append(cur.strip())
    return parts


def _parse_call(operand: str) -> dict:
    """``FB302, DB302 (I_x := L 28.1, Q_y := "Out") "Name", DB302`` -> callee + parameter list."""
    depth, quote, start = 0, False, -1
    for i, ch in enumerate(operand):
        if ch == '"':
            quote = not quote
        elif not quote and ch == "(":
            start = i
            break
    if start < 0:
        return {"callee": operand.strip(), "args": [], "operand": operand}
    end, depth, quote = -1, 0, False
    for i in range(start, len(operand)):
        ch = operand[i]
        if ch == '"':
            quote = not quote
        elif not quote:
            depth += ch == "("
            depth -= ch == ")"
            if depth == 0:
                end = i
                break
    if end < 0:
        raise _Fail
    args = []
    for part in _split_top(operand[start + 1:end]):
        param, sep, value = part.partition(":=")
        if not sep:
            raise _Fail
        args.append({"param": param.strip(), "value": value.strip()})
    tail = operand[end + 1:].strip().lstrip(",").strip()
    return {"callee": operand[:start].strip() + (f" {tail}" if tail else ""), "args": args, "operand": operand}


def _norm_temp(text: str) -> str:
    return " ".join(text.split())


def _has_box(node) -> bool:
    if isinstance(node, list):
        return any(_has_box(i) for i in node)
    if not isinstance(node, dict):
        return False
    if node.get("t") in ("timer", "counter", "call", "calc"):
        return True
    return any(_has_box(node[k]) for k in ("items", "item", "en") if k in node)


def _inline_temp_bits(outputs: list[dict], boxes: list[dict]) -> None:
    """Temp bits set earlier in the network (``= L 28.1``) are replaced by the logic that drives them,
    wherever they are read again (a contact, a box EN or a call parameter)."""
    import copy

    coils = {_norm_temp(o["operand"]): o for o in outputs if o["t"] == "coil" and o["operand"].startswith("L ")}
    if not coils:
        return
    reads: dict[str, int] = {k: 0 for k in coils}

    def count(node):
        if isinstance(node, list):
            for it in node:
                count(it)
        elif isinstance(node, dict):
            if node.get("t") == "contact" and _norm_temp(node["operand"]) in reads:
                reads[_norm_temp(node["operand"])] += 1
            for key in ("items", "item", "en", "expr", "cu", "cd", "s", "r"):
                if key in node:
                    count(node[key])

    for o in outputs:
        if "expr" in o and not (o["t"] == "coil" and _norm_temp(o["operand"]) in coils):
            count(o["expr"])
    for b in boxes:
        count(b)
    # never draw a timer / counter / call twice: a temp bit whose logic holds a box and is read more than once stays a coil
    for k in list(coils):
        if reads[k] > 1 and _has_box(coils[k]["expr"]):
            del coils[k]
    if not coils:
        return
    arg_uses: dict[str, int] = {k: 0 for k in coils}
    for b in boxes:
        for a in b.get("args", []):
            k = _norm_temp(a["value"])
            if k in arg_uses:
                arg_uses[k] += 1
    replaced: set[str] = set()

    def rewrite(node):
        if isinstance(node, list):
            for i, it in enumerate(node):
                node[i] = rewrite(it)
            return node
        if not isinstance(node, dict):
            return node
        if node.get("t") == "contact":
            k = _norm_temp(node["operand"])
            if k in coils:
                replaced.add(k)
                inner = copy.deepcopy(coils[k]["expr"])
                return {"t": "not", "item": inner} if node["neg"] else inner
            return node
        for key in ("items", "item", "en", "expr", "cu", "cd", "s", "r"):
            if key in node:
                node[key] = rewrite(node[key])
        return node

    for o in outputs:
        if o["t"] != "coil" or _norm_temp(o["operand"]) not in coils:
            o["expr"] = rewrite(o["expr"]) if "expr" in o else None
    for b in boxes:
        rewrite(b)
    for k, o in list(coils.items()):
        if arg_uses[k] == 1:
            for b in boxes:
                for a in b.get("args", []):
                    if _norm_temp(a["value"]) == k:
                        a["expr"] = o["expr"]
                        a["inlined_from"] = o["operand"]
                        replaced.add(k)
        if k in replaced and arg_uses[k] <= 1:
            outputs.remove(o)


def _mark_used(node, used: set) -> None:
    if not isinstance(node, dict):
        return
    if node["t"] in ("calc", "call", "timer", "counter"):
        used.add(id(node))
        _mark_used(node.get("en"), used)
        for k in ("cu", "cd", "s", "r"):
            _mark_used(node.get(k), used)
    if node["t"] == "flipflop":
        _mark_used(node["s"], used)
        _mark_used(node["r"], used)
    for k in ("items",):
        for it in node.get(k, []):
            _mark_used(it, used)
    for k in ("item", "en"):
        _mark_used(node.get(k), used)


_BIN = {"+R", "-R", "*R", "/R", "+I", "-I", "*I", "/I", "+D", "-D", "*D", "/D", "MOD"}
_UN = {"ITD", "DTR", "DTB", "ABS", "SQR", "SQRT", "RND", "RND+", "RND-", "TRUNC", "LN", "EXP", "SIN", "COS", "TAN",
       "NEGR", "NEGI", "NEGD", "INVI", "INVD", "ITB", "BTI", "BTD", "CAW", "CAD"}
_PLUMB = {"SET", "SAVE", "CLR", "NOP", "BLD"}


def _starts_calc(stl: list[dict], i: int) -> bool:
    j = i
    while j < len(stl) and stl[j]["op"] == "L":
        j += 1
    if j >= len(stl):
        return False
    op = stl[j]["op"]
    return op in _BIN or op in _UN or op == "T"


def _calc(stl: list[dict], i: int) -> tuple[dict, int]:
    """One LAD box in STL: loads, arithmetic/conversions, ``T dest``, then the ENO plumbing."""
    stack: list = []
    n = len(stl)
    while i < n:
        st = stl[i]
        op = st["op"]
        if op == "L":
            stack.append(_ref(st))
        elif op in _BIN:
            if len(stack) < 2:
                raise _Fail
            b, a = stack.pop(), stack.pop()
            stack.append({"op": op, "args": [a, b]})
        elif op in _UN:
            if not stack:
                raise _Fail
            stack.append({"op": op, "args": [stack.pop()]})
        elif op == "T":
            if len(stack) != 1:
                raise _Fail
            node = {"t": "calc", "dest": st.get("name") or st["operand"], "dest_operand": st["operand"],
                    "expr": stack[0]}
            i += 1
            while i < n and (stl[i]["op"] in _PLUMB or (stl[i]["op"] == "AN" and stl[i]["operand"] == "OV")):
                if stl[i].get("label"):
                    break
                i += 1
            return node, i - 1
        else:
            raise _Fail
        i += 1
    raise _Fail


def evaluate(node: dict, value_of) -> bool | None:
    """Three-valued evaluation: True / False, or None when a needed value is unknown.

    ``value_of(operand)`` returns a bool or None; compare nodes use ``value_of`` on both sides too.
    """
    t = node["t"]
    if t == "contact":
        v = value_of(node["operand"])
        return None if v is None else (not v if node["neg"] else bool(v))
    if t == "const":
        return node["value"]
    if t == "midcoil":
        return evaluate(node["item"], value_of)
    if t == "not":
        v = evaluate(node["item"], value_of)
        return None if v is None else not v
    if t in ("and", "or"):
        vals = [evaluate(i, value_of) for i in node["items"]]
        if t == "and":
            return False if False in vals else (None if None in vals else True)
        return True if True in vals else (None if None in vals else False)
    return None  # boxes need their own models
