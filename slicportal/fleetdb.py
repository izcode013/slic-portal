"""SLIC Portal fleet SQLite: PLC info, README notes, and uptime for troubleshooting."""
from __future__ import annotations

import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import fleet

PATH = fleet.BASE_DIR / "slic_portal_fleet.sqlite"
PROGRAMS_DIR = fleet.BASE_DIR / "plc_programs"
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._\- ]+")

SCHEMA = """
CREATE TABLE IF NOT EXISTS plc_info (
  plc_id          TEXT PRIMARY KEY,
  description     TEXT NOT NULL DEFAULT '',
  program_version TEXT NOT NULL DEFAULT '',
  program_file    TEXT NOT NULL DEFAULT '',
  program_name    TEXT NOT NULL DEFAULT '',
  program_uploaded_at TEXT NOT NULL DEFAULT '',
  updated_at      TEXT NOT NULL,
  updated_by      TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS rig_readme (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  plc_id     TEXT NOT NULL,
  body       TEXT NOT NULL,
  author     TEXT NOT NULL,
  event_at   TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_rig_readme_plc ON rig_readme(plc_id, event_at DESC, id DESC);
CREATE TABLE IF NOT EXISTS plc_uptime (
  plc_id            TEXT PRIMARY KEY,
  is_online         INTEGER NOT NULL DEFAULT 0,
  online_since      TEXT,
  offline_since     TEXT,
  last_online_at    TEXT,
  last_offline_at   TEXT,
  last_check_at     TEXT,
  last_latency_ms   INTEGER,
  current_seconds   INTEGER NOT NULL DEFAULT 0,
  last_uptime_secs  INTEGER,
  updated_at        TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS plc_uptime_sessions (
  id                INTEGER PRIMARY KEY AUTOINCREMENT,
  plc_id            TEXT NOT NULL,
  started_at        TEXT NOT NULL,
  ended_at          TEXT,
  duration_seconds  INTEGER,
  end_reason        TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_uptime_sessions_plc
  ON plc_uptime_sessions(plc_id, started_at DESC);
CREATE TABLE IF NOT EXISTS plc_uptime_events (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  plc_id       TEXT NOT NULL,
  event_type   TEXT NOT NULL,
  at           TEXT NOT NULL,
  online       INTEGER NOT NULL,
  latency_ms   INTEGER,
  detail       TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_uptime_events_plc
  ON plc_uptime_events(plc_id, id DESC);
"""


def _conn() -> sqlite3.Connection:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    PROGRAMS_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(PATH, timeout=10)
    c.executescript(SCHEMA)
    _ensure_plc_info_cols(c)
    return c


def _ensure_plc_info_cols(c: sqlite3.Connection) -> None:
    """Older DBs only had description/version — add program file columns if missing."""
    cols = {row[1] for row in c.execute("PRAGMA table_info(plc_info)").fetchall()}
    for name, ddl in (
        ("program_file", "ALTER TABLE plc_info ADD COLUMN program_file TEXT NOT NULL DEFAULT ''"),
        ("program_name", "ALTER TABLE plc_info ADD COLUMN program_name TEXT NOT NULL DEFAULT ''"),
        (
            "program_uploaded_at",
            "ALTER TABLE plc_info ADD COLUMN program_uploaded_at TEXT NOT NULL DEFAULT ''",
        ),
    ):
        if name not in cols:
            c.execute(ddl)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clean_program_name(name: str) -> str:
    text = " ".join((name or "").replace("\\", "/").split("/")[-1].split())
    text = _SAFE_NAME.sub("", text).strip(" ._")
    return text[:160] or "program"


def _parse_iso(raw: str | None) -> datetime | None:
    text = (raw or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def format_duration(seconds: int | float | None) -> str:
    """Human label like '2 days 5 hours' or '45 minutes'."""
    try:
        total = int(max(0, round(float(seconds or 0))))
    except (TypeError, ValueError):
        total = 0
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days} day{'s' if days != 1 else ''}")
    if hours:
        parts.append(f"{hours} hour{'s' if hours != 1 else ''}")
    if minutes and days < 1:
        parts.append(f"{minutes} minute{'s' if minutes != 1 else ''}")
    if not parts:
        parts.append(f"{secs} second{'s' if secs != 1 else ''}")
    return " ".join(parts[:3])


