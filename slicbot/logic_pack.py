"""Logic pack: the program's ladder as text the bot can read.

Built automatically from the imported logic (same trigger as the import report) and
stored beside logic.json. Per block it holds one entry per network: its title and
comment, then each output (coil, set/reset, function) with the condition that drives
it, written from the real wiring (series = AND, parallel branches = OR).

A question only receives the blocks that match it, plus a short index of every block,
so a program with hundreds of rungs stays cheap to ask about.

Read-only: it describes the imported drawing and never touches a PLC.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from slicbot import ladder_graph as G

PACK_NAME = "logic_pack.json"
RUNG_LIMIT = 900            # characters per network
BUDGET = 24000              # characters of block text sent with one question
_COMPARE = {"GT": ">", "GE": ">=", "LT": "<", "LE": "<=", "EQ": "=", "NE": "<>"}
_STOP = set(
    "the and for how does what why when where which with from this that into have has are was "
    "not you can top plc program look calibrate explain show tell about use used using".split()
)


# ------------------------------------------------------------------ expressions
def _and(*parts):
    flat: list = []
    for part in parts:
        if part in (None, "", ("and", [])):
            continue
        if isinstance(part, tuple) and part[0] == "and":
            flat.extend(part[1])
        else:
            flat.append(part)
    return ("and", flat) if len(flat) != 1 else flat[0]


def _or(parts: list):
    flat: list = []
    for part in parts:
        if isinstance(part, tuple) and part[0] == "or":
            flat.extend(part[1])
        else:
            flat.append(part)
    seen: list = []
    for part in flat:
        if part not in seen:
            seen.append(part)
    if any(p == ("and", []) for p in seen):
        return ("and", [])          # one branch is always on
    return ("or", seen) if len(seen) != 1 else seen[0]


def _fmt(expr, parent: str = "") -> str:
    if expr in (None, ""):
        return "always"
    if isinstance(expr, str):
        return expr
    kind, items = expr
    if not items:
        return "always"
    text = (" AND " if kind == "and" else " OR ").join(_fmt(i, kind) for i in items)
    return f"({text})" if parent and parent != kind else text


def _name(op: dict) -> str:
    tag = str(op.get("tag") or "")
    if tag:
        return tag
    lit = op.get("literal")
    return str(lit) if lit not in (None, "") else "?"


class _Rung:
    def __init__(self, network: dict, notes: dict[str, str]):
        self.graph = G.build_rung_graph(network)
        self.nodes = self.graph.nodes
        self.notes = notes
        self.memo: dict[tuple, Any] = {}
        self.busy: set[tuple] = set()

    def note(self, el: dict) -> str:
        tag = str(el.get("tag") or "")
        desc = str(el.get("description") or "").strip()
        if tag and desc and tag not in self.notes:
            self.notes[tag] = desc
        return tag

    def feeds(self, nid: str, pin) -> list:
        key = (nid, "L", pin)
        out: list = []
        for net in self.graph.nets:
            if key in net["sinks"]:
                out.extend(net["sources"])
        return out

    def cond_in(self, nid: str, pin):
        srcs = self.feeds(nid, pin)
        if not srcs:
            return ("and", [])
        return _or([self.value(s) for s in srcs])

    def value(self, src):
        nid, _side, pin = src
        if nid == "RAIL":
            return ("and", [])
        key = (nid, pin)
        if key in self.memo:
            return self.memo[key]
        if key in self.busy:
            return "?loop?"
        self.busy.add(key)
        try:
            node = self.nodes.get(nid)
            el = node.element if node else None
            val: Any = "?"
            if el is not None:
                kind = el.get("type")
                if kind == "contact":
                    tag = self.note(el)
                    k = str(el.get("kind") or "NO")
                    if k == "NC":
                        item = f"NOT {tag}"
                    elif k in ("P", "N"):
                        item = f"{'rising' if k == 'P' else 'falling'} edge of {tag}"
                    else:
                        item = tag
                    val = _and(self.cond_in(nid, None), item)
                elif kind == "call":
                    val = self.cond_in(nid, None)
                elif kind == "function":
                    enable = self.cond_in(nid, -1)
                    if pin is None or pin < 0:
                        val = enable
                    else:
                        val = _and(enable, self.function_result(nid, el, pin))
                else:
                    val = self.cond_in(nid, None)
            self.memo[key] = val
            return val
        finally:
            self.busy.discard(key)

    def pin_operand(self, nid: str, el: dict, pin: dict) -> str:
        op = pin.get("operand") or {}
        text = _name(op) if (op.get("tag") or op.get("literal") not in (None, "")) else ""
        if text and text != "?":
            if op.get("tag") and op.get("description") and op["tag"] not in self.notes:
                self.notes[op["tag"]] = str(op["description"]).strip()
            return text
        idx = pin.get("index")
        if idx is None:
            m = re.search(r"(\d+)$", str(pin.get("pin") or ""))
            idx = int(m.group(1)) if m else 0
        srcs = self.feeds(nid, int(idx))
        if srcs:
            return "result of " + _fmt(_or([self.pin_source_text(s) for s in srcs]))
        return "?"

    def pin_source_text(self, src) -> str:
        nid, _side, _pin = src
        node = self.nodes.get(nid)
        el = node.element if node else None
        if el is None:
            return "?"
        return f"{el.get('instruction')} output"

    def function_result(self, nid: str, el: dict, pin: int):
        instr = str(el.get("instruction") or "")
        ins = [p for p in el.get("pins") or [] if p.get("dir") != "out"]
        ins.sort(key=lambda p: _pin_no(p))
        prefix = instr.split("_", 1)[0]
        if prefix in _COMPARE and len(ins) >= 2:
            a = self.pin_operand(nid, el, ins[0])
            b = self.pin_operand(nid, el, ins[1])
            return f"{a} {_COMPARE[prefix]} {b}"
        return f"{instr} output"

    def describe(self) -> list[str]:
        lines: list[str] = []
        for nid, node in self.nodes.items():
            el = node.element
            if el is None:
                continue
            kind = el.get("type")
            if kind == "coil":
                tag = self.note(el)
                k = str(el.get("kind") or "coil")
                cond = _fmt(self.cond_in(nid, None))
                verb = {
                    "set": f"{tag} is SET (latched on) when",
                    "reset": f"{tag} is RESET (cleared) when",
                    "neg": f"{tag} is ON when NOT",
                    "pos": f"{tag} pulses on the rising edge of",
                }.get(k, f"{tag} is ON when")
                if k in ("neg", "pos"):
                    lines.append(f"{verb} ({cond})")
                else:
                    lines.append(f"{verb} {cond}")
            elif kind == "call":
                target = el.get("target") or el.get("name") or "?"
                lines.append(f"CALL {target} when {_fmt(self.cond_in(nid, None))}")
            elif kind == "function":
                instr = str(el.get("instruction") or "FUNCTION")
                if instr.split("_", 1)[0] in _COMPARE:
                    # Compare boxes are conditions; they show up inside the outputs they gate.
                    continue
                ins = sorted((p for p in el.get("pins") or [] if p.get("dir") != "out"), key=_pin_no)
                outs = [p for p in el.get("pins") or [] if p.get("dir") == "out"]
                args = ", ".join(f"{p.get('pin')}={self.pin_operand(nid, el, p)}" for p in ins)
                dest = ", ".join(
                    f"{o.get('pin')}->{_name(o.get('operand') or {})}"
                    for o in outs if (o.get("operand") or {}).get("tag")
                )
                inst = (el.get("instance") or {}).get("tag")
                extra = f" instance {inst}" if inst else ""
                lines.append(
                    f"{instr}({args}{extra}){(' ' + dest) if dest else ''} runs when "
                    f"{_fmt(self.cond_in(nid, -1))}"
                )
        return lines


def _pin_no(pin: dict) -> int:
    if pin.get("index") is not None:
        return int(pin["index"])
    m = re.search(r"(\d+)$", str(pin.get("pin") or ""))
    return int(m.group(1)) if m else 0


# ------------------------------------------------------------------ blocks
def block_text(block: dict) -> dict:
    """One logic block as separate network entries (each with its own tag meanings)."""
    nets: list[dict] = []
    comment = ""
    calls: list[str] = []
    unknown = 0
    for net in block.get("networks") or []:
        kind = net.get("kind") or "logic"
        number = net.get("number") or net.get("index")
        if kind == "empty":
            continue
        if kind == "comment":
            comment = re.sub(r"[<>=*#\-_]{3,}", " ", str(net.get("text") or net.get("title") or "")).strip()
            comment = re.sub(r"\s+", " ", comment)
            continue
        head = f"Network {number}" + (f": {comment}" if comment else "")
        comment = ""
        notes: dict[str, str] = {}
        try:
            if "stl" in net:  # STEP 7 source network: statements already summarised at import
                body = ([f"Title: {net['title']}"] if net.get("title") else []) + (
                    [f"Note: {net['comment']}"] if net.get("comment") else []
                ) + list(net.get("summary") or []) + list(net.get("data") or [])
                if net.get("layout") == "stl":
                    body.insert(0, "(statement list, read top to bottom; = assigns the running result)")
            else:
                body = _Rung(net, notes).describe()
        except Exception as exc:  # one odd rung must not lose the block
            body = [f"(could not be summarised: {type(exc).__name__})"]
        for el in net.get("elements") or []:
            if el.get("type") == "call" and (el.get("target") or el.get("name")):
                calls.append(str(el.get("target") or el.get("name")))
            if el.get("type") == "function" and str(el.get("instruction") or "").startswith("unsupported"):
                unknown += 1
        text = head + "\n" + "\n".join("  " + line for line in body)
        if len(text) > RUNG_LIMIT:
            text = text[:RUNG_LIMIT] + " …"
        used = [t for t in notes if re.search(rf"(?<![A-Za-z0-9_]){re.escape(t)}(?![A-Za-z0-9_])", text)]
        legend = "; ".join(f"{t} = {notes[t]}" for t in used[:12])
        if legend:
            text += "\n  where: " + legend
        nets.append({"n": number, "text": text})
    return {
        "key": block.get("key"),
        "name": block.get("name"),
        "target": block.get("target") or "",
        "nets": nets,
        "calls": sorted(set(calls)),
        "rungs": len(nets),
        "exact": block.get("layout_source") == "exact",
        "unknown": unknown,
    }


def build(ir: dict) -> dict:
    blocks = [block_text(b) for b in ir.get("blocks") or [] if isinstance(b, dict) and b.get("kind") in {"LD", "STL"}]
    index = ["Program blocks (the networks that match the question follow):"]
    for b in blocks:
        called = f"; calls {', '.join(b['calls'])}" if b["calls"] else ""
        flag = "" if b["exact"] else " [APPROXIMATE]"
        index.append(f"- {b['key']}: {b['rungs']} networks{called}{flag}")
    return {"index": "\n".join(index), "blocks": blocks}


def write_beside(version_dir: Path, ir: dict) -> None:
    try:
        (version_dir / PACK_NAME).write_text(json.dumps(build(ir)), encoding="utf-8")
    except Exception:
        pass


def read(version_dir: Path) -> dict | None:
    path = version_dir / PACK_NAME
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    except (OSError, ValueError):
        return None


# ------------------------------------------------------------------ selection
def _skeleton(word: str) -> str:
    """Rig programs abbreviate: torque -> trq, pressure -> prs. Consonants of the word."""
    return re.sub(r"[aeiou]", "", word.lower())


def _terms(question: str) -> set[str]:
    return {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9_]{2,}", question)} - _STOP


def _score_net(text: str, block_key: str, terms: set[str]) -> float:
    low = text.lower()
    key = block_key.lower()
    score = 0.0
    for t in terms:
        hits = len(re.findall(rf"(?<![a-z0-9]){re.escape(t)}", low))
        score += min(hits, 3)
        if len(t) >= 4 and (t[:4] in key or (len(_skeleton(t)) >= 3 and _skeleton(t)[:3] in key)):
            score += 3  # the block is named after the topic
    return score


def select(pack: dict, question: str, budget: int = BUDGET) -> str:
    """The index plus the networks that best match the question (within the budget)."""
    terms = _terms(question)
    pool: list[tuple[float, dict, dict]] = []
    for b in pack.get("blocks") or []:
        for net in b.get("nets") or []:
            sc = _score_net(net["text"], str(b["key"]), terms)
            if sc > 0:
                pool.append((sc, b, net))
    pool.sort(key=lambda p: -p[0])
    chosen: dict[str, list[dict]] = {}
    used = 0
    for sc, b, net in pool:
        if used + len(net["text"]) > budget:
            continue
        chosen.setdefault(b["key"], []).append(net)
        used += len(net["text"])
    out = [pack.get("index", "")]
    for b in pack.get("blocks") or []:
        picked = chosen.get(b["key"])
        if not picked:
            continue
        picked.sort(key=lambda n: (isinstance(n["n"], str), n["n"]))
        flag = "layout exact" if b["exact"] else "APPROXIMATE layout"
        extra = f"; {b['unknown']} unnamed function boxes in this block" if b.get("unknown") else ""
        out.append(f"### Block {b['key']} ({flag}{extra}) - matching networks only\n" + "\n".join(n["text"] for n in picked))
    if not chosen:
        out.append("(No network matches the words in the question; name the block or the equipment.)")
    return "\n\n".join(out)


def select_networks(pack: dict, wanted: list[tuple[str, object]], budget: int = 3500, per_net: int = 900) -> str:
    """Specific networks, in the order given: wanted = [(block key, network number), ...].  Used for "what do these
    values do": the logic around where each logged tag is used.  Same wording and flags as select()."""
    by_key = {str(b.get("key")): b for b in pack.get("blocks") or []}
    picked: dict[str, list[dict]] = {}
    seen: set[tuple[str, str]] = set()
    used = 0
    for key, num in wanted:
        b = by_key.get(str(key))
        if not b or (str(key), str(num)) in seen:
            continue
        net = next((n for n in b.get("nets") or [] if str(n["n"]) == str(num)), None)
        if net is None or "Title: Block interface" in net["text"]:  # the variable list says nothing about what a value means
            continue
        text = net["text"] if len(net["text"]) <= per_net else net["text"][:per_net] + " …"
        if used + len(text) > budget:
            continue
        seen.add((str(key), str(num)))
        picked.setdefault(str(key), []).append({"n": net["n"], "text": text})
        used += len(text)
    out = []
    for key, nets in picked.items():
        b = by_key[key]
        flag = "layout exact" if b.get("exact") else "APPROXIMATE layout"
        nets.sort(key=lambda n: (isinstance(n["n"], str), n["n"]))
        out.append(f"### Block {key}" + (f" {b['name']}" if b.get("name") else "") + f" ({flag}) - networks that use the logged values\n"
                   + "\n".join(n["text"] for n in nets))
    return "\n\n".join(out)
