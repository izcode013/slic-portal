"""Proficy LD drawing import from the CArchive cell grid.

The Data stream of each LD block is the drawing. Slot positions and object-id
links build the IR. XRef is not used for layout.
"""
from __future__ import annotations

import contextvars
import re

import struct
from typing import Any

IMPORTER_VERSION = "13"

# Connection mask in the second byte of a cell body.
LINK_LEFT = 0x01
LINK_UP = 0x02
LINK_RIGHT = 0x04
LINK_DOWN = 0x08

# LDFunctionHead bytes 4-5 are the function family. The segment payload is
# the PME instruction ID from instructions.xml. The family must own that ID.
_INSTRUCTION_IDS: dict[int, str] = {
    45: "ADD_INT",
    47: "SUB_INT",
    49: "MUL_INT",
    51: "DIV_INT",
    74: "MUL_REAL",
    75: "DIV_REAL",
    187: "REAL_TO_INT",
    208: "INT_TO_REAL",
    233: "MOVE_WORD",
    235: "MOVE_INT",
    237: "MOVE_BOOL",
    347: "SCALE_INT",
    409: "DINT_TO_INT",
    426: "GT_INT",
    430: "GE_INT",
    434: "LT_INT",
    438: "LE_INT",
    442: "RANGE_INT",
    541: "SWAP_WORD",
    615: "SCALE_DINT",
    745: "PNIO_DEV_COMM",
}

_HEAD_FAMILY: dict[int, frozenset[int]] = {
    1: frozenset({187, 208, 233, 235, 237, 409, 541}),
    2: frozenset({45, 47, 49, 51, 74, 75, 426, 430, 434, 438, 745}),
    3: frozenset({442}),
    5: frozenset({347, 615}),
}

# Instruction ids are numbered per controller family, so ids this table does not
# know are learned from the project's own XRef (see proficy.learn_instruction_ids)
# and held here only while that project is being imported.
LEARNED_IDS: contextvars.ContextVar[dict[int, str]] = contextvars.ContextVar("learned_ids", default={})

# Kept for callers that still name a function from kind and payload.
_PAYLOAD_NAMES: dict[tuple[int, int], str] = {
    (2, 0xE9): "MOVE_WORD",
    (2, 0xEB): "MOVE_INT",
    (2, 0xED): "MOVE_BOOL",
    (2, 0xBB): "REAL_TO_INT",
    (3, 0x4A): "MUL_REAL",
    (3, 0x1B6): "LE_INT",
    (2, 0x21D): "SWAP_WORD",
    (3, 0x2F): "SUB_INT",
    (3, 0x2D): "ADD_INT",
    (3, 0x31): "MUL_INT",
    (3, 0x33): "DIV_INT",
    (6, 0x15B): "SCALE_INT",
    (3, 0x1B2): "LT_INT",
    (3, 0x1AE): "GE_INT",
    (3, 0x1AA): "GT_INT",
    (3, 0x2E9): "PNIO_DEV_COMM",
    (4, 0x1BA): "RANGE_INT",
    (6, 0x267): "SCALE_DINT",
    (2, 0x199): "DINT_TO_INT",
    (2, 0xD0): "INT_TO_REAL",
    (3, 0x4B): "DIV_REAL",
}


_EXTRA: dict[str, int] = {}


def _map_extra(cell: dict) -> int:
    """Archive map indices taken by objects nested inside a cell (experiment hook)."""
    if not _EXTRA:
        return 0
    n = 0
    if "literal" in cell:
        n += _EXTRA.get("lit", 0)
    if cell.get("instance"):
        n += _EXTRA.get("inst", 0)
    n += _EXTRA.get(cell.get("class") or "", 0)
    return n


class LdParseError(ValueError):
    """The drawing stream could not be walked."""


def _u16(blob: bytes, at: int) -> int:
    if at + 2 > len(blob):
        raise LdParseError(f"truncated WORD at {at}")
    return struct.unpack_from("<H", blob, at)[0]


def _u32(blob: bytes, at: int) -> int:
    if at + 4 > len(blob):
        raise LdParseError(f"truncated DWORD at {at}")
    return struct.unpack_from("<I", blob, at)[0]


def _class_name_at(blob: bytes, at: int) -> tuple[str, int, int] | None:
    if at + 6 > len(blob) or blob[at : at + 2] != b"\xff\xff":
        return None
    schema = _u16(blob, at + 2)
    nlen = _u16(blob, at + 4)
    if not (2 <= nlen <= 64) or at + 6 + nlen > len(blob):
        return None
    raw = blob[at + 6 : at + 6 + nlen]
    if not all(32 <= c < 127 for c in raw):
        return None
    name = raw.decode("ascii")
    if not name[0].isalpha() or not all(ch.isalnum() or ch == "_" for ch in name):
        return None
    if schema > 64:
        return None
    return name, schema, at + 6 + nlen


def _read_comment_string(blob: bytes, at: int) -> tuple[str, int]:
    if blob[at : at + 2] != b"\xff\xff":
        raise LdParseError(f"comment string marker missing at {at}")
    pos = at + 4
    n = blob[pos]
    pos += 1
    if n == 0xFF:
        n = _u16(blob, pos)
        pos += 2
        if n == 0xFFFF:
            n = _u32(blob, pos)
            pos += 4
    if pos + n > len(blob):
        raise LdParseError(f"comment string overruns at {at}")
    return blob[pos : pos + n].decode("latin1"), pos + n


def _read_short_string(blob: bytes, at: int) -> tuple[str, int]:
    if at >= len(blob):
        raise LdParseError(f"truncated string at {at}")
    n = blob[at]
    pos = at + 1
    if n == 0xFF:
        n = _u16(blob, pos)
        pos += 2
        if n == 0xFFFF:
            n = _u32(blob, pos)
            pos += 4
    if pos + n > len(blob):
        raise LdParseError(f"string overruns at {at}")
    return blob[pos : pos + n].decode("latin1"), pos + n


def _grid_size(blob: bytes, count: int, header_end: int) -> tuple[int, int]:
    header = blob[:header_end]
    found: tuple[int, int] | None = None
    for at in range(0, max(0, len(header) - 7)):
        rows = _u32(header, at)
        cols = _u32(header, at + 4)
        if 1 <= rows <= 4096 and 1 <= cols <= 256 and rows * cols == count:
            found = (rows, cols)
    if found is None:
        raise LdParseError(f"header does not hold rows*cols equal to array count {count}")
    return found


