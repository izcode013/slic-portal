"""Dump the CArchive cell grid of one Proficy LD block Data stream.

Usage:
    python tools/dump_pme_ld.py <SwxCF|zip> <Block>

Walks the block Data stream as an MFC CArchive. The first object is the
CObArray cell grid. Each slot is printed with its index, row and column.
Null slots are WORD 0x0000. Every other slot is one object, consumed by
its exact serialized length.
"""
from __future__ import annotations

import io
import struct
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from slicbot.importers.proficy import _tag_label, _tag_map_from_swxcf  # noqa: E402


def _load_swxcf(path: Path) -> bytes:
    data = path.read_bytes()
    if path.suffix.lower() == ".zip" or data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = [
                n
                for n in zf.namelist()
                if n.lower().endswith(".swxcf") and not n.endswith("/")
            ]
            if not names:
                raise SystemExit(f"No .SwxCF inside {path}")
            return zf.read(names[0])
    return data


def _block_streams(swxcf: bytes, block: str) -> tuple[bytes, list[str]]:
    import olefile

    if not olefile.isOleFile(io.BytesIO(swxcf)):
        raise SystemExit("Not an OLE .SwxCF project")
    ole = olefile.OleFileIO(io.BytesIO(swxcf))
    wanted = block.casefold()
    found: list[str] = []
    data = None
    for stream in ole.listdir():
        if len(stream) < 4:
            continue
        if not str(stream[0]).startswith("Document"):
            continue
        if stream[1] != "LDBlocks":
            continue
        if stream[-1] != "Data":
            continue
        found.append(stream[2])
        if stream[2].casefold() == wanted:
            data = ole.openstream(stream).read()
    if data is None:
        raise SystemExit(
            f"Block {block!r} has no Data stream. Blocks: {', '.join(found) or '(none)'}"
        )
    return data, found


def _hex(data: bytes) -> str:
    return " ".join(f"{b:02x}" for b in data)


def _u16(blob: bytes, at: int) -> int:
    if at + 2 > len(blob):
        raise ValueError(f"truncated WORD at {at}")
    return struct.unpack_from("<H", blob, at)[0]


def _u32(blob: bytes, at: int) -> int:
    if at + 4 > len(blob):
        raise ValueError(f"truncated DWORD at {at}")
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


def _read_comment_string(blob: bytes, at: int) -> tuple[str, int, int]:
    if blob[at : at + 2] != b"\xff\xff":
        raise ValueError(f"comment string marker missing at {at}")
    style = _u16(blob, at + 2)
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
        raise ValueError(f"comment string overruns at {at}")
    text = blob[pos : pos + n].decode("latin1")
    return text, style, pos + n


def _read_short_string(blob: bytes, at: int) -> tuple[str, int]:
    if at >= len(blob):
        raise ValueError(f"truncated string at {at}")
    n = blob[at]
    pos = at + 1
    if n == 0xFF:
        n = _u16(blob, pos)
        pos += 2
        if n == 0xFFFF:
            n = _u32(blob, pos)
            pos += 4
    if pos + n > len(blob):
        raise ValueError(f"string overruns at {at}")
    return blob[pos : pos + n].decode("latin1"), pos + n


def _grid_size(blob: bytes, count: int, header_end: int | None = None) -> tuple[int, int]:
    """Read rows and cols from this file's Data header.

    The header stores rows and cols as DWORDs, sometimes twice. The pair whose
    product equals the CObArray count is the stored grid. The later pair is
    the used size when the two pairs differ.
    """
    end = header_end if header_end is not None else min(len(blob), 512)
    header = blob[:end]
    found: tuple[int, int] | None = None
    for at in range(0, max(0, len(header) - 7)):
        rows = _u32(header, at)
        cols = _u32(header, at + 4)
        if 1 <= rows <= 4096 and 1 <= cols <= 256 and rows * cols == count:
            found = (rows, cols)
    if found is None:
        raise ValueError(f"header does not hold rows*cols equal to array count {count}")
    return found


def _tag_text(tid: int, tags: dict[int, dict]) -> str:
    name, address = _tag_label(tid, tags)
    info = tags.get(tid) or {}
    desc = info.get("comment") or ""
    parts = [f"tag 0x{tid:04x}", name]
    if address:
        parts.append(address)
    if desc and desc != name:
        parts.append(desc)
    return " ".join(parts)


class _WalkError(Exception):
    pass


