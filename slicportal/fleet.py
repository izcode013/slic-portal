"""SLIC Portal fleet registry: hand-edited rigs/PLCs and ICMP online checks.

Designed for a future AWS host behind VPN. Online means the host answers ping.
"""
from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

BASE_DIR = Path(__file__).resolve().parent.parent
PATH = BASE_DIR / "slic_portal_fleet.json"
_LEGACY_PATHS = (
    BASE_DIR / "sliccore_fleet.json",
    BASE_DIR / "slicbot_fleet.json",
)

try:
    from dotenv import load_dotenv
    load_dotenv(BASE_DIR / ".env")
except ImportError:
    pass

_HOST_RE = re.compile(
    r"^(?:"
    r"(?:\d{1,3}\.){3}\d{1,3}"
    r"|(?:[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?\.)*[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?"
    r")$"
)


# Optional hardware details kept with each PLC (nameplate / controller info).
DETAIL_FIELDS = ("equipment", "manufacturer", "model", "part_number", "serial_number", "firmware", "location")
DETAIL_MAX = 120


def _details(row: dict) -> dict:
    return {k: str(row.get(k) or "").strip()[:DETAIL_MAX] for k in DETAIL_FIELDS}


def host_from_opc(url: str) -> str:
    """Pull host/IP from an opc.tcp:// URL or plain host:port string."""
    raw = (url or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "opc.tcp://" + raw
    parsed = urlparse(raw)
    return (parsed.hostname or "").strip()


def _seed() -> list[dict]:
    plc_url = os.getenv("PLC_URL", "opc.tcp://192.168.0.2:4840")
    host = host_from_opc(plc_url) or "192.168.0.2"
    return [{
        "id": str(uuid.uuid4()),
        "rig_id": os.getenv("RIG_ID", "BENCH"),
        "name": "Bench transfer pump",
        "host": host,
        "opc_url": plc_url or f"opc.tcp://{host}:4840",
        "notes": "Seeded from local .env",
    }]


def _existing_path() -> Path | None:
    if PATH.exists():
        return PATH
    for legacy in _LEGACY_PATHS:
        if legacy.exists():
            return legacy
    return None


def _raw_payload() -> dict | None:
    path = _existing_path()
    if path is None:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if isinstance(data, dict):
        return data
    if isinstance(data, list):
        return {"plcs": data}
    return None


def load_empty_rigs() -> list[str]:
    """Rig names with no PLCs yet (created via Add rig)."""
    data = _raw_payload()
    if not data:
        return []
    raw = data.get("empty_rigs") or []
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        rid = str(item or "").strip()
        if rid and rid not in seen:
            seen.add(rid)
            out.append(rid)
    return out


def load() -> list[dict]:
    path = _existing_path()
    if path is None:
        rows = _seed()
        save(rows)
        return rows
    data = _raw_payload()
    if data is None:
        return _seed()
    rows = data.get("plcs")
    if not isinstance(rows, list):
        return _seed()
    cleaned = []
    for row in rows:
        item = _normalize(row)
        if item:
            cleaned.append(item)
    if path != PATH:
        save(cleaned, empty_rigs=load_empty_rigs())
    return cleaned


def save(rows: list[dict], *, empty_rigs: list[str] | None = None) -> list[dict]:
    cleaned = []
    for row in rows:
        item = _normalize(row)
        if item:
            cleaned.append(item)
    if empty_rigs is None:
        empty_rigs = load_empty_rigs()
    plc_rigs = {r["rig_id"] for r in cleaned}
    kept: list[str] = []
    seen: set[str] = set()
    for rid in empty_rigs:
        name = (rid or "").strip()
        if not name or name in plc_rigs or name in seen:
            continue
        seen.add(name)
        kept.append(name)
    payload = {
        "version": 1,
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "empty_rigs": kept,
        "plcs": cleaned,
    }
    PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return cleaned


def _normalize(row) -> dict | None:
    if not isinstance(row, dict):
        return None
    host = (row.get("host") or "").strip()
    if not host:
        host = host_from_opc(row.get("opc_url") or "")
    if not host or not _HOST_RE.fullmatch(host):
        return None
    opc = (row.get("opc_url") or "").strip()
    if not opc:
        opc = f"opc.tcp://{host}:4840"
    rid = (row.get("rig_id") or "").strip() or "UNKNOWN"
    name = (row.get("name") or "").strip() or rid
    notes = (row.get("notes") or "").strip()
    pid = (row.get("id") or "").strip() or str(uuid.uuid4())
    return {
        "id": pid,
        "rig_id": rid,
        "name": name,
        "host": host,
        "opc_url": opc,
        "notes": notes,
        **_details(row),
    }


def add_rig(rig_id: str) -> tuple[list[dict], str | None]:
    """Register a rig name with no PLCs. Add PLCs later via add_plc."""
    rid = (rig_id or "").strip()
    if not rid:
        return load(), "Rig name is required."
    if len(rid) > 64:
        return load(), "Rig name is too long."
    rows = load()
    empty = load_empty_rigs()
    if any(r.get("rig_id") == rid for r in rows) or rid in empty:
        return rows, "A rig with that name already exists."
    empty.append(rid)
    return save(rows, empty_rigs=empty), None


def add_plc(
    *,
    rig_id: str,
    name: str,
    host: str,
    opc_url: str = "",
    notes: str = "",
    **details: str,
) -> tuple[list[dict], str | None, dict | None]:
    """Add a PLC. Returns (rows, error, created_row). details: any of DETAIL_FIELDS."""
    host = (host or "").strip()
    if not host:
        host = host_from_opc(opc_url)
    if not host or not _HOST_RE.fullmatch(host):
        return load(), "Host must be an IPv4 address or hostname.", None
    rows = load()
    created = {
        "id": str(uuid.uuid4()),
        "rig_id": (rig_id or "").strip() or "UNKNOWN",
        "name": (name or "").strip() or (rig_id or "PLC"),
        "host": host,
        "opc_url": (opc_url or "").strip() or f"opc.tcp://{host}:4840",
        "notes": (notes or "").strip(),
        **_details(details),
    }
    rows.append(created)
    # Drops this rig from empty_rigs when the first PLC is attached.
    return save(rows), None, created


def update_plc(plc_id: str, **fields) -> tuple[list[dict], str | None]:
    rows = load()
    found = False
    for row in rows:
        if row["id"] != plc_id:
            continue
        found = True
        merged = {**row, **{k: v for k, v in fields.items() if v is not None}}
        item = _normalize(merged)
        if item is None:
            return rows, "Host must be an IPv4 address or hostname."
        row.clear()
        row.update(item)
        break
    if not found:
        return rows, "That PLC was not found."
    return save(rows), None


def remove_plc(plc_id: str) -> list[dict]:
    rows = [r for r in load() if r["id"] != plc_id]
    return save(rows)


def rename_rig(rig_id: str, new_id: str) -> tuple[list[dict], str | None]:
    """Rename a rig. PLC names that start with the old rig name keep that prefix updated."""
    old = (rig_id or "").strip()
    new = (new_id or "").strip()
    if not new:
        return load(), "Rig name is required."
    if len(new) > 64:
        return load(), "Rig name is too long."
    rows = load()
    empty = load_empty_rigs()
    in_plcs = any(r.get("rig_id") == old for r in rows)
    in_empty = old in empty
    if not in_plcs and not in_empty:
        return rows, "That rig was not found."
    if new != old and (any(r.get("rig_id") == new for r in rows) or new in empty):
        return rows, "A rig with that name already exists."
    old_prefix = f"{old} · "
    new_prefix = f"{new} · "
    for row in rows:
        if row.get("rig_id") != old:
            continue
        row["rig_id"] = new
        name = row.get("name") or ""
        if name.startswith(old_prefix):
            row["name"] = new_prefix + name[len(old_prefix):]
    empty = [new if r == old else r for r in empty]
    return save(rows, empty_rigs=empty), None


def remove_rig(rig_id: str) -> tuple[list[dict], str | None]:
    old = (rig_id or "").strip()
    rows = load()
    empty = load_empty_rigs()
    if not any(r.get("rig_id") == old for r in rows) and old not in empty:
        return rows, "That rig was not found."
    empty = [r for r in empty if r != old]
    return save([r for r in rows if r.get("rig_id") != old], empty_rigs=empty), None


def ping_host(host: str, timeout_ms: int = 1000) -> dict:
    """ICMP ping. online means a reply was received."""
    host = (host or "").strip()
    started = time.perf_counter()
    if not host or not _HOST_RE.fullmatch(host):
        return {
            "host": host,
            "online": False,
            "latency_ms": None,
            "checked_at": _now(),
            "error": "bad host",
        }
    system = platform.system().lower()
    if system == "windows":
        cmd = ["ping", "-n", "1", "-w", str(max(1, int(timeout_ms))), host]
    else:
        secs = max(1, int((timeout_ms + 999) / 1000))
        cmd = ["ping", "-c", "1", "-W", str(secs), host]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=max(2.0, timeout_ms / 1000 + 1.5),
        )
    except subprocess.TimeoutExpired:
        return {
            "host": host,
            "online": False,
            "latency_ms": None,
            "checked_at": _now(),
            "error": "ping timeout",
        }
    except OSError as e:
        return {
            "host": host,
            "online": False,
            "latency_ms": None,
            "checked_at": _now(),
            "error": str(e),
        }
    elapsed = round((time.perf_counter() - started) * 1000)
    online = proc.returncode == 0
    latency = _parse_latency(proc.stdout or "") if online else None
    if online and latency is None:
        latency = elapsed
    return {
        "host": host,
        "online": online,
        "latency_ms": latency,
        "checked_at": _now(),
        "error": None if online else "no reply",
    }


