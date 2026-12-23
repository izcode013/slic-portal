import sqlite3
from pathlib import Path

from tools.slic_manager import format_local_time, query_activity


def _make_db(path: Path, rows: int = 3, with_table: bool = True) -> None:
    conn = sqlite3.connect(path)
    if with_table:
        conn.execute(
            """
            CREATE TABLE audit_logs (
                id INTEGER PRIMARY KEY, at TEXT, user_id INTEGER, username TEXT, role TEXT,
                ip_address TEXT, action TEXT, target TEXT, details TEXT, result TEXT
            )
            """
        )
        for i in range(rows):
            conn.execute(
                "INSERT INTO audit_logs (at, username, role, ip_address, action, target, details, result) "
                "VALUES (?, ?, 'Admin', '10.0.0.5', ?, ?, '{\"secret_marker\": 1}', 'ok')",
                (f"2026-12-18 1{i}:00:00", "boss" if i % 2 == 0 else "alex", f"action_{i}", f"target_{i}"),
            )
        conn.commit()
    conn.close()


def test_activity_newest_first_with_user_filter_and_limit(tmp_path: Path) -> None:
    db = tmp_path / "database.sqlite"
    _make_db(db, rows=5)
    before = db.read_bytes()

    rows, users, err = query_activity(db)
    assert err is None
    assert users == ["alex", "boss"]
    assert [r.action for r in rows] == ["action_4", "action_3", "action_2", "action_1", "action_0"]
    assert rows[0].at_local == format_local_time("2026-12-18 14:00:00")
    assert all("secret_marker" not in repr(r) for r in rows)

    only_alex, _, _ = query_activity(db, username="alex")
    assert [r.username for r in only_alex] == ["alex", "alex"]

    limited, _, _ = query_activity(db, limit=2)
    assert len(limited) == 2

    assert db.read_bytes() == before


def test_activity_messages_instead_of_crashing(tmp_path: Path) -> None:
    rows, users, err = query_activity(tmp_path / "missing.sqlite")
    assert (rows, users, err) == ([], [], "Portal database not found")

    db = tmp_path / "database.sqlite"
    _make_db(db, with_table=False)
    _, _, err = query_activity(db)
    assert err is not None and "php artisan migrate" in err
