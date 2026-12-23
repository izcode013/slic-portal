"""GE / Emerson Proficy Machine Edition (Cimplicity) program import.

.SwxCF is an OLE compound project. We extract LD block names, cross-ref rung
ops (when LDXREF is present), and tag addresses into logic IR so the ladder
can show Proficy structure — not Siemens/TIA.

For fuller rung operands, upload a Machine Edition
\"Export All Blocks to Folder\" XML zip (still Proficy, not Openness).
"""
from __future__ import annotations

import io
import re
import zipfile
from collections import defaultdict
from pathlib import Path

from slicbot import logic_ir

IMPORTER_VERSION = "13"
from slicbot.importers.base import Detection, ImportResult

_PROJECT_SUFFIXES = (".swxcf", ".swx", ".gef", ".gefanuc", ".pfx")
_XREF_PAT = re.compile(
    rb"\[LD Block,'(?P<blk>[^']+)': Rung (?P<rung>\d+)\]\s+(?P<op>[A-Z][A-Z0-9_]*)(?P<rest>.*?)(?=\[LD Block,|$)",
    re.DOTALL,
)
_TAG_REF = re.compile(rb"<(\d+),(\d+)>")
_CALL_REF = re.compile(rb"\{(\d+)\}")
_LIT_REF = re.compile(rb"(?<![<\w])(-?\d+(?:\.\d+)?)(?![>\w])")
_ADDR_PAT = re.compile(rb"%[AIQMRG][I]?[0-9]{1,5}")
_CONTACT_OPS = {"NOCON": ("contact", False), "NCCON": ("contact", True)}
_COIL_OPS = {"COIL": "coil", "PTCON": "scoil", "NTCON": "rcoil"}
_MOVE_OPS = {
    "MOVE_INT", "MOVE_BOOL", "MOVE_WORD", "MOVE_DINT", "MOVE_REAL",
    "SWAP_WORD",
}
_CMP_OPS = {
    "EQ_INT": "==", "NE_INT": "<>", "GT_INT": ">", "LT_INT": "<",
    "GE_INT": ">=", "LE_INT": "<=",
    "EQ_DINT": "==", "NE_DINT": "<>", "GT_DINT": ">", "LT_DINT": "<",
    "GE_DINT": ">=", "LE_DINT": "<=",
    "EQ_REAL": "==", "NE_REAL": "<>", "GT_REAL": ">", "LT_REAL": "<",
    "GE_REAL": ">=", "LE_REAL": "<=",
}
_MATH_OPS = {
    "ADD_INT", "SUB_INT", "MUL_INT", "DIV_INT",
    "ADD_DINT", "SUB_DINT", "MUL_DINT", "DIV_DINT",
    "ADD_REAL", "SUB_REAL", "MUL_REAL", "DIV_REAL",
    "SCALE_INT", "SCALE_DINT", "SCALE_REAL",
}


def _is_pme_block_xml(name: str, data: bytes) -> bool:
    lower = name.lower()
    if not lower.endswith(".xml"):
        return False
    head = data[:4000].lower()
    return (
        b"ladderlogic" in head
        or b"leftpowerrail" in head
        or b"<nocon" in head
        or b"<nccon" in head
        or b"machine edition" in head
        or b"proficy" in head
    )


def import_project(members: list[tuple[str, bytes]], detection: Detection) -> ImportResult:
    files: dict[str, dict[str, bytes]] = {"xml": {}, "pack": {}, "project": {}}
    skipped: list[str] = []
    pme_xml: dict[str, bytes] = {}
    swxcf: tuple[str, bytes] | None = None

    for name, data in members:
        base = Path(name.replace("\\", "/")).name
        if not base or base.startswith(".") or "__MACOSX" in name.replace("\\", "/"):
            continue
        lower = base.lower()
        if lower.endswith(_PROJECT_SUFFIXES):
            files["project"][base] = data
            if lower.endswith((".swxcf", ".swx")):
                swxcf = (base, data)
        elif _is_pme_block_xml(base, data):
            files["project"][base] = data
            pme_xml[base] = data
        elif lower.endswith(".xml"):
            # Sidecar next to .SwxCF (project metadata), keep with project.
            files["project"][base] = data
        else:
            skipped.append(base)

    if not swxcf and not pme_xml and not any(
        n.lower().endswith(_PROJECT_SUFFIXES) for n in files["project"]
    ):
        return ImportResult(
            ok=False,
            detection=detection,
            skipped=skipped,
            message=(
                "No Proficy / Machine Edition project found. "
                "Upload a .SwxCF zip, or a Machine Edition "
                "\"Export All Blocks to Folder\" XML zip."
            ),
        )

    ir = None
    message = "Proficy / Machine Edition project stored for this PLC."
    if swxcf:
        try:
            ir = ir_from_swxcf(swxcf[1], file_name=swxcf[0])
            n_blocks = len(ir.get("blocks") or [])
            n_nets = sum(len(b.get("networks") or []) for b in (ir.get("blocks") or []))
            message = (
                f"Proficy project stored ({n_blocks} LD blocks, {n_nets} rungs). "
                "Ladder uses Machine Edition block names, tag names, and CALL targets."
            )
        except Exception as exc:  # noqa: BLE001 - keep the project even if IR extract fails
            message = (
                f"Proficy project stored, but ladder extract failed ({exc}). "
                "Try Machine Edition → Export All Blocks to Folder, then upload that XML zip."
            )
    elif pme_xml:
        try:
            ir = ir_from_pme_xml(pme_xml)
            message = (
                f"Proficy Machine Edition block export stored "
                f"({len(ir.get('blocks') or [])} blocks)."
            )
        except Exception as exc:  # noqa: BLE001
            message = f"Proficy XML export stored, but ladder parse failed ({exc})."

    return ImportResult(
        ok=True,
        detection=detection,
        files=files,
        ir=ir,
        skipped=skipped,
        message=message,
    )


def ir_from_swxcf(data: bytes, *, file_name: str = "project.SwxCF") -> dict:
    """Build logic IR from the LD drawing grid stored in a .SwxCF project."""
    from slicbot.importers.proficy_ld import block_from_data

    ir = logic_ir.empty_ir(vendor="proficy", format="proficy_project", source=file_name)
    tags_by_id = _tag_map_from_swxcf(data)
    calls_by_id = _block_id_map(data)
    documents = _ld_documents(data, tags_by_id, calls_by_id)
    learned: dict[int, str] = {}
    for attempt in range(2):
        blocks, name_count = _build_ld_blocks(documents, tags_by_id, calls_by_id, file_name, learned)
        if attempt == 0:
            from slicbot import instruction_registry

            proven = learn_instruction_ids(blocks)
            # Ids proven by this project win; the rest come from the family seen before.
            learned = {**instruction_registry.resolve(proven), **proven}
            if not learned:
                break
            instruction_registry.remember(proven, file_name)
    ir["learned_instruction_ids"] = {str(k): v for k, v in learned.items()}
    ir["blocks"] = blocks
    return _finish_swxcf_ir(ir, data, tags_by_id, file_name)


def _finish_swxcf_ir(ir: dict, data: bytes, tags_by_id: dict, file_name: str) -> dict:
    ir["blocks"] = list(ir["blocks"]) + _st_blocks(data, file_name)
    ir["tags"] = _tags_from_map(tags_by_id) or _tags_from_swxcf(data)
    from slicbot.ladder_gates import apply_gates

    apply_gates(ir)
    return ir


