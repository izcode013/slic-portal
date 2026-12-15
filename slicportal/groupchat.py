"""ECS technician group chat for SLIC Portal (company staff only; SQLite, multi-browser)."""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from . import fleet

PATH = fleet.BASE_DIR / "slic_portal_groupchat.sqlite"
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._\-]{0,31}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS group_messages (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  room       TEXT NOT NULL DEFAULT 'main',
  user_name  TEXT NOT NULL,
  role       TEXT,
  body       TEXT NOT NULL,
  sent_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_group_room_id ON group_messages(room, id);
"""


def _conn() -> sqlite3.Connection:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(PATH, timeout=10)
    c.executescript(SCHEMA)
    cols = {r[1] for r in c.execute("PRAGMA table_info(group_messages)")}
    if "role" not in cols:
        c.execute("ALTER TABLE group_messages ADD COLUMN role TEXT")
    return c


def clean_name(name: str) -> str | None:
    text = " ".join((name or "").split()).strip()
    if not text or not _NAME_RE.fullmatch(text):
        return None
    return text


def post(
    user_name: str,
    body: str,
    room: str = "main",
    role: str | None = None,
) -> tuple[int | None, str | None]:
    name = clean_name(user_name)
    if not name:
        return None, "Pick a display name (letters, numbers, spaces, . _ -)."
    text = (body or "").strip()
    if not text:
        return None, "Message is empty."
    if len(text) > 4000:
        return None, "Message is too long."
    when = datetime.now(timezone.utc).isoformat(timespec="seconds")
    role_name = (role or "").strip() or None
    with _conn() as c:
        cur = c.execute(
            "INSERT INTO group_messages (room, user_name, role, body, sent_at) "
            "VALUES (?,?,?,?,?)",
            (room or "main", name, role_name, text, when),
        )
        return cur.lastrowid, None


def recent(room: str = "main", limit: int = 200, after_id: int = 0) -> list[dict]:
    with _conn() as c:
        c.row_factory = sqlite3.Row
        if after_id:
            rows = c.execute(
                "SELECT id, user_name, role, body, sent_at FROM group_messages "
                "WHERE room = ? AND id > ? ORDER BY id ASC LIMIT ?",
                (room or "main", after_id, limit),
            ).fetchall()
        else:
            rows = c.execute(
                "SELECT id, user_name, role, body, sent_at FROM ("
                "  SELECT id, user_name, role, body, sent_at FROM group_messages "
                "  WHERE room = ? ORDER BY id DESC LIMIT ?"
                ") ORDER BY id ASC",
                (room or "main", limit),
            ).fetchall()
    return [dict(r) for r in rows]


def latest_id(room: str = "main") -> int:
    with _conn() as c:
        row = c.execute(
            "SELECT MAX(id) FROM group_messages WHERE room = ?", (room or "main",),
        ).fetchone()
    return int(row[0] or 0)
