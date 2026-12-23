"""One-shot InfluxQL discovery. Do not commit secrets. Read-only SELECT/SHOW/EXPLAIN."""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        os.environ.setdefault(k, v)


# Prefer project .env (slic_cloud keys). portal_web/.env has no Influx keys.
load_env(ROOT / ".env")
load_env(ROOT / "portal_web" / ".env")

sys.path.insert(0, str(ROOT))
from slicbot import slic_cloud  # noqa: E402


def series_values(body: dict) -> list:
    out = []
    for result in body.get("results") or []:
        if result.get("error"):
            return [("ERROR", result["error"])]
        for series in result.get("series") or []:
            cols = series.get("columns") or []
            name = series.get("name")
            tags = series.get("tags") or {}
            for row in series.get("values") or []:
                out.append({"name": name, "tags": tags, "columns": cols, "row": row})
    return out


def print_section(title: str) -> None:
    print()
    print("=" * 72)
    print(title)
    print("=" * 72)


def main() -> None:
    print("configured:", slic_cloud.configured())
    print("status:", slic_cloud.status())
    print("NOTE: portal_web/.env has no Influx keys; used project .env SLIC_* keys.")

    # 1. SHOW MEASUREMENTS
    print_section("1. SHOW MEASUREMENTS")
    body = slic_cloud.query("SHOW MEASUREMENTS")
    rows = series_values(body)
    if rows and rows[0][0] == "ERROR" if isinstance(rows[0], tuple) else False:
        print(rows)
        return
    names = [r["row"][0] for r in rows if r.get("row")]
    print(f"count: {len(names)}")
    for n in names[:30]:
        print(n)
    if len(names) > 30:
        print(f"... ({len(names) - 30} more)")

    # 2. SHOW TAG KEYS
    print_section("2. SHOW TAG KEYS")
    body = slic_cloud.query("SHOW TAG KEYS")
    rows = series_values(body)
    print(f"count: {len(rows)}")
    for r in rows[:30]:
        print(f"measurement={r.get('name')!r}  key={r['row'][0]!r}")
    if len(rows) > 30:
        print(f"... ({len(rows) - 30} more)")

    # 3. SHOW TAG VALUES WITH KEY = rig_id
    print_section('3. SHOW TAG VALUES WITH KEY = "rig_id"')
    body = slic_cloud.query('SHOW TAG VALUES WITH KEY = "rig_id"')
    rows = series_values(body)
    print(f"count: {len(rows)}")
    rig_ids = sorted({str(r["row"][1]) if len(r["row"]) > 1 else str(r["row"][0]) for r in rows if r.get("row")})
    # Influx SHOW TAG VALUES columns are typically ["key","value"]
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
    unique_rigs = sorted({v[2] for v in vals})
    print(f"unique_rig_id count: {len(unique_rigs)}")
    for u in unique_rigs[:30]:
        print(" ", u)
    if len(unique_rigs) > 30:
        print(f"  ... ({len(unique_rigs) - 30} more)")

    # Map Akita 28: fleet uses name 'Akita 28'; Influx may use UUID.
    fleet = json.loads((ROOT / "slic_portal_fleet.json").read_text(encoding="utf-8"))
    fleet_rigs = sorted({p.get("rig_id") for p in fleet.get("plcs") or [] if p.get("rig_id")})
    print("fleet rig_id names:", fleet_rigs)
    akita_candidates = [u for u in unique_rigs if "kita" in u.lower() or "28" in u]
    print("name-like candidates in Influx:", akita_candidates)

    # Prefer exact 'Akita 28' if present; else leave for admin UUID mapping.
    akita = "Akita 28" if "Akita 28" in unique_rigs else (akita_candidates[0] if akita_candidates else None)
    if akita is None and unique_rigs:
        # Often UUID — print note; try SELECT with literal from fleet won't work.
        print("Akita 28 not found by name in rig_id tags. Will also try uuid-like listing.")
    print("chosen akita rig_id for further queries:", akita)

    if not akita:
        # If only UUIDs, still run field keys for each measurement (global)
        print_section("4/5 skipped — no Akita rig_id resolved by name")
        print("unique rig_ids (all):")
        for u in unique_rigs:
            print(" ", u)
        # Still show field keys for measurements
        print_section("4. SHOW FIELD KEYS (all measurements, no rig filter)")
        for m in names:
            body = slic_cloud.query(f'SHOW FIELD KEYS FROM "{m}"')
            frows = series_values(body)
            print(f"\n-- {m} field count: {len(frows)}")
            for fr in frows[:30]:
                print(" ", fr["row"])
            if len(frows) > 30:
                print(f"  ... ({len(frows) - 30} more)")
        return

    # 4. FIELD KEYS per measurement (filtered conceptually by whether measurement has that rig)
    print_section(f'4. SHOW FIELD KEYS per measurement (Akita rig_id={akita!r})')
    for m in names:
        # Check if this measurement has data for akita
        check = slic_cloud.query(
            f'SELECT * FROM "{m}" WHERE "rig_id" = \'{akita}\' ORDER BY time DESC LIMIT 1'
        )
        has = bool(series_values(check))
        body = slic_cloud.query(f'SHOW FIELD KEYS FROM "{m}"')
        frows = series_values(body)
        print(f"\n-- {m}  has_akita_rows={has}  field_count={len(frows)}")
        for fr in frows[:30]:
            print(" ", fr["row"])
        if len(frows) > 30:
            print(f"  ... ({len(frows) - 30} more)")

    # 5. Recent rows
    print_section(f"5. SELECT * ... WHERE rig_id = Akita LIMIT 3")
    now = datetime.now(timezone.utc)
    for m in names:
        body = slic_cloud.query(
            f'SELECT * FROM "{m}" WHERE "rig_id" = \'{akita}\' ORDER BY time DESC LIMIT 3'
        )
        rows = series_values(body)
        print(f"\n-- {m} rows={len(rows)}")
        if not rows:
            print("  (no rows)")
            continue
        cols = rows[0]["columns"]
        print("  columns:", cols)
        for r in rows:
            row = r["row"]
            # pair col->val
            paired = dict(zip(cols, row))
            t = paired.get("time")
            age = None
            if isinstance(t, (int, float)):
                # epoch ms
                ts = t / 1000.0 if t > 1e12 else t
                age = now.timestamp() - ts
                paired["time_iso"] = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
                paired["age_seconds"] = round(age, 1)
            # type samples for non-tag fields
            types = {k: type(v).__name__ for k, v in paired.items() if k not in ("time", "time_iso", "age_seconds")}
            print("  row:", {k: paired[k] for k in list(paired)[:12]}, "..." if len(paired) > 12 else "")
            print("  types(sample):", dict(list(types.items())[:20]))
            if "age_seconds" in paired:
                print(f"  time freshness: {paired['time_iso']}  age_s={paired['age_seconds']}")

    # 6. Address examples from field names
    print_section("6. PLC address field-name examples")
    examples = []
    all_fields = []
    for m in names:
        body = slic_cloud.query(f'SHOW FIELD KEYS FROM "{m}"')
        for fr in series_values(body):
            fname = fr["row"][0]
            ftype = fr["row"][1] if len(fr["row"]) > 1 else "?"
            all_fields.append((m, fname, ftype))
    # Prefer address-like names
    import re

    patterns = [
        re.compile(r"^%?[IQMRiqmr]\d", re.I),
        re.compile(r"^R\d+", re.I),
        re.compile(r"^AI\d+", re.I),
        re.compile(r"^AQ\d+", re.I),
        re.compile(r"^I\d+", re.I),
        re.compile(r"^Q\d+", re.I),
        re.compile(r"^M\d+", re.I),
        re.compile(r"%"),
        re.compile(r"_"),
    ]
    for m, fname, ftype in all_fields:
        if any(p.search(fname) for p in patterns):
            examples.append((m, fname, ftype))
        if len(examples) >= 40:
            break
    if len(examples) < 10:
        examples = [(m, f, t) for m, f, t in all_fields[:40]]
    print(f"total fields across measurements: {len(all_fields)}")
    print("first 10 address-like (or first fields if few matches):")
    for item in examples[:10]:
        print(" ", item)
    # bit vs register heuristic
    bitish = [e for e in all_fields if re.search(r"(bit|%I|%Q|%M|^I\d|^Q\d|^M\d|\.\d+$)", e[1], re.I)]
    regish = [e for e in all_fields if re.search(r"(^R\d|%R|AI|AQ|INT|REAL|WORD)", e[1], re.I)]
    print(f"heuristic bit-like field count: {len(bitish)}")
    print(f"heuristic register/analog-like field count: {len(regish)}")
    print("sample bit-like:", bitish[:5])
    print("sample reg-like:", regish[:5])


if __name__ == "__main__":
    main()
