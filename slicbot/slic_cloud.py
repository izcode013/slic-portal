"""Read-only access to SLIC cloud InfluxDB 1.x (InfluxQL).

Credentials and host come from the third-party Access Key package:
  SLIC_INFLUX_HOST, SLIC_PUBLIC_KEY, SLIC_SECRET_KEY, SLIC_INFLUX_DB

This is separate from the local InfluxDB 2.0 sample log in slicbot.influx.
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from slicbot import config


SWITCH_FILE = config.BASE_DIR / "slicbot_battleship_switch.json"
MAX_DISCONNECT_MIN = 480
DEFAULT_DISCONNECT_MIN = 120
_sw_lock = threading.Lock()
_sw_state: dict | None = None  # {"until": epoch s, "by": str, "at": iso}


def has_keys() -> bool:
    """The host and read-only keys are present in .env (whether or not troubleshooting has paused battleship)."""
    return bool(config.SLIC_INFLUX_HOST and config.SLIC_PUBLIC_KEY and config.SLIC_SECRET_KEY)


def _load_switch() -> dict:
    global _sw_state
    with _sw_lock:
        if _sw_state is None:
            try:
                data = json.loads(SWITCH_FILE.read_text(encoding="utf-8"))
                _sw_state = data if isinstance(data, dict) else {}
            except (OSError, ValueError):
                _sw_state = {}
        return _sw_state


def disconnected_state() -> dict | None:
    """{until, by, at, minutes_left} while battleship is paused for troubleshooting, else None.  Expires by itself."""
    st = _load_switch()
    until = st.get("until")
    if not isinstance(until, (int, float)) or until <= time.time():
        return None
    return {"until": int(until), "by": str(st.get("by") or ""), "at": str(st.get("at") or ""),
            "minutes_left": max(1, int((until - time.time()) / 60 + 0.5))}


def set_connected(connected: bool, by: str = "", minutes: int = DEFAULT_DISCONNECT_MIN) -> dict | None:
    """Pause (connected=False) or resume battleship reading.  A pause ends by itself after `minutes` (1-480)."""
    global _sw_state
    state: dict = {}
    if not connected:
        mins = max(1, min(int(minutes or DEFAULT_DISCONNECT_MIN), MAX_DISCONNECT_MIN))
        state = {"until": time.time() + mins * 60, "by": str(by or "")[:80],
                 "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    with _sw_lock:
        _sw_state = state
        try:
            SWITCH_FILE.write_text(json.dumps(state), encoding="utf-8")
        except OSError:
            pass  # the pause still holds in memory
    with _db_lock:
        _db_cache.clear()
    return disconnected_state()


def configured() -> bool:
    """Battleship can be read right now: keys present and not paused for troubleshooting."""
    return has_keys() and disconnected_state() is None


def off_reason() -> str:
    """Plain words for why battleship cannot be read."""
    d = disconnected_state()
    if d:
        return f"Battleship is disconnected for troubleshooting ({d['minutes_left']} min left, or reconnect it)."
    return "Battleship is not configured in .env."


def status() -> str:
    if not configured():
        return "SLIC cloud InfluxDB is not configured."
    return f"SLIC cloud InfluxDB 1.x @ {config.SLIC_INFLUX_HOST} db={config.SLIC_INFLUX_DB}"


def _bare(sql: str) -> str:
    """The statement with quoted text and comments removed, upper-cased (for keyword checks)."""
    out, quote, i = [], "", 0
    while i < len(sql):
        ch = sql[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif sql.startswith("--", i):
            break
        else:
            out.append(ch)
        i += 1
    return "".join(out).upper()


def check_read_only(sql: str) -> None:
    """Refuse anything that could write: stacked statements, SELECT ... INTO, or a quoted-text trick."""
    bare = _bare(sql)
    if ";" in bare:
        raise ValueError("Only one statement is allowed.")
    words = set(bare.replace("(", " ").replace(")", " ").replace(",", " ").split())
    if "INTO" in words:
        raise ValueError("SELECT ... INTO writes data and is not allowed.")


_DB_OK = re.compile(r"^[A-Za-z0-9_\-]{1,80}$")
_db_lock = threading.Lock()
_db_cache: dict[str, tuple[float, str]] = {}


def _hex(rig_id: str) -> str:
    return re.sub(r"[^0-9a-f]", "", str(rig_id or "").lower())


def pick_database(rig_id: str, names: list[str]) -> str | None:
    """The rig's own database from SHOW DATABASES: rig_<rig id without dashes> (case-insensitive)."""
    want = "rig_" + _hex(rig_id)
    for n in names:
        if n.lower() == want and _DB_OK.match(n):
            return n
    return None


