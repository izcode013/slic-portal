"""Logged history of selected tags from SLIC cloud (battleship InfluxDB), read-only.

The user picks tags and a time range; nothing they type is ever pasted into a query.  Tags are matched against the
columns that battleship really logs for this PLC (taken from its newest sample), the measurement and rig id come from
``slicbot_live_map.json``, and the time range is two integers that are range-checked here.  One fixed query shape:

    SELECT <mean|max|last>("col") AS "v0", ... FROM "<measurement>" WHERE "rig_id"='<rig>'
      AND time >= <from>ms AND time <= <to>ms [GROUP BY time(<n>s) fill(none)] [LIMIT n]

Limits protect the shared SLIC server: at most MAX_TAGS tags, MAX_DAYS days, MAX_ROWS rows, two queries at once, and
identical requests are answered from a short cache.  Values are only ever read.
"""
from __future__ import annotations

import csv
import io
import re
import threading
import time
from datetime import datetime, timezone

from slicbot import live_values, slic_cloud
from slicbot.xref import norm_address

MAX_TAGS = 12
MAX_DAYS = 31
MAX_ROWS = 20000          # rows per request (after bucketing)
TARGET_BUCKETS = 1500     # auto step aims for about this many points per tag
CACHE_S = 20.0
_COL_OK = re.compile(r"^[A-Za-z0-9_.\[\]%]{1,64}$")  # % for GE registers such as %R00341
_BIT = re.compile(r"^(?:[IQM]\d+\.[0-7]|DB\d+\.DBX\d+\.[0-7])$")
_STEPS = (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 14400, 21600, 43200, 86400)

_gate = threading.BoundedSemaphore(2)
_lock = threading.Lock()
_cache: dict[tuple, tuple[float, dict]] = {}


class HistoryError(ValueError):
    """A problem the person can fix (bad range, no tags, tag not logged).  The message is safe to show."""


def _func(address: str) -> str:
    """Bits keep their peaks (max); numbers are averaged."""
    return "max" if _BIT.match(address) else "mean"


def pick_step(span_s: float, step: str | int | None) -> int:
    """Seconds per bucket; 0 = raw rows as logged.  'auto' picks a round step giving about TARGET_BUCKETS points."""
    if step in (None, "", "auto"):
        want = span_s / TARGET_BUCKETS
        return next((s for s in _STEPS if s >= want), _STEPS[-1])
    if step == "raw" or step == 0:
        return 0
    try:
        n = int(step)
    except (TypeError, ValueError):
        raise HistoryError("Unknown step.") from None
    if n not in _STEPS:
        raise HistoryError("Choose Auto, Raw, or one of the listed intervals.")
    return n


def check_range(from_ms, to_ms, now_ms: float | None = None) -> tuple[int, int]:
    try:
        a, b = int(from_ms), int(to_ms)
    except (TypeError, ValueError):
        raise HistoryError("Choose a start and end time.") from None
    now = int((time.time() * 1000) if now_ms is None else now_ms)
    if a < 946_684_800_000 or b < 946_684_800_000:
        raise HistoryError("Choose a start and end time.")
    if b > now + 60_000:
        b = now
    if a >= b:
        raise HistoryError("The start time must be before the end time.")
    if b - a > MAX_DAYS * 86_400_000:
        raise HistoryError(f"Choose a range of {MAX_DAYS} days or less.")
    return a, b


def build_statement(m: dict, cols: list[str], from_ms: int, to_ms: int, step_s: int, envelope: bool = False) -> str:
    """cols are raw column names already checked against the logged columns.  Integers only for time."""
    for c in cols:
        if not _COL_OK.match(c):
            raise HistoryError("Unsupported tag name.")
    where = (f'WHERE "rig_id" = \'{m["rig_id"]}\' AND time >= {int(from_ms)}ms AND time <= {int(to_ms)}ms')
    if step_s:
        sel = ", ".join(f'{_func(norm_address(c))}("{c}") AS "v{i}"' for i, c in enumerate(cols))
        if envelope:  # lowest and highest value inside each bucket, so a short spike is not averaged away
            ana = [(i, c) for i, c in enumerate(cols) if _func(norm_address(c)) == "mean"]
            sel += "".join(f', min("{c}") AS "n{i}", max("{c}") AS "x{i}"' for i, c in ana)
        return (f'SELECT {sel} FROM "{m["measurement"]}" {where} GROUP BY time({int(step_s)}s) fill(none) '
                f"LIMIT {MAX_ROWS + 1}")
    sel = ", ".join(f'"{c}" AS "v{i}"' for i, c in enumerate(cols))
    return f'SELECT {sel} FROM "{m["measurement"]}" {where} ORDER BY time ASC LIMIT {MAX_ROWS + 1}'


