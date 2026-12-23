"""Latest live values for a PLC from SLIC cloud (battleship InfluxDB), read-only.

Two fixed query shapes only: the newest row of the PLC's measurement for its rig (freshness), and LAST(*) over
31 days (the last value of every field).  The logger writes a field only when it changes, so the newest row alone
holds just a few fields; the last value of each field is the live value (SLIC third-party guide, section 3.4).
Nothing the user types ever reaches the query; the measurement name and rig id come from a small map file
(``slicbot_live_map.json``) and are checked against a strict pattern first.  Values are keyed by normalised
address (``M103.2``, ``DB375.DBD16``) so the ladder can match them to its contacts.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

from slicbot import config, slic_cloud
from slicbot.xref import norm_address

MAP_FILE = Path(__file__).resolve().parent.parent / "slicbot_live_map.json"
WINDOW = "31d"           # newest-row query: how far back to look for the freshest row (freshness only)
LAST_WINDOW = "31d"      # LAST(*) query: a field that has not changed for longer than this is not listed
LAST_CACHE_S = 15.0      # the heavier LAST(*) query is shared by every viewer for this long
STALE_AFTER_S = 60       # older than this is shown as stale in the viewer
CACHE_S = 2.0            # several viewers share one query
_NAME_OK = re.compile(r"^[A-Za-z0-9_ .\-]{1,64}$")
_RIG_OK = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")
_TAGS = {"rig_id", "user"}

_lock = threading.Lock()
_cache: dict[str, tuple[float, dict]] = {}
_last_cache: dict[str, tuple[float, dict]] = {}


def mapping(plc_id: str) -> dict | None:
    """{"measurement", "rig_id"} for this PLC, or None when it is not linked to battleship data."""
    try:
        data = json.loads(MAP_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    row = (data.get("plcs") or {}).get(plc_id)
    if not isinstance(row, dict):
        return None
    m, r = str(row.get("measurement") or ""), str(row.get("rig_id") or "")
    if not (_NAME_OK.match(m) and _RIG_OK.match(r)):
        return None
    return {"measurement": m, "rig_id": r}


def _db(m: dict) -> str:
    """The rig's own database (one per rig)."""
    return slic_cloud.rig_database(m["rig_id"])


def _statement(m: dict) -> str:
    return (f'SELECT * FROM "{m["measurement"]}" WHERE "rig_id" = \'{m["rig_id"]}\' '
            f"AND time > now() - {WINDOW} ORDER BY time DESC LIMIT 1")


def _last_statement(m: dict) -> str:
    return (f'SELECT LAST(*) FROM "{m["measurement"]}" WHERE "rig_id" = \'{m["rig_id"]}\' '
            f"AND time > now() - {LAST_WINDOW}")


def parse_last(body: dict[str, Any]) -> dict:
    """InfluxDB JSON of SELECT LAST(*) -> {values, raw}; columns come back as last_<field>, which is stripped."""
    values: dict[str, float | None] = {}
    raw: dict[str, str] = {}
    for res in body.get("results") or []:
        if res.get("error"):
            raise RuntimeError(str(res["error"]))
        for s in res.get("series") or []:
            cols, rows = s.get("columns") or [], s.get("values") or []
            if not rows:
                continue
            for col, val in zip(cols, rows[0]):
                if col == "time" or col in _TAGS:
                    continue
                name = col[5:] if col.startswith("last_") else col
                if val is None:  # no point for this rig in the window
                    continue
                key = norm_address(name)
                values[key] = float(val)
                raw[key] = name
    return {"values": values, "raw": raw}


def last_all(plc_id: str, m: dict) -> dict:
    """The last value of every field this rig has logged in the last 31 days: {values, raw}.  Cached briefly.
    Raises RuntimeError (with secrets removed) when battleship cannot be read."""
    with _lock:
        hit = _last_cache.get(plc_id)
        if hit and time.monotonic() - hit[0] < LAST_CACHE_S:
            return hit[1]
    try:
        got = parse_last(slic_cloud.query(_last_statement(m), timeout=25.0, db=_db(m)))
    except RuntimeError as exc:
        raise RuntimeError(_clean(str(exc))[:300]) from None
    with _lock:
        _last_cache[plc_id] = (time.monotonic(), got)
    return got


def _clean(text: str) -> str:
    for secret in (config.SLIC_PUBLIC_KEY, config.SLIC_SECRET_KEY):
        if secret:
            text = text.replace(secret, "***")
    return text