def rig_database(rig_id: str) -> str:
    """Name of the database that holds this rig's data (one database per rig, found with SHOW DATABASES).

    Cached ten minutes.  Falls back to the legacy shared database in .env (SLIC_INFLUX_DB) when no rig database
    is found or the list cannot be read, so an older setup keeps working."""
    now = time.monotonic()
    with _db_lock:
        hit = _db_cache.get(rig_id)
        if hit and now < hit[0]:
            return hit[1]
    ttl, name = 600.0, None
    try:
        name = pick_database(rig_id, _measurement_names(query("SHOW DATABASES", timeout=15.0, db="")))
    except Exception:  # noqa: BLE001 - fall back to the configured database
        ttl = 30.0
    name = name or config.SLIC_INFLUX_DB
    with _db_lock:
        _db_cache[rig_id] = (now + ttl, name)
    return name


def query(influxql: str, *, epoch: str = "ms", timeout: float = 30.0, db: str | None = None) -> dict[str, Any]:
    """Run a read-only InfluxQL statement. Returns the InfluxDB 1.x JSON body.

    db: the database to read (a rig database); "" sends no database (SHOW DATABASES); None uses SLIC_INFLUX_DB."""
    if not has_keys():
        raise RuntimeError("SLIC cloud InfluxDB is not configured.")
    if disconnected_state():
        raise RuntimeError(off_reason())
    sql = (influxql or "").strip()
    if not sql:
        raise ValueError("Query is empty.")
    # Soft guard: refuse obvious non-read statements.
    head = sql.split(None, 1)[0].upper()
    if head not in {"SELECT", "SHOW", "EXPLAIN"}:
        raise ValueError("Only SELECT, SHOW, and EXPLAIN are allowed on this key.")
    check_read_only(sql)

    host = config.SLIC_INFLUX_HOST.rstrip("/")
    database = config.SLIC_INFLUX_DB if db is None else db
    if database and not _DB_OK.match(database):
        raise ValueError("Unsupported database name.")
    fields = {"u": config.SLIC_PUBLIC_KEY, "p": config.SLIC_SECRET_KEY, "epoch": epoch, "q": sql}
    if database:
        fields["db"] = database
    params = urllib.parse.urlencode(fields)
    url = f"{host}/query?{params}"
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"InfluxDB HTTP {exc.code}: {detail or exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Could not reach SLIC InfluxDB: {exc.reason}") from exc


def ping() -> dict[str, Any]:
    """Lightweight connectivity check: SHOW DATABASES (one database per rig) with a short timeout."""
    if not has_keys():
        return {"ok": False, "configured": False, "error": "Not configured."}
    d = disconnected_state()
    if d:
        return {"ok": False, "configured": True, "disconnected": d, "host": config.SLIC_INFLUX_HOST, "error": off_reason()}
    try:
        names = _measurement_names(query("SHOW DATABASES", timeout=15.0, db=""))
        return {
            "ok": True,
            "configured": True,
            "host": config.SLIC_INFLUX_HOST,
            "databases": len(names),
            "sample": names[:20],
            "legacy_database": config.SLIC_INFLUX_DB,
        }
    except Exception as exc:  # noqa: BLE001 - surfaced to callers as status
        return {"ok": False, "configured": True, "host": config.SLIC_INFLUX_HOST, "error": str(exc)}


def _measurement_names(body: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for result in body.get("results") or []:
        for series in result.get("series") or []:
            for row in series.get("values") or []:
                if row:
                    out.append(str(row[0]))
    return out
