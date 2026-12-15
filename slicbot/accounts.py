"""User accounts and chat copies.

SQLite (the same file as the question log) is the local copy and always works.
Every account and every question with its answer is also written to TimescaleDB
and InfluxDB. A database that is down never blocks sign in or chat: the rows wait
in SQLite and are pushed on the next sync.
Only a salted password hash is stored, never the password.
"""
import hashlib
import hmac
import json
import os
import re
import sqlite3
import threading
from datetime import datetime, timezone

from . import config

USERNAME_RE = re.compile(r"[A-Za-z0-9._-]{3,32}")
MIN_PASSWORD = 8
_ITERATIONS = 200_000
_REMOTES = ("timescale", "influx")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  username      TEXT PRIMARY KEY,
  display_name  TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  role          TEXT NOT NULL,
  created_at    TEXT NOT NULL,
  last_login    TEXT
);
CREATE TABLE IF NOT EXISTS mirror_state (
  kind TEXT NOT NULL,
  key  TEXT NOT NULL,
  db   TEXT NOT NULL,
  PRIMARY KEY (kind, key, db)
);
CREATE TABLE IF NOT EXISTS user_prefs (
  username TEXT NOT NULL,
  pref_key TEXT NOT NULL,
  pref_val TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (username, pref_key)
);
"""

_sync_lock = threading.Lock()


def _conn():
    c = sqlite3.connect(config.LOG_DB)
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA)
    return c


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _remotes() -> dict:
    """The two database modules. A long-running server may hold an older copy, so reload it."""
    import importlib
    from . import influx, timescale
    out = {}
    for name, module in (("timescale", timescale), ("influx", influx)):
        if not all(hasattr(module, fn) for fn in ("find_user", "save_user", "save_chat")):
            module = importlib.reload(module)
        out[name] = module
    return out


def _key(username: str) -> str:
    return (username or "").strip().lower()


# ---------- passwords ----------
def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _ITERATIONS)
    return f"pbkdf2_sha256${_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, rounds, salt, digest = stored.split("$")
        if scheme != "pbkdf2_sha256":
            return False
        probe = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(rounds))
        return hmac.compare_digest(probe.hex(), digest)
    except (ValueError, TypeError):
        return False


def remember_token(username: str) -> str:
    """Signed value for the "stay signed in" cookie. Needs this machine's secret to forge."""
    return hmac.new(_secret(), _key(username).encode(), hashlib.sha256).hexdigest()


def _secret() -> bytes:
    path = config.BASE_DIR / ".slicbot_secret"
    try:
        raw = path.read_bytes()
        if len(raw) >= 16:
            return raw + config.APP_PASSWORD.encode()
    except OSError:
        pass
    raw = os.urandom(32)
    try:
        path.write_bytes(raw)
    except OSError:
        pass
    return raw + config.APP_PASSWORD.encode()


# ---------- lookups ----------
def _row_to_user(row) -> dict:
    return {
        "username": row["username"], "display_name": row["display_name"],
        "password_hash": row["password_hash"], "role": row["role"],
        "created_at": row["created_at"],
    }


def find_user(username: str) -> dict | None:
    """Local copy first, then TimescaleDB, then InfluxDB (an account made on another PC)."""
    key = _key(username)
    if not key:
        return None
    with _conn() as c:
        row = c.execute("SELECT * FROM users WHERE username = ?", (key,)).fetchone()
    if row:
        return _row_to_user(row)
    for name, module in _remotes().items():
        try:
            found = module.find_user(key)
        except Exception:
            found = None
        if found and found.get("role") and found.get("password_hash"):
            found["username"] = key
            found["created_at"] = found.get("created_at") or _now()
            with _conn() as c:
                c.execute(
                    "INSERT OR IGNORE INTO users (username, display_name, password_hash, role, created_at) "
                    "VALUES (?,?,?,?,?)",
                    (key, found["display_name"], found["password_hash"], found["role"], found["created_at"]),
                )
                c.execute("INSERT OR IGNORE INTO mirror_state VALUES ('user', ?, ?)", (key, name))
            return found
    return None


def check_new_account(username: str, password: str, confirm: str, role: str, roles) -> str:
    """Reason a sign up is not allowed, or blank."""
    username = (username or "").strip()
    if not USERNAME_RE.fullmatch(username):
        return "User name must be 3 to 32 letters, numbers, dots, dashes or underscores."
    if len(password or "") < MIN_PASSWORD:
        return f"Password must be at least {MIN_PASSWORD} characters."
    if password != confirm:
        return "The two passwords do not match."
    if role not in roles:
        return "Pick a role."
    if find_user(username):
        return "That user name is already taken."
    return ""


