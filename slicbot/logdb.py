"""Question log (SQLite for the bench; same tables can move to PostgreSQL later)."""
import json
import sqlite3
from datetime import datetime, timedelta, timezone

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS questions (
  question_id     INTEGER PRIMARY KEY AUTOINCREMENT,
  conversation_id TEXT,
  rig_id          TEXT,
  user_name       TEXT,
  role            TEXT,
  asked_at        TEXT,
  machine         TEXT,
  pack_version    TEXT,
  question_text   TEXT,
  tag_snapshot    TEXT,
  answer_text     TEXT,
  status          TEXT,
  provider        TEXT,
  model           TEXT,
  prompt_version  TEXT,
  tokens_in       INTEGER,
  tokens_out      INTEGER,
  cost_usd        REAL,
  latency_ms      INTEGER,
  cache_hit       INTEGER,
  tech_notes      TEXT
);
CREATE TABLE IF NOT EXISTS conversations (
  conversation_id TEXT PRIMARY KEY,
  user_id         TEXT NOT NULL,
  role            TEXT NOT NULL,
  rig_id          TEXT,
  title           TEXT,
  created_at      TEXT NOT NULL,
  updated_at      TEXT NOT NULL,
  -- Portal chat scope: 'rig' (whole rig) or a PLC id.
  -- Future hook: merge sibling scopes (same rig, multiple plc_id) into one troubleshooting answer.
  scope           TEXT DEFAULT 'rig',
  plc_id          TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_conversations_user_role
  ON conversations (user_id, role, updated_at);
CREATE TABLE IF NOT EXISTS chat_hidden (
  conversation_id TEXT PRIMARY KEY,
  hidden_at       TEXT
);
CREATE TABLE IF NOT EXISTS feedback_review (
  question_id   INTEGER PRIMARY KEY REFERENCES questions(question_id),
  rating        TEXT,
  comment       TEXT,
  review_status TEXT DEFAULT 'new',
  real_cause    TEXT,
  fix_done      TEXT,
  downtime_min  INTEGER,
  reviewer      TEXT,
  reviewed_at   TEXT
);
-- AI calls that are not chat answers (screenshot prefill, ...). Chat usage lives in questions.
CREATE TABLE IF NOT EXISTS ai_usage (
  usage_id    INTEGER PRIMARY KEY AUTOINCREMENT,
  used_at     TEXT NOT NULL,
  provider    TEXT NOT NULL,
  model       TEXT,
  kind        TEXT,
  tokens_in   INTEGER,
  tokens_out  INTEGER,
  cost_usd    REAL
);
"""

# Client-facing SLICBOT (drillers) vs ECS Portal staff (technicians/admins).
DRILLER_ROLES = ("Driller",)
TECH_REVIEW_ROLES = ("Technician", "Admin")
_BACKFILLED = False


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _ensure_column(c: sqlite3.Connection, table: str, column: str, decl: str) -> None:
    cols = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
    if column not in cols:
        c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")


def normalize_scope(scope: str | None, plc_id: str | None = "") -> tuple[str, str]:
    """Return (scope, plc_id). scope is 'rig' or a plc id string."""
    pid = (plc_id or "").strip()
    raw = (scope or "").strip()
    if raw in ("", "rig", "whole", "whole_rig"):
        return "rig", ""
    if raw.startswith("plc:"):
        pid = raw[4:].strip() or pid
        return (pid or "rig"), pid
    # Treat any other non-empty token as a PLC id
    return raw, raw if not pid else pid


def _conn():
    global _BACKFILLED
    c = sqlite3.connect(config.LOG_DB)
    # Base tables/indexes first. Scope index is created after ALTER so legacy DBs
    # (conversations without scope) do not abort executescript mid-run.
    c.executescript(SCHEMA)
    # Logs made before the technical notes / scope columns existed get them added.
    _ensure_column(c, "questions", "tech_notes", "TEXT")
    _ensure_column(c, "questions", "scope", "TEXT DEFAULT 'rig'")
    _ensure_column(c, "questions", "plc_id", "TEXT DEFAULT ''")
    _ensure_column(c, "conversations", "scope", "TEXT DEFAULT 'rig'")
    _ensure_column(c, "conversations", "plc_id", "TEXT DEFAULT ''")
    c.execute(
        "CREATE INDEX IF NOT EXISTS idx_conversations_rig_scope "
        "ON conversations (user_id, role, rig_id, scope)"
    )
    if not _BACKFILLED:
        _backfill_conversations(c)
        _BACKFILLED = True
    return c


def _backfill_conversations(c: sqlite3.Connection) -> None:
    """Create conversations rows for legacy question threads missing one."""
    rows = c.execute(
        """
        SELECT q.conversation_id,
               MIN(q.question_id) AS first_id,
               MAX(q.asked_at) AS last_at
        FROM questions q
        WHERE q.conversation_id IS NOT NULL AND q.conversation_id != ''
          AND q.conversation_id NOT IN (SELECT conversation_id FROM conversations)
        GROUP BY q.conversation_id
        """
    ).fetchall()
    for conv_id, first_id, last_at in rows:
        first = c.execute(
            """SELECT user_name, role, COALESCE(rig_id, ''), COALESCE(question_text, ''),
                      COALESCE(asked_at, '')
               FROM questions WHERE question_id = ?""",
            (first_id,),
        ).fetchone()
        if not first:
            continue
        user_id = (first[0] or "").strip() or "unknown"
        role = (first[1] or "").strip() or "unknown"
        rig_id = first[2] or ""
        title = (first[3] or "").strip() or "(empty)"
        created = first[4] or last_at or _now()
        updated = last_at or created
        c.execute(
            """INSERT OR IGNORE INTO conversations
               (conversation_id, user_id, role, rig_id, title, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?)""",
            (conv_id, user_id, role, rig_id, title[:200], created, updated),
        )


def ensure_conversation(
    conversation_id: str,
    user_id: str,
    role: str,
    rig_id: str = "",
    title: str | None = None,
    scope: str = "rig",
    plc_id: str = "",
) -> None:
    """Create or refresh a conversation owned by user_id + role (+ optional rig/scope)."""
    conv_id = (conversation_id or "").strip()
    if not conv_id:
        return
    uid = (user_id or "").strip() or "unknown"
    role_name = (role or "").strip() or "unknown"
    sc, pid = normalize_scope(scope, plc_id)
    when = _now()
    with _conn() as c:
        row = c.execute(
            "SELECT conversation_id, title FROM conversations WHERE conversation_id = ?",
            (conv_id,),
        ).fetchone()
        if row:
            new_title = title.strip()[:200] if title and title.strip() else None
            if new_title and (not row[1] or row[1] in ("", "(empty)")):
                c.execute(
                    """UPDATE conversations
                       SET updated_at = ?, rig_id = COALESCE(NULLIF(?, ''), rig_id),
                           scope = COALESCE(NULLIF(?, ''), scope),
                           plc_id = COALESCE(NULLIF(?, ''), plc_id),
                           title = ?
                       WHERE conversation_id = ?""",
                    (when, rig_id or "", sc, pid, new_title, conv_id),
                )
            else:
                c.execute(
                    """UPDATE conversations
                       SET updated_at = ?, rig_id = COALESCE(NULLIF(?, ''), rig_id),
                           scope = COALESCE(NULLIF(?, ''), scope),
                           plc_id = COALESCE(NULLIF(?, ''), plc_id)
                       WHERE conversation_id = ?""",
                    (when, rig_id or "", sc, pid, conv_id),
                )
            return
        c.execute(
            """INSERT INTO conversations
               (conversation_id, user_id, role, rig_id, title, created_at, updated_at,
                scope, plc_id)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                conv_id,
                uid,
                role_name,
                rig_id or "",
                (title or "").strip()[:200] or "(empty)",
                when,
                when,
                sc,
                pid,
            ),
        )


