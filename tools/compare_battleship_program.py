"""Why don't the tags battleship sends match the tags in the uploaded program?  Read-only.

Run from the project folder:
    python tools\compare_battleship_program.py            (Top Drive)
    python tools\compare_battleship_program.py <plc id>   (another linked PLC)
Prints a summary by address area and writes docs\battleship_vs_program_<name>.csv.  Keys are never printed."""
from __future__ import annotations

import csv
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from slicbot import compare_tags, live_values, programs  # noqa: E402

TOP_DRIVE = "77fe723f-8cf1-489a-8f36-4b988b17c0ad"


def main() -> int:
    plc = sys.argv[1] if len(sys.argv) > 1 else TOP_DRIVE
    m = live_values.mapping(plc)
    if m is None:
        print("This PLC is not linked to battleship (slicbot_live_map.json).")
        return 1
    ir = programs.logic_document(plc)
    if not ir:
        print("This PLC has no active program.")
        return 1
    try:
        last = live_values.last_all(plc, m)
    except RuntimeError as exc:
        print("Could not read battleship:", exc)
        return 1
    res = compare_tags.compare(last["values"], [t for t in ir.get("tags") or [] if isinstance(t, dict)])
    t = res["totals"]
    print(f"Program tags: {t['program_tags']}   Logged by battleship: {t['logged']}")
    print(f"  matched a program tag:         {t['matched']}")
    print(f"  inside a bigger program tag:   {t['inside_tag']}")
    print(f"  not in the program at all:     {t['not_in_program']}")
    print(f"  program tags not logged:       {t['offline']}\n")
    print(f"{'Area':<8}{'Program':>9}{'Logged':>8}{'Matched':>9}{'Inside':>8}{'Not in prog':>13}{'Offline':>9}")
    for area, a in sorted(res["areas"].items()):
        print(f"{area:<8}{a['program_tags']:>9}{a['logged']:>8}{a['matched']:>9}{a['inside_tag']:>8}{a['not_in_program']:>13}{a['offline']:>9}")
    out = Path(__file__).resolve().parent.parent / "docs" / f"battleship_vs_program_{re.sub(r'[^A-Za-z0-9]+', '_', plc[:8])}.csv"
    with out.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["address", "last value", "group", "program tag", "note"])
        for r in res["rows"]:
            w.writerow([r["address"], r["value"], r["group"], r["program_tag"], r["note"]])
        w.writerow([])
        w.writerow(["PROGRAM TAGS NOT LOGGED (offline)", "", "", "", ""])
        for tag in res["offline"]:
            w.writerow([tag.get("address"), "", "offline", tag.get("name"), tag.get("datatype") or ""])
    print(f"\nFull list written to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