def uptime_label(*, online: bool, since: str | None, seconds: int | None = None) -> str:
    """'Live for 1 day 2 hours' or 'Offline for 45 minutes'."""
    if seconds is None:
        start = _parse_iso(since)
        if start is None:
            return "Uptime unknown"
        seconds = int(max(0, (datetime.now(timezone.utc) - start).total_seconds()))
    span = format_duration(seconds)
    return f"Live for {span}" if online else f"Offline for {span}"


def get_info(plc_id: str) -> dict:
    """Return description + program_version / uploaded file for a PLC."""
    pid = (plc_id or "").strip()
    empty = {
        "plc_id": pid,
        "description": "",
        "program_version": "",
        "program_file": "",
        "program_name": "",
        "program_uploaded_at": "",
        "updated_at": "",
        "updated_by": "",
    }
    if not pid:
        return empty
    with _conn() as c:
        c.row_factory = sqlite3.Row
        row = c.execute(
            "SELECT plc_id, description, program_version, program_file, program_name, "
            "program_uploaded_at, updated_at, updated_by "
            "FROM plc_info WHERE plc_id = ?",
            (pid,),
        ).fetchone()
    return dict(row) if row else empty


def program_path(info: dict) -> Path | None:
    stored = (info or {}).get("program_file") or ""
    if not stored:
        return None
    path = PROGRAMS_DIR / stored
    return path if path.is_file() else None


def set_info(
    plc_id: str,
    *,
    description: str | None = None,
    program_version: str | None = None,
    updated_by: str = "",
) -> tuple[dict, str | None]:
    """Upsert PLC description / program version. Pass None to leave a field unchanged."""
    pid = (plc_id or "").strip()
    if not pid:
        return get_info(""), "Missing PLC id."
    current = get_info(pid)
    desc = current["description"] if description is None else (description or "").strip()
    ver = (
        current["program_version"]
        if program_version is None
        else (program_version or "").strip()
    )
    if len(desc) > 2000:
        return current, "Description is too long."
    if len(ver) > 200:
        return current, "Program version is too long."
    when = _now()
    who = (updated_by or "").strip()
    with _conn() as c:
        c.execute(
            "INSERT INTO plc_info (plc_id, description, program_version, program_file, "
            "program_name, program_uploaded_at, updated_at, updated_by) "
            "VALUES (?,?,?,?,?,?,?,?) "
            "ON CONFLICT(plc_id) DO UPDATE SET "
            "description = excluded.description, "
            "program_version = excluded.program_version, "
            "updated_at = excluded.updated_at, "
            "updated_by = excluded.updated_by",
            (
                pid,
                desc,
                ver,
                current.get("program_file") or "",
                current.get("program_name") or "",
                current.get("program_uploaded_at") or "",
                when,
                who,
            ),
        )
    return get_info(pid), None


def store_program(
    plc_id: str,
    *,
    data: bytes,
    file_name: str,
    description: str | None = None,
    uploaded_by: str = "",
) -> tuple[dict, str | None]:
    """Save a PLC program file (TIA / STEP 7 / Click / GE / other) for this rig."""
    pid = (plc_id or "").strip()
    if not pid:
        return get_info(""), "Pick a rig first."
    raw = data or b""
    if not raw:
        return get_info(pid), "Choose a program file to upload."
    if len(raw) > 80 * 1024 * 1024:
        return get_info(pid), "Program file is too large (80 MB max)."
    original = _clean_program_name(file_name)
    suffix = Path(original).suffix.lower()[:20]
    stored = f"{pid}_{uuid.uuid4().hex[:12]}{suffix}"
    PROGRAMS_DIR.mkdir(parents=True, exist_ok=True)
    dest = PROGRAMS_DIR / stored
    current = get_info(pid)
    old = program_path(current)
    try:
        dest.write_bytes(raw)
    except OSError as e:
        return current, f"Could not save program file: {e}"
    if old and old != dest and old.is_file():
        try:
            old.unlink()
        except OSError:
            pass
    when = _now()
    who = (uploaded_by or "").strip()
    desc = current["description"] if description is None else (description or "").strip()
    if len(desc) > 2000:
        try:
            dest.unlink()
        except OSError:
            pass
        return current, "Description is too long."
    # Version label = original file name (works for any PLC brand).
    ver = original[:200]
    with _conn() as c:
        c.execute(
            "INSERT INTO plc_info (plc_id, description, program_version, program_file, "
            "program_name, program_uploaded_at, updated_at, updated_by) "
            "VALUES (?,?,?,?,?,?,?,?) "
            "ON CONFLICT(plc_id) DO UPDATE SET "
            "description = excluded.description, "
            "program_version = excluded.program_version, "
            "program_file = excluded.program_file, "
            "program_name = excluded.program_name, "
            "program_uploaded_at = excluded.program_uploaded_at, "
            "updated_at = excluded.updated_at, "
            "updated_by = excluded.updated_by",
            (pid, desc, ver, stored, original, when, when, who),
        )
    return get_info(pid), None


