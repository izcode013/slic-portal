"""Rebuild stored program logic for every PLC, or one PLC.

Usage:
    python tools/rebuild_programs.py
    python tools/rebuild_programs.py --plc <id>
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from slicbot import programs
from slicportal import fleet


def main() -> int:
    parser = argparse.ArgumentParser(description="Refresh stored program logic.")
    parser.add_argument("--plc", help="PLC id. Omit to refresh every PLC that has a stored program.")
    args = parser.parse_args()
    rows = fleet.load()
    if args.plc:
        rows = [row for row in rows if row.get("id") == args.plc]
        if not rows:
            print(f"PLC {args.plc} was not found.")
            return 1
    failed = 0
    for row in rows:
        plc_id = str(row.get("id") or "")
        if not programs.summary(plc_id).get("has_program"):
            print(f"{row.get('name') or plc_id}: no stored program")
            continue
        try:
            result = programs.refresh_logic(plc_id, row=row)
        except programs.ProgramError as exc:
            failed += 1
            print(f"{row.get('name') or plc_id}: {exc}")
            continue
        print(f"{row.get('name') or plc_id}: {result['message']}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