def _next_is_slot(
    blob: bytes,
    at: int,
    class_by_index: dict[int, str],
    object_by_index: dict[int, str] | None = None,
) -> bool:
    if at + 2 > len(blob):
        return True
    word = _u16(blob, at)
    if word == 0 or word == 0xFFFF:
        return True
    if word & 0x8000:
        return (word & 0x7FFF) in class_by_index
    if object_by_index is not None and word in object_by_index:
        return True
    return False


def _parse_body(
    blob: bytes,
    at: int,
    name: str,
    tags: dict[int, dict],
    class_by_index: dict[int, str],
    object_by_index: dict[int, str] | None = None,
) -> tuple[int, list[str]]:
    """Consume one object body. Return (end offset, decoded field lines)."""
    start = at
    fields: list[str] = []
    n = len(blob)

    if name == "LDComment":
        if at + 4 > n:
            raise _WalkError(f"truncated LDComment at {start}")
        fields.append(f"lead {_hex(blob[at:at + 4])}")
        at += 4
        text, style, at = _read_comment_string(blob, at)
        shown = text.replace("\r", "\\r").replace("\n", "\\n")
        fields.append(f"style {style}: {shown}")
    elif name == "LDCall":
        if at + 8 > n:
            raise _WalkError(f"truncated LDCall at {start}")
        size = 68 if blob[at + 1] == 0 else 64
        if at + size > n:
            raise _WalkError(f"truncated LDCall at {start}")
        fields.append(f"call {_hex(blob[at:at + 10])} ordinal {_u32(blob, at + 6)}")
        at += size
    elif name == "LDShuntHorz":
        if at + 4 > n:
            raise _WalkError(f"truncated LDShuntHorz at {start}")
        fields.append(f"wire {_hex(blob[at:at + 2])} flags {_hex(blob[at + 2:at + 4])}")
        at += 4
    elif name == "LDFunctionHead":
        if at + 6 > n:
            raise _WalkError(f"truncated LDFunctionHead at {start}")
        fields.append(f"head {_hex(blob[at:at + 6])}")
        at += 6
    elif name == "LDFunctionSegment":
        if at + 7 > n:
            raise _WalkError(f"truncated LDFunctionSegment at {start}")
        fields.append(f"segment {_hex(blob[at:at + 7])}")
        at += 7
        # A short segment ends here. Longer ones carry a type byte and payload.
        more = not _next_is_slot(blob, at, class_by_index, object_by_index)
        if more:
            kind = blob[at]
            at += 1
            if at + 4 > n:
                raise _WalkError(f"truncated LDFunctionSegment payload at {start}")
            payload = _u32(blob, at)
            fields.append(f"kind {kind} payload 0x{payload:08x}")
            at += 4
            if at >= n:
                raise _WalkError(f"truncated LDFunctionSegment flag at {start}")
            fields.append(f"flag {blob[at]:02x}")
            at += 1
            if blob[at : at + 4] == b"\xff\xff\xff\xff":
                fields.append("param none")
                at += 4
            elif blob[at : at + 4] == b"\xff\xff\x0a\xff":
                at += 4
                if at + 4 > n:
                    raise _WalkError(f"truncated function parameter at {start}")
                fields.append(f"param lead {_hex(blob[at:at + 4])}")
                at += 4
                text, at = _read_short_string(blob, at)
                fields.append(f"param {text!r}")
            else:
                raise _WalkError(
                    f"unknown LDFunctionSegment trailer at {at}: {_hex(blob[at:at + 8])}"
                )
    elif name in {
        "LDDataInput",
        "LDDataOutput",
        "LDContactNO",
        "LDContactNC",
        "LDCoilNO",
        "LDCoilSet",
        "LDCoilReset",
        "LDContactPtransIEC",
        "LDContactNtransIEC",
    }:
        if at + 6 > n:
            raise _WalkError(f"truncated {name} at {start}")
        kind = blob[at : at + 2]
        fields.append(f"prefix {_hex(blob[at:at + 6])}")
        if name in {"LDContactPtransIEC", "LDContactNtransIEC"}:
            if at + 30 > n:
                raise _WalkError(f"truncated {name} at {start}")
            tid = _u32(blob, at + 10)
            fields.append(_tag_text(tid, tags))
            at += 30
            fields.append(f"raw {_hex(blob[start:at])}")
            fields.append(f"length {at - start}")
            return at, fields
        if at + 6 <= n and blob[at + 4 : at + 6] == b"\x01\xff":
            tag_at = blob.find(b"\x72\x08\x00\x00", at, min(n, at + 20))
            if tag_at < 0:
                raise _WalkError(f"unknown {name} bit operand at {start}")
            tid = _u32(blob, tag_at + 4)
            fields.append(_tag_text(tid, tags))
            pos = tag_at + 8
            if blob[pos : pos + 2] == b"\x0a\xff":
                pos += 6
                text, pos = _read_short_string(blob, pos)
                fields.append(f"bit {text!r}")
            if name == "LDDataInput":
                fields.append(f"word 0x{_u16(blob, pos):04x}")
                pos += 2
            at = pos
            fields.append(f"raw {_hex(blob[start:at])}")
            fields.append(f"length {at - start}")
            return at, fields
        if name == "LDDataInput" and blob[at + 2 : at + 4] == b"\x01\x00" and blob[at + 4] == 0x0B:
            text, end = _read_short_string(blob, at + 14)
            fields.append(f"literal {text!r} word 0x{_u16(blob, end):04x}")
            at = end + 2
            fields.append(f"raw {_hex(blob[start:at])}")
            fields.append(f"length {at - start}")
            return at, fields
        # Tag operands carry 72 08 00 00 and a DWORD id. Literal inputs carry a value string.
        tag_at = blob.find(b"\x72\x08\x00\x00", at, min(n, at + 16))
        if tag_at >= 0 and name != "LDDataInput" or (
            tag_at >= 0 and blob[at + 2 : at + 4] != b"\x01\x00"
        ):
            body_len = 16 if name == "LDDataInput" else 14
            if at + body_len > n:
                raise _WalkError(f"truncated {name} at {start}")
            tid = _u32(blob, tag_at + 4)
            fields.append(_tag_text(tid, tags))
            if name == "LDDataInput":
                fields.append(f"word 0x{_u16(blob, at + 14):04x}")
            at += body_len
        elif name == "LDDataInput":
            # 44 04 01 00 0a ff + DWORD + length-prefixed text + WORD
            if at + 10 > n:
                raise _WalkError(f"truncated literal LDDataInput at {start}")
            value = _u32(blob, at + 6)
            text, end = _read_short_string(blob, at + 10)
            if end + 2 > n:
                raise _WalkError(f"truncated literal LDDataInput word at {start}")
            word = _u16(blob, end)
            fields.append(f"literal {text!r} value {value} word 0x{word:04x}")
            at = end + 2
        else:
            raise _WalkError(f"unknown {name} operand at {start}: {_hex(blob[at:at + 16])}")
        _ = kind
    else:
        raise _WalkError(f"unsupported class {name} at {start}")

    fields.append(f"raw {_hex(blob[start:at])}")
    fields.append(f"length {at - start}")
    return at, fields