def _call_targets(header: bytes, names_by_id: dict[int, str]) -> list[str]:
    """Call targets stored in the Data header, in call-ordinal order."""
    targets: list[str] = []
    at = 0
    while at + 4 <= len(header):
        if header[at : at + 2] == b"\x16\x00" and at + 4 <= len(header):
            bid = _u16(header, at + 2)
            if bid in names_by_id:
                targets.append(names_by_id[bid])
                at += 4
                continue
        at += 1
    return targets


def _next_is_slot(
    blob: bytes,
    at: int,
    class_by_index: dict[int, str],
    object_by_index: dict[int, str],
) -> bool:
    if at + 2 > len(blob):
        return True
    word = _u16(blob, at)
    if word == 0 or word == 0xFFFF:
        return True
    if word & 0x8000:
        return (word & 0x7FFF) in class_by_index
    return word in object_by_index


def _tag_info(tid: int, tags: dict[int, dict]) -> dict[str, str]:
    info = tags.get(tid) or {}
    name = info.get("name") or f"#{tid}"
    return {
        "tag": name,
        "address": info.get("address") or "",
        "description": info.get("comment") or "",
        "tid": tid,
    }


_BIT_AREAS = {"G", "I", "Q", "M", "T", "S", "SA", "SB", "SC"}
_TYPE_BITS = {"BOOL": 1, "BYTE": 8, "INT": 16, "UINT": 16, "WORD": 16, "DINT": 32, "UDINT": 32,
              "DWORD": 32, "REAL": 32}
_TYPE_WORDS = {"INT": 1, "UINT": 1, "WORD": 1, "DINT": 2, "UDINT": 2, "DWORD": 2, "REAL": 2}


def _subscript_array_element(cell: dict, text: str, info: dict) -> None:
    """Machine Edition shows ``name[N]`` for element N of an array tag, at address base + N
    elements (bit areas count bits: INT = 16 per element; word areas count words).
    Other tags keep the old ``name[bit]`` form and the base address."""
    name = cell.get("tag") or ""
    if not (name.endswith("[0]") and text.isdigit()):
        cell["tag"] = f"{name}[{text}]"
        return
    index = int(text)
    cell["tag"] = f"{name[:-3]}[{index}]"
    address = cell.get("address") or ""
    m = re.fullmatch(r"%([A-Z]{1,2})(\d{4,5})", address)
    if not m or not index:
        return
    area, number = m.group(1), int(m.group(2))
    kind = str(info.get("datatype") or "").upper()
    step = (_TYPE_BITS if area in _BIT_AREAS else _TYPE_WORDS).get(kind)
    if step:
        width = len(m.group(2))
        cell["address"] = f"%{area}{number + index * step:0{width}d}"


