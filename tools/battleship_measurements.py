"""List what SLIC cloud (battleship) holds for this rig: one line per controller (measurement).

Read-only.  Run from the project folder:   python tools\\battleship_measurements.py
Keys come from .env and are never printed."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from slicbot import live_values  # noqa: E402


def main() -> int:
    out = live_values.discover()
    if not out.get("ok"):
        print("Could not read battleship:", out.get("error"))
        return 1
    print(f"{'Measurement':<28}{'Status':<9}{'Last data':<14}{'Fields':<8}Linked to")
    for r in out["measurements"]:
        age = r.get("age_s")
        last = "-" if age is None else (f"{age:.0f} s ago" if age < 120 else f"{age / 3600:.1f} h ago" if age < 172800 else f"{age / 86400:.1f} d ago")
        print(f"{r['measurement']:<28}{r.get('status', ''):<9}{last:<14}{str(r.get('fields', '')):<8}{', '.join(r.get('linked_to') or []) or '-'}"
              + (f"   ({r['error']})" if r.get("error") else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