def parse(body: dict, n: int, exact: bool = False) -> dict:
    """InfluxDB JSON -> {times:[ms], values:[[v0..] per tag]}; empty when no rows."""
    times: list[int] = []
    cols: list[list] = [[] for _ in range(n)]
    for res in body.get("results") or []:
        if res.get("error"):
            raise RuntimeError(str(res["error"]))
        for s in res.get("series") or []:
            for row in s.get("values") or []:
                times.append(int(row[0]))
                for i in range(n):
                    v = row[i + 1] if i + 1 < len(row) else None
                    cols[i].append(None if v is None else float(v))
    return {"times": times, "values": cols}


SEED_DAYS = 31


def seed_statement(m: dict, cols: list[str], from_ms: int) -> str:
    """Last logged value of each column before the window (the logger writes only on change)."""
    for c in cols:
        if not _COL_OK.match(c):
            raise HistoryError("Unsupported tag name.")
    sel = ", ".join(f'LAST("{c}") AS "v{i}"' for i, c in enumerate(cols))
    return (f'SELECT {sel} FROM "{m["measurement"]}" WHERE "rig_id" = \'{m["rig_id"]}\' '
            f"AND time < {int(from_ms)}ms AND time >= {int(from_ms) - SEED_DAYS * 86_400_000}ms")


def hold_forward(times: list[int], values: list[list], seeds: list, a_ms: int, b_ms: int) -> dict:
    """Carry each tag's last known value forward, so a tag that did not change still draws as a flat line.

    Adds a point at the window start (from the value logged before it) and at the window end.  `changed`
    marks the points the logger really wrote; the rest are held values."""
    n = len(values)
    ts = list(times)
    cols = [list(c) for c in values]
    real = [[v is not None for v in c] for c in cols]
    if not ts or ts[0] > a_ms:
        if any(x is not None for x in seeds) or not ts:
            ts.insert(0, a_ms)
            for i in range(n):
                cols[i].insert(0, seeds[i])
                real[i].insert(0, False)
    if ts and ts[-1] < b_ms:
        ts.append(b_ms)
        for i in range(n):
            cols[i].append(None)
            real[i].append(False)
    for i in range(n):
        last = None
        for j in range(len(ts)):
            if cols[i][j] is None:
                cols[i][j] = last
            else:
                last = cols[i][j]
    return {"times": ts, "values": cols, "changed": real}


_cols_cache: dict[str, tuple[float, dict]] = {}


def logged_columns(plc_id: str, m: dict) -> dict:
    """{normalised address: exact column name} for every field logged in the last 31 days (one LAST(*) query).

    Works for a rig that is offline right now, because the history is what is wanted.  Cached for five minutes."""
    with _lock:
        hit = _cols_cache.get(plc_id)
        if hit and time.monotonic() - hit[0] < 300:
            return hit[1]
    try:  # LAST(*): every field the rig logged in the last 31 days, not just those in the newest row
        raw = live_values.last_all(plc_id, m)["raw"]
    except RuntimeError as exc:
        raise RuntimeError(live_values._clean(str(exc))[:300]) from None
    raw = {k: v for k, v in raw.items() if _COL_OK.match(v)}
    with _lock:
        _cols_cache[plc_id] = (time.monotonic(), raw)
    return raw


