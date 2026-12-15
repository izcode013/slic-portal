"""Print a rung's connection netlist as text.

Usage:
    python tools/print_rung.py <plc_id|zip|swxcf> <block> <rung>
    python tools/print_rung.py a66de168-9a84-439e-96cc-d605583116c4 MakeUp 4
    python tools/print_rung.py plc_programs/samples/Akita28_Hydraulics_v108.zip MakeUp 6
"""
from __future__ import annotations

import argparse
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from slicbot import logic_ir, programs
from slicbot.ladder_graph import build_rung_graph, format_netlist
from slicbot.importers import proficy as proficy_imp


def _load_ir(source: str) -> dict:
    path = Path(source)
    if path.is_file() and path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as archive:
            name = next(n for n in archive.namelist() if n.lower().endswith((".swxcf", ".swx")))
            return proficy_imp.ir_from_swxcf(archive.read(name), file_name=Path(name).name)
    if path.is_file() and path.suffix.lower() in {".swxcf", ".swx"}:
        return proficy_imp.ir_from_swxcf(path.read_bytes(), file_name=path.name)
    # PLC id → active stored logic.
    ir = programs.logic_document(source)
    if ir:
        return ir
    raise SystemExit(f"No program IR for {source!r}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Print a rung connection netlist.")
    parser.add_argument("source", help="PLC id, .SwxCF, or project zip")
    parser.add_argument("block", help="Block key, e.g. MakeUp")
    parser.add_argument("rung", type=int, help="Vendor rung number")
    args = parser.parse_args()
    ir = _load_ir(args.source)
    block = next(
        (b for b in (ir.get("blocks") or []) if isinstance(b, dict) and b.get("key") == args.block),
        None,
    )
    if block is None:
        keys = [b.get("key") for b in (ir.get("blocks") or []) if isinstance(b, dict)]
        raise SystemExit(f"Block {args.block!r} not found. Have: {keys}")
    network = next(
        (
            n for n in (block.get("networks") or [])
            if isinstance(n, dict) and int(n.get("number") or n.get("index") or 0) == args.rung
        ),
        None,
    )
    if network is None:
        raise SystemExit(f"Rung {args.rung} not in {args.block}")
    graph = build_rung_graph(network)
    print(f"{args.block} rung {args.rung}")
    print(format_netlist(graph))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