def list_readme(plc_id: str, limit: int = 50) -> list[dict]:
    pid = (plc_id or "").strip()
    if not pid:
        return []
    with _conn() as c:
        c.row_factory = sqlite3.Row
        rows = c.execute(
            "SELECT id, plc_id, body, author, event_at, created_at, updated_at "
            "FROM rig_readme WHERE plc_id = ? "
            "ORDER BY updated_at DESC, id DESC LIMIT ?",
            (pid, max(1, int(limit))),
        ).fetchall()
    return [dict(r) for r in rows]


def add_readme(
    plc_id: str,
    body: str,
    author: str,
    event_at: str | None = None,
) -> tuple[int | None, str | None]:
    """Add a README note. event_at is ISO local/UTC string; default = now UTC."""
    pid = (plc_id or "").strip()
    if not pid:
        return None, "Pick a rig first."
    text = (body or "").strip()
    if not text:
        return None, "README note is empty."
    if len(text) > 8000:
        return None, "README note is too long."
    who = " ".join((author or "").split()).strip() or "technician"
    if len(who) > 64:
        return None, "Author name is too long."
    when = (event_at or "").strip() or _now()
    # Accept "YYYY-MM-DD HH:MM:SS" from Streamlit datetime and normalize to ISO.
    try:
        if "T" not in when and " " in when:
            when = datetime.fromisoformat(when.replace(" ", "T")).isoformat(timespec="seconds")
        else:
            when = datetime.fromisoformat(when).isoformat(timespec="seconds")
    except ValueError:
        return None, "Date/time must be a valid date and time."
    created = _now()
    with _conn() as c:
        cur = c.execute(
            "INSERT INTO rig_readme (plc_id, body, author, event_at, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?)",
            (pid, text, who, when, created, created),
        )
        return cur.lastrowid, None


def delete_readme(note_id: int, plc_id: str) -> str | None:
    nid = int(note_id or 0)
    pid = (plc_id or "").strip()
    if not nid or not pid:
        return "Missing note."
    with _conn() as c:
        cur = c.execute(
            "DELETE FROM rig_readme WHERE id = ? AND plc_id = ?",
            (nid, pid),
        )
        if cur.rowcount < 1:
            return "That note was not found."
    return None


def get_uptime(plc_id: str) -> dict:
    """Current uptime row for a PLC (empty defaults if none)."""
    pid = (plc_id or "").strip()
    empty = {
        "plc_id": pid,
        "is_online": 0,
        "online_since": None,
        "offline_since": None,
        "last_online_at": None,
        "last_offline_at": None,
        "last_check_at": None,
        "last_latency_ms": None,
        "current_seconds": 0,
        "last_uptime_secs": None,
        "updated_at": "",
        "uptime_label": "Uptime unknown",
    }
    if not pid:
        return empty
    with _conn() as c:
        c.row_factory = sqlite3.Row
        row = c.execute(
            "SELECT plc_id, is_online, online_since, offline_since, last_online_at, "
            "last_offline_at, last_check_at, last_latency_ms, current_seconds, "
            "last_uptime_secs, updated_at FROM plc_uptime WHERE plc_id = ?",
            (pid,),
        ).fetchone()
    if not row:
        return empty
    data = dict(row)
    online = bool(data.get("is_online"))
    since = data.get("online_since") if online else data.get("offline_since")
    start = _parse_iso(since)
    secs = (
        int(max(0, (datetime.now(timezone.utc) - start).total_seconds()))
        if start
        else int(data.get("current_seconds") or 0)
    )
    data["current_seconds"] = secs
    data["uptime_label"] = uptime_label(online=online, since=since, seconds=secs)
    return data


