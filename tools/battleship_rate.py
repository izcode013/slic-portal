"""How often does battleship really hold data?  Read-only; run from the project folder:

    python tools\\battleship_rate.py                 (Top Drive, last 120 s)
    python tools\\battleship_rate.py <plc id> 300    (another PLC, last 300 s)
    python tools\\battleship_rate.py <plc id> 60 "DB375.DBD1356,DB375.DBD16"   (rate of those fields)

It reads the newest rows of the PLC's measurement (SELECT only, filtered by rig_id and a short time window) and
prints how many distinct timestamps there are per second, the gaps between them, and how often a few fields
changed.  Keys come from .env and are never printed."""
from __future__ import annotations

import statistics
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from slicbot import live_values, slic_cloud  # noqa: E402

TOP_DRIVE = "77fe723f-8cf1-489a-8f36-4b988b17c0ad"


def main() -> int:
    plc = sys.argv[1] if len(sys.argv) > 1 else TOP_DRIVE
    secs = max(10, min(900, int(sys.argv[2]) if len(sys.argv) > 2 else 120))
    m = live_values.mapping(plc)
    if not m:
        print("That PLC is not linked to battleship.")
        return 1
    if not slic_cloud.configured():
        print(slic_cloud.off_reason())
        return 1
    b = int(time.time() * 1000)
    a = b - secs * 1000
    sql = (f'SELECT * FROM "{m["measurement"]}" WHERE "rig_id" = \'{m["rig_id"]}\' AND time >= {a}ms AND time <= {b}ms '
           "ORDER BY time ASC LIMIT 20000")
    body = slic_cloud.query(sql, timeout=40.0, db=slic_cloud.rig_database(m["rig_id"]))
    times: list[int] = []
    cols: list[str] = []
    rows: list[list] = []
    for res in body.get("results") or []:
        if res.get("error"):
            print("battleship error:", res["error"])
            return 1
        for s in res.get("series") or []:
            cols = s.get("columns") or []
            rows = s.get("values") or []
    times = [int(r[0]) for r in rows]
    print(f"{m['measurement']}: {len(rows)} rows in the last {secs} s")
    if len(times) < 2:
        print("Not enough rows to measure (is the rig logging right now?).")
        return 0
    gaps = [y - x for x, y in zip(times, times[1:])]
    per_sec = Counter(t // 1000 for t in times)
    print(f"rows per second: mean {len(times) / secs:.2f}, most in one second {max(per_sec.values())}, "
          f"seconds with no row {secs - len(per_sec)}")
    print(f"gap between rows (ms): min {min(gaps)}, median {statistics.median(gaps):.0f}, max {max(gaps)}")
    print("first 12 timestamps (ms into the window):", [t - a for t in times[:12]])
    wanted = [w.strip() for w in sys.argv[3].split(",")] if len(sys.argv) > 3 else ["%R00648", "%R00431", "%R01064", "%M00002"]
    for want in wanted:
        if want not in cols:
            print(f"{want}: not a logged field of this measurement")
            continue
        i = cols.index(want)
        ts = [int(r[0]) for r in rows if r[i] is not None]
        line = f"{want}: written in {len(ts)} of {len(rows)} rows, {len(ts) / secs:.2f} per second on average"
        if len(ts) > 1:
            ps = Counter(t // 1000 for t in ts)
            g = [y - x for x, y in zip(ts, ts[1:])]
            line += f"; most in one second {max(ps.values())}; gap ms min {min(g)}, median {statistics.median(g):.0f}, max {max(g)}"
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