def _parse_body(
    blob: bytes,
    at: int,
    name: str,
    tags: dict[int, dict],
    class_by_index: dict[int, str],
    object_by_index: dict[int, str],
) -> tuple[int, dict[str, Any]]:
    start = at
    n = len(blob)
    cell: dict[str, Any] = {"class": name}

    if name == "LDComment":
        if at + 4 > n:
            raise LdParseError(f"truncated LDComment at {start}")
        at += 4
        text, at = _read_comment_string(blob, at)
        cell["text"] = text
    elif name in {"LDShuntHorz", "LDShuntVert"}:
        if at + 4 > n:
            raise LdParseError(f"truncated {name} at {start}")
        cell["connect"] = blob[at + 1]
        at += 4
    elif name == "LDFunctionHead":
        if at + 6 > n:
            raise LdParseError(f"truncated LDFunctionHead at {start}")
        cell["connect"] = blob[at + 1]
        cell["head_bytes"] = bytes(blob[at : at + 6])
        cell["head_code"] = int.from_bytes(blob[at + 4 : at + 6], "little")
        at += 6
    elif name == "LDFunctionSegment":
        if at + 7 > n:
            raise LdParseError(f"truncated LDFunctionSegment at {start}")
        cell["connect"] = blob[at + 1]
        cell["pin"] = blob[at + 4]
        cell["head"] = _u16(blob, at + 5)
        at += 7
        if not _next_is_slot(blob, at, class_by_index, object_by_index):
            kind = blob[at]
            at += 1
            payload = _u32(blob, at)
            at += 4
            at += 1  # flag
            cell["kind"] = kind
            cell["payload"] = payload
            if blob[at : at + 4] == b"\xff\xff\xff\xff":
                at += 4
            elif blob[at : at + 2] == b"\x02\x00" and blob[at + 10 : at + 12] == b"\xff\xff":
                # Instruction with an instance variable (timers, counters): a tag
                # reference (word 2, scope u32, variable id u32) then the end marker.
                tid = _u32(blob, at + 6)
                cell.update(_tag_info(tid, tags))
                cell["tag_id"] = tid
                # Machine Edition prints a timer/counter instance without the array index.
                cell["instance"] = re.sub(r"\[0\]$", "", cell.get("tag") or "")
                at += 12
            elif blob[at : at + 4] == b"\xff\xff\x0a\xff":
                at += 8
                text, at = _read_short_string(blob, at)
                cell["param"] = text
            else:
                raise LdParseError(f"unknown LDFunctionSegment trailer at {at}")
    elif name in {"LDContactPtransIEC", "LDContactNtransIEC"}:
        if at + 30 > n:
            raise LdParseError(f"truncated {name} at {start}")
        cell["connect"] = blob[at + 1]
        tid = _u32(blob, at + 10)
        cell.update(_tag_info(tid, tags))
        cell["tag_id"] = tid
        at += 30
    elif name in {
        "LDDataInput",
        "LDDataOutput",
        "LDContactNO",
        "LDContactNC",
        "LDCoilNO",
        "LDCoilSet",
        "LDCoilReset",
        "LDCoilNC",
        "LDCoilPtrans",
    }:
        if at + 6 > n:
            raise LdParseError(f"truncated {name} at {start}")
        cell["connect"] = blob[at + 1]
        if at + 6 <= n and blob[at + 4 : at + 6] == b"\x01\xff":
            # Bit reference: tag, then a literal bit index. Inputs keep the segment WORD.
            tag_at = blob.find(b"\x72\x08\x00\x00", at, min(n, at + 20))
            if tag_at < 0 and blob[at + 6 : at + 8] == b"\x02\x00":
                tag_at = at + 8  # scope-less tag reference (scope u32, variable id u32)
            if tag_at < 0:
                raise LdParseError(f"unknown {name} bit operand at {start}")
            tid = _u32(blob, tag_at + 4)
            cell.update(_tag_info(tid, tags))
            cell["tag_id"] = tid
            pos = tag_at + 8
            if blob[pos : pos + 2] == b"\x0a\xff":
                pos += 2
                pos += 4
                text, pos = _read_short_string(blob, pos)
                cell["bit"] = text
                _subscript_array_element(cell, text, tags.get(tid) or {})
            if name == "LDDataInput":
                cell["segment"] = _u16(blob, pos)
                pos += 2
            at = pos
        else:
            tag_at = blob.find(b"\x72\x08\x00\x00", at, min(n, at + 16))
            nwords = 2
            if (tag_at < 0 and blob[at + 4 : at + 6] in (b"\x02\x00", b"\x03\x00")
                    and not (name == "LDDataInput" and blob[at + 2 : at + 4] == b"\x01\x00")):
                nwords = blob[at + 4]  # 3 = a third u32 (e.g. index) follows the variable id
                # Tag reference whose scope word is not the usual 0x0872 (system / CPU
                # tags in other projects): scope u32 at +6, variable id u32 at +10.
                tag_at = at + 6
            is_literal = name == "LDDataInput" and blob[at + 2 : at + 4] == b"\x01\x00"
            if tag_at >= 0 and not is_literal:
                body_len = 6 + 4 * nwords + (2 if name == "LDDataInput" else 0)
                if at + body_len > n:
                    raise LdParseError(f"truncated {name} at {start}")
                tid = _u32(blob, tag_at + 4)
                cell.update(_tag_info(tid, tags))
                cell["tag_id"] = tid
                if name == "LDDataInput":
                    cell["segment"] = _u16(blob, at + body_len - 2)
                at += body_len
            elif name == "LDDataInput" and blob[at + 4] == 0x0B:
                # REAL literal: double, text, segment WORD.
                text, end = _read_short_string(blob, at + 14)
                cell["literal"] = text
                cell["segment"] = _u16(blob, end)
                at = end + 2
            elif name == "LDDataInput":
                value = _u32(blob, at + 6)
                text, end = _read_short_string(blob, at + 10)
                cell["literal"] = text
                cell["value"] = value
                cell["segment"] = _u16(blob, end)
                at = end + 2
            else:
                raise LdParseError(f"unknown {name} operand at {start}")
    elif name == "LDCall":
        if at + 8 > n:
            raise LdParseError(f"truncated LDCall at {start}")
        cell["connect"] = blob[at + 1]
        cell["ordinal"] = _u32(blob, at + 6)
        # Calls whose connection byte is 0 occupy 68 bytes. Calls with a
        # left link occupy 64 bytes.
        at += 68 if blob[at + 1] == 0 else 64
        if at > n:
            raise LdParseError(f"truncated LDCall at {start}")
    else:
        raise LdParseError(f"unsupported class {name} at {start}")
    cell["length"] = at - start
    return at, cell


def parse_ld_data(
    blob: bytes,
    tags: dict[int, dict],
    names_by_id: dict[int, str] | None = None,
) -> dict[str, Any]:
    """Walk one LD Data stream into grid cells."""
    names_by_id = names_by_id or {}
    at = 0
    while at < len(blob) and _class_name_at(blob, at) is None:
        at += 1
    if at >= len(blob):
        raise LdParseError("No CArchive class record in Data")
    header_end = at
    named = _class_name_at(blob, at)
    if named is None or named[0] != "CObArray":
        raise LdParseError(f"Expected CObArray at {at}")
    _name, _schema, body = named
    class_by_index: dict[int, str] = {}
    map_count = 1
    class_index = map_count
    map_count += 1
    object_index = map_count
    map_count += 1
    class_by_index[class_index] = "CObArray"
    object_by_index: dict[int, str] = {object_index: "CObArray"}
    count = _u16(blob, body)
    count_size = 2
    if count == 0xFFFF:
        count = _u32(blob, body + 2)
        count_size = 6
    rows, cols = _grid_size(blob, count, header_end)
    calls = _call_targets(blob[:header_end], names_by_id)
    at = body + count_size

    cells: list[dict[str, Any]] = []
    slot = 0
    nulls = 0
    error = ""
    drift: list[dict[str, Any]] = []  # map-index repairs (reported by diagnostics)
    referenced: set[int] = set()
    while slot < count:
        if at + 2 > len(blob):
            # Trailing empty cells may be omitted once the stream ends.
            nulls += count - slot
            slot = count
            break
        word = _u16(blob, at)
        if word == 0:
            nulls += 1
            at += 2
            slot += 1
            continue
        row = slot // cols
        col = slot % cols
        shared = False
        if word == 0xFFFF:
            named = _class_name_at(blob, at)
            if named is None:
                error = f"bad new class at slot {slot}"
                break
            cname, _schema, body_at = named
            class_index = map_count
            map_count += 1
            object_index = map_count
            map_count += 1
            class_by_index[class_index] = cname
            object_by_index[object_index] = cname
            at = body_at
            name = cname
        elif word & 0x8000:
            class_index = word & 0x7FFF
            name = class_by_index.get(class_index)
            if name is None:
                # The archive map counter drifted (some object takes indices we do
                # not count). A reference can only name a class defined earlier, so
                # the first reference to an unknown index belongs to the newest class
                # definition nobody has referenced yet: shift the map to match.
                fresh = [i for i in class_by_index if i not in referenced and i > 1]
                anchor = max(fresh) if fresh else None
                if anchor is not None and 0 < class_index - anchor <= 64:
                    delta = class_index - anchor
                    class_by_index = {(k + delta if k >= anchor else k): v for k, v in class_by_index.items()}
                    object_by_index = {(k + delta if k >= anchor else k): v for k, v in object_by_index.items()}
                    referenced = {(k + delta if k >= anchor else k) for k in referenced}
                    map_count += delta
                    drift.append({"slot": slot, "offset": at, "shift": delta,
                                  "class": class_by_index[class_index]})
                    name = class_by_index[class_index]
            if name is not None:
                referenced.add(class_index)
            if name is None:
                error = f"unknown class ref 0x{word:04x} at slot {slot}"
                cells.append({
                    "slot": slot,
                    "row": row,
                    "col": col,
                    "class": f"ref 0x{word:04x}",
                    "object": None,
                    "unsupported": True,
                })
                break
            object_index = map_count
            map_count += 1
            object_by_index[object_index] = name
            at += 2
        elif word in object_by_index:
            name = object_by_index[word]
            object_index = word
            shared = True
            at += 2
        else:
            error = f"object ref 0x{word:04x} at slot {slot}"
            break

        if shared:
            cells.append({
                "slot": slot,
                "row": row,
                "col": col,
                "class": name,
                "object": object_index,
                "shared": True,
            })
            slot += 1
            continue
        try:
            at, cell = _parse_body(blob, at, name, tags, class_by_index, object_by_index)
        except (LdParseError, ValueError, IndexError) as exc:
            error = str(exc)
            cells.append({
                "slot": slot,
                "row": row,
                "col": col,
                "class": name,
                "object": object_index,
                "unsupported": True,
            })
            break
        cell.update({
            "slot": slot,
            "row": row,
            "col": col,
            "object": object_index,
        })
        # An instance variable written inside a segment is an object of its own in
        # the archive's map, so it takes an index (class tags count from it).
        map_count += int(cell.get("map_extra") or 0)
        map_count += _map_extra(cell)
        cells.append(cell)
        slot += 1

    if at + 2 == len(blob) and blob[at : at + 2] == b"\x00\x00":
        at += 2
    while at < len(blob) and blob[at] == 0:
        at += 1

    placement = _place_geometry(cells, count, cols)

    return {
        "rows": rows,
        "cols": cols,
        "count": count,
        "walked": slot,
        "nulls": nulls,
        "cells": cells,
        "calls": calls,
        "bytes": len(blob),
        "consumed": at,
        "error": error,
        "drift": drift,
        "complete": not error and slot == count and at == len(blob) and placement["ok"],
        "placement": placement,
    }