def list_uptime_sessions(plc_id: str, limit: int = 20) -> list[dict]:
    pid = (plc_id or "").strip()
    if not pid:
        return []
    with _conn() as c:
        c.row_factory = sqlite3.Row
        rows = c.execute(
            "SELECT id, plc_id, started_at, ended_at, duration_seconds, end_reason "
            "FROM plc_uptime_sessions WHERE plc_id = ? "
            "ORDER BY started_at DESC, id DESC LIMIT ?",
            (pid, max(1, int(limit))),
        ).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        secs = item.get("duration_seconds")
        if secs is None and not item.get("ended_at"):
            start = _parse_iso(item.get("started_at"))
            if start:
                secs = int(max(0, (datetime.now(timezone.utc) - start).total_seconds()))
        item["duration_label"] = format_duration(secs)
        out.append(item)
    return out


def list_uptime_events(plc_id: str, limit: int = 40) -> list[dict]:
    pid = (plc_id or "").strip()
    if not pid:
        return []
    with _conn() as c:
        c.row_factory = sqlite3.Row
        rows = c.execute(
            "SELECT id, plc_id, event_type, at, online, latency_ms, detail "
            "FROM plc_uptime_events WHERE plc_id = ? "
            "ORDER BY id DESC LIMIT ?",
            (pid, max(1, int(limit))),
        ).fetchall()
    return [dict(r) for r in rows]


def _open_session(c: sqlite3.Connection, plc_id: str, started_at: str) -> None:
    open_row = c.execute(
        "SELECT id FROM plc_uptime_sessions "
        "WHERE plc_id = ? AND ended_at IS NULL ORDER BY id DESC LIMIT 1",
        (plc_id,),
    ).fetchone()
    if open_row:
        return
    c.execute(
        "INSERT INTO plc_uptime_sessions (plc_id, started_at, ended_at, duration_seconds, end_reason) "
        "VALUES (?,?,NULL,NULL,'')",
        (plc_id, started_at),
    )


def _close_session(
    c: sqlite3.Connection,
    plc_id: str,
    ended_at: str,
    reason: str = "went_offline",
) -> int | None:
    open_row = c.execute(
        "SELECT id, started_at FROM plc_uptime_sessions "
        "WHERE plc_id = ? AND ended_at IS NULL ORDER BY id DESC LIMIT 1",
        (plc_id,),
    ).fetchone()
    if not open_row:
        return None
    start = _parse_iso(open_row[1])
    end = _parse_iso(ended_at) or datetime.now(timezone.utc)
    secs = int(max(0, (end - start).total_seconds())) if start else 0
    c.execute(
        "UPDATE plc_uptime_sessions "
        "SET ended_at = ?, duration_seconds = ?, end_reason = ? WHERE id = ?",
        (ended_at, secs, reason, open_row[0]),
    )
    return secs


