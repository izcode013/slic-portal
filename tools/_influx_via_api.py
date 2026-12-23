"""Discover Influx via portal SLIC API (/cloud/influx/*). Keys stay on API host."""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def series_values(body: dict) -> list:
    out = []
    for result in body.get("results") or []:
        if result.get("error"):
            return [("ERROR", result["error"])]
        for series in result.get("series") or []:
            cols = series.get("columns") or []
            name = series.get("name")
            for row in series.get("values") or []:
                out.append({"name": name, "columns": cols, "row": row})
    return out


def main() -> None:
    env = load_env(ROOT / "portal_web" / ".env")
    base = (env.get("SLIC_API_URL") or "").rstrip("/")
    token = env.get("SLIC_API_TOKEN") or ""
    if not base or not token:
        print("portal_web/.env missing SLIC_API_URL or SLIC_API_TOKEN")
        print("keys present:", sorted(k for k in env if k.startswith("SLIC_")))
        sys.exit(1)
    print("API base:", base)
    print("token set:", bool(token), "len:", len(token))

    def api(path: str, params: dict | None = None):
        q = urllib.parse.urlencode(params or {})
        url = f"{base}{path}" + (f"?{q}" if q else "")
        req = urllib.request.Request(
            url,
            headers={"X-Slic-Token": token, "Accept": "application/json"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:800]
            raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc

    def iq(sql: str):
        return api("/cloud/influx/query", {"q": sql})

    print("\n=== status ===")
    try:
        print(json.dumps(api("/cloud/influx/status"), indent=2)[:2000])
    except Exception as exc:
        print("status failed:", exc)

    print("\n=== 1. SHOW MEASUREMENTS ===")
    body = iq("SHOW MEASUREMENTS")
    rows = series_values(body)
    if rows and isinstance(rows[0], tuple):
        print(rows)
        print("raw:", json.dumps(body)[:1500])
        sys.exit(1)
    names = [r["row"][0] for r in rows if r.get("row")]
    print("count:", len(names))
    for n in names[:30]:
        print(n)
    if len(names) > 30:
        print(f"... ({len(names) - 30} more)")

    print("\n=== 2. SHOW TAG KEYS ===")
    body = iq("SHOW TAG KEYS")
    rows = series_values(body)
    print("count:", len(rows))
    for r in rows[:30]:
        print(f"measurement={r.get('name')!r} key={r['row'][0]!r}")
    if len(rows) > 30:
        print(f"... ({len(rows) - 30} more)")

    print('\n=== 3. SHOW TAG VALUES WITH KEY = "rig_id" ===')
    body = iq('SHOW TAG VALUES WITH KEY = "rig_id"')
    rows = series_values(body)
    print("count:", len(rows))
    vals = []
    for r in rows:
        row = r.get("row") or []
        if len(row) >= 2:
            vals.append((r.get("name"), row[0], row[1]))
        elif row:
            vals.append((r.get("name"), "rig_id", row[0]))
    for item in vals[:30]:
        print(item)
    if len(vals) > 30:
        print(f"... ({len(vals) - 30} more)")
    unique = sorted({v[2] for v in vals})
    print("unique_rig_id count:", len(unique))
    for u in unique[:30]:
        print(" ", u)
    if len(unique) > 30:
        print(f"  ... ({len(unique) - 30} more)")

    fleet = json.loads((ROOT / "slic_portal_fleet.json").read_text(encoding="utf-8"))
    print("fleet local names:", sorted({p.get("rig_id") for p in fleet.get("plcs") or []}))

    akita = None
    for u in unique:
        if u.lower() in {"akita 28", "akita28", "akita-28"} or "akita" in u.lower():
            akita = u
            break
    if akita is None and "Akita 28" in unique:
        akita = "Akita 28"
    print("Akita candidate from tags:", akita)

    if akita is None:
        print("No name match; listing UUID-like tags for admin mapping:")
        for u in unique:
            print(" ", u)
        # Continue field discovery without rig filter on SELECT
        akita_for_select = None
    else:
        akita_for_select = akita

    print("\n=== 4. SHOW FIELD KEYS FROM each measurement ===")
    for m in names:
        body = iq(f'SHOW FIELD KEYS FROM "{m}"')
        frows = series_values(body)
        if frows and isinstance(frows[0], tuple):
            print(m, frows)
            continue
        print(f"\n-- {m} field_count={len(frows)}")
        for fr in frows[:30]:
            print(" ", fr["row"])
        if len(frows) > 30:
            print(f"  ... ({len(frows) - 30} more)")

    print("\n=== 5. SELECT * ... ORDER BY time DESC LIMIT 3 ===")
    now = datetime.now(timezone.utc)
    if not akita_for_select:
        print("Skipping SELECT with rig filter — no Akita rig_id resolved.")
        print("Trying LIMIT 3 without rig filter per measurement to inspect shape:")
        for m in names[:5]:
            body = iq(f'SELECT * FROM "{m}" ORDER BY time DESC LIMIT 3')
            rows = series_values(body)
            print(f"\n-- {m} rows={len(rows) if not (rows and isinstance(rows[0], tuple)) else 'ERR'}")
            if rows and isinstance(rows[0], tuple):
                print(rows)
                continue
            if not rows:
                print("  (empty)")
                continue
            cols = rows[0]["columns"]
            print("  columns:", cols)
            for r in rows:
                paired = dict(zip(cols, r["row"]))
                t = paired.get("time")
                if isinstance(t, (int, float)):
                    ts = t / 1000.0 if t > 1e12 else float(t)
                    paired["time_iso"] = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
                    paired["age_s"] = round(now.timestamp() - ts, 1)
                types = {k: type(v).__name__ for k, v in paired.items()}
                print("  sample keys:", list(paired.keys())[:25], "total", len(paired))
                print("  types:", dict(list(types.items())[:25]))
                if "age_s" in paired:
                    print("  freshness:", paired.get("time_iso"), "age_s=", paired["age_s"])
                # print first few field values (not secrets)
                preview = {k: paired[k] for k in list(paired)[:15]}
                print("  preview:", preview)
    else:
        for m in names:
            sql = (
                f'SELECT * FROM "{m}" WHERE "rig_id" = \'{akita_for_select}\' '
                f"ORDER BY time DESC LIMIT 3"
            )
            body = iq(sql)
            rows = series_values(body)
            print(f"\n-- {m} rows={len(rows) if not (rows and isinstance(rows[0], tuple)) else 'ERR'}")
            if rows and isinstance(rows[0], tuple):
                print(rows)
                continue
            if not rows:
                print("  (no rows for this rig)")
                continue
            cols = rows[0]["columns"]
            print("  columns:", cols)
            for r in rows:
                paired = dict(zip(cols, r["row"]))
                t = paired.get("time")
                if isinstance(t, (int, float)):
                    ts = t / 1000.0 if t > 1e12 else float(t)
                    paired["time_iso"] = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
                    paired["age_s"] = round(now.timestamp() - ts, 1)
                types = {k: type(v).__name__ for k, v in paired.items()}
                print("  types:", dict(list(types.items())[:30]))
                print("  preview keys:", list(paired.keys())[:20], "n=", len(paired))
                if "age_s" in paired:
                    print("  freshness:", paired.get("time_iso"), "age_s=", paired["age_s"])

    print("\n=== 6. Field name address examples ===")
    import re

    all_fields = []
    for m in names:
        body = iq(f'SHOW FIELD KEYS FROM "{m}"')
        for fr in series_values(body):
            if isinstance(fr, tuple):
                continue
            fname = fr["row"][0]
            ftype = fr["row"][1] if len(fr["row"]) > 1 else "?"
            all_fields.append((m, fname, ftype))
    print("total fields:", len(all_fields))
    patterns = [
        re.compile(r"%?[IQMRiqmr]\d"),
        re.compile(r"^R\d+", re.I),
        re.compile(r"^AI\d+", re.I),
        re.compile(r"^AQ\d+", re.I),
        re.compile(r"%"),
        re.compile(r"\.\d+$"),
    ]
    examples = [e for e in all_fields if any(p.search(e[1]) for p in patterns)]
    if len(examples) < 10:
        examples = all_fields[:40]
    print("examples (up to 10):")
    for e in examples[:10]:
        print(" ", e)
    bitish = [e for e in all_fields if re.search(r"(%I|%Q|%M|^I\d|^Q\d|^M\d|bit|\.\d+$)", e[1], re.I)]
    regish = [e for e in all_fields if re.search(r"(%R|^R\d|AI|AQ|INT|REAL|WORD)", e[1], re.I)]
    print("bit-like count:", len(bitish), "sample:", bitish[:5])
    print("register-like count:", len(regish), "sample:", regish[:5])
    print("first 30 field names raw:")
    for e in all_fields[:30]:
        print(" ", e)


if __name__ == "__main__":
    main()