def dump(blob: bytes, tags: dict[int, dict]) -> str:
    lines: list[str] = []
    lines.append(f"Data length {len(blob)}")
    lines.append(f"header raw: {_hex(blob[:74])}")

    at = 0
    # The drawing object starts at the first new-class record.
    while at < len(blob) and _class_name_at(blob, at) is None:
        at += 1
    if at >= len(blob):
        raise SystemExit("No CArchive class record in Data")
    header_end = at
    lines.append(f"header bytes: {header_end}")

    named = _class_name_at(blob, at)
    if named is None or named[0] != "CObArray":
        raise SystemExit(f"Expected CObArray at {at}")
    name, schema, body = named
    class_by_index: dict[int, str] = {}
    map_count = 1
    class_index = map_count
    map_count += 1
    object_index = map_count
    map_count += 1
    class_by_index[class_index] = name
    object_by_index: dict[int, str] = {object_index: name}
    count = _u16(blob, body)
    count_size = 2
    if count == 0xFFFF:
        count = _u32(blob, body + 2)
        count_size = 6
    rows, cols = _grid_size(blob, count, header_end)
    lines.append(
        f"{at:5d} 0x{at:04x}  CObArray  new class#{class_index} object#{object_index} "
        f"schema {schema}  count {count}  grid {rows}x{cols}"
    )
    at = body + count_size

    slot = 0
    objects = 0
    nulls = 0
    pending_null = None

    def flush_nulls() -> None:
        nonlocal pending_null
        if pending_null is None:
            return
        first, last, nslot = pending_null
        lines.append(
            f"slot {first}-{last}  null x{nslot}  "
            f"row {first // cols} col {first % cols} .. row {last // cols} col {last % cols}"
        )
        pending_null = None

    while slot < count:
        if at + 2 > len(blob):
            flush_nulls()
            # Trailing empty cells may be omitted once the stream ends.
            omitted = count - slot
            if omitted:
                lines.append(
                    f"slot {slot}-{count - 1}  null x{omitted}  "
                    f"row {slot // cols} col {slot % cols} .. row {(count - 1) // cols} col {(count - 1) % cols}"
                )
                nulls += omitted
                slot = count
            break
        word = _u16(blob, at)
        if word == 0:
            nulls += 1
            if pending_null is None:
                pending_null = (slot, slot, 1)
            else:
                pending_null = (pending_null[0], slot, pending_null[2] + 1)
            at += 2
            slot += 1
            continue

        flush_nulls()
        row = slot // cols
        col = slot % cols
        rec_at = at
        how = ""
        schema = None
        if word == 0xFFFF:
            named = _class_name_at(blob, at)
            if named is None:
                lines.append(f"slot {slot} row {row} col {col}  offset {at}  bad new class {_hex(blob[at:at + 8])}")
                break
            cname, schema, body = named
            class_index = map_count
            map_count += 1
            object_index = map_count
            map_count += 1
            class_by_index[class_index] = cname
            object_by_index[object_index] = cname
            how = f"new class#{class_index} object#{object_index} schema {schema}"
            at = body
            name = cname
        elif word == 0x7FFF:
            lines.append(f"slot {slot} row {row} col {col}  offset {at}  big object tag")
            break
        elif word & 0x8000:
            class_index = word & 0x7FFF
            name = class_by_index.get(class_index)
            if name is None:
                lines.append(
                    f"slot {slot} row {row} col {col}  offset {at}  unknown class ref 0x{word:04x}"
                )
                break
            object_index = map_count
            map_count += 1
            object_by_index[object_index] = name
            how = f"ref 0x{word:04x} class#{class_index} object#{object_index}"
            at += 2
        elif word in object_by_index:
            name = object_by_index[word]
            how = f"object ref 0x{word:04x} object#{word}"
            objects += 1
            lines.append(
                f"slot {slot} row {row} col {col}  {rec_at:5d} 0x{rec_at:04x}  {name}  {how}"
            )
            lines.append("         shared object, no new body")
            at += 2
            slot += 1
            continue
        else:
            lines.append(
                f"slot {slot} row {row} col {col}  offset {at}  object ref 0x{word:04x}"
            )
            break

        try:
            at, fields = _parse_body(blob, at, name, tags, class_by_index, object_by_index)
        except (_WalkError, ValueError, IndexError) as exc:
            lines.append(
                f"slot {slot} row {row} col {col}  offset {rec_at}  {name}  parse error: {exc}"
            )
            lines.append(f"         next {_hex(blob[at:at + 24])}")
            break

        objects += 1
        lines.append(
            f"slot {slot} row {row} col {col}  {rec_at:5d} 0x{rec_at:04x}  {name}  {how}"
        )
        lines.append(f"         object#{object_index}")
        for field in fields:
            lines.append(f"         {field}")
        slot += 1

    flush_nulls()
    # A trailing null WORD can follow the last slot.
    if at + 2 == len(blob) and blob[at : at + 2] == b"\x00\x00":
        lines.append(f"trailer {at} 0x{at:04x}  00 00")
        at += 2
    lines.append("")
    lines.append(f"slots declared {count}")
    lines.append(f"slots walked {slot}")
    lines.append(f"objects {objects}")
    lines.append(f"nulls {nulls}")
    lines.append(f"bytes consumed {at}")
    lines.append(f"bytes left {len(blob) - at}")
    if at < len(blob):
        lines.append(f"unparsed tail: {_hex(blob[at:at + 64])}" + (" ..." if len(blob) - at > 64 else ""))
    lines.append("class map:")
    for index in sorted(class_by_index):
        lines.append(f"  class#{index} {class_by_index[index]}")
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: python tools/dump_pme_ld.py <SwxCF|zip> <Block>", file=sys.stderr)
        return 2
    path = Path(argv[1])
    if not path.is_file():
        print(f"File not found: {path}", file=sys.stderr)
        return 2
    swxcf = _load_swxcf(path)
    tags = _tag_map_from_swxcf(swxcf)
    blob, _found = _block_streams(swxcf, argv[2])
    sys.stdout.write(dump(blob, tags))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