def log_usage(provider: str, model: str, kind: str, tokens_in: int, tokens_out: int, cost_usd: float) -> None:
    with _conn() as c:
        c.execute(
            "INSERT INTO ai_usage (used_at, provider, model, kind, tokens_in, tokens_out, cost_usd) "
            "VALUES (?,?,?,?,?,?,?)",
            (_now(), provider, model, kind, int(tokens_in or 0), int(tokens_out or 0), float(cost_usd or 0)),
        )


def usage_summary(provider: str, days: int = 30) -> dict:
    """Tokens and estimated cost for one provider: chat answers plus other AI calls."""
    now = datetime.now(timezone.utc)
    local_midnight = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    cutoffs = {
        "today": local_midnight.astimezone(timezone.utc),
        "week": now - timedelta(days=7),
        "period": now - timedelta(days=days),
    }
    sql = (
        "SELECT kind, COUNT(*), COALESCE(SUM(tokens_in),0), COALESCE(SUM(tokens_out),0), "
        "COALESCE(SUM(cost_usd),0) FROM ("
        "  SELECT 'chat' AS kind, tokens_in, tokens_out, cost_usd FROM questions "
        "  WHERE provider = ? AND asked_at >= ?"
        "  UNION ALL "
        "  SELECT kind, tokens_in, tokens_out, cost_usd FROM ai_usage "
        "  WHERE provider = ? AND used_at >= ?"
        ") GROUP BY kind"
    )
    out: dict = {"days": days}
    with _conn() as c:
        for name, since in cutoffs.items():
            iso = since.isoformat(timespec="seconds")
            rows = c.execute(sql, (provider, iso, provider, iso)).fetchall()
            total = {"calls": 0, "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0, "by_kind": {}}
            for kind, calls, tin, tout, cost in rows:
                total["calls"] += calls
                total["tokens_in"] += tin
                total["tokens_out"] += tout
                total["cost_usd"] += cost
                total["by_kind"][kind] = {"calls": calls, "tokens": tin + tout}
            total["cost_usd"] = round(total["cost_usd"], 4)
            out[name] = total
    return out


def log_question(**f) -> int:
    f.setdefault("asked_at", _now())
    if isinstance(f.get("tag_snapshot"), (dict, list)):
        f["tag_snapshot"] = json.dumps(f["tag_snapshot"], default=str)
    conv_id = (f.get("conversation_id") or "").strip()
    user_id = (f.get("user_name") or "").strip()
    role = (f.get("role") or "").strip()
    if conv_id:
        ensure_conversation(
            conv_id,
            user_id=user_id,
            role=role,
            rig_id=f.get("rig_id") or "",
            title=f.get("question_text") or "",
            scope=f.get("scope") or "rig",
            plc_id=f.get("plc_id") or "",
        )
    cols = ",".join(f)
    with _conn() as c:
        cur = c.execute(
            f"INSERT INTO questions ({cols}) VALUES ({','.join('?' * len(f))})",
            list(f.values()),
        )
        if conv_id:
            c.execute(
                "UPDATE conversations SET updated_at = ? WHERE conversation_id = ?",
                (f.get("asked_at") or _now(), conv_id),
            )
        return cur.lastrowid


def log_feedback(question_id: int, rating: str, comment: str = ""):
    with _conn() as c:
        c.execute(
            "INSERT INTO feedback_review (question_id, rating, comment) VALUES (?,?,?) "
            "ON CONFLICT(question_id) DO UPDATE SET rating=excluded.rating, comment=excluded.comment",
            (question_id, rating, comment),
        )


def chat_list(
    user_name: str,
    limit: int = 10,
    role: str | None = None,
    rig_id: str | None = None,
    scope: str | None = None,
) -> list[dict]:
    """Newest chats for this user (+ role when given), titled from the conversation row.

    Optional rig_id / scope filter for Portal per-rig subchats.
    """
    uid = (user_name or "").strip()
    role_name = (role or "").strip() or None
    rid = (rig_id or "").strip() or None
    sc = None
    if scope is not None:
        sc, _ = normalize_scope(scope)
    with _conn() as c:
        where = [
            "c.user_id = ?",
            "c.conversation_id NOT IN (SELECT conversation_id FROM chat_hidden)",
        ]
        args: list = [uid]
        if role_name:
            where.append("c.role = ?")
            args.append(role_name)
        if rid:
            where.append("c.rig_id = ?")
            args.append(rid)
        if sc:
            where.append("COALESCE(NULLIF(c.scope, ''), 'rig') = ?")
            args.append(sc)
        args.append(limit)
        sql = f"""
            SELECT c.conversation_id, c.title, c.rig_id, c.updated_at, c.user_id, c.role,
                   COALESCE(NULLIF(c.scope, ''), 'rig') AS scope,
                   COALESCE(c.plc_id, '') AS plc_id,
                   (SELECT COUNT(*) FROM questions q
                    WHERE q.conversation_id = c.conversation_id) AS cnt
            FROM conversations c
            WHERE {' AND '.join(where)}
            ORDER BY c.updated_at DESC
            LIMIT ?
        """
        rows = c.execute(sql, args).fetchall()
        out = []
        for conv_id, title, rig, last_at, owner, owner_role, scope_v, plc, count in rows:
            out.append({
                "id": conv_id,
                "title": title or "(empty)",
                "rig_id": rig or "",
                "scope": scope_v or "rig",
                "plc_id": plc or "",
                "count": int(count or 0),
                "last_at": last_at,
                "user_id": owner or "",
                "role": owner_role or "",
            })
    return out


def find_or_create_scoped_conversation(
    *,
    user_id: str,
    role: str,
    rig_id: str,
    scope: str = "rig",
    plc_id: str = "",
) -> str:
    """Reuse the newest open conversation for this user/rig/scope, or mint a new id."""
    import uuid

    uid = (user_id or "").strip() or "unknown"
    role_name = (role or "").strip() or "unknown"
    rid = (rig_id or "").strip()
    sc, pid = normalize_scope(scope, plc_id)
    existing = chat_list(uid, limit=1, role=role_name, rig_id=rid, scope=sc)
    if existing:
        return existing[0]["id"]
    conv_id = str(uuid.uuid4())
    ensure_conversation(
        conv_id,
        user_id=uid,
        role=role_name,
        rig_id=rid,
        title="(empty)",
        scope=sc,
        plc_id=pid,
    )
    return conv_id


def count_questions_today() -> int:
    """UTC calendar-day question count (fleet summary tile)."""
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    with _conn() as c:
        row = c.execute(
            "SELECT COUNT(*) FROM questions WHERE asked_at LIKE ?",
            (f"{day}%",),
        ).fetchone()
    return int(row[0] or 0) if row else 0


def hide_conversation(conv_id: str) -> None:
    """Remove a chat from the user's history. Its rows stay in the log and both databases."""
    if not conv_id:
        return
    with _conn() as c:
        c.execute(
            "INSERT OR REPLACE INTO chat_hidden (conversation_id, hidden_at) VALUES (?, ?)",
            (conv_id, _now()),
        )


def conversation(conv_id: str, user_name: str = "", limit: int = 200, role: str | None = None):
    """Questions and answers of one chat, oldest first, so a refresh can restore it."""
    if not conv_id:
        return []
    uid = (user_name or "").strip()
    role_name = (role or "").strip() or None
    with _conn() as c:
        c.row_factory = sqlite3.Row
        if uid and role_name:
            rows = c.execute(
                """SELECT q.question_id, q.asked_at, q.question_text, q.answer_text,
                          q.tag_snapshot, q.model, q.latency_ms, q.tech_notes,
                          q.user_name, q.role, f.rating
                   FROM questions q LEFT JOIN feedback_review f USING(question_id)
                   WHERE q.conversation_id = ?
                     AND (q.user_name IS NULL OR q.user_name = '' OR q.user_name = ?)
                     AND (q.role IS NULL OR q.role = '' OR q.role = ?)
                   ORDER BY q.question_id ASC LIMIT ?""",
                (conv_id, uid, role_name, limit),
            ).fetchall()
        elif uid:
            rows = c.execute(
                """SELECT q.question_id, q.asked_at, q.question_text, q.answer_text,
                          q.tag_snapshot, q.model, q.latency_ms, q.tech_notes,
                          q.user_name, q.role, f.rating
                   FROM questions q LEFT JOIN feedback_review f USING(question_id)
                   WHERE q.conversation_id = ?
                     AND (q.user_name IS NULL OR q.user_name = '' OR q.user_name = ?)
                   ORDER BY q.question_id ASC LIMIT ?""",
                (conv_id, uid, limit),
            ).fetchall()
        else:
            rows = c.execute(
                """SELECT q.question_id, q.asked_at, q.question_text, q.answer_text,
                          q.tag_snapshot, q.model, q.latency_ms, q.tech_notes,
                          q.user_name, q.role, f.rating
                   FROM questions q LEFT JOIN feedback_review f USING(question_id)
                   WHERE q.conversation_id = ?
                   ORDER BY q.question_id ASC LIMIT ?""",
                (conv_id, limit),
            ).fetchall()
    return [dict(r) for r in rows]


def list_conversations_for_roles(
    roles: tuple[str, ...] | list[str],
    limit: int = 200,
) -> list[dict]:
    """All conversations for review (any user) filtered by role set."""
    role_list = [r for r in roles if r]
    if not role_list:
        return []
    placeholders = ",".join("?" * len(role_list))
    with _conn() as c:
        c.row_factory = sqlite3.Row
        rows = c.execute(
            f"""
            SELECT c.conversation_id, c.user_id, c.role, c.rig_id, c.title,
                   c.created_at, c.updated_at,
                   (SELECT COUNT(*) FROM questions q
                    WHERE q.conversation_id = c.conversation_id) AS turn_count
            FROM conversations c
            WHERE c.role IN ({placeholders})
            ORDER BY c.updated_at DESC
            LIMIT ?
            """,
            (*role_list, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def conversation_review(conv_id: str, limit: int = 500) -> dict | None:
    """Full conversation header + turns for portal training review."""
    if not conv_id:
        return None
    with _conn() as c:
        c.row_factory = sqlite3.Row
        header = c.execute(
            """SELECT conversation_id, user_id, role, rig_id, title, created_at, updated_at
               FROM conversations WHERE conversation_id = ?""",
            (conv_id,),
        ).fetchone()
        if not header:
            return None
        turns = c.execute(
            """SELECT q.question_id, q.asked_at, q.user_name, q.role, q.question_text,
                      q.answer_text, q.tech_notes, q.model, q.status, f.rating
               FROM questions q LEFT JOIN feedback_review f USING(question_id)
               WHERE q.conversation_id = ?
               ORDER BY q.question_id ASC LIMIT ?""",
            (conv_id, limit),
        ).fetchall()
    return {"conversation": dict(header), "turns": [dict(t) for t in turns]}


def recent_questions(limit: int = 40) -> list[dict]:
    """Newest questions from every user with their answer and technical notes, for the
    technical roles' Questions page."""
    with _conn() as c:
        c.row_factory = sqlite3.Row
        rows = c.execute(
            """SELECT question_id, asked_at, user_name, role, question_text, answer_text,
                      tech_notes, model, latency_ms, status, prompt_version
               FROM questions ORDER BY question_id DESC LIMIT ?""",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def recent(limit: int = 50):
    with _conn() as c:
        return c.execute(
            """SELECT q.question_id, q.asked_at, q.machine, q.question_text, q.model,
                      q.cost_usd, q.latency_ms, f.rating, f.comment
               FROM questions q LEFT JOIN feedback_review f USING(question_id)
               ORDER BY q.question_id DESC LIMIT ?""",
            (limit,),
        ).fetchall()