def fetch(plc_id: str, tags: list[str], from_ms, to_ms, step="auto", ir: dict | None = None, hold: bool = True) -> dict:
    """History for the chosen tag addresses.  Raises HistoryError for fixable problems, RuntimeError for server ones."""
    m = live_values.mapping(plc_id)
    if m is None:
        raise HistoryError("This PLC is not linked to live data, so it has no logged history.")
    if not slic_cloud.configured():
        raise HistoryError(slic_cloud.off_reason())
    wanted = []
    for t in tags or []:
        n = norm_address(str(t))
        if n and n not in wanted:
            wanted.append(n)
    if not wanted:
        raise HistoryError("Select at least one tag.")
    if len(wanted) > MAX_TAGS:
        raise HistoryError(f"Select {MAX_TAGS} tags or fewer.")
    a, b = check_range(from_ms, to_ms)
    step_s = pick_step((b - a) / 1000.0, step)

    raw = logged_columns(plc_id, m)  # the columns battleship really logs (and their exact spelling)
    missing = [w for w in wanted if w not in raw]
    if missing:
        raise HistoryError("Not logged by battleship, so there is no history: " + ", ".join(missing[:6]))
    cols = [raw[w] for w in wanted]

    key = (plc_id, tuple(cols), a // 1000, b // 1000, step_s, bool(hold))
    with _lock:
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_S:
            return hit[1]
    ana = [i for i, w in enumerate(wanted) if step_s and _func(w) == "mean"]
    sql = build_statement(m, cols, a, b, step_s, envelope=True)
    if not _gate.acquire(timeout=10):
        raise RuntimeError("Another history request is running. Try again in a moment.")
    try:
        try:
            got = parse(slic_cloud.query(sql, timeout=30.0, db=slic_cloud.rig_database(m["rig_id"])), len(cols) + 2 * len(ana), exact=not step_s)
        except RuntimeError as exc:
            raise RuntimeError(live_values._clean(str(exc))[:300]) from None
    finally:
        _gate.release()
    truncated = len(got["times"]) > MAX_ROWS
    if truncated:
        got = {"times": got["times"][:MAX_ROWS], "values": [c[:MAX_ROWS] for c in got["values"]]}
    nc = len(cols)
    lo_cols = [list(c) for c in got["values"][:nc]]  # per bucket lowest / highest (bits and raw rows: the value itself)
    hi_cols = [list(c) for c in got["values"][:nc]]
    for k, i in enumerate(ana):
        lo_cols[i] = got["values"][nc + 2 * k]
        hi_cols[i] = got["values"][nc + 2 * k + 1]
    got = {"times": got["times"], "values": got["values"][:nc]}
    changed = None
    if hold:
        seeds = [None] * len(cols)
        try:
            sb = slic_cloud.query(seed_statement(m, cols, a), timeout=20.0, db=slic_cloud.rig_database(m["rig_id"]))
            seeds = parse(sb, len(cols), exact=not step_s)["values"]
            seeds = [c[0] if c else None for c in seeds]
        except (RuntimeError, HistoryError):
            pass  # no earlier value: the line simply starts at the first logged change
        held = hold_forward(got["times"], got["values"] + lo_cols + hi_cols, seeds * 3, a, b)
        got = {"times": held["times"], "values": held["values"][:nc]}
        lo_cols, hi_cols = held["values"][nc:2 * nc], held["values"][2 * nc:]
        changed = held["changed"][:nc]
    names = {}
    if ir:
        for row in live_values.describe({w: None for w in wanted}, ir):
            names[row["address"]] = row["symbol"]
    out = {"ok": True, "from_ms": a, "to_ms": b, "step_s": step_s, "truncated": truncated, "points": len(got["times"]),
           "series": [{"address": w, "name": names.get(w, ""), "agg": _func(w) if step_s else "raw"} for w in wanted],
           "times": got["times"], "values": got["values"], "held": bool(hold), "changed": changed,
           "mins": lo_cols if step_s else None, "maxs": hi_cols if step_s else None}
    with _lock:
        _cache[key] = (time.monotonic(), out)
        if len(_cache) > 64:
            _cache.pop(next(iter(_cache)))
    return out


def to_csv(data: dict, tz: str = "UTC") -> bytes:
    """CSV text: one row per time, one column per tag (header = address, plus the symbol name row-less in the header)."""
    from zoneinfo import ZoneInfo

    try:
        zone = ZoneInfo(tz or "UTC")
    except Exception:  # noqa: BLE001 - unknown zone name: fall back to UTC
        zone = timezone.utc
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    heads = [f'{s["address"]} ({s["name"]})' if s.get("name") else s["address"] for s in data["series"]]
    w.writerow(["time", "time_utc"] + heads)
    for i, t in enumerate(data["times"]):
        d = datetime.fromtimestamp(t / 1000.0, tz=timezone.utc)
        w.writerow([d.astimezone(zone).isoformat(timespec="seconds"), d.isoformat(timespec="seconds")]
                   + ["" if col[i] is None else col[i] for col in data["values"]])
    return buf.getvalue().encode("utf-8")