def sign_up(username: str, password: str, role: str) -> dict:
    """Save the account in SQLite, then push it to both databases in the background."""
    username = username.strip()
    user = {
        "username": _key(username), "display_name": username,
        "password_hash": hash_password(password), "role": role, "created_at": _now(),
    }
    with _conn() as c:
        c.execute(
            "INSERT INTO users (username, display_name, password_hash, role, created_at, last_login) "
            "VALUES (?,?,?,?,?,?)",
            (user["username"], user["display_name"], user["password_hash"], role,
             user["created_at"], user["created_at"]),
        )
    sync_async()
    return user


def sign_in(username: str, password: str) -> dict | None:
    user = find_user(username)
    if not user or not verify_password(password or "", user["password_hash"]):
        return None
    with _conn() as c:
        c.execute("UPDATE users SET last_login = ? WHERE username = ?", (_now(), user["username"]))
    sync_async()
    return user


# ---------- per-user preferences ----------
def get_pref(username: str, pref_key: str, default=None):
    """Read one preference for a user. JSON values are decoded automatically."""
    name = _key(username)
    if not name or not pref_key:
        return default
    with _conn() as c:
        row = c.execute(
            "SELECT pref_val FROM user_prefs WHERE username = ? AND pref_key = ?",
            (name, pref_key),
        ).fetchone()
    if not row:
        return default
    raw = row["pref_val"]
    try:
        return json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return raw if raw is not None else default


def set_pref(username: str, pref_key: str, value) -> None:
    """Save one preference for a user (JSON-encoded when not a plain string)."""
    name = _key(username)
    if not name or not pref_key:
        return
    if isinstance(value, str):
        raw = value
    else:
        raw = json.dumps(value)
    with _conn() as c:
        c.execute(
            "INSERT INTO user_prefs (username, pref_key, pref_val, updated_at) VALUES (?,?,?,?) "
            "ON CONFLICT(username, pref_key) DO UPDATE SET pref_val=excluded.pref_val, "
            "updated_at=excluded.updated_at",
            (name, pref_key, raw, _now()),
        )


# ---------- copies in TimescaleDB and InfluxDB ----------
def sync_async() -> None:
    threading.Thread(target=sync_mirrors, daemon=True).start()


def sync_mirrors(limit: int = 200) -> str:
    """Push accounts and chat rows that a database does not have yet. Returns a short status."""
    if not _sync_lock.acquire(blocking=False):
        return "busy"
    try:
        modules = _remotes()
        problems = []
        for db in _REMOTES:
            module = modules[db]
            with _conn() as c:
                users = c.execute(
                    "SELECT * FROM users WHERE username NOT IN "
                    "(SELECT key FROM mirror_state WHERE kind='user' AND db=?) LIMIT ?", (db, limit),
                ).fetchall()
            for row in users:
                err = module.save_user(_row_to_user(row))
                if err:
                    problems.append(f"{db}: {err}")
                    break
                with _conn() as c:
                    c.execute("INSERT OR IGNORE INTO mirror_state VALUES ('user', ?, ?)", (row["username"], db))
            if problems and problems[-1].startswith(db):
                continue
            with _conn() as c:
                chats = c.execute(
                    "SELECT question_id, rig_id, asked_at, conversation_id, user_name, role, machine, "
                    "question_text, answer_text, model, status FROM questions "
                    "WHERE CAST(question_id AS TEXT) NOT IN "
                    "(SELECT key FROM mirror_state WHERE kind='chat' AND db=?) "
                    "ORDER BY question_id LIMIT ?", (db, limit),
                ).fetchall()
            for r in chats:
                err = module.save_chat({
                    "question_id": r["question_id"], "rig_id": r["rig_id"], "asked_at": r["asked_at"],
                    "conversation_id": r["conversation_id"], "username": r["user_name"],
                    "role": r["role"], "machine": r["machine"], "question": r["question_text"],
                    "answer": r["answer_text"], "model": r["model"], "status": r["status"],
                })
                if err:
                    problems.append(f"{db}: {err}")
                    break
                with _conn() as c:
                    c.execute("INSERT OR IGNORE INTO mirror_state VALUES ('chat', ?, ?)",
                              (str(r["question_id"]), db))
        return "; ".join(problems) or "ok"
    finally:
        _sync_lock.release()