_CONTACT_COIL_OPS = {
    "NOCON", "NCCON", "COIL", "SETCOIL", "RESETCOIL", "POSCOIL", "NEGCOIL", "NCCOIL",
    "PTCON", "NTCON", "CALL", "ENCOIL",
}


def learn_instruction_ids(blocks: list[dict]) -> dict[int, str]:
    """Learn instruction id -> opcode from rungs whose XRef names the function.

    Controller families number instructions differently, so an id the built-in table
    does not know is matched against the opcodes the project's own cross-reference
    lists for the same rung. Only unanimous matches are kept.
    """
    import re as _re

    votes: dict[int, dict[str, int]] = {}
    for block in blocks:
        xref = block.get("xref") or {}
        for net in block.get("networks") or []:
            ops = [
                item["op"] for item in (xref.get(str(net.get("index"))) or [])
                if item["op"] not in _CONTACT_COIL_OPS
            ]
            unknown: list[int] = []
            for el in net.get("elements") or []:
                if el.get("type") != "function":
                    continue
                name = str(el.get("instruction") or "")
                found = _re.search(r"ID_(\d+)", name)
                if found:
                    unknown.append(int(found.group(1)))
                else:
                    # The XRef repeats an opcode once per operand; a known function
                    # accounts for every repeat.
                    ops = [op for op in ops if op != name]
            distinct = sorted(set(ops))
            if len(unknown) == 1 and len(distinct) == 1:
                vote = votes.setdefault(unknown[0], {})
                vote[distinct[0]] = vote.get(distinct[0], 0) + 1
    out: dict[int, str] = {}
    for ident, tally in votes.items():
        if len(tally) == 1:
            out[ident] = next(iter(tally))
    return out


def _build_ld_blocks(documents, tags_by_id, calls_by_id, file_name, learned):
    from slicbot.importers.proficy_ld import LEARNED_IDS, block_from_data

    token = LEARNED_IDS.set(dict(learned))
    try:
        return _build_ld_blocks_inner(documents, tags_by_id, calls_by_id, file_name, block_from_data)
    finally:
        LEARNED_IDS.reset(token)


def _build_ld_blocks_inner(documents, tags_by_id, calls_by_id, file_name, block_from_data):
    name_count: dict[str, int] = {}
    for item in documents:
        name_count[item["name"]] = name_count.get(item["name"], 0) + 1
    # _MAIN first, then the rest in project order.
    documents.sort(key=lambda item: (item["name"] != "_MAIN", 0))
    blocks = []
    used_keys: set[str] = set()
    for item in documents:
        name = item["name"]
        blob = item["blob"]
        key = name
        if name_count[name] > 1:
            # One project can hold several targets, each with its own _MAIN.
            key = f"{item['target']}/{name}"
        base_key, n = key, 2
        while key in used_keys:
            key = f"{base_key}#{n}"
            n += 1
        used_keys.add(key)
        if blob:
            block = block_from_data(name, blob, tags_by_id, calls_by_id, file_name)
            if item["xref"]:
                block["xref"] = {str(k): v for k, v in item["xref"].items()}
        else:
            block = {
                "key": name,
                "name": name,
                "kind": "LD",
                "file": file_name,
                "layout_source": "approximate",
                "networks": [{
                    "index": 1,
                    "title": "(no drawing stream)",
                    "branches": [[]],
                    "output": [],
                    "elements": [],
                    "wires": [],
                }],
            }
        block["key"] = key
        block["name"] = key if key != name else name
        block["target"] = item["target"]
        block["document"] = item["doc"]
        blocks.append(block)
    return blocks, name_count


def _op_key(item) -> tuple:
    if isinstance(item, dict):
        return (item.get("op"), tuple(item.get("args") or []), item.get("raw") or "")
    return (str(item), (), "")


def ir_from_pme_xml(files: dict[str, bytes]) -> dict:
    """Best-effort IR from Machine Edition Export All Blocks XML files."""
    ir = logic_ir.empty_ir(vendor="proficy", format="proficy_project", source="pme_xml_export")
    blocks = []
    for name, data in sorted(files.items()):
        stem = Path(name).stem
        text = data.decode("utf-8", errors="replace")
        # Clipboard / export style lines: NOCON tag; COIL tag;
        networks = _networks_from_pme_text(text)
        if not networks:
            # Still register the block so it shows up.
            networks = [{"index": 1, "title": stem, "branches": [[]], "output": []}]
        blocks.append({
            "key": stem,
            "name": stem,
            "kind": "LD",
            "file": name,
            "networks": networks,
        })
    ir["blocks"] = blocks
    return ir


def _unzip_ldxref(raw: bytes) -> bytes:
    """Per-block XRef streams often have a short binary header before a zip of LDXREF.TMP."""
    if raw[:2] == b"PK":
        blob = raw
    else:
        idx = raw.find(b"PK\x03\x04")
        if idx < 0:
            return raw
        blob = raw[idx:]
    try:
        return zipfile.ZipFile(io.BytesIO(blob)).read("LDXREF.TMP")
    except Exception:
        return raw


def _resolve_args(rest: bytes, tags_by_id: dict[int, dict], calls_by_id: dict[int, str]) -> list[str]:
    args: list[str] = []
    used = bytearray(len(rest))
    for m in _TAG_REF.finditer(rest):
        tid = int(m.group(2))
        info = tags_by_id.get(tid) or {}
        args.append(info.get("name") or f"#{tid}")
        for i in range(m.start(), m.end()):
            used[i] = 1
    for m in _CALL_REF.finditer(rest):
        cid = int(m.group(1))
        args.append(calls_by_id.get(cid) or f"block_{cid}")
        for i in range(m.start(), m.end()):
            used[i] = 1
    leftover = bytes(b if not used[i] else 32 for i, b in enumerate(rest))
    for m in _LIT_REF.finditer(leftover):
        args.append(m.group(1).decode())
    return args


def _xref_from_bytes(
    raw: bytes,
    tags_by_id: dict[int, dict] | None = None,
    calls_by_id: dict[int, str] | None = None,
) -> dict[str, dict[int, list]]:
    tags_by_id = tags_by_id or {}
    calls_by_id = calls_by_id or {}
    out: dict[str, dict[int, list]] = defaultdict(lambda: defaultdict(list))
    body = _unzip_ldxref(raw)
    for m in _XREF_PAT.finditer(body):
        rest = m.group("rest") or b""
        cut = rest.find(b"DrillersConsolePLC")
        if cut >= 0:
            rest = rest[:cut]
        # Keep the operand text; drop trailing binary record bytes.
        cleaned = bytearray()
        for b in rest:
            if b in (9, 10, 13) or 32 <= b < 127:
                cleaned.append(b)
            elif cleaned:
                break
        rest = bytes(cleaned)
        item = {
            "op": m.group("op").decode(),
            "args": _resolve_args(rest, tags_by_id, calls_by_id),
        }
        out[m.group("blk").decode()][int(m.group("rung"))].append(item)
    return {k: dict(v) for k, v in out.items()}


def _parse_ldxref(
    data: bytes,
    tags_by_id: dict[int, dict] | None = None,
    calls_by_id: dict[int, str] | None = None,
) -> dict[str, dict[int, list]]:
    """Project-level LDXREF.TMP (often only one busy block) when the .SwxCF wraps a zip."""
    if data[:2] == b"PK" or zipfile.is_zipfile(io.BytesIO(data)):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if "LDXREF.TMP" in archive.namelist():
                    return _xref_from_bytes(archive.read("LDXREF.TMP"), tags_by_id, calls_by_id)
        except zipfile.BadZipFile:
            pass
    return _xref_from_bytes(data, tags_by_id, calls_by_id)


