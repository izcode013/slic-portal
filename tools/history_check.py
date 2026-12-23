"""Show what Raw history returns for some tags: real writes versus carried-forward values.  Read-only.

    python tools\\history_check.py                                (Top Drive, R00648 R00431 R01064, last 2 min)
    python tools\\history_check.py <plc id> "%R00648,%M00002" 5   (your tags, last 5 min)

A value marked * was really written by the logger on that row.  A value without * is the tag's previous value,
carried forward for display.  Keys come from .env and are never printed."""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from slicbot import history  # noqa: E402

TOP_DRIVE = "77fe723f-8cf1-489a-8f36-4b988b17c0ad"


def main() -> int:
    plc = sys.argv[1] if len(sys.argv) > 1 else TOP_DRIVE
    tags = [t.strip() for t in (sys.argv[2] if len(sys.argv) > 2 else "%R00648,%R00431,%R01064").split(",") if t.strip()]
    mins = max(1, min(30, int(sys.argv[3]) if len(sys.argv) > 3 else 2))
    b = int(time.time() * 1000)
    a = b - mins * 60_000
    try:
        d = history.fetch(plc, tags, a, b, "raw", hold=True)
    except (history.HistoryError, RuntimeError) as exc:
        print("Could not read:", exc)
        return 1
    names = [s["address"] for s in d["series"]]
    print(f"{d['points']} rows (the first and last rows are the window edges added for display)\n")
    print("time (rig PC)  " + "  ".join(f"{n:>14}" for n in names))
    real_counts = [0] * len(names)
    for j, t in enumerate(d["times"]):
        cells = []
        for i in range(len(names)):
            v = d["values"][i][j]
            real = bool(d["changed"][i][j])
            real_counts[i] += real
            cells.append(f"{'' if v is None else v}{'*' if real else ' '}".rjust(14))
        print(time.strftime("%H:%M:%S", time.localtime(t / 1000)) + f".{t % 1000:03d}  " + "  ".join(cells))
    print("\nreal writes per tag:", ", ".join(f"{n} {c}" for n, c in zip(names, real_counts)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
