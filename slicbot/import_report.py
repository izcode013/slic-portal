"""Import report: what the importer understood about an uploaded program, and what not.

Written automatically beside logic.json every time a program is imported or its
logic is refreshed, for every vendor. It carries the same facts that were needed to
debug the first Proficy projects by hand (how far each block was read, where a read
stopped and the bytes there, repairs the reader made, gate failures, learned
instruction ids), so a new program that does not import cleanly arrives with its own
bug report instead of needing a debugging session.

Read-only: it only describes an already-imported IR and never touches a PLC.

Command line, for a folder of programs::

    python -m slicbot.import_report path/to/program.SwxCF [more files, zips or folders]
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

REPORT_NAME = "import_report.json"
TEXT_NAME = "import_report.txt"


def _gate_failures(block: dict) -> list[dict]:
    return [
        {"gate": g.get("id"), "name": g.get("name"), "detail": str(g.get("detail") or "")[:600]}
        for g in (block.get("gates") or [])
        if isinstance(g, dict) and not g.get("pass")
    ]


def _unknown_instructions(block: dict) -> dict[str, int]:
    """Function boxes drawn as 'unsupported: head N ID_x': read, but not named."""
    counts: dict[str, int] = {}
    for net in block.get("networks") or []:
        for el in net.get("elements") or []:
            name = str(el.get("instruction") or "")
            if el.get("type") == "function" and name.startswith("unsupported"):
                key = name.replace("unsupported: ", "")
                counts[key] = counts.get(key, 0) + 1
    return counts


def _block_report(block: dict) -> dict:
    parse = block.get("parse") or {}
    failures = _gate_failures(block)
    error = str(parse.get("error") or "")
    unknown = _unknown_instructions(block)
    if block.get("layout_source") in ("exact", "decoded_mc7") and not failures and not unknown:
        status = "ok"
    elif error or (parse and not parse.get("complete")):
        status = "failed"
    else:
        status = "attention"
    rep: dict[str, Any] = {
        "key": block.get("key"),
        "name": block.get("name"),
        "target": block.get("target") or "",
        "document": block.get("document") or "",
        "kind": block.get("kind"),
        "status": status,
        "layout_source": block.get("layout_source"),
        "rungs": len(block.get("networks") or []),
    }
    if parse:
        rep["read"] = {
            "cells_walked": parse.get("walked"),
            "cells_total": parse.get("count"),
            "bytes_consumed": parse.get("consumed"),
            "bytes_total": parse.get("bytes"),
            "records_decoded": parse.get("decoded"),
            "records_unsupported": parse.get("unsupported"),
        }
        if parse.get("unsupported_classes"):
            rep["unsupported_classes"] = parse["unsupported_classes"]
        if parse.get("drift"):
            # The reader repaired its archive map counter; harmless when gates pass,
            # the first place to look when they do not.
            rep["map_repairs"] = parse["drift"]
        if error:
            rep["error"] = error
        if parse.get("stop"):
            rep["stopped_at"] = parse["stop"]
        links = parse.get("links") or {}
        if links and not links.get("ok", True):
            rep["unlinked_inputs"] = {"inputs": links.get("inputs"), "linked": links.get("linked"),
                                      "missing": links.get("missing")}
    if failures:
        rep["gate_failures"] = failures
    if unknown:
        rep["unknown_instructions"] = unknown
    return rep


def build_report(ir: dict) -> dict:
    blocks = [_block_report(b) for b in (ir.get("blocks") or []) if isinstance(b, dict)]
    counts = {"ok": 0, "attention": 0, "failed": 0}
    for b in blocks:
        counts[b["status"]] += 1
    overall = "failed" if counts["failed"] else ("attention" if counts["attention"] else "ok")
    advice: list[str] = []
    if counts["failed"]:
        advice.append(
            "Some blocks could not be read to the end. They are drawn from the part that was "
            "read and marked approximate. Send this report and the project file to Claude: "
            "each failed block lists the byte offset where reading stopped and the bytes there."
        )
    if any(b.get("gate_failures") for b in blocks):
        advice.append(
            "Some blocks were read completely but disagree with the project's cross-reference. "
            "Validate the project in Machine Edition (rebuilds the cross-reference), upload it "
            "again, and if the difference remains send this report to Claude."
        )
    if any(b.get("unknown_instructions") for b in blocks):
        advice.append(
            "Some function boxes have an instruction id this importer cannot name yet (drawn as "
            "'unsupported: head N ID_x', operands kept). Their names are learned from the project's "
            "cross-reference, which is missing for some blocks: in Machine Edition run Validate All "
            "and save, then upload again. Ids are remembered for later programs of the same family."
        )
    if ir.get("learned_instruction_ids"):
        advice.append(
            "Instruction ids this version did not know were learned from the project's own "
            "cross-reference (listed under learned_instruction_ids)."
        )
    names = [b["key"] for b in blocks]
    dup = sorted({n for n in names if names.count(n) > 1})
    if dup:
        advice.append(f"Duplicate block keys: {dup}")
    return {
        "generated": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "importer_version": ir.get("importer_version"),
        "vendor": ir.get("vendor"),
        "format": ir.get("format"),
        "source": ir.get("source"),
        "status": overall,
        "summary": {"blocks": len(blocks), **counts,
                    "rungs": sum(b["rungs"] for b in blocks)},
        "learned_instruction_ids": ir.get("learned_instruction_ids") or {},
        "advice": advice,
        "blocks": blocks,
    }


def render_text(report: dict) -> str:
    s = report["summary"]
    lines = [
        f"Import report - {report.get('source') or 'program'} "
        f"({report.get('vendor')}/{report.get('format')}, importer v{report.get('importer_version')})",
        f"Status: {report['status'].upper()}  |  {s['blocks']} blocks, {s['rungs']} rungs  |  "
        f"{s['ok']} ok, {s['attention']} need attention, {s['failed']} failed",
        "",
    ]
    for b in report["blocks"]:
        mark = {"ok": "OK  ", "attention": "WARN", "failed": "FAIL"}[b["status"]]
        where = f" [{b['target']}]" if b.get("target") else ""
        lines.append(f"{mark} {b['key']}{where}: {b['rungs']} rungs, {b.get('layout_source')}")
        if b.get("error"):
            lines.append(f"       read stopped: {b['error']}")
        if b.get("stopped_at"):
            st = b["stopped_at"]
            lines.append(f"       at byte {st['offset']} (cell {st['slot']} of {st['of']}): {st['hex']}")
        for g in b.get("gate_failures") or []:
            lines.append(f"       gate {g['gate']} {g['name']}: {g['detail'][:200]}")
        if b.get("unknown_instructions"):
            lines.append(f"       unnamed instructions: {b['unknown_instructions']}")
        if b.get("unsupported_classes"):
            lines.append(f"       unsupported records: {b['unsupported_classes']}")
        if b.get("map_repairs"):
            lines.append(f"       reader repaired its map {len(b['map_repairs'])}x: {b['map_repairs'][:3]}")
    if report.get("learned_instruction_ids"):
        lines += ["", f"Learned instruction ids: {report['learned_instruction_ids']}"]
    for a in report.get("advice") or []:
        lines += ["", a]
    return "\n".join(lines) + "\n"


def write_beside(version_dir: Path, ir: dict) -> dict | None:
    """Write import_report.json / .txt in a program version folder. Never raises."""
    try:
        report = build_report(ir)
        version_dir.mkdir(parents=True, exist_ok=True)
        (version_dir / REPORT_NAME).write_text(json.dumps(report, indent=2), encoding="utf-8")
        (version_dir / TEXT_NAME).write_text(render_text(report), encoding="utf-8")
        return report
    except Exception:
        return None


def read_report(version_dir: Path) -> dict | None:
    path = version_dir / REPORT_NAME
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    except (OSError, ValueError):
        return None


def _ir_for_file(path: Path) -> list[tuple[str, dict]]:
    import zipfile

    from slicbot.importers import proficy

    out: list[tuple[str, dict]] = []
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as z:
            for name in z.namelist():
                if name.lower().endswith((".swxcf", ".swx")):
                    out.append((f"{path.name}:{name}", proficy.ir_from_swxcf(z.read(name), file_name=name)))
        return out
    if path.suffix.lower() in {".swxcf", ".swx"}:
        out.append((path.name, proficy.ir_from_swxcf(path.read_bytes(), file_name=path.name)))
    return out


def main(argv: list[str]) -> int:
    paths: list[Path] = []
    for arg in argv:
        p = Path(arg)
        paths += sorted(p.rglob("*")) if p.is_dir() else [p]
    worst = 0
    for p in paths:
        try:
            items = _ir_for_file(p)
        except Exception as exc:  # report, keep going: one bad file must not stop a batch
            print(f"FAIL {p}: {type(exc).__name__}: {exc}")
            worst = 2
            continue
        for label, ir in items:
            report = build_report(ir)
            s = report["summary"]
            print(f"{report['status'].upper():9} {label}: {s['blocks']} blocks, {s['ok']} ok, "
                  f"{s['attention']} attention, {s['failed']} failed")
            if report["status"] != "ok":
                print(render_text(report))
                worst = max(worst, 1)
    return worst


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
