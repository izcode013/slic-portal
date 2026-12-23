import sqlite3
import subprocess
from pathlib import Path

from tools import slic_manager
from tools.slic_manager import (
    AUDIT_TABLE_MISSING,
    change_password_args,
    change_role_args,
    portal_admin_count,
    portal_has_audit_table,
    portal_roles,
    run_user_command,
)

SECRET = "N3w-Secret-Pass!"


class _Done:
    def __init__(self, returncode: int, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _capture(monkeypatch, result: _Done) -> dict:
    seen: dict = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        seen["kwargs"] = kwargs
        return result

    monkeypatch.setattr(slic_manager.subprocess, "run", fake_run)
    return seen


def test_password_goes_through_stdin_never_the_command_line(monkeypatch):
    seen = _capture(monkeypatch, _Done(0, "Password changed for sam.\n"))

    ok, message = run_user_command(change_password_args("sam"), f"{SECRET}\n{SECRET}\n", secret=SECRET)

    assert ok and message == "Password changed for sam."
    assert seen["cmd"] == ["php", "artisan", "slic:user-password", "--stdin", "--no-ansi", "--", "sam"]
    assert all(SECRET not in part for part in seen["cmd"])
    assert seen["kwargs"]["input"] == f"{SECRET}\n{SECRET}\n"
    assert "env" not in seen["kwargs"]
    assert seen["kwargs"]["capture_output"] is True
    assert "shell" not in seen["kwargs"]


def test_secret_is_masked_if_the_command_ever_echoes_it(monkeypatch):
    _capture(monkeypatch, _Done(1, f"\x1b[31mBad password {SECRET}\x1b[0m\n"))

    ok, message = run_user_command(change_password_args("sam"), f"{SECRET}\n{SECRET}\n", secret=SECRET)

    assert not ok
    assert SECRET not in message
    assert "\x1b" not in message
    assert message.startswith("Bad password")


def test_role_args_keep_the_username_positional():
    assert change_role_args("-x", "Admin") == ["slic:user-role", "--no-ansi", "--", "-x", "Admin"]


def test_missing_audit_table_error_gets_a_clear_message(monkeypatch):
    _capture(monkeypatch, _Done(1, "SQLSTATE[HY000]: General error: 1 no such table: audit_logs"))

    ok, message = run_user_command(change_role_args("sam", "Admin"))

    assert not ok and message == AUDIT_TABLE_MISSING
    assert "php artisan migrate" in message


def test_timeout_and_missing_php_are_reported(monkeypatch):
    def timeout(*_a, **_k):
        raise subprocess.TimeoutExpired("php", 60)

    monkeypatch.setattr(slic_manager.subprocess, "run", timeout)
    assert run_user_command(change_role_args("sam", "Admin"))[0] is False

    def missing(*_a, **_k):
        raise FileNotFoundError("php")

    monkeypatch.setattr(slic_manager.subprocess, "run", missing)
    ok, message = run_user_command(change_role_args("sam", "Admin"))
    assert not ok and "PHP was not found" in message


def test_roles_come_from_the_user_model():
    assert portal_roles() == ("Driller", "Technician", "Admin")


def test_roles_fall_back_when_the_model_is_missing(tmp_path: Path):
    assert portal_roles(tmp_path / "nope.php") == ("Driller", "Technician", "Admin")


def test_audit_table_and_admin_count(tmp_path: Path):
    db = tmp_path / "database.sqlite"
    assert portal_has_audit_table(db) is None
    assert portal_admin_count(db) is None

    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, role TEXT)")
    conn.executemany(
        "INSERT INTO users (username, role) VALUES (?, ?)",
        [("boss", "Admin"), ("alex", "Technician")],
    )
    conn.commit()
    conn.close()
    assert portal_has_audit_table(db) is False
    assert portal_admin_count(db) == 1

    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE audit_logs (id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.close()
    assert portal_has_audit_table(db) is True