def record_checks(rows: list[dict]) -> list[dict]:
    """Persist online/offline transitions + enrich rows with uptime fields for the UI."""
    if not rows:
        return []
    when = _now()
    enriched = []
    with _conn() as c:
        c.row_factory = sqlite3.Row
        for row in rows:
            pid = (row.get("id") or "").strip()
            if not pid:
                enriched.append(dict(row))
                continue
            online = 1 if row.get("online") else 0
            latency = row.get("latency_ms")
            checked = (row.get("checked_at") or when).strip() or when
            prev = c.execute(
                "SELECT is_online, online_since, offline_since, last_uptime_secs "
                "FROM plc_uptime WHERE plc_id = ?",
                (pid,),
            ).fetchone()
            prev_online = int(prev["is_online"]) if prev else None
            online_since = prev["online_since"] if prev else None
            offline_since = prev["offline_since"] if prev else None
            last_uptime = prev["last_uptime_secs"] if prev else None
            last_online_at = None
            last_offline_at = None
            detail = ""

            if prev_online is None:
                # First observation — start tracking from this check.
                if online:
                    online_since = checked
                    offline_since = None
                    last_online_at = checked
                    _open_session(c, pid, checked)
                    detail = "first_seen_online"
                    c.execute(
                        "INSERT INTO plc_uptime_events "
                        "(plc_id, event_type, at, online, latency_ms, detail) "
                        "VALUES (?,?,?,?,?,?)",
                        (pid, "online", checked, 1, latency, detail),
                    )
                else:
                    online_since = None
                    offline_since = checked
                    last_offline_at = checked
                    detail = "first_seen_offline"
                    c.execute(
                        "INSERT INTO plc_uptime_events "
                        "(plc_id, event_type, at, online, latency_ms, detail) "
                        "VALUES (?,?,?,?,?,?)",
                        (pid, "offline", checked, 0, latency, detail),
                    )
            elif prev_online == 0 and online == 1:
                online_since = checked
                offline_since = None
                last_online_at = checked
                _open_session(c, pid, checked)
                detail = "came_online"
                c.execute(
                    "INSERT INTO plc_uptime_events "
                    "(plc_id, event_type, at, online, latency_ms, detail) "
                    "VALUES (?,?,?,?,?,?)",
                    (pid, "online", checked, 1, latency, detail),
                )
            elif prev_online == 1 and online == 0:
                closed = _close_session(c, pid, checked, "went_offline")
                if closed is not None:
                    last_uptime = closed
                offline_since = checked
                last_offline_at = checked
                detail = "went_offline"
                c.execute(
                    "INSERT INTO plc_uptime_events "
                    "(plc_id, event_type, at, online, latency_ms, detail) "
                    "VALUES (?,?,?,?,?,?)",
                    (pid, "offline", checked, 0, latency, detail),
                )
            else:
                # Same state — heartbeat only (keep sparse: store check timestamp on state row).
                detail = "still_online" if online else "still_offline"

            since = online_since if online else offline_since
            start = _parse_iso(since)
            current_secs = (
                int(max(0, (datetime.now(timezone.utc) - start).total_seconds()))
                if start
                else 0
            )
            # Merge last_* only when this transition set them.
            prev_full = c.execute(
                "SELECT last_online_at, last_offline_at FROM plc_uptime WHERE plc_id = ?",
                (pid,),
            ).fetchone()
            if last_online_at is None and prev_full:
                last_online_at = prev_full["last_online_at"]
            if last_offline_at is None and prev_full:
                last_offline_at = prev_full["last_offline_at"]

            c.execute(
                "INSERT INTO plc_uptime ("
                "plc_id, is_online, online_since, offline_since, last_online_at, "
                "last_offline_at, last_check_at, last_latency_ms, current_seconds, "
                "last_uptime_secs, updated_at"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(plc_id) DO UPDATE SET "
                "is_online = excluded.is_online, "
                "online_since = excluded.online_since, "
                "offline_since = excluded.offline_since, "
                "last_online_at = COALESCE(excluded.last_online_at, plc_uptime.last_online_at), "
                "last_offline_at = COALESCE(excluded.last_offline_at, plc_uptime.last_offline_at), "
                "last_check_at = excluded.last_check_at, "
                "last_latency_ms = excluded.last_latency_ms, "
                "current_seconds = excluded.current_seconds, "
                "last_uptime_secs = COALESCE(excluded.last_uptime_secs, plc_uptime.last_uptime_secs), "
                "updated_at = excluded.updated_at",
                (
                    pid,
                    online,
                    online_since,
                    offline_since,
                    last_online_at,
                    last_offline_at,
                    checked,
                    latency,
                    current_secs,
                    last_uptime,
                    when,
                ),
            )
            label = uptime_label(online=bool(online), since=since, seconds=current_secs)
            enriched.append({
                **row,
                "online_since": online_since,
                "offline_since": offline_since,
                "uptime_seconds": current_secs,
                "last_uptime_secs": last_uptime,
                "uptime_label": label,
            })
    return enriched
