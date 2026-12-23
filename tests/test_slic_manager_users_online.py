import sqlite3
from pathlib import Path

from tools.slic_manager import (
    format_users_online_diagnostics,
    parse_device,
    query_users_online,
)


def _make_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            name TEXT,
            username TEXT,
            email TEXT,
            role TEXT,
            password TEXT,
            two_factor_secret TEXT,
            last_login_at TEXT
        );
        CREATE TABLE sessions (
            id TEXT PRIMARY KEY,
            user_id INTEGER,
            ip_address TEXT,
            user_agent TEXT,
            payload TEXT,
            last_activity INTEGER
        );
        """
    )
    conn.execute(
        "INSERT INTO users VALUES (1, 'Alex Tech', 'alex', 'alex@secret.local', 'Technician', 'HASH_1', '2FA_1', '2026-12-18 10:00:00')"
    )
    conn.execute(
        "INSERT INTO users VALUES (2, 'Sam Admin', 'sam', 'sam@secret.local', 'Admin', 'HASH_2', '2FA_2', '2026-12-18 09:30:00')"
    )
    now = 1_700_000_000
    # Active session 1 for Alex (most recent, on this PC)
    conn.execute(
        "INSERT INTO sessions VALUES ('s1', 1, '192.168.1.50', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0 Safari/537.36', 'SECRET_PAYLOAD_1', ?)",
        (now - 12,),
    )
    # Active session 2 for Alex (second device, iPhone)
    conn.execute(
        "INSERT INTO sessions VALUES ('s2', 1, '192.168.1.77', 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Version/17.0 Mobile/15E148 Safari/604.1', 'SECRET_PAYLOAD_2', ?)",
        (now - 90,),
    )
    # Expired session for Sam (10 minutes ago -> outside 5-min window, inside 15-min window)
    conn.execute(
        "INSERT INTO sessions VALUES ('s3', 2, '192.168.1.88', 'Mozilla/5.0 (X11; Linux x86_64; rv:120.0) Gecko/20100101 Firefox/120.0', 'SECRET_PAYLOAD_3', ?)",
        (now - 600,),
    )
    # Guest session (user_id IS NULL, recent)
    conn.execute(
        "INSERT INTO sessions VALUES ('s4', NULL, '192.168.1.99', 'Mozilla/5.0 Chrome/120.0', 'GUEST_PAYLOAD', ?)",
        (now - 5,),
    )
    conn.commit()
    conn.close()


def test_query_users_online_filters_and_sorts(tmp_path: Path) -> None:
    db = tmp_path / "database.sqlite"
    _make_db(db)
    now = 1_700_000_000

    rows, err = query_users_online(db, window_minutes=5, now=now, local_ips={"192.168.1.50"})
    assert err is None
    assert len(rows) == 2

    # Sorted by most recent activity: s1 (12 s ago) then s2 (1 min ago)
    assert rows[0].username == "alex"
    assert rows[0].is_this_pc is True
    assert rows[0].ip_display == "192.168.1.50 (this PC)"
    assert rows[0].device == "Chrome on Windows"
    assert rows[0].last_active == "12 s ago"
    assert rows[0].signed_in == "2026-12-18 10:00:00"

    assert rows[1].username == "alex"
    assert rows[1].is_this_pc is False
    assert rows[1].ip_display == "192.168.1.77"
    assert rows[1].device == "Safari on iPhone"
    assert rows[1].last_active == "1 min ago"

    # Wider window includes Sam's 10-min-old session, still excludes guest
    rows15, err15 = query_users_online(db, window_minutes=15, now=now, local_ips={"192.168.1.50"})
    assert err15 is None
    assert [r.username for r in rows15] == ["alex", "alex", "sam"]
    assert rows15[2].device == "Firefox on Linux"

    # Diagnostics output includes users, omits device text and any secrets/emails
    diag = "\n".join(format_users_online_diagnostics(rows, err, 5))
    assert "Alex Tech" in diag
    assert "192.168.1.50 (this PC)" in diag
    assert "Chrome on Windows" not in diag
    assert "Safari on iPhone" not in diag
    assert "SECRET_PAYLOAD" not in diag
    assert "HASH_1" not in diag
    assert "2FA_1" not in diag
    assert "alex@secret.local" not in diag


def test_missing_database_returns_plain_message(tmp_path: Path) -> None:
    rows, err = query_users_online(tmp_path / "missing.sqlite")
    assert rows == []
    assert err == "Portal database not found"


def test_parse_device_labels() -> None:
    assert parse_device("Mozilla/5.0 (Windows NT 10.0) Edg/120.0") == "Edge on Windows"
    assert parse_device("Mozilla/5.0 (Macintosh; Intel Mac OS X) Safari/605.1") == "Safari on macOS"
    assert parse_device("") == "Unknown"