def parse(body: dict[str, Any], now_ms: float | None = None) -> dict:
    """InfluxDB 1.x JSON for the one-row query -> {time_ms, age_s, values}."""
    series = None
    for res in body.get("results") or []:
        if res.get("error"):
            raise RuntimeError(str(res["error"]))
        for s in res.get("series") or []:
            series = s
    if not series or not series.get("values"):
        return {"time_ms": None, "age_s": None, "values": {}, "raw": {}}
    cols, row = series["columns"], series["values"][0]
    values: dict[str, float | None] = {}
    raw: dict[str, str] = {}  # normalised address -> the column name exactly as battleship stores it
    t_ms = None
    for col, val in zip(cols, row):
        if col == "time":
            t_ms = float(val)
        elif col not in _TAGS:
            values[norm_address(col)] = None if val is None else float(val)
            raw[norm_address(col)] = col
    now = time.time() * 1000 if now_ms is None else now_ms
    return {"time_ms": t_ms, "age_s": None if t_ms is None else max(0.0, (now - t_ms) / 1000.0), "values": values, "raw": raw}


def fetch(plc_id: str) -> dict:
    """Latest values for the PLC.  Never raises: problems come back as ok=False with a plain message."""
    m = mapping(plc_id)
    if m is None:
        return {"configured": False, "ok": False, "values": {}, "error": "This PLC is not linked to live data."}
    if not slic_cloud.configured():
        return {"configured": False, "ok": False, "values": {}, "error": slic_cloud.off_reason(),
                "disconnected": slic_cloud.disconnected_state()}
    with _lock:
        hit = _cache.get(plc_id)
        if hit and time.monotonic() - hit[0] < CACHE_S:
            return hit[1]
    out: dict = {"configured": True, "measurement": m["measurement"], "rig_id": m["rig_id"], "ok": False,
                 "values": {}, "stale_after_s": STALE_AFTER_S}
    try:
        got = parse(slic_cloud.query(_statement(m), timeout=10.0, db=_db(m)))  # newest row: when data last arrived
        try:  # last value of every field: change-only writes mean the newest row holds just a few of them
            last = last_all(plc_id, m)
        except RuntimeError as exc:
            last = {"values": {}, "raw": {}}
            out["partial"] = "Only the newest sample could be read: " + str(exc)[:200]
        vals = dict(got["values"])
        raws = dict(got["raw"])
        for addr, v in last["values"].items():
            if vals.get(addr) is None:
                vals[addr] = v
            raws.setdefault(addr, last["raw"][addr])
        got = {**got, "values": vals, "raw": raws}
        out.update(got, ok=True)
        out["no_data"] = got["time_ms"] is None
        out["stale"] = out["no_data"] or got["age_s"] > STALE_AFTER_S
        out["logged"] = sorted(got["values"])
    except Exception as exc:  # noqa: BLE001 - reported to the viewer as text
        out["error"] = _clean(str(exc))[:300]
    with _lock:
        _cache[plc_id] = (time.monotonic(), out)
    return out


def describe(values: dict, ir: dict | None) -> list[dict]:
    """One row per logged address for the "Live values" list: address, value, symbol and where the program uses it."""
    from slicbot import xref

    rows = []
    for addr, val in sorted(values.items()):
        row = {"address": addr, "value": val, "symbol": "", "comment": "", "datatype": "", "blocks": [], "uses": 0}
        if ir:
            try:
                res = xref.search(ir, addr)
            except Exception:  # noqa: BLE001 - a label problem must never hide the value
                res = {}
            want = xref.norm_address(addr)
            hit = next((r for r in res.get("results") or [] if xref.norm_address(r.get("address") or "") == want), None)
            if hit:
                row.update(symbol=hit.get("name") or "", comment=hit.get("comment") or "", datatype=hit.get("datatype") or "",
                           uses=hit.get("use_count") or 0)
            row["blocks"] = [{"block": m["block"], "block_name": m.get("block_name", ""), "networks": m["networks"]}
                             for m in (res.get("matching_blocks") or [])][:12]
        rows.append(row)
    return rows


def apply_battleship(rows: list[dict]) -> list[dict]:
    """A PLC linked to battleship (slicbot_live_map.json) is online when fresh data arrived, not when a ping answers.

    Applies to every present and future PLC listed in the map. Rows that are not linked keep their ping result."""
    from concurrent.futures import ThreadPoolExecutor

    linked = [r for r in rows if r.get("id") and mapping(str(r["id"]))]
    if not linked or not slic_cloud.configured():
        return rows

    def check(r: dict) -> dict:
        try:
            d = fetch(str(r["id"]))
        except Exception as exc:  # noqa: BLE001
            d = {"ok": False, "error": str(exc)}
        fresh = bool(d.get("ok")) and not d.get("no_data") and not d.get("stale")
        return {**r, "online": fresh, "source": "battleship", "battleship": True,
                "data_age_s": None if d.get("age_s") is None else round(d["age_s"], 1), "latency_ms": None}

    with ThreadPoolExecutor(max_workers=min(8, len(linked))) as pool:
        done = {str(r["id"]): x for r, x in zip(linked, pool.map(check, linked))}
    return [done.get(str(r.get("id")), r) for r in rows]