def _parse_ole_block_xrefs(
    data: bytes,
    tags_by_id: dict[int, dict] | None = None,
    calls_by_id: dict[int, str] | None = None,
) -> dict[str, dict[int, list]]:
    import olefile

    if not olefile.isOleFile(io.BytesIO(data)):
        return {}
    ole = olefile.OleFileIO(io.BytesIO(data))
    merged: dict[str, dict[int, list]] = {}
    for stream in ole.listdir():
        if not (
            len(stream) >= 4
            and stream[0] == "Document 29"
            and stream[1] == "LDBlocks"
            and stream[-1] == "XRef"
        ):
            continue
        part = _xref_from_bytes(ole.openstream(stream).read(), tags_by_id, calls_by_id)
        for blk, rungs in part.items():
            bucket = merged.setdefault(blk, {})
            for index, ops in rungs.items():
                bucket[index] = list(ops)
    return merged


def _block_id_map(data: bytes) -> dict[int, str]:
    """LD Properties store the numeric block id used by CALL {id}."""
    import olefile
    import struct

    out: dict[int, str] = {}
    if not olefile.isOleFile(io.BytesIO(data)):
        return out
    ole = olefile.OleFileIO(io.BytesIO(data))
    for stream in ole.listdir():
        if (
            len(stream) == 4
            and str(stream[0]).startswith("Document")
            and stream[1] == "LDBlocks"
            and stream[-1] == "Properties"
        ):
            blob = ole.openstream(stream).read()
            if len(blob) >= 8:
                bid = struct.unpack_from("<I", blob, 4)[0]
                if 1 <= bid <= 10_000_000:
                    out[bid] = stream[2]
        if (
            len(stream) >= 3
            and str(stream[0]).startswith("Document")
            and stream[1] == "STBlocks"
            and stream[2] not in {"\x06Header"}
        ):
            try:
                bid = int(stream[2])
            except ValueError:
                continue
            name = stream[2]
            if stream[-1] == "ExtraGenericInfo":
                extra = ole.openstream(stream).read()
                m = re.search(rb"[A-Za-z_][A-Za-z0-9_]{1,31}", extra)
                if m:
                    name = m.group().decode()
                    # ExtraGenericInfo often concatenates the short name with a type tag.
                    short = re.match(r"[A-Z][A-Z0-9_]{1,15}", name)
                    if short:
                        name = short.group()
            out[bid] = name if stream[-1] == "ExtraGenericInfo" else out.get(bid, name)
    return out


# --- TagData records -----------------------------------------------------------------
# Every variable is a record: scope word, variable id, [kind u16], description, [u32],
# name, a list of cross-reference paths, then its reference address ("%R00608") as a
# length-prefixed string. The scope word differs per project (and per target), so it is
# found from the data. The address is read from the record's own bytes, up to the next
# record; the old window search took a neighbouring record's address.
_TAG_PRINT = set(range(32, 127)) | {9, 10, 13}
_TAG_NAME_RE = re.compile(r"[#%A-Za-z_][A-Za-z0-9_#.\[\]$-]*")
_TAG_ADDR_RE = re.compile(rb"\x09\x05\x00(.)\x00\x00\x00(%[A-Za-z][A-Za-z0-9]*)", re.S)
_TAG_SCOPE_RE = re.compile(rb"\x09\x05\x00(.)\x00\x00\x00(%[A-Za-z][A-Za-z0-9]*)\x11.{4}.{4}(.{4})", re.S)


def _tag_printable(raw: bytes) -> bool:
    return all(c in _TAG_PRINT for c in raw)