def check_all(timeout_ms: int = 1000, workers: int = 64) -> list[dict]:
    """Ping every registered PLC in parallel; return rows with status fields."""
    rows = load()
    if not rows:
        return []
    results = {}
    with ThreadPoolExecutor(max_workers=min(workers, max(1, len(rows)))) as pool:
        futures = {
            pool.submit(ping_host, row["host"], timeout_ms): row["id"]
            for row in rows
        }
        for fut in as_completed(futures):
            results[futures[fut]] = fut.result()
    out = []
    for row in rows:
        status = results.get(row["id"]) or {
            "online": False, "latency_ms": None, "checked_at": _now(), "error": "not checked",
        }
        out.append({**row, **status})
    return out


_BG = {"rows": None, "done_at": 0.0, "running": False}
_BG_LOCK = threading.Lock()


def refresh_in_background() -> None:
    """Start one check_all() off the page thread; repeat calls while it runs are no-ops."""
    with _BG_LOCK:
        if _BG["running"]:
            return
        _BG["running"] = True

    def work():
        try:
            rows = check_all()
            with _BG_LOCK:
                _BG["rows"] = rows
                _BG["done_at"] = time.monotonic()
        finally:
            with _BG_LOCK:
                _BG["running"] = False

    threading.Thread(target=work, daemon=True, name="slic-fleet-ping").start()


def background_result(newer_than: float) -> tuple[list[dict] | None, float]:
    """Rows from the last background check if it finished after newer_than (monotonic)."""
    with _BG_LOCK:
        if _BG["rows"] is not None and _BG["done_at"] > newer_than:
            return _BG["rows"], _BG["done_at"]
    return None, 0.0


def _parse_latency(text: str) -> int | None:
    m = re.search(r"time[=<]([\d.]+)\s*ms", text, re.I)
    if not m:
        return None
    try:
        return int(round(float(m.group(1))))
    except ValueError:
        return None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