def merge_tags(tags: list[dict], live: dict, ir: dict | None = None) -> dict:
    """Mark which program tags have a live value coming in from battleship.  Read-only; changes `tags` in place.

    Returns the summary {configured, ok, status, age_s, logged, live, total}:
      status  "live" (fresh data) | "stale" | "no_data" | "off" (not linked / not configured) | "error"
      logged  addresses present in the newest sample
      live    tags (plus logged addresses missing from the tag list) that have a value right now
    A logged address that is not in the program's tag list is appended as an extra row (extra=True) so nothing that
    arrives is hidden.  When data is stale or missing nothing is marked live: a stale number must not look current."""
    from slicbot import xref

    total = len(tags)
    for t in tags:
        t["live"] = False
        t["logged"] = False
        t["value"] = None
    summary = {"configured": bool(live.get("configured")), "ok": bool(live.get("ok")), "status": "off",
               "age_s": live.get("age_s"), "logged": 0, "live": 0, "total": total}
    if live.get("disconnected"):  # paused for troubleshooting: the list shows the program's own tags only
        summary["disconnected"] = live["disconnected"]
        summary["error"] = live.get("error") or ""
    if not live.get("configured"):
        return summary
    if not live.get("ok"):
        summary["status"] = "error"
        summary["error"] = live.get("error") or ""
        return summary
    values = live.get("values") or {}
    summary["logged"] = len(values)
    for t in tags:  # logged = battleship keeps a history for this address (even when the newest sample is old)
        t["logged"] = xref.norm_address(t.get("address") or "") in values
    if live.get("no_data") or not values:
        summary["status"] = "no_data"
        return summary
    if live.get("stale"):
        summary["status"] = "stale"
        return summary
    summary["status"] = "live"
    by_addr: dict[str, list[dict]] = {}
    for t in tags:
        key = xref.norm_address(t.get("address") or "")
        if key:
            by_addr.setdefault(key, []).append(t)
    matched_tags = 0
    missing = {}
    for addr, val in values.items():
        if val is None:
            continue
        hits = by_addr.get(xref.norm_address(addr))
        if hits:
            for t in hits:
                t["live"], t["value"] = True, val
            matched_tags += len(hits)
        else:
            missing[addr] = val
    extras = []
    if missing:
        for row in describe(missing, ir):
            extras.append({"name": row["symbol"] or row["address"], "address": row["address"],
                           "datatype": row["datatype"], "table": "", "comment": row["comment"],
                           "plc": tags[0].get("plc", "") if tags else "", "live": True, "logged": True, "value": row["value"],
                           "extra": True})
    tags.extend(extras)
    summary["live"] = matched_tags + len(extras)
    summary["extra"] = len(extras)
    return summary


def discover(rig_ids: list[str] | None = None, max_measurements: int = 40) -> dict:
    """What battleship holds for the rig(s) in the map file: every measurement, when it last received data and
    how many fields it has.  Read-only (SHOW MEASUREMENTS plus one newest-row query per measurement and rig).
    Used to link more PLCs: each controller is its own measurement (SIMATIC_1, GE_1, Console PLC GE, ...)."""
    if not slic_cloud.configured():
        return {"ok": False, "error": slic_cloud.off_reason(), "measurements": []}
    try:
        data = json.loads(MAP_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    linked = {}
    for pid, row in (data.get("plcs") or {}).items():
        if isinstance(row, dict):
            linked.setdefault((str(row.get("measurement")), str(row.get("rig_id"))), []).append(str(row.get("name") or pid))
    rigs = [r for r in (rig_ids or sorted({k[1] for k in linked})) if _RIG_OK.match(str(r))]
    out = []
    for rig in rigs:
        db = slic_cloud.rig_database(rig)
        try:
            body = slic_cloud.query("SHOW MEASUREMENTS", timeout=15.0, db=db)
        except RuntimeError as exc:
            return {"ok": False, "error": _clean(str(exc))[:300], "measurements": out}
        names: list[str] = []
        for res in body.get("results") or []:
            for s in res.get("series") or []:
                names += [str(v[0]) for v in s.get("values") or [] if v]
        for name in names[:max_measurements]:
            if not _NAME_OK.match(name):
                out.append({"measurement": name, "status": "skipped", "note": "unusual name"})
                continue
            item = {"database": db, "measurement": name, "rig_id": rig, "linked_to": linked.get((name, rig), [])}
            try:
                got = parse(slic_cloud.query(_statement({"measurement": name, "rig_id": rig}), timeout=15.0, db=db))
                last = parse_last(slic_cloud.query(_last_statement({"measurement": name, "rig_id": rig}), timeout=25.0, db=db))
            except RuntimeError as exc:
                item.update(status="error", error=_clean(str(exc))[:200])
            else:
                age = got["age_s"]
                item.update(fields=len(last["values"]),
                            age_s=None if age is None else round(age, 1),
                            status="empty" if age is None else ("live" if age <= STALE_AFTER_S else "stale"))
            out.append(item)
    return {"ok": True, "measurements": out}