def _tag_scopes(blob: bytes) -> set[bytes]:
    counts: dict[bytes, int] = {}
    for m in _TAG_SCOPE_RE.finditer(blob):
        if m.group(1)[0] == len(m.group(2)):
            counts[m.group(3)] = counts.get(m.group(3), 0) + 1
    top = max(counts.values()) if counts else 0
    return {s for s, n in counts.items() if n >= max(3, top // 20)}


def _tag_records(blob: bytes) -> list[dict]:
    """Variables of a TagData stream: id, name, description, address, array flag."""
    import struct

    scopes = _tag_scopes(blob)
    if not scopes:
        return []
    marks = [m.start() for m in re.finditer(b"|".join(re.escape(s) for s in scopes), blob)]
    out: list[dict] = []
    n = len(blob)
    for k, mp in enumerate(marks):
        q = mp + 4
        if q + 12 > n:
            continue
        tid = struct.unpack_from("<I", blob, q)[0]
        if not 1 <= tid <= 500_000:
            continue
        nxt = marks[k + 1] if k + 1 < len(marks) else n
        found = None
        for off in (4, 6):  # 6: arrays carry a kind WORD after the id
            dl = struct.unpack_from("<I", blob, q + off)[0]
            if not (1 <= dl <= 600 and q + off + 4 + dl <= n):
                continue
            raw = blob[q + off + 4 : q + off + 4 + dl]
            if not _tag_printable(raw):
                continue
            desc = raw.decode("latin1").strip()
            nat = q + off + 4 + dl
            kind = None if off == 4 else struct.unpack_from("<H", blob, q + 4)[0]
            name, end = "", nat
            for skip in (0, 4):  # an extra u32 can sit between description and name
                at = nat + skip
                if at + 4 > n:
                    continue
                nl = struct.unpack_from("<I", blob, at)[0]
                if 1 <= nl <= 80 and at + 4 + nl <= n and _tag_printable(blob[at + 4 : at + 4 + nl]):
                    cand = blob[at + 4 : at + 4 + nl].decode("latin1").strip()
                    if cand and " " not in cand and _TAG_NAME_RE.fullmatch(cand):
                        name, end = cand, at + 4 + nl
                        break
            if not name:
                if " " not in desc and _TAG_NAME_RE.fullmatch(desc):
                    name, desc = desc, ""
                else:
                    continue
            found = (kind, desc, name, end)
            break
        if not found:
            continue
        kind, desc, name, end = found
        address = ""
        for m in _TAG_ADDR_RE.finditer(blob[end:nxt]):
            if m.group(1)[0] == len(m.group(2)):
                address = m.group(2).decode()
                break
        if not address and re.fullmatch(r"[A-Z]{1,2}\d{4,5}", name):
            address = "%" + name  # a variable named for its address
        out.append({"tid": tid, "name": name, "desc": desc, "address": address, "array": kind is not None})
    return out



def _tag_map_from_swxcf(data: bytes) -> dict[int, dict]:
    """Map Machine Edition tag ids to names/addresses from TagData."""
    import olefile
    import struct

    tags: dict[int, dict] = {}
    if not olefile.isOleFile(io.BytesIO(data)):
        return tags
    ole = olefile.OleFileIO(io.BytesIO(data))
    blob = b""
    for stream in ole.listdir():
        if "/".join(stream).endswith("TagData"):
            blob = ole.openstream(stream).read()
            break
    if not blob:
        return tags
    i = 0
    n = len(blob)
    while i + 12 < n:
        tid = struct.unpack_from("<I", blob, i)[0]
        dlen = struct.unpack_from("<I", blob, i + 4)[0]
        if not (1 <= tid <= 500_000 and 1 <= dlen <= 180 and i + 8 + dlen <= n):
            i += 1
            continue
        desc = blob[i + 8 : i + 8 + dlen]
        if not all(32 <= c < 127 for c in desc):
            i += 1
            continue
        desc_s = desc.decode("latin1").strip()
        if not desc_s:
            i += 1
            continue
        name_s = ""
        name_at = i + 8 + dlen
        if name_at + 4 <= n:
            nlen = struct.unpack_from("<I", blob, name_at)[0]
            if 1 <= nlen <= 80 and name_at + 4 + nlen <= n:
                raw_name = blob[name_at + 4 : name_at + 4 + nlen]
                if all(32 <= c < 127 for c in raw_name):
                    cand = raw_name.decode("latin1").strip()
                    if cand and re.match(r"[#%A-Za-z_]", cand) and " " not in cand:
                        name_s = cand
        label = name_s or desc_s
        if not re.match(r"[#%A-Za-z0-9_]", label):
            i += 1
            continue
        address = ""
        # Address often sits just before the id in a length-prefixed % field.
        window = blob[max(0, i - 24) : i]
        am = re.search(rb"%[A-Za-z][A-Za-z0-9]{0,12}", window)
        if am:
            address = am.group().decode()
        elif desc_s.startswith("%"):
            address = desc_s
        tags[tid] = {
            "name": label,
            "address": address,
            "datatype": "",
            "comment": desc_s if desc_s != label else "",
        }
        i += 8 + dlen
    records = _tag_records(blob)
    if records:
        legacy = tags
        tags = {}
        for rec in records:
            if rec["tid"] in tags:
                continue
            name = rec["name"] + "[0]" if rec["array"] else rec["name"]  # PME shows element 0
            tags[rec["tid"]] = {
                "name": name,
                "address": rec["address"],
                "datatype": "",
                "comment": " ".join(rec["desc"].split()) if rec["desc"] and rec["desc"] != name else "",
            }
        for tid, info in legacy.items():  # pseudo-tags the record reader does not model
            if tid not in tags:
                lit = str(info.get("name") or "")
                tags[tid] = {**info, "address": lit if lit.startswith("%") else ""}
    else:
        _apply_display_addresses(blob, tags)
    _apply_datatypes(blob, tags)
    _apply_member_datatypes(blob, tags)
    _apply_alias_datatypes(blob, tags)
    return tags


def _datatype_from_record(window: bytes) -> str:
    """Machine Edition stores the variable type with the initial value."""
    if window.startswith(b"\x0c\x09") or b"\x0c\x09\x00" in window[:180]:
        return "STRUCTURE"
    if (
        len(window) >= 3
        and window[2] == 0
        and window[0] in (0, 1, 2)
        and b"\x09\x05" not in window[:12]
        and b"\x00\x00\x17" not in window[:24]
        and window[1] >= 0x20
    ):
        if window[0] == 0:
            return "BOOL"
        if window[0] == 2:
            return "REAL"
        if window[0] == 1:
            return "INT"
    pos = window.find(b"\x09\x05")
    enc = window[:pos] if pos >= 0 else window[:96]
    if enc.endswith((b"\x10\x80", b"\x10\x40", b"\x20\x80", b"\x20\x40")):
        kind = None
        for off in range(len(enc) - 3, -1, -1):
            if enc[off] == 1 and enc[off + 2] == 0:
                kind = enc[off + 1]
                break
        if kind == 0x10:
            return "WORD"
        return "INT"
    if enc.endswith(b"\x01\x01\x00"):
        return "DINT"
    if len(enc) >= 7 and enc[-7:-4] == b"\x01\x05\x00":
        return "DINT"
    if enc.endswith(b"\x02\x81\x00") or b"\x02\x81\x00" in enc[-14:] or b"\x02\x85\x00" in enc[-16:] or b"\x02\x89\x00" in enc[-16:]:
        return "REAL"
    if len(enc) >= 3 and enc[-3] == 0 and enc[-1] == 0 and enc[-2] < 0x20:
        return "BOOL"
    return ""


def _apply_datatypes(blob: bytes, tags: dict[int, dict]) -> None:
    """Fill each tag's data type from its TagData record."""
    import struct

    starts: list[tuple[int, int, int, str]] = []
    i = 0
    n = len(blob)
    while True:
        at = blob.find(b"\x72\x08\x00\x00", i)
        if at < 0:
            break
        if at + 12 <= n:
            tid = struct.unpack_from("<I", blob, at + 4)[0]
            name_at = at + 8
            nlen = struct.unpack_from("<I", blob, name_at)[0]
            # Array records store a dimension prefix before the name length.
            if not (1 <= nlen <= 180):
                for skip in (2, 4, 6):
                    if name_at + skip + 4 > n:
                        break
                    cand = struct.unpack_from("<I", blob, name_at + skip)[0]
                    if 1 <= cand <= 180 and name_at + skip + 4 + cand <= n:
                        raw = blob[name_at + skip + 4 : name_at + skip + 4 + cand]
                        if raw and all(32 <= c < 127 for c in raw):
                            nlen = cand
                            name_at = name_at + skip
                            break
            if 1 <= nlen <= 180 and name_at + 4 + nlen <= n:
                raw = blob[name_at + 4 : name_at + 4 + nlen]
                if raw and all(32 <= c < 127 for c in raw):
                    label = raw.decode("latin1").strip()
                    if (
                        label
                        and not label.startswith(("$", "\\"))
                        and re.search(r"[A-Za-z0-9#%]", label)
                        and re.fullmatch(r"[#%.A-Za-z0-9_ ()'./,;:-]+", label)
                    ):
                        starts.append((at, tid, name_at + 4 + nlen, label))
                elif not raw or raw == b"\x00":
                    starts.append((at, tid, name_at + 4, ""))
        i = at + 1
    by_id: dict[int, str] = {}
    by_name: dict[str, str] = {}
    by_address: dict[str, str] = {}
    for index, (at, tid, after, name) in enumerate(starts):
        end = starts[index + 1][0] if index + 1 < len(starts) else min(n, after + 320)
        window = blob[after:end]
        dtype = _datatype_from_record(window)
        if not dtype and not name:
            dtype = _datatype_from_record(blob[at + 8 : end])
        if not dtype:
            continue
        by_id.setdefault(tid, dtype)
        if name:
            by_name.setdefault(name, dtype)
        # System bits store the description first, then the # name.
        if after + 4 <= end:
            nlen = struct.unpack_from("<I", blob, after)[0]
            if 1 <= nlen <= 40 and after + 4 + nlen <= end:
                raw = blob[after + 4 : after + 4 + nlen]
                if raw and all(32 <= c < 127 for c in raw):
                    by_name.setdefault(raw.decode("latin1").strip(), dtype)
        found = re.search(rb"%[A-Za-z][A-Za-z0-9]{1,12}", window[:220])
        if found:
            by_address.setdefault(found.group().decode(), dtype)
    _apply_view_datatypes(blob, by_name)
    for tid, info in tags.items():
        name = info.get("name") or ""
        dtype = by_id.get(tid) or by_name.get(name) or ""
        if not dtype and name.startswith("%"):
            dtype = by_address.get(name) or _datatype_for_address(blob, name)
        if not dtype and info.get("address"):
            dtype = by_address.get(info.get("address") or "") or ""
        if dtype:
            info["datatype"] = dtype


def _apply_view_datatypes(blob: bytes, by_name: dict[str, str]) -> None:
    """View system variables store the type after their property list."""
    import struct

    marker = b"\x65\x00\x00\x00\x8d\x5e"
    start = 0
    n = len(blob)
    while True:
        at = blob.find(marker, start)
        if at < 0:
            break
        code_at = at + 24
        kind = ""
        if code_at < n:
            code = blob[code_at]
            if code == 0:
                kind = "BOOL"
            elif code == 1:
                kind = "INT"
            elif code == 3:
                kind = "STRING"
        if kind:
            window_at = max(0, at - 520)
            window = blob[window_at:at]
            hash_at = -1
            for pos in range(len(window) - 1, 0, -1):
                if window[pos] == 0x23 and 65 <= window[pos + 1] <= 122:
                    hash_at = pos
                    break
            if hash_at >= 0:
                raw = bytearray()
                for c in window[hash_at:]:
                    if 32 <= c < 127:
                        raw.append(c)
                    else:
                        break
                name = raw.decode("latin1").strip()
                if name.startswith("#") and len(name) > 1:
                    by_name[name] = kind
                # Description is length-prefixed immediately before the system name.
                name_len_at = hash_at - 4
                if name_len_at >= 8:
                    # The description ends where the system-name length begins.
                    desc_end = name_len_at - 4
                    for back in range(4, 190):
                        pos = desc_end - back
                        if pos < 4:
                            break
                        nlen = struct.unpack_from("<I", window, pos - 4)[0]
                        if nlen == back:
                            raw_desc = window[pos:pos + nlen]
                            if raw_desc and all(32 <= c < 127 for c in raw_desc):
                                by_name[raw_desc.decode("latin1").strip()] = kind
                                break
        start = at + 1


_MEMBER_KINDS = {0x60, 0x61, 0x65, 0x6C, 0x71, 0x75, 0xE1, 0xE5}
_MEMBER_TYPES = {0: "BOOL", 1: "INT", 2: "REAL", 3: "STRING"}


def _member_datatype_before(blob: bytes, name_at: int) -> str:
    """Type stored immediately before a member or date-part name."""
    import struct

    if name_at < 8:
        return ""
    nlen = struct.unpack_from("<I", blob, name_at - 4)[0]
    if not (1 <= nlen <= 180):
        return ""
    # Layout: type, kind, 00, optional display word or date values, id, name length, name.
    start = max(0, name_at - 22)
    window = blob[start:name_at - 4]
    for off in range(len(window) - 3, -1, -1):
        kind = window[off + 1]
        if window[off + 2] != 0 or kind not in _MEMBER_KINDS:
            continue
        rest = window[off + 3 :]
        if kind == 0x6C:
            if len(rest) != 12:
                continue
        elif not (4 <= len(rest) <= 14):
            continue
        mapped = _MEMBER_TYPES.get(window[off])
        if mapped:
            return mapped
    return ""


def _apply_member_datatypes(blob: bytes, tags: dict[int, dict]) -> None:
    """Fill member and date-part types from the encoding stored before the name."""
    missing = [
        info
        for info in tags.values()
        if info.get("name") and (not info.get("datatype") or info.get("name") in {"YR", "MO", "DAY", "HR", "MIN", "SEC", "MS"})
    ]
    if not missing:
        return
    found: dict[str, str] = {}
    for info in missing:
        name = info.get("name") or ""
        if name in found:
            if found[name]:
                info["datatype"] = found[name]
            continue
        raw = name.encode("latin1", "replace")
        idx = 0
        while True:
            at = blob.find(raw, idx)
            if at < 0:
                break
            dtype = _member_datatype_before(blob, at)
            if dtype == "BOOL" and blob[at + len(raw) : at + len(raw) + 2] == b"\x6c\x00":
                # Date-part declarations omit the type byte; the typed record follows.
                later = ""
                look = at + 1
                while True:
                    nxt = blob.find(raw, look)
                    if nxt < 0:
                        break
                    cand = _member_datatype_before(blob, nxt)
                    if cand and cand != "BOOL":
                        later = cand
                        break
                    look = nxt + 1
                if later:
                    dtype = later
            if not dtype and " " in name and at + len(raw) + 3 <= len(blob):
                # A description is followed by the member encoding it labels.
                after = blob[at + len(raw) : at + len(raw) + 3]
                if after[2] == 0 and after[1] in _MEMBER_KINDS:
                    dtype = _MEMBER_TYPES.get(after[0], "")
            if dtype:
                found[name] = dtype
                info["datatype"] = dtype
                break
            idx = at + 1
    for info in missing:
        if not info.get("datatype"):
            dtype = found.get(info.get("name") or "")
            if dtype:
                info["datatype"] = dtype


def _apply_alias_datatypes(blob: bytes, tags: dict[int, dict]) -> None:
    """HMI aliases keep the PLC variable id after that variable's type record."""
    import struct

    for tid, info in tags.items():
        if info.get("datatype"):
            continue
        needle = b"\x11" + struct.pack("<I", tid)
        idx = 0
        while True:
            at = blob.find(needle, idx)
            if at < 0:
                break
            prop = blob.rfind(b"\x09\x05", max(0, at - 28), at)
            if prop >= 0 and at - prop <= 16:
                dtype = _datatype_from_record(blob[max(0, prop - 24) : prop])
                if dtype:
                    info["datatype"] = dtype
                    break
            idx = at + 1


def _datatype_for_address(blob: bytes, address: str) -> str:
    """Type of the variable whose stored reference address matches this name."""
    if not address.startswith("%"):
        return ""
    raw = address.encode("latin1")
    at = blob.find(raw)
    if at < 0:
        return ""
    prop = blob.rfind(b"\x09\x05", max(0, at - 24), at)
    if prop < 0:
        return ""
    return _datatype_from_record(blob[max(0, prop - 20) : prop + 2])


def _apply_display_addresses(blob: bytes, tags: dict[int, dict]) -> None:
    """Machine Edition shows the reference address stored with the variable."""
    import struct

    starts: list[tuple[int, int]] = []
    for tid in tags:
        pat = b"\x72\x08\x00\x00" + struct.pack("<I", tid)
        at = blob.find(pat)
        if at >= 0:
            starts.append((at, tid))
    starts.sort()
    for index, (at, tid) in enumerate(starts):
        info = tags.get(tid) or {}
        name = info.get("name") or ""
        if not name:
            continue
        name_at = blob.find(name.encode("latin1", "replace"), at, at + 96)
        if name_at < 0:
            continue
        end = starts[index + 1][0] if index + 1 < len(starts) else min(len(blob), name_at + len(name) + 280)
        window = blob[name_at + len(name) : end]
        found = re.search(rb"%[A-Za-z][A-Za-z0-9]{1,12}", window)
        if found:
            info["address"] = found.group().decode()
            continue
        before = blob[max(0, at - 22) : at]
        found = re.search(rb"%[A-Za-z][A-Za-z0-9]{1,12}", before)
        if found and before.rstrip(b"\x00").endswith(found.group()) or found:
            # Keep an address that sits on this record when none follows the name.
            if found and b"%" in before:
                info["address"] = found.group().decode()


def _tags_from_map(tags_by_id: dict[int, dict]) -> list[dict]:
    seen: set[str] = set()
    out: list[dict] = []
    for info in tags_by_id.values():
        name = info.get("name") or ""
        if not name or name in seen:
            continue
        seen.add(name)
        out.append({
            "name": name,
            "address": info.get("address") or "",
            "datatype": info.get("datatype") or "",
            "comment": info.get("comment") or "",
        })
        if len(out) >= 8000:
            break
    return out


def _st_blocks(data: bytes, file_name: str) -> list[dict]:
    """Include Structured Text blocks so mixed Proficy programs stay readable."""
    import olefile

    if not olefile.isOleFile(io.BytesIO(data)):
        return []
    ole = olefile.OleFileIO(io.BytesIO(data))
    names = _block_id_map(data)
    blocks = []
    seen: set[str] = set()
    for stream in ole.listdir():
        if not (
            len(stream) >= 4
            and str(stream[0]).startswith("Document")
            and stream[1] == "STBlocks"
            and stream[-1] == "ScriptText"
        ):
            continue
        try:
            bid = int(stream[2])
        except ValueError:
            bid = 0
        name = names.get(bid) or stream[2]
        if name in seen:
            continue
        seen.add(name)
        raw = ole.openstream(stream).read()
        if raw[:2] in {b"\xff\xfe", b"\xfe\xff"} or (len(raw) > 3 and raw[1] == 0):
            text = raw.decode("utf-16le", errors="ignore")
        else:
            text = raw.decode("latin1", "replace")
        text = text.replace("\x00", "").lstrip("\ufeff")
        lines = [ln.strip() for ln in text.splitlines() if ln.strip() and ln.strip() not in {"'"}]
        networks = []
        for i, line in enumerate(lines[:120], start=1):
            networks.append({
                "index": i,
                "title": line[:120],
                "branches": [[]],
                "output": [{"op": "calc", "name": "ST", "block": line[:160]}],
            })
        if not networks:
            networks = [{"index": 1, "title": name, "branches": [[]], "output": []}]
        blocks.append({
            "key": f"ST:{name}",
            "name": f"{name} (ST)",
            "kind": "ST",
            "file": file_name,
            "networks": networks,
        })
    return blocks


_RECORD_NAME = re.compile(rb"([A-Za-z0-9_]+) \[LD Block,'")


def _target_from_xref(body: bytes) -> str:
    """Target (resource) name written in front of every XRef record of a document.

    Each record is length-prefixed, and the length byte can itself be a letter, so
    the name shared by all records is the common ending of the candidates.
    """
    cands = [m.group(1).decode("latin-1") for m in _RECORD_NAME.finditer(body)]
    if not cands:
        return ""
    common = cands[0]
    for cand in cands[1:]:
        while common and not cand.endswith(common):
            common = common[1:]
        if not common:
            break
    if len(set(cands)) == 1 and len(cands) < 2:
        return common
    return common


def _ld_documents(
    data: bytes,
    tags_by_id: dict[int, dict] | None = None,
    calls_by_id: dict[int, str] | None = None,
) -> list[dict]:
    """Every LD block of the project with its document, target and XRef.

    A project holds one document per target (resource). Block names are only unique
    inside a document, so blocks are addressed by (document, name).
    """
    import olefile

    if not olefile.isOleFile(io.BytesIO(data)):
        return [
            {"doc": "", "name": name, "blob": b"", "xref": rungs, "target": ""}
            for name, rungs in sorted(_parse_ldxref(data).items())
        ]
    ole = olefile.OleFileIO(io.BytesIO(data))
    skip = {"Folders", "Properties", "Active", "Inactive"}
    docs: dict[str, dict] = {}
    for stream in ole.listdir():
        if not (len(stream) >= 4 and str(stream[0]).startswith("Document") and stream[1] == "LDBlocks"):
            continue
        if stream[2] in skip:
            continue
        doc = docs.setdefault(stream[0], {"blocks": {}, "xref_raw": []})
        if stream[-1] == "Data":
            doc["blocks"].setdefault(stream[2], {})["blob"] = ole.openstream(stream).read()
        elif stream[-1] == "XRef":
            doc["xref_raw"].append(ole.openstream(stream).read())
    out: list[dict] = []
    for doc_name in sorted(docs, key=lambda d: int(re.sub(r"\D", "", d) or 0)):
        doc = docs[doc_name]
        xref: dict[str, dict[int, list]] = {}
        bodies = b""
        for raw in doc["xref_raw"]:
            bodies += _unzip_ldxref(raw)
            for blk, rungs in _xref_from_bytes(raw, tags_by_id, calls_by_id).items():
                bucket = xref.setdefault(blk, {})
                for index, ops in rungs.items():
                    bucket[index] = list(ops)
        target = _target_from_xref(bodies) or doc_name.replace("Document ", "Doc ")
        for name, parts in doc["blocks"].items():
            if "blob" not in parts:
                continue
            out.append({
                "doc": doc_name,
                "name": name,
                "blob": parts["blob"],
                "xref": xref.get(name) or {},
                "target": target,
            })
    return out


def _ld_block_names(data: bytes) -> list[str]:
    import olefile

    if not olefile.isOleFile(io.BytesIO(data)):
        return sorted(_parse_ldxref(data))
    ole = olefile.OleFileIO(io.BytesIO(data))
    names: list[str] = []
    seen: set[str] = set()
    for stream in ole.listdir():
        if (
            len(stream) >= 3
            and str(stream[0]).startswith("Document")
            and stream[1] == "LDBlocks"
            and stream[2] not in {"Folders", "Properties", "Active", "Inactive"}
            and stream[-1] == "Data"
        ):
            name = stream[2]
            if name not in seen:
                seen.add(name)
                names.append(name)
    # Keep _MAIN first when present.
    if "_MAIN" in names:
        names.remove("_MAIN")
        names.insert(0, "_MAIN")
    return names


def _block_comment(data: bytes, block_name: str) -> str:
    """First LDComment text from a block's Data stream, if present."""
    import olefile

    if not olefile.isOleFile(io.BytesIO(data)):
        return ""
    ole = olefile.OleFileIO(io.BytesIO(data))
    stream = ["Document 29", "LDBlocks", block_name, "Data"]
    try:
        blob = ole.openstream(stream).read()
    except Exception:
        return ""
    marker = b"LDComment"
    i = blob.find(marker)
    if i < 0:
        return ""
    window = blob[i + len(marker) : i + len(marker) + 400]
    parts = re.findall(rb"[\x20-\x7e]{8,80}", window)
    text = " ".join(p.decode("latin1", "replace") for p in parts[:4])
    text = re.sub(r"\s+", " ", text).strip(" .")
    return text[:160]


def _tags_from_swxcf(data: bytes) -> list[dict]:
    import olefile

    tags: list[dict] = []
    seen: set[str] = set()
    if not olefile.isOleFile(io.BytesIO(data)):
        return tags
    ole = olefile.OleFileIO(io.BytesIO(data))
    # TagData stream path is stable across PME versions we have seen.
    for stream in ole.listdir():
        joined = "/".join(stream)
        if not joined.endswith("TagData"):
            continue
        blob = ole.openstream(stream).read()
        for addr in _ADDR_PAT.findall(blob):
            name = addr.decode()
            if name in seen:
                continue
            seen.add(name)
            tags.append({"name": name, "address": name, "datatype": "", "comment": ""})
        break
    return tags[:5000]


def _ld_data_streams(data: bytes) -> dict[str, bytes]:
    import olefile

    if not olefile.isOleFile(io.BytesIO(data)):
        return {}
    ole = olefile.OleFileIO(io.BytesIO(data))
    out: dict[str, bytes] = {}
    for stream in ole.listdir():
        if (
            len(stream) >= 4
            and str(stream[0]).startswith("Document")
            and stream[1] == "LDBlocks"
            and stream[-1] == "Data"
        ):
            out[stream[2]] = ole.openstream(stream).read()
    return out


def _tag_label(tid: int, tags_by_id: dict[int, dict]) -> tuple[str, str]:
    info = tags_by_id.get(tid) or {}
    return info.get("name") or f"#{tid}", info.get("address") or ""


def _read_comment(blob: bytes, at: int) -> tuple[str, int] | None:
    if at >= len(blob):
        return None
    n = blob[at]
    pos = at + 1
    if n == 0xFF and pos + 2 <= len(blob):
        n = int.from_bytes(blob[pos : pos + 2], "little")
        pos += 2
    if n < 4 or pos + n > len(blob):
        return None
    text = blob[pos : pos + n]
    if not all(32 <= c < 127 for c in text):
        return None
    return text.decode("latin1").rstrip(), pos + n


def _ld_events(blob: bytes, tags_by_id: dict[int, dict]) -> list[dict]:
    """Ordered ladder objects from an LD Data stream."""
    import struct

    events: list[dict] = []
    i = 0
    n = len(blob)
    nc_class = None
    contact_class = None
    last_new = ""
    while i < n:
        if blob[i : i + 4] == b"\xff\xff\x01\x00":
            parsed = _read_comment(blob, i + 4)
            if parsed and parsed[0] and not parsed[0].startswith("LD"):
                events.append({"kind": "comment", "text": parsed[0], "at": i})
                i = parsed[1]
                continue
        if blob[i : i + 2] == b"\xff\xff" and i + 6 <= n:
            nlen = struct.unpack_from("<H", blob, i + 4)[0]
            if 3 <= nlen <= 40 and i + 6 + nlen <= n:
                raw_name = blob[i + 6 : i + 6 + nlen]
                if all(32 <= c < 127 for c in raw_name):
                    last_new = raw_name.decode()
                    if last_new == "LDComment" or last_new.startswith("LD"):
                        i += 6 + nlen
                        if last_new == "LDComment":
                            # Comment text follows the class record.
                            look = blob.find(b"\xff\xff\x01\x00", i, i + 12)
                            if look >= 0:
                                parsed = _read_comment(blob, look + 4)
                                if parsed:
                                    events.append({"kind": "comment", "text": parsed[0], "at": look})
                                    i = parsed[1]
                                    continue
                        if last_new == "LDFunctionHead":
                            events.append({"kind": "fbstart", "at": i})
                        if last_new == "LDCall":
                            events.append({"kind": "call", "at": i})
                        continue
        if i + 2 < n and blob[i + 1] == 0x80 and 0 < blob[i] < 0x80:
            ref = blob[i]
            if last_new == "LDContactNC" and nc_class is None:
                nc_class = ref
                last_new = ""
            elif last_new == "LDContactNO" and contact_class is None:
                contact_class = ref
                last_new = ""
            elif last_new in {"LDComment", "LDContactNC", "LDContactNO"}:
                pass
            if ref == 3 or last_new == "LDComment":
                parsed = _read_comment(blob, i + 6) or _read_comment(blob, i + 2)
                # Later comments: class ref, padding, length-prefixed text.
                if blob[i : i + 2] == bytes([ref, 0x80]):
                    for off in range(i + 2, min(n - 1, i + 10)):
                        parsed = _read_comment(blob, off)
                        if parsed and parsed[0][:1].isalnum() or (parsed and parsed[0][:1] in "#("):
                            if parsed and len(parsed[0]) >= 4:
                                events.append({"kind": "comment", "text": parsed[0], "at": i})
                                i = parsed[1]
                                last_new = ""
                                break
                    else:
                        parsed = None
                    if events and events[-1].get("kind") == "comment" and events[-1].get("at") == i:
                        continue
            if blob[i + 6 : i + 8] == b"\x08\xff" or blob[i + 2 : i + 6] == b"\xf5\x00\x00\x00":
                events.append({"kind": "call", "at": i})
            elif blob[i + 2 : i + 4] == b"\xf5\x01":
                events.append({"kind": "fbstart", "at": i})
            if blob[i + 2 : i + 4] in {b"\xf5\x05", b"\xfd\x0d", b"\xfb\x0b", b"\xf3\x03", b"\xfd\x0c", b"\xf3\x02", b"\xfb\x0a"}:
                events.append({"kind": "wire", "flag": blob[i + 2], "at": i})
            i += 2
            continue
        if blob[i : i + 4] == b"\x72\x08\x00\x00" and i >= 6 and i + 8 <= n:
            flags = blob[i - 6 : i]
            tid = struct.unpack_from("<I", blob, i + 4)[0]
            name, address = _tag_label(tid, tags_by_id)
            prefix = flags[0]
            kind = "contact"
            if prefix == 0x11:
                kind = "coil"
            elif prefix == 0x44:
                kind = "input"
            elif prefix == 0xF1:
                kind = "output"
            nc = flags[2:4] == b"\x00\x00" and kind == "contact" and name == "#T_SEC"
            # LDContactNC instances use the NC class; first instance follows the class name.
            window = blob[max(0, i - 28) : i]
            if b"LDContactNC" in window or (nc_class is not None and bytes([nc_class, 0x80]) in window):
                nc = True
            events.append({
                "kind": kind,
                "name": name,
                "address": address,
                "nc": nc,
                "at": i,
            })
            i += 8
            continue
        if blob[i + 4 : i + 6] == b"\x08\xff" and blob[i : i + 2] in {b"\xf5\x00", b"\xf5\x01"}:
            if not events or events[-1].get("kind") != "call" or abs(events[-1].get("at", 0) - i) > 12:
                events.append({"kind": "call", "at": i})
            i += 6
            continue
        i += 1
    return events


def _xref_calls(rungs: dict) -> list[str]:
    found = []
    for index in sorted(rungs):
        for raw in rungs[index]:
            op, args = _as_item(raw)
            if op == "CALL":
                found.append(args[0] if args else "CALL")
    return found


def _xref_functions(rungs: dict) -> list[tuple[int, str]]:
    found = []
    skip = set(_CONTACT_OPS) | set(_COIL_OPS) | {"CALL", "PTCON", "NTCON"}
    for index in sorted(rungs):
        for raw in rungs[index]:
            op, args = _as_item(raw)
            if op and op not in skip and op not in _CMP_OPS:
                found.append((index, op))
    return found


def _networks_from_ld_data(
    blob: bytes,
    rungs: dict,
    tags_by_id: dict[int, dict],
    calls_by_id: dict[int, str],
) -> list[dict]:
    if not blob:
        return []
    events = _ld_events(blob, tags_by_id)
    if not events:
        return []
    calls = _xref_calls(rungs)
    functions = _xref_functions(rungs)
    call_at = 0
    fn_at = 0
    networks: list[dict] = []
    index = 1

    branches: list[list[dict]] = [[]]
    outputs: list[dict] = []
    series_coils: list[dict] = []
    fb: dict | None = None
    parallel_open = False
    has_logic = False

    def flush() -> None:
        nonlocal branches, outputs, series_coils, fb, parallel_open, has_logic, index, call_at, fn_at
        if fb is not None:
            name = functions[fn_at][1] if fn_at < len(functions) else (fb.get("name") or "FUNCTION")
            fn_at += 1
            inputs = fb.get("inputs") or []
            outs_fb = fb.get("outputs") or []
            pins_in, pins_out = _fb_pins(name, len(inputs), len(outs_fb))
            shown_out = [{"name": item["name"], "pin": pins_out[i] if i < len(pins_out) else ""} for i, item in enumerate(outs_fb)]
            if not shown_out and pins_out:
                shown_out = [{"name": "", "pin": pin} for pin in pins_out]
            outputs.append({
                "op": "fb",
                "name": name,
                "inputs": [{"name": item["name"], "pin": pins_in[i] if i < len(pins_in) else ""} for i, item in enumerate(inputs)],
                "outputs": shown_out,
            })
            fb = None
        if not has_logic and not outputs and not series_coils:
            branches = [[]]
            outputs = []
            series_coils = []
            parallel_open = False
            return
        networks.append({
            "index": index,
            "title": f"Rung {index}",
            "branches": branches if any(branches) else [[]],
            # Coils stored between function operands still belong after the block.
            "output": outputs + series_coils,
        })
        index += 1
        branches = [[]]
        outputs = []
        series_coils = []
        parallel_open = False
        has_logic = False

    def contact_item(ev: dict) -> dict:
        item = {"op": "contact", "name": ev["name"], "nc": bool(ev.get("nc"))}
        if ev.get("address"):
            item["address"] = ev["address"]
        return item

    def coil_item(ev: dict) -> dict:
        item = {"op": "coil", "name": ev["name"], "tag": ev["name"]}
        if ev.get("address"):
            item["address"] = ev["address"]
        return item

    pending_wires: list[int] = []

    for ev in events:
        kind = ev["kind"]
        if kind == "wire":
            pending_wires.append(ev.get("flag") or 0)
            if ev.get("flag") in {0xFD, 0xFB}:
                parallel_open = True
            elif ev.get("flag") == 0xF3:
                parallel_open = False
            continue
        if kind == "comment":
            flush()
            networks.append({
                "index": index,
                "title": ev["text"],
                "branches": [[]],
                "output": [],
                "comment": True,
            })
            index += 1
            continue
        if kind == "fbstart":
            if fb is None:
                fb = {"name": "", "inputs": [], "outputs": []}
            has_logic = True
            continue
        if kind == "input":
            if fb is None:
                fb = {"name": "", "inputs": [], "outputs": []}
            fb["inputs"].append(ev)
            has_logic = True
            continue
        if kind == "output":
            if fb is None:
                fb = {"name": "", "inputs": [], "outputs": []}
            fb["outputs"].append(ev)
            has_logic = True
            continue
        if kind == "contact":
            if has_logic and (outputs or series_coils or fb is not None):
                if parallel_open:
                    branches.append([contact_item(ev)])
                else:
                    flush()
                    branches[0].append(contact_item(ev))
            else:
                branches[-1].append(contact_item(ev))
            has_logic = True
            continue
        if kind == "coil":
            if fb is not None and not fb.get("outputs") and not outputs:
                series_coils.append(coil_item(ev))
            else:
                if fb is not None:
                    # Finish the function before a following coil on the same rung.
                    name = functions[fn_at][1] if fn_at < len(functions) else "FUNCTION"
                    fn_at += 1
                    inputs = fb.get("inputs") or []
                    outs_fb = fb.get("outputs") or []
                    pins_in, pins_out = _fb_pins(name, len(inputs), len(outs_fb))
                    outputs.append({
                        "op": "fb",
                        "name": name,
                        "inputs": [{"name": item["name"], "pin": pins_in[i] if i < len(pins_in) else ""} for i, item in enumerate(inputs)],
                        "outputs": [{"name": item["name"], "pin": pins_out[i] if i < len(pins_out) else ""} for i, item in enumerate(outs_fb)],
                    })
                    fb = None
                    outputs.extend(series_coils)
                    series_coils.clear()
                outputs.append(coil_item(ev))
            has_logic = True
            continue
        if kind == "call":
            if outputs or series_coils or fb is not None:
                flush()
            target = calls[call_at] if call_at < len(calls) else "CALL"
            call_at += 1
            outputs.append({"op": "call", "name": target, "block": target})
            has_logic = True
            continue
    flush()
    return networks


def _fb_pins(name: str, n_in: int, n_out: int) -> tuple[list[str], list[str]]:
    key = (name or "").upper()
    if key == "PNIO_DEV_COMM":
        return ["IOController", "IODevice"][: max(n_in, 2)], ["OK", "Primary"]
    if key.startswith("MOVE"):
        return ["IN"] * max(n_in, 1), ["Q"] * max(n_out, 1)
    return [""] * n_in, [""] * n_out


def _as_item(op) -> tuple[str, list[str]]:
    if isinstance(op, dict):
        return str(op.get("op") or ""), [str(a) for a in (op.get("args") or [])]
    return str(op), []


def _ops_to_network(index: int, ops: list) -> dict:
    contacts: list[dict] = []
    outputs: list[dict] = []
    for raw in ops:
        op, args = _as_item(raw)
        label = args[0] if args else op
        if op in _CONTACT_OPS:
            kind, nc = _CONTACT_OPS[op]
            contacts.append({"op": kind, "name": label, "nc": nc})
        elif op in _CMP_OPS:
            left = args[0] if args else op
            right = args[1] if len(args) > 1 else "?"
            contacts.append({
                "op": "cmp",
                "name": f"{left} {_CMP_OPS[op]} {right}",
                "left": left,
                "cmp": _CMP_OPS[op],
                "right": right,
            })
        elif op in _COIL_OPS:
            outputs.append({"op": _COIL_OPS[op], "name": label, "tag": label})
        elif op == "CALL":
            block = args[0] if args else "CALL"
            outputs.append({"op": "call", "name": block, "block": block})
        elif op in _MOVE_OPS:
            src = args[0] if args else "?"
            dst = args[1] if len(args) > 1 else (args[0] if args else op)
            outputs.append({"op": "move", "name": dst, "dst": dst, "src": src})
        elif op in _MATH_OPS:
            eq = f"{op}({', '.join(args)})" if args else op
            outputs.append({"op": "math", "name": eq, "equation": eq, "detail": eq})
        else:
            detail = f"{op}({', '.join(args)})" if args else op
            outputs.append({"op": "calc", "name": op, "block": detail, "detail": detail})
    return {
        "index": index,
        "title": f"Rung {index}",
        "branches": [contacts] if contacts else [[]],
        "output": outputs,
    }


def _networks_from_pme_text(text: str) -> list[dict]:
    """Parse simple PME export / clipboard text (NOCON …; COIL …; END_RUNG)."""
    networks: list[dict] = []
    contacts: list[dict] = []
    outputs: list[dict] = []
    index = 1

    def flush() -> None:
        nonlocal index, contacts, outputs
        if contacts or outputs:
            networks.append({
                "index": index,
                "title": f"Rung {index}",
                "branches": [contacts or []],
                "output": outputs,
            })
            index += 1
            contacts, outputs = [], []

    for raw_line in text.splitlines():
        line = raw_line.strip().rstrip(";")
        if not line or line.startswith("<") or line.startswith("<?"):
            # Skip XML markup for now; structured XML parser can replace this later.
            if "END_RUNG" in line.upper():
                flush()
            continue
        upper = line.upper()
        if upper.startswith("END_RUNG") or upper == "END_RUNG":
            flush()
            continue
        if upper.startswith("NOCON ") or upper.startswith("NOCON\t"):
            name = line.split(None, 1)[1].split(",")[0].strip()
            contacts.append({"op": "contact", "name": name or "NOCON", "nc": False})
        elif upper.startswith("NCCON ") or upper.startswith("NCCON\t"):
            name = line.split(None, 1)[1].split(",")[0].strip()
            contacts.append({"op": "contact", "name": name or "NCCON", "nc": True})
        elif upper.startswith("COIL ") or upper.startswith("COIL\t"):
            name = line.split(None, 1)[1].split(",")[0].strip()
            outputs.append({"op": "coil", "name": name or "COIL", "tag": name or "COIL"})
        elif upper.startswith("CALL ") or upper.startswith("CALL\t"):
            name = line.split(None, 1)[1].strip()
            outputs.append({"op": "call", "name": name, "block": name})
    flush()
    return networks