def _place_geometry(cells: list[dict[str, Any]], count: int, cols: int) -> dict[str, Any]:
    """Give every cell its real grid position.

    The CObArray is written row by row, but a function box writes its
    LDFunctionSegment records straight after its LDFunctionHead. Those
    segments really sit in the cells below the head (one pin row each), and
    the walk later skips those claimed cells without writing a null. When a
    claimed cell is written explicitly it is a shared reference to the
    segment, and it uses up that cell. Slot order alone shifts everything
    after a multi-row box, which is what left wires dangling (spec section 6).
    """
    if cols <= 0:
        return {"ok": False, "error": "no grid width"}
    by_slot = {c["slot"]: c for c in cells}
    head_pos: dict[int, tuple[int, int]] = {}
    seg_count: dict[int, int] = {}
    claimed: dict[tuple[int, int], int | None] = {}
    taken: set[tuple[int, int]] = set()
    problems: list[str] = []
    cursor = 0

    def free_cursor() -> int:
        nonlocal cursor
        while (cursor // cols, cursor % cols) in claimed:
            cursor += 1
        return cursor

    for slot in range(count):
        cell = by_slot.get(slot)
        cls = cell.get("class") if cell else None
        if cell is not None:
            cell["slot_row"], cell["slot_col"] = cell.get("row"), cell.get("col")
        if cls == "LDFunctionSegment" and not cell.get("shared") and cell.get("head") in head_pos:
            head_id = cell["head"]
            hr, hc = head_pos[head_id]
            k = seg_count.get(head_id, 0) + 1
            seg_count[head_id] = k
            pos = (hr + k, hc)
            if pos in claimed or pos in taken:
                problems.append(f"segment {cell.get('object')} overlaps cell {pos}")
            claimed[pos] = cell.get("object")
            cell["row"], cell["col"] = pos
            continue
        if cell is not None and cell.get("shared") and (cursor // cols, cursor % cols) in claimed:
            pos = (cursor // cols, cursor % cols)
            if claimed[pos] != cell.get("object"):
                problems.append(f"shared ref {cell.get('object')} at {pos} claimed by {claimed[pos]}")
            cell["row"], cell["col"] = pos
            cell["claimed_ref"] = True
            cursor += 1
            continue
        index = free_cursor()
        pos = (index // cols, index % cols)
        cursor += 1
        if cell is None:
            continue
        if pos in taken:
            problems.append(f"{cls} {cell.get('object')} overlaps cell {pos}")
        taken.add(pos)
        cell["row"], cell["col"] = pos
        if cls == "LDFunctionHead" and not cell.get("shared"):
            head_pos[cell.get("object")] = pos
    end = free_cursor()
    rows_used = max((c["row"] for c in cells), default=-1) + 1
    if end > count:
        problems.append(f"walk ran past the grid ({end} > {count})")
    orphan = [c.get("object") for c in cells if c.get("class") == "LDFunctionSegment"
              and not c.get("shared") and c.get("head") not in head_pos]
    if orphan:
        problems.append(f"segments without a placed head: {orphan[:5]}")
    return {"ok": not problems, "problems": problems[:20], "rows_used": rows_used, "cursor_end": end}


def _clean_comment(text: str) -> str:
    lines = []
    for line in text.replace("\r", "\n").split("\n"):
        stripped = line.strip().strip("*").strip("-").strip()
        if stripped:
            lines.append(stripped)
    return " ".join(lines).strip()


def _operand(cell: dict[str, Any]) -> dict[str, Any]:
    if "literal" in cell:
        return {"literal": cell["literal"], "row": cell["row"], "col": cell["col"]}
    out = {
        "tag": cell.get("tag") or "",
        "address": cell.get("address") or "",
        "description": cell.get("description") or "",
        "row": cell["row"],
        "col": cell["col"],
    }
    if cell.get("tid") is not None:
        out["tid"] = cell["tid"]
    return out


def _instruction(
    segments: list[dict[str, Any]],
    head_code: int | None = None,
) -> tuple[str, dict[str, Any]]:
    params: dict[str, Any] = {}
    for seg in segments:
        if "payload" not in seg:
            continue
        payload = int(seg["payload"])
        kind = int(seg.get("kind") or 0)
        learned = LEARNED_IDS.get().get(payload)
        name = learned or _INSTRUCTION_IDS.get(payload) or _PAYLOAD_NAMES.get((kind, payload))
        family = _HEAD_FAMILY.get(int(head_code)) if head_code is not None and not learned else None
        if name is None or (family is not None and payload not in family):
            shown = name or f"ID_{payload}"
            name = f"unsupported: head {head_code} {shown}"
        if seg.get("param") is not None:
            params["length"] = seg["param"]
        return name, params
    return "FUNCTION", params


def _element_for_cell(cell: dict[str, Any], calls: list[str]) -> dict[str, Any]:
    cls = cell.get("class") or ""
    base = {
        "row": cell["row"],
        "col": cell["col"],
        "width": 1,
        "height": 1,
        "object": cell.get("object"),
        "connect": cell.get("connect"),
    }
    if cell.get("unsupported"):
        base.update({"type": "unsupported", "instruction": f"unsupported: {cls}"})
        return base
    if cell.get("shared"):
        base.update({
            "type": "reference",
            "instruction": cls,
            "ref": cell.get("object"),
        })
        return base
    if cls == "LDComment":
        base.update({"type": "comment", "instruction": "COMMENT", "text": _clean_comment(cell.get("text") or "")})
        return base
    if cls in {"LDShuntHorz", "LDShuntVert"}:
        base.update({"type": "wire", "instruction": "WIRE"})
        return base
    if cls == "LDContactPtransIEC":
        base.update({
            "type": "contact",
            "kind": "P",
            "instruction": "PTCON",
            "tag": cell.get("tag") or "",
            "address": cell.get("address") or "",
            "description": cell.get("description") or "",
        })
        return base
    if cls == "LDContactNO":
        base.update({
            "type": "contact",
            "kind": "NO",
            "instruction": "NOCON",
            "tag": cell.get("tag") or "",
            "address": cell.get("address") or "",
            "description": cell.get("description") or "",
        })
        return base
    if cls == "LDContactNtransIEC":
        base.update({
            "type": "contact",
            "kind": "N",
            "instruction": "NTCON",
            "tag": cell.get("tag") or "",
            "address": cell.get("address") or "",
            "description": cell.get("description") or "",
        })
        return base
    if cls == "LDContactNC":
        base.update({
            "type": "contact",
            "kind": "NC",
            "instruction": "NCCON",
            "tag": cell.get("tag") or "",
            "address": cell.get("address") or "",
            "description": cell.get("description") or "",
        })
        return base
    if cls in {"LDCoilNO", "LDCoilSet", "LDCoilReset", "LDCoilNC", "LDCoilPtrans"}:
        kind = {
            "LDCoilNO": "coil", "LDCoilSet": "set", "LDCoilReset": "reset",
            "LDCoilNC": "neg", "LDCoilPtrans": "pos",
        }[cls]
        base.update({
            "type": "coil",
            "kind": kind,
            "instruction": {
                "coil": "COIL", "set": "SETCOIL", "reset": "RESETCOIL",
                "neg": "NCCOIL", "pos": "POSCOIL",
            }[kind],
            "tag": cell.get("tag") or "",
            "address": cell.get("address") or "",
            "description": cell.get("description") or "",
        })
        return base
    if cls == "LDCall":
        ordinal = int(cell.get("ordinal") or 0)
        target = calls[ordinal] if 0 <= ordinal < len(calls) else f"CALL_{ordinal}"
        base.update({"type": "call", "instruction": "CALL", "target": target})
        return base
    if cls in {"LDDataInput", "LDDataOutput"}:
        base.update({
            "type": "operand",
            "instruction": "INPUT" if cls == "LDDataInput" else "OUTPUT",
            "operand": _operand(cell),
        })
        return base
    base.update({"type": "unsupported", "instruction": f"unsupported: {cls}"})
    return base


def _wires_for(cells: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_pos = {(c["row"], c["col"]): c for c in cells}
    wires: list[dict[str, Any]] = []
    for cell in cells:
        mask = cell.get("connect")
        if mask is None:
            continue
        row, col = cell["row"], cell["col"]
        links = (
            (LINK_LEFT, row, col - 1, "left"),
            (LINK_RIGHT, row, col + 1, "right"),
            (LINK_UP, row - 1, col, "up"),
            (LINK_DOWN, row + 1, col, "down"),
        )
        for bit, rr, cc, side in links:
            if mask & bit:
                wires.append({
                    "from": [row, col],
                    "to": [rr, cc],
                    "side": side,
                    "to_object": (by_pos.get((rr, cc)) or {}).get("object"),
                })
    return wires


def _contact_item(cell: dict[str, Any]) -> dict[str, Any]:
    item = {
        "op": "contact",
        "name": cell.get("tag") or "?",
        "nc": cell.get("class") == "LDContactNC",
    }
    if cell.get("address"):
        item["address"] = cell["address"]
    return item


def _compat_output(element: dict[str, Any]) -> dict[str, Any] | None:
    kind = element.get("type")
    if kind == "coil":
        op = {"coil": "coil", "set": "scoil", "reset": "rcoil"}.get(element.get("kind") or "coil", "coil")
        item = {"op": op, "name": element.get("tag") or "", "tag": element.get("tag") or ""}
        if element.get("address"):
            item["address"] = element["address"]
        return item
    if kind == "call":
        target = element.get("target") or "CALL"
        return {"op": "call", "name": target, "block": target}
    if kind == "function":
        pins = element.get("pins") or []
        inputs = []
        outputs = []
        for pin in pins:
            operand = pin.get("operand") or {}
            name = operand.get("tag") or operand.get("literal") or ""
            shown = {"name": name, "pin": pin.get("pin") or ""}
            if pin.get("dir") == "out":
                outputs.append(shown)
            else:
                inputs.append(shown)
        instr = element.get("instruction") or "FUNCTION"
        if instr.startswith("MOVE"):
            src = inputs[0]["name"] if inputs else "?"
            dst = outputs[0]["name"] if outputs else instr
            return {"op": "move", "name": dst, "dst": dst, "src": src, "instruction": instr}
        return {"op": "fb", "name": instr, "inputs": inputs, "outputs": outputs}
    if kind == "unsupported":
        label = element.get("instruction") or "unsupported"
        return {"op": "calc", "name": label, "block": label, "detail": label}
    return None


def _continues(row_cells: list[dict[str, Any]], open_logic: bool, prev_down: bool) -> bool:
    if not open_logic:
        return False
    if row_cells and (row_cells[0].get("connect") or 0) & LINK_UP:
        return True
    if any(c.get("class") in {"LDDataInput", "LDDataOutput"} for c in row_cells):
        return True
    starts_contact = bool(row_cells) and row_cells[0].get("class") in {
        "LDContactNO",
        "LDContactNC",
        "LDContactPtransIEC",
        "LDContactNtransIEC",
    }
    if prev_down and starts_contact:
        return True
    if (
        row_cells
        and min(c["col"] for c in row_cells) > 1
        and not any(c.get("class") == "LDFunctionHead" for c in row_cells)
        and not any(c.get("class") == "LDComment" for c in row_cells)
    ):
        return True
    return False


def _split_call_rungs(networks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each CALL is its own rung. Calls stored side by side stay separate rungs."""
    split: list[dict[str, Any]] = []
    for network in networks:
        cells = list(network.get("_cells") or [])
        if network.get("kind") != "logic" or not any(c.get("class") == "LDCall" for c in cells):
            split.append(network)
            continue
        ordered = sorted(cells, key=lambda c: (c["row"], c["col"]))
        bucket: list[dict[str, Any]] = []

        def emit(kind: str, group: list[dict[str, Any]], title: str = "") -> None:
            split.append({
                "index": 0,
                "number": 0,
                "kind": kind,
                "title": title or "Rung",
                "text": title,
                "comment": kind == "comment",
                "elements": [],
                "wires": [],
                "branches": [[]],
                "output": [],
                "_cells": group,
            })

        for cell in ordered:
            if cell.get("class") == "LDComment":
                if bucket:
                    emit("logic", bucket)
                    bucket = []
                text = _clean_comment(cell.get("text") or "")
                emit("comment", [cell], text)
                split[-1]["elements"] = [_element_for_cell(cell, [])]
                continue
            bucket.append(cell)
            if cell.get("class") == "LDCall":
                emit("logic", bucket)
                bucket = []
        if bucket:
            emit("logic", bucket)
    number = 0
    for network in split:
        number += 1
        network["index"] = number
        network["number"] = number
        if network.get("kind") == "logic":
            network["title"] = f"Rung {number}"
        elif network.get("kind") == "comment":
            network["title"] = network.get("text") or network.get("title") or ""
    return split


def _networks_by_connection(cells: list[dict[str, Any]], calls: list[str]) -> list[dict[str, Any]]:
    """Split the block into rungs by what is wired together.

    Every rung is one connected group of cells: connection bits join
    neighbours, segments join their head, shared references join the object
    they point at, and operands join their segment. Comment cells are rungs of
    their own. Rungs are numbered top to bottom, as Machine Edition shows them.
    """
    parent: dict[int, int] = {}

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    keyed = list(enumerate(cells))
    for i, _ in keyed:
        parent[i] = i
    by_pos: dict[tuple[int, int], int] = {(c["row"], c["col"]): i for i, c in keyed}
    by_obj: dict[int, int] = {}
    for i, c in keyed:
        if c.get("object") is not None and not c.get("shared"):
            by_obj[c["object"]] = i
    for i, c in keyed:
        if c.get("class") == "LDComment":
            continue
        mask = c.get("connect") or 0
        for bit, dr, dc in ((LINK_LEFT, 0, -1), (LINK_RIGHT, 0, 1), (LINK_UP, -1, 0), (LINK_DOWN, 1, 0)):
            if mask & bit:
                j = by_pos.get((c["row"] + dr, c["col"] + dc))
                if j is not None and cells[j].get("class") != "LDComment":
                    union(i, j)
        for key in ("head", "segment"):
            ref = c.get(key)
            if isinstance(ref, int) and ref in by_obj:
                union(i, by_obj[ref])
        if c.get("shared") and c.get("object") in by_obj:
            union(i, by_obj[c["object"]])
        if c.get("class") == "LDDataOutput":
            j = by_pos.get((c["row"], c["col"] - 1))
            if j is not None and cells[j].get("class") == "LDFunctionSegment":
                union(i, j)

    groups: dict[int, list[dict[str, Any]]] = {}
    for i, c in keyed:
        groups.setdefault(find(i), []).append(c)
    ordered = sorted(groups.values(), key=lambda g: (min(c["row"] for c in g), min(c["col"] for c in g)))

    # Machine Edition numbers a blank row between rungs as an (empty) rung.
    # Rows with no cell at all, above the last used row, are those rungs.
    used_rows = {c["row"] for c in cells}
    for g in ordered:
        used_rows.update(range(min(c["row"] for c in g), max(c["row"] for c in g) + 1))
    if used_rows:
        comment_rows = {c["row"] for c in cells if c.get("class") == "LDComment"}
        # A blank row counts as a rung only straight after a comment: the
        # comment is then a two-row note (verified against the AAScreenAddressing
        # cross-reference). Other blank rows are plain spacing.
        blank = [
            {"row": r, "col": 0, "class": "_EmptyRung"}
            for r in range(max(used_rows))
            if r not in used_rows and (r - 1) in comment_rows
        ]
        if blank:
            ordered = sorted(
                ordered + [[b] for b in blank],
                key=lambda g: (min(c["row"] for c in g), min(c["col"] for c in g)),
            )

    networks: list[dict[str, Any]] = []
    for number, group in enumerate(ordered, start=1):
        group.sort(key=lambda c: (c["row"], c["col"]))
        if group[0].get("class") == "_EmptyRung":
            networks.append({
                "index": number, "number": number, "kind": "empty",
                "title": f"Rung {number}", "elements": [], "wires": [],
                "branches": [[]], "output": [], "_cells": [], "row": group[0]["row"],
            })
            continue
        if all(c.get("class") == "LDComment" for c in group):
            comment = group[0]
            text = _clean_comment(comment.get("text") or "")
            networks.append({
                "index": number,
                "number": number,
                "kind": "comment",
                "title": text,
                "text": text,
                "comment": True,
                "elements": [_element_for_cell(comment, calls)],
                "wires": [],
                "branches": [[]],
                "output": [],
                "_cells": list(group),
            })
            continue
        networks.append({
            "index": number,
            "number": number,
            "kind": "logic",
            "title": f"Rung {number}",
            "elements": [],
            "wires": [],
            "branches": [[]],
            "output": [],
            "_cells": list(group),
        })
    return networks


def networks_from_grid(parsed: dict[str, Any]) -> list[dict[str, Any]]:
    """Build spec IR networks from slot positions and object-id links."""
    cells = list(parsed.get("cells") or [])
    calls = list(parsed.get("calls") or [])
    by_object = {c.get("object"): c for c in cells if c.get("object") is not None and not c.get("shared")}

    inputs_by_segment: dict[int, list[dict[str, Any]]] = {}
    outputs_by_segment: dict[int, list[dict[str, Any]]] = {}
    ordered = sorted(cells, key=lambda c: (c["row"], c["col"], c.get("slot") or 0))
    for index, cell in enumerate(ordered):
        if cell.get("class") != "LDDataInput" or cell.get("shared"):
            continue
        seg_id = cell.get("segment")
        if isinstance(seg_id, int):
            inputs_by_segment.setdefault(seg_id, []).append(cell)
        # Outputs are paired by position below (the segment on their left),
        # now that segments sit in their real cells.
        nxt = None
        if (
            nxt
            and nxt.get("class") == "LDDataOutput"
            and not nxt.get("shared")
            and isinstance(seg_id, int)
        ):
            outputs_by_segment.setdefault(seg_id, []).append(nxt)
            nxt["paired_segment"] = seg_id

    # An output at the end of a function chain does not follow an input.
    # It belongs to the function segment immediately to its left.
    by_pos = {(c["row"], c["col"]): c for c in cells}
    for cell in cells:
        if cell.get("class") != "LDDataOutput" or cell.get("shared") or cell.get("paired_segment") is not None:
            continue
        col = cell["col"] - 1
        found = None
        while col >= 0:
            left = by_pos.get((cell["row"], col))
            if left and left.get("class") == "LDFunctionSegment":
                found = left.get("object")
                break
            if left and left.get("class") != "LDShuntHorz":
                break
            col -= 1
        if isinstance(found, int):
            outputs_by_segment.setdefault(found, []).append(cell)
            cell["paired_segment"] = found

    networks = _networks_by_connection(cells, calls)
    networks = _split_call_rungs(networks)

    for network in networks:
        group = network.pop("_cells", [])
        if network.get("kind") == "comment":
            continue
        heads = [c for c in group if c.get("class") == "LDFunctionHead" and not c.get("shared")]
        segments = [c for c in group if c.get("class") == "LDFunctionSegment"]
        segs_by_head: dict[int, list[dict[str, Any]]] = {}
        for seg in segments:
            if seg.get("shared"):
                continue
            head_id = seg.get("head")
            if isinstance(head_id, int):
                segs_by_head.setdefault(head_id, []).append(seg)

        elements: list[dict[str, Any]] = []
        used_heads = set()
        for cell in group:
            cls = cell.get("class")
            if cls == "LDFunctionHead" and not cell.get("shared"):
                owned = segs_by_head.get(cell.get("object"), [])
                owned.sort(key=lambda s: (s["row"], s["col"]))
                instr, params = _instruction(owned, cell.get("head_code"))
                instruction_id = next(
                    (int(seg["payload"]) for seg in owned if "payload" in seg),
                    None,
                )
                instruction_known = (
                    instruction_id in _INSTRUCTION_IDS
                    and instr == _INSTRUCTION_IDS.get(instruction_id)
                ) or (
                    instruction_id in LEARNED_IDS.get()
                    and instr == LEARNED_IDS.get().get(instruction_id)
                )
                pins: list[dict[str, Any]] = []
                instance = next((seg for seg in owned if seg.get("instance") is not None), None)
                for seg in owned:
                    seg_id = seg.get("object")
                    pin_no = int(seg.get("pin") or 0)
                    for src in inputs_by_segment.get(seg_id, []):
                        operand = _operand(src)
                        if instance is not None and "literal" in operand:
                            operand["preset"] = True  # timer/counter preset: not in the XRef
                        pins.append({
                            "pin": f"IN{pin_no}" if pin_no else "IN",
                            "dir": "in",
                            "segment": seg_id,
                            "operand": operand,
                        })
                    for dst in outputs_by_segment.get(seg_id, []):
                        pins.append({
                            "pin": f"Q{pin_no}" if pin_no else "Q",
                            "dir": "out",
                            "segment": seg_id,
                            "operand": _operand(dst),
                        })
                elements.append({
                    "type": "function",
                    "row": cell["row"],
                    "col": cell["col"],
                    "width": 1,
                    "height": 1 + len(owned),
                    "instruction": instr,
                    "instruction_id": instruction_id,
                    "instruction_known": instruction_known,
                    "params": params,
                    "pins": pins,
                    **(
                        {"instance": {
                            "tag": instance.get("instance") or f"#{instance.get('tag_id')}",
                            "address": instance.get("address") or "",
                        }}
                        if instance is not None else {}
                    ),
                    "object": cell.get("object"),
                    "connect": cell.get("connect"),
                    # Real cells of the box: the head and one pin row per segment,
                    # each with its own connection bits (power can leave on a pin row).
                    "cells": [{"row": cell["row"], "col": cell["col"], "connect": cell.get("connect"), "role": "head"}]
                    + [
                        {"row": seg["row"], "col": seg["col"], "connect": seg.get("connect"), "role": "pin", "pin": k}
                        for k, seg in enumerate(owned, start=1)
                    ],
                })
                used_heads.add(cell.get("object"))
                continue
            if cls == "LDFunctionSegment":
                continue
            if cls in {"LDDataInput", "LDDataOutput"}:
                # Storage cells. Linked operands are drawn at the box pins.
                if cls == "LDDataOutput" and cell.get("paired_segment") is None:
                    elements.append(_element_for_cell(cell, calls))
                elif cls == "LDDataInput" and cell.get("segment") not in by_object:
                    elements.append(_element_for_cell(cell, calls))
                continue
            elements.append(_element_for_cell(cell, calls))

        for head_id, owned in segs_by_head.items():
            if head_id not in used_heads and head_id not in {h.get("object") for h in heads}:
                seg = owned[0]
                elements.append({
                    "type": "unsupported",
                    "row": seg["row"],
                    "col": seg["col"],
                    "width": len(owned),
                    "height": 1,
                    "instruction": f"unsupported: LDFunctionSegment head {head_id}",
                })

        network["elements"] = elements
        network["wires"] = _wires_for(group)
        # Operand storage cells: wire ends that stop at a variable or constant.
        network["terminals"] = [
            {"row": c["row"], "col": c["col"], "connect": c.get("connect"), "class": c.get("class")}
            for c in group
            if c.get("class") in {"LDDataInput", "LDDataOutput"}
            or (c.get("class") == "LDFunctionSegment" and c.get("shared"))
        ]

        branches: list[list[dict]] = [[]]
        output: list[dict] = []
        branch_row = None
        for cell in group:
            if cell.get("class") in {"LDContactNO", "LDContactNC"}:
                if branch_row is None:
                    branch_row = cell["row"]
                elif cell["row"] != branch_row and ((cell.get("connect") or 0) & LINK_UP or cell["row"] != branch_row):
                    if cell["row"] != branches and cell["row"] != branch_row:
                        if not branches[-1] or cell["row"] != branch_row:
                            branches.append([])
                            branch_row = cell["row"]
                branches[-1].append(_contact_item(cell))
                branch_row = cell["row"]
        for element in elements:
            item = _compat_output(element)
            if item:
                output.append(item)
        network["branches"] = branches if any(branches) else [[]]
        network["output"] = output

    if parsed.get("error"):
        number = (networks[-1]["index"] if networks else 0) + 1
        networks.append({
            "index": number,
            "number": number,
            "kind": "logic",
            "title": f"Rung {number}",
            "elements": [{
                "type": "unsupported",
                "row": 0,
                "col": 1,
                "width": 1,
                "height": 1,
                "instruction": f"unsupported: {parsed.get('error')}",
            }],
            "wires": [],
            "branches": [[]],
            "output": [{"op": "calc", "name": "unsupported", "block": str(parsed.get("error")), "detail": str(parsed.get("error"))}],
        })
    return networks


def _link_report(parsed: dict[str, Any]) -> dict[str, Any]:
    """Object-id links: LDDataInput → LDFunctionSegment → LDFunctionHead."""
    cells = [c for c in (parsed.get("cells") or []) if not c.get("shared")]
    by_object = {c.get("object"): c for c in cells if c.get("object") is not None}
    inputs = [c for c in cells if c.get("class") == "LDDataInput"]
    linked = 0
    missing = []
    for cell in inputs:
        seg = by_object.get(cell.get("segment"))
        head = by_object.get(seg.get("head")) if isinstance(seg, dict) else None
        if (
            isinstance(seg, dict)
            and seg.get("class") == "LDFunctionSegment"
            and isinstance(head, dict)
            and head.get("class") == "LDFunctionHead"
        ):
            linked += 1
        else:
            missing.append(cell.get("tag") or cell.get("literal") or cell.get("object"))
    return {
        "inputs": len(inputs),
        "linked": linked,
        "missing": missing[:12],
        "ok": linked == len(inputs),
    }


def _unsupported_counts(records: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for cell in records:
        if cell.get("unsupported"):
            key = str(cell.get("class") or "?")
            counts[key] = counts.get(key, 0) + 1
    return counts


def _stop_context(blob: bytes, parsed: dict[str, Any]) -> dict[str, Any] | None:
    """Where the walk stopped and the bytes around it, for a bug report."""
    if parsed.get("complete") or not parsed.get("error"):
        return None
    at = int(parsed.get("consumed") or 0)
    return {
        "offset": at,
        "slot": parsed.get("walked"),
        "of": parsed.get("count"),
        "hex": blob[max(0, at - 24) : at + 48].hex(" "),
        "hex_start": max(0, at - 24),
    }


def block_from_data(
    name: str,
    blob: bytes,
    tags: dict[int, dict],
    names_by_id: dict[int, str],
    file_name: str,
) -> dict[str, Any]:
    try:
        parsed = parse_ld_data(blob, tags, names_by_id)
        networks = networks_from_grid(parsed)
        exact = bool(parsed.get("complete"))
        records = list(parsed.get("cells") or [])
        unsupported_n = sum(1 for cell in records if cell.get("unsupported"))
        links = _link_report(parsed)
        return {
            "key": name,
            "name": name,
            "kind": "LD",
            "file": file_name,
            "layout_source": "exact" if exact else "approximate",
            "grid": {"rows": parsed["rows"], "cols": parsed["cols"]},
            "networks": networks,
            "parse": {
                "complete": bool(parsed.get("complete")),
                "walked": parsed.get("walked"),
                "count": parsed.get("count"),
                "rows": parsed.get("rows"),
                "cols": parsed.get("cols"),
                "bytes": parsed.get("bytes"),
                "consumed": parsed.get("consumed"),
                "records": len(records),
                "decoded": len(records) - unsupported_n,
                "unsupported": unsupported_n,
                "column0": sum(1 for cell in records if cell.get("col") == 0),
                "error": parsed.get("error") or "",
                "links": links,
                "drift": list(parsed.get("drift") or []),
                "unsupported_classes": _unsupported_counts(records),
                "stop": _stop_context(blob, parsed),
            },
        }
    except (LdParseError, ValueError, IndexError, struct.error) as exc:
        return {
            "key": name,
            "name": name,
            "kind": "LD",
            "file": file_name,
            "layout_source": "approximate",
            "grid": {"rows": 0, "cols": 0},
            "networks": [{
                "index": 1,
                "number": 1,
                "kind": "logic",
                "title": "Rung 1",
                "elements": [{
                    "type": "unsupported",
                    "row": 0,
                    "col": 1,
                    "width": 1,
                    "height": 1,
                    "instruction": f"unsupported: {exc}",
                }],
                "wires": [],
                "branches": [[]],
                "output": [],
            }],
        }
