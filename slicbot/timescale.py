"""Time-series log of each PLC read, in TimescaleDB.

SQLite still keeps one row per input or output change. This table keeps every
sample from a successful read, then drops rows older than the retention window.
A database that is down does not block the PLC read.
"""
import time
from datetime import datetime, timezone

from . import config

_status = "not configured"
_ready = False
_next_try = 0.0


def status() -> str:
    return _status


def history(start: datetime, end: datetime, seconds: int, tags: list[str]) -> tuple[list[tuple], str]:
    """Last numeric sample in each interval. Times come back in local time."""
    url = config.TIMESCALE_URL
    if not url:
        return [], "TimescaleDB is not configured."
    if not tags:
        return [], "Pick at least one input or output."
    seconds = max(1, min(int(seconds), 14400))
    if start.tzinfo is None:
        start = start.astimezone()
    if end.tzinfo is None:
        end = end.astimezone()
    if end < start:
        return [], "The end is before the start."
    try:
        import psycopg
        with psycopg.connect(url, connect_timeout=2) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT time_bucket(make_interval(secs => %s), time) AS bucket,
                              tag,
                              (array_agg(value_num ORDER BY time DESC))[1]
                       FROM plc_samples
                       WHERE time >= %s AND time <= %s
                         AND tag = ANY(%s)
                         AND value_num IS NOT NULL
                       GROUP BY bucket, tag
                       ORDER BY bucket, tag""",
                    (seconds, start, end, list(tags)),
                )
                rows = [
                    (bucket.astimezone(), tag, float(value))
                    for bucket, tag, value in cur.fetchall()
                ]
    except Exception as e:
        return [], f"{type(e).__name__}: {e}"
    if not rows:
        return [], "No samples in that time range."
    return rows, ""


def record(snap: dict) -> int:
    """Insert one sample per tag. Returns how many rows were written."""
    global _status, _ready, _next_try
    url = config.TIMESCALE_URL
    if not url:
        _status = "not configured"
        return 0
    if "error" in snap or not snap.get("values"):
        return 0
    if time.monotonic() < _next_try:
        return 0
    try:
        import psycopg
    except ImportError:
        _status = "psycopg is not installed"
        return 0
    when = _when(snap.get("time"))
    rows = [_row(when, tag, value) for tag, value in snap["values"].items()]
    try:
        with psycopg.connect(url, connect_timeout=2) as conn:
            if not _ready:
                _ensure(conn)
                _ready = True
            with conn.cursor() as cur:
                cur.executemany(
                    """INSERT INTO plc_samples
                       (time, tag, value_text, value_num, value_bool)
                       VALUES (%s, %s, %s, %s, %s)""",
                    rows,
                )
        days = config.TIMESCALE_RETENTION_DAYS
        _status = f"logged {len(rows)} points, kept {days} days"
        _next_try = 0.0
        return len(rows)
    except Exception as e:
        _status = f"{type(e).__name__}: {e}"
        _ready = False
        _next_try = time.monotonic() + 30
        return 0


# ---------- accounts and chat (plain tables, kept forever) ----------
_accounts_ready = False


def _accounts_conn():
    """Connection with the user and chat tables in place. Raises if the database is down."""
    global _accounts_ready
    import psycopg
    conn = psycopg.connect(config.TIMESCALE_URL, connect_timeout=2)
    if not _accounts_ready:
        with conn.cursor() as cur:
            cur.execute(
                """CREATE TABLE IF NOT EXISTS slicbot_users (
                     username      TEXT PRIMARY KEY,
                     display_name  TEXT,
                     password_hash TEXT NOT NULL,
                     role          TEXT NOT NULL,
                     created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
                   )"""
            )
            cur.execute(
                """CREATE TABLE IF NOT EXISTS slicbot_chat (
                     question_id     BIGINT NOT NULL,
                     rig_id          TEXT NOT NULL DEFAULT '',
                     asked_at        TIMESTAMPTZ,
                     conversation_id TEXT,
                     username        TEXT,
                     role            TEXT,
                     machine         TEXT,
                     question        TEXT,
                     answer          TEXT,
                     model           TEXT,
                     status          TEXT,
                     PRIMARY KEY (rig_id, question_id)
                   )"""
            )
            cur.execute(
                """CREATE INDEX IF NOT EXISTS ix_slicbot_chat_conv
                   ON slicbot_chat (conversation_id, asked_at)"""
            )
        conn.commit()
        _accounts_ready = True
    return conn


def save_user(user: dict) -> str:
    """Upsert one account. Returns "" when saved, else the reason."""
    if not config.TIMESCALE_URL:
        return "TimescaleDB is not configured."
    try:
        with _accounts_conn() as conn:
            conn.execute(
                """INSERT INTO slicbot_users (username, display_name, password_hash, role, created_at)
                   VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (username) DO UPDATE SET
                     display_name = EXCLUDED.display_name,
                     password_hash = EXCLUDED.password_hash,
                     role = EXCLUDED.role""",
                (user["username"], user["display_name"], user["password_hash"],
                 user["role"], _when(user.get("created_at"))),
            )
        return ""
    except Exception as e:
        return f"{type(e).__name__}: {e}"


def find_user(username: str) -> dict | None:
    if not config.TIMESCALE_URL:
        return None
    try:
        with _accounts_conn() as conn:
            row = conn.execute(
                """SELECT username, display_name, password_hash, role, created_at
                   FROM slicbot_users WHERE username = %s""",
                (username,),
            ).fetchone()
    except Exception:
        return None
    if not row:
        return None
    return {
        "username": row[0], "display_name": row[1] or row[0], "password_hash": row[2],
        "role": row[3], "created_at": row[4].isoformat(timespec="seconds"),
    }


def save_chat(row: dict) -> str:
    """Upsert one question and answer. Returns "" when saved, else the reason."""
    if not config.TIMESCALE_URL:
        return "TimescaleDB is not configured."
    try:
        with _accounts_conn() as conn:
            conn.execute(
                """INSERT INTO slicbot_chat
                   (question_id, rig_id, asked_at, conversation_id, username, role,
                    machine, question, answer, model, status)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (rig_id, question_id) DO UPDATE SET
                     answer = EXCLUDED.answer, status = EXCLUDED.status""",
                (row["question_id"], row.get("rig_id") or "", _when(row.get("asked_at")),
                 row.get("conversation_id"), row.get("username"), row.get("role"),
                 row.get("machine"), row.get("question"), row.get("answer"),
                 row.get("model"), row.get("status")),
            )
        return ""
    except Exception as e:
        return f"{type(e).__name__}: {e}"


def _when(text) -> datetime:
    if not text:
        return datetime.now(timezone.utc)
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return datetime.now(timezone.utc)


def _row(when: datetime, tag: str, value):
    number = None
    flag = None
    if isinstance(value, bool):
        flag = value
        number = 1.0 if value else 0.0
    else:
        try:
            number = float(value)
        except (TypeError, ValueError):
            number = None
    return (when, tag, str(value), number, flag)


def _ensure(conn) -> None:
    days = int(config.TIMESCALE_RETENTION_DAYS)
    with conn.cursor() as cur:
        cur.execute("CREATE EXTENSION IF NOT EXISTS timescaledb")
        cur.execute(
            """CREATE TABLE IF NOT EXISTS plc_samples (
                 time       TIMESTAMPTZ NOT NULL,
                 tag        TEXT NOT NULL,
                 value_text TEXT,
                 value_num  DOUBLE PRECISION,
                 value_bool BOOLEAN
               )"""
        )
        cur.execute(
            "SELECT create_hypertable('plc_samples', 'time', if_not_exists => TRUE)"
        )
        cur.execute(
            """CREATE INDEX IF NOT EXISTS ix_plc_samples_tag_time
               ON plc_samples (tag, time DESC)"""
        )
        cur.execute(
            """SELECT add_retention_policy(
                 'plc_samples', make_interval(days => %s), if_not_exists => TRUE
               )""",
            (days,),
        )
