#!/usr/bin/env python3
"""SLIC Manager — one window to start/stop/restart Portal + API services on Windows.

Replaces the many terminal windows from run_portal_web.bat / run_portal_lan.bat.
Uses only the Python standard library (tkinter). Does not bind ports itself.
Never prints or stores keys from .env.
"""
from __future__ import annotations

import json
import os
import queue
import re
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import webbrowser
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import tkinter as tk
from tkinter import messagebox, scrolledtext, ttk

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

ROOT = Path(__file__).resolve().parents[1]
PORTAL = ROOT / "portal_web"
PORTAL_DB = PORTAL / "database" / "database.sqlite"
FIREWALL_BAT = ROOT / "allow_lan_firewall.bat"
REMOVE_FIREWALL_BAT = ROOT / "remove_lan_firewall.bat"

USERS_ONLINE_REFRESH_MS = 10_000
USERS_ONLINE_WINDOWS = (1, 5, 15, 30)
ACTIVITY_LIMIT = 200
ACTIVITY_ALL_USERS = "All users"

IGNORE_DIR_NAMES = {
    "tests",
    "knowledge_base",
    "program_versions",
    "node_modules",
    "vendor",
    "__pycache__",
    ".git",
    "storage",
    "bootstrap",
    "public",
}

SECRET_ENV_KEYS = {
    "SLIC_API_TOKEN",
    "SLIC_SECRET_KEY",
    "SLIC_PUBLIC_KEY",
    "APP_KEY",
    "REVERB_APP_SECRET",
    "REVERB_APP_KEY",
    "XAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "XAI_MANAGEMENT_KEY",
    "DB_PASSWORD",
    "PASSKEYS_USER_HANDLE_SECRET",
}

LOG_KEEP = 400
LOG_SHOW = 20
HEALTH_INTERVAL_MS = 2000
AUTO_APPLY_POLL_MS = 5000
AUTO_APPLY_QUIET_S = 3.0
STOP_WAIT_S = 12.0
PORT_WAIT_S = 8.0
BATTLESHIP_RETEST_MS = 60_000

# Safe-to-display / in-memory-only keys from project-root .env (never Influx keys).
_ENV_SAFE_KEYS = {
    "SLIC_INFLUX_HOST",
    "SLIC_INFLUX_DB",
    "SLIC_API_URL",
    "SLIC_API_TOKEN",  # used in memory for API calls only; never shown
}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _now() -> float:
    return time.time()


def _iso(ts: float | None = None) -> str:
    return datetime.fromtimestamp(ts or _now(), tz=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _which(cmd: str) -> str | None:
    from shutil import which

    return which(cmd)


def find_lan_ip() -> str | None:
    try:
        out = subprocess.check_output(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "(Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway -ne $null "
                "-and $_.NetAdapter.Status -eq 'Up' } | Select-Object -First 1).IPv4Address.IPAddress",
            ],
            text=True,
            timeout=8,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        ).strip()
        return out.splitlines()[0].strip() if out.strip() else None
    except Exception:
        return None


def network_profile() -> str:
    try:
        out = subprocess.check_output(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "$p = Get-NetConnectionProfile | Where-Object { $_.IPv4Connectivity -ne 'Disconnected' } "
                "| Select-Object -First 1; if ($p) { $p.NetworkCategory }",
            ],
            text=True,
            timeout=8,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        ).strip()
        return out.splitlines()[0].strip() if out.strip() else "Unknown"
    except Exception:
        return "Unknown"


def firewall_rule_exists(name: str) -> bool:
    try:
        out = subprocess.check_output(
            ["netsh", "advfirewall", "firewall", "show", "rule", f"name={name}"],
            text=True,
            timeout=8,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        return "No rules match" not in out and "Rule Name:" in out
    except Exception:
        return False


def port_listener(port: int) -> tuple[bool, str]:
    """Return (in_use, description)."""
    try:
        out = subprocess.check_output(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f"$c = Get-NetTCPConnection -LocalPort {port} -State Listen -ErrorAction SilentlyContinue | "
                "Select-Object -First 1; if (-not $c) { 'free' } else { "
                "$p = Get-Process -Id $c.OwningProcess -ErrorAction SilentlyContinue; "
                "\"busy|$($c.OwningProcess)|$($p.ProcessName)|$($c.LocalAddress)\" }",
            ],
            text=True,
            timeout=8,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        ).strip()
        line = out.splitlines()[-1].strip() if out.strip() else "free"
        if line == "free" or not line.startswith("busy|"):
            return False, "free"
        _, pid, name, addr = (line.split("|") + ["", "", ""])[:4]
        return True, f"{name or 'unknown'} (PID {pid}) on {addr}"
    except Exception as exc:
        return False, f"check failed: {exc}"


def tcp_open(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def tcp_open_any(
    port: int,
    hosts: tuple[str, ...] = ("127.0.0.1", "::1", "localhost"),
    timeout: float = 0.75,
) -> str | None:
    """Return the first host that accepts a TCP connection on port, else None.

    Vite (and some other local servers) may bind only to IPv6 ::1 when
    'localhost' resolves that way, so 127.0.0.1 alone is not enough.
    """
    for host in hosts:
        if tcp_open(host, port, timeout=timeout):
            return host
    return None


def read_root_env_safe() -> dict[str, str]:
    """Load selected values from project-root .env. Never returns Influx key fields."""
    path = ROOT / ".env"
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    try:
        for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            if key not in _ENV_SAFE_KEYS:
                continue
            out[key] = val.strip().strip('"').strip("'")
    except OSError:
        pass
    return out


def parse_influx_endpoint(host_url: str) -> tuple[str, int, str]:
    """Return (hostname, port, base_url without trailing slash)."""
    from urllib.parse import urlparse

    raw = (host_url or "").strip().rstrip("/")
    if not raw:
        return "", 8086, ""
    if "://" not in raw:
        raw = "http://" + raw
    parsed = urlparse(raw)
    hostname = parsed.hostname or ""
    port = parsed.port or 8086
    base = f"{parsed.scheme}://{hostname}:{port}"
    return hostname, port, base


def redact_secrets(text: str, extra_secrets: list[str] | None = None) -> str:
    """Remove known secret names and any provided secret values from text."""
    out = text or ""
    for key in SECRET_ENV_KEYS:
        out = re.sub(rf"({re.escape(key)}\s*[=:]\s*)\S+", r"\1***", out, flags=re.I)
    out = re.sub(r"(Bearer\s+)\S+", r"\1***", out, flags=re.I)
    out = re.sub(r"(X-Slic-Token\s*[=:]\s*)\S+", r"\1***", out, flags=re.I)
    # InfluxQL query URLs may embed u=/p=; never show those values.
    out = re.sub(r"([?&][up]=)[^&\s\"']+", r"\1***", out, flags=re.I)
    for secret in extra_secrets or []:
        if secret and len(secret) >= 4:
            out = out.replace(secret, "***")
    return out


@dataclass
class BattleshipStep:
    key: str
    label: str
    ok: bool | None = None  # None = not run / skipped
    ms: float = 0.0
    detail: str = ""


@dataclass
class BattleshipResult:
    overall: str = "stopped"  # running | unhealthy | stopped | starting
    message: str = "Not tested yet."
    host: str = ""
    database: str = ""
    measurements: int | None = None
    api_down: bool = False
    steps: list[BattleshipStep] = field(default_factory=list)
    tested_at: str = ""

    def to_diag_lines(self) -> list[str]:
        lines = [
            "Battleship (InfluxDB):",
            f"  Overall: {self.overall} — {self.message}",
            f"  Host: {self.host or '(none)'}",
            f"  Database: {self.database or '(none)'}",
            f"  Tested at: {self.tested_at or '(never)'}",
        ]
        if self.measurements is not None:
            lines.append(f"  Measurements: {self.measurements}")
        for step in self.steps:
            if step.ok is None:
                mark = "—"
            else:
                mark = "OK" if step.ok else "FAIL"
            lines.append(
                f"  Step {step.key} ({step.label}): {mark} in {step.ms:.0f} ms"
                + (f" — {step.detail}" if step.detail else "")
            )
        return lines


def run_battleship_test() -> BattleshipResult:
    """Three-step Battleship check. Never contacts battleship with Influx keys."""
    env = read_root_env_safe()
    host_url = env.get("SLIC_INFLUX_HOST", "")
    database = env.get("SLIC_INFLUX_DB", "") or "slicone"
    api_url = (env.get("SLIC_API_URL") or "http://127.0.0.1:8510").rstrip("/")
    api_token = env.get("SLIC_API_TOKEN", "")
    hostname, port, base = parse_influx_endpoint(host_url)

    steps = [
        BattleshipStep("1", "Reachable"),
        BattleshipStep("2", "Server answers"),
        BattleshipStep("3", "Key accepted"),
    ]
    result = BattleshipResult(
        host=hostname or host_url or "(not set)",
        database=database,
        steps=steps,
        tested_at=_iso(),
    )

    # --- Step 1: DNS + TCP ---
    t0 = _now()
    if not hostname:
        steps[0].ok = False
        steps[0].ms = (_now() - t0) * 1000
        steps[0].detail = "SLIC_INFLUX_HOST is empty"
        result.overall = "unhealthy"
        result.message = (
            "Fill in SLIC_INFLUX_HOST, SLIC_INFLUX_DB, SLIC_PUBLIC_KEY and "
            "SLIC_SECRET_KEY in .env."
        )
        return result
    try:
        socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        if not tcp_open(hostname, port, timeout=5.0):
            raise OSError(f"TCP connect to {hostname}:{port} failed")
        steps[0].ok = True
        steps[0].detail = f"{hostname}:{port}"
    except OSError as exc:
        steps[0].ok = False
        steps[0].detail = redact_secrets(str(exc), [api_token])
        steps[0].ms = (_now() - t0) * 1000
        result.overall = "unhealthy"
        result.message = (
            "Can't reach battleship from this PC. Check the network, VPN and port 8086."
        )
        return result
    steps[0].ms = (_now() - t0) * 1000

    # --- Step 2: GET /ping (no key). Any HTTP reply means the path works. ---
    t1 = _now()
    try:
        req = urllib.request.Request(f"{base}/ping", method="GET")
        try:
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                status = resp.status
        except urllib.error.HTTPError as exc:
            # 4xx/5xx still prove the host answered; only no-response is a failure.
            status = exc.code
        steps[1].ok = True
        steps[1].detail = f"GET /ping → {status}"
    except Exception as exc:
        steps[1].ok = False
        steps[1].detail = redact_secrets(str(exc), [api_token])
        steps[1].ms = (_now() - t1) * 1000
        result.overall = "unhealthy"
        result.message = (
            "Can't reach battleship from this PC. Check the network, VPN and port 8086."
        )
        return result
    steps[1].ms = (_now() - t1) * 1000

    # --- Step 3: authenticated status via SLICBOT API only ---
    t2 = _now()
    if not api_health_ok(timeout=1.5):
        steps[2].ok = False
        steps[2].ms = (_now() - t2) * 1000
        steps[2].detail = "SLICBOT API not running"
        result.api_down = True
        result.overall = "unhealthy"
        result.message = (
            "The SLICBOT API is not running. Start it, then test battleship again."
        )
        return result

    try:
        req = urllib.request.Request(
            f"{api_url}/cloud/influx/status",
            method="GET",
            headers={"X-Slic-Token": api_token, "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=20.0) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
        steps[2].ms = (_now() - t2) * 1000
        if not body.get("configured", True):
            steps[2].ok = False
            steps[2].detail = "not configured"
            result.overall = "unhealthy"
            result.message = (
                "Fill in SLIC_INFLUX_HOST, SLIC_INFLUX_DB, SLIC_PUBLIC_KEY and "
                "SLIC_SECRET_KEY in .env."
            )
            return result
        if body.get("ok"):
            steps[2].ok = True
            count = body.get("measurements")
            result.measurements = int(count) if count is not None else None
            if body.get("host"):
                # Display host from API (safe); never keys.
                result.host = str(body.get("host"))
            if body.get("database"):
                result.database = str(body.get("database"))
            steps[2].detail = (
                f"{result.measurements} measurements"
                if result.measurements is not None
                else "ok"
            )
            result.overall = "running"
            meas = (
                f"{result.measurements} measurements"
                if result.measurements is not None
                else "measurements unknown"
            )
            result.message = (
                f"Connected — host {result.host}, database {result.database}, {meas}."
            )
            return result
        # configured but not ok — treat as key/permission problem
        err = redact_secrets(str(body.get("error") or "rejected"), [api_token])
        steps[2].ok = False
        steps[2].detail = err
        result.overall = "unhealthy"
        low = err.lower()
        if "401" in low or "unauthorized" in low:
            result.message = (
                "The key or secret was rejected. Check them against the access key "
                "package or ask for a new one."
            )
        elif "403" in low or "forbidden" in low:
            result.message = (
                "The server refused this PC's address. Ask whether access is limited "
                "by IP address."
            )
        else:
            result.message = (
                "The key or secret was rejected. Check them against the access key "
                "package or ask for a new one."
            )
        return result
    except urllib.error.HTTPError as exc:
        steps[2].ms = (_now() - t2) * 1000
        steps[2].ok = False
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            detail = exc.reason or ""
        steps[2].detail = redact_secrets(f"HTTP {exc.code}: {detail}", [api_token])
        result.overall = "unhealthy"
        if exc.code == 401:
            # Could be bad API token OR bad Influx key forwarded as 401 from API.
            # Prefer Influx wording when body mentions unauthorized from Influx.
            low = steps[2].detail.lower()
            if "bad token" in low or "slic_api_token" in low:
                result.message = (
                    "The SLICBOT API rejected this manager's API token. Check "
                    "SLIC_API_TOKEN in .env (never share it)."
                )
            else:
                result.message = (
                    "The key or secret was rejected. Check them against the access key "
                    "package or ask for a new one."
                )
        elif exc.code == 403:
            result.message = (
                "The server refused this PC's address. Ask whether access is limited "
                "by IP address."
            )
        else:
            result.message = redact_secrets(
                f"Battleship status check failed (HTTP {exc.code}).", [api_token]
            )
        return result
    except urllib.error.URLError as exc:
        steps[2].ms = (_now() - t2) * 1000
        steps[2].ok = False
        steps[2].detail = "SLICBOT API not reachable"
        result.api_down = True
        result.overall = "unhealthy"
        result.message = (
            "The SLICBOT API is not running. Start it, then test battleship again."
        )
        return result
    except Exception as exc:
        steps[2].ms = (_now() - t2) * 1000
        steps[2].ok = False
        steps[2].detail = redact_secrets(str(exc), [api_token])
        result.overall = "unhealthy"
        result.message = redact_secrets(f"Battleship status check failed: {exc}", [api_token])
        return result


def http_ok(url: str, timeout: float = 2.0) -> bool:
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 400
    except Exception:
        return False


def api_health_ok(timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8510/health", timeout=timeout) as resp:
            if resp.status != 200:
                return False
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
            return bool(body.get("ok"))
    except Exception:
        return False


def newest_mtime(paths: list[Path], *, ignore_names: set[str] = IGNORE_DIR_NAMES) -> float:
    newest = 0.0
    for root in paths:
        if not root.exists():
            continue
        if root.is_file():
            try:
                newest = max(newest, root.stat().st_mtime)
            except OSError:
                pass
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in ignore_names and not d.startswith(".")]
            for name in filenames:
                if name.startswith(".") or name.endswith((".pyc", ".pyo")):
                    continue
                try:
                    newest = max(newest, (Path(dirpath) / name).stat().st_mtime)
                except OSError:
                    pass
    return newest


def kill_tree(pid: int) -> None:
    if pid <= 0:
        return
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    else:
        try:
            os.kill(pid, 15)
        except OSError:
            pass


def wait_process_gone(pid: int, timeout: float = STOP_WAIT_S) -> bool:
    if pid <= 0:
        return True
    deadline = _now() + timeout
    while _now() < deadline:
        if sys.platform == "win32":
            r = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}"],
                capture_output=True,
                text=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            if str(pid) not in r.stdout:
                return True
        else:
            try:
                os.kill(pid, 0)
            except OSError:
                return True
        time.sleep(0.25)
    return False


def wait_port_free(port: int, timeout: float = PORT_WAIT_S) -> bool:
    deadline = _now() + timeout
    while _now() < deadline:
        busy, _ = port_listener(port)
        if not busy:
            return True
        time.sleep(0.25)
    return False


# ---------------------------------------------------------------------------
# Leftover process detection & safe cleanup
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProcInfo:
    pid: int
    ppid: int
    name: str
    cmdline: str
    port: int | None = None

    @property
    def label(self) -> str:
        base = self.name[:-4] if self.name.lower().endswith(".exe") else self.name
        return f"{base or 'unknown'} (PID {self.pid})"


@dataclass
class CleanupResult:
    killed: list[ProcInfo] = field(default_factory=list)
    foreign: list[ProcInfo] = field(default_factory=list)
    still_busy: list[tuple[int, str]] = field(default_factory=list)
    other_managers: list[ProcInfo] = field(default_factory=list)

    def format_summary(self, prefix: str = "Stopped.") -> str:
        parts = [prefix]
        if self.killed:
            noun = "process" if len(self.killed) == 1 else "processes"
            who = ", ".join(p.label for p in self.killed)
            parts.append(f"Also ended {len(self.killed)} leftover {noun}: {who}.")
        if self.foreign:
            who = ", ".join(
                f"{p.label} on port {p.port}" if p.port else p.label for p in self.foreign
            )
            parts.append(f"Left foreign process alone: {who}.")
        if self.still_busy:
            who = ", ".join(f"port {port} ({desc})" for port, desc in self.still_busy)
            parts.append(f"Still busy: {who}.")
        return " ".join(parts)


def _own_pids() -> tuple[int, int]:
    return os.getpid(), os.getppid()


def is_another_manager(
    proc: ProcInfo,
    *,
    own_pid: int | None = None,
    own_ppid: int | None = None,
) -> bool:
    """True when proc is a different SLIC Manager window (never killed silently)."""
    me, parent = _own_pids()
    if own_pid is not None:
        me = own_pid
    if own_ppid is not None:
        parent = own_ppid
    if proc.pid <= 0 or proc.pid in (me, parent):
        return False
    cmd = (proc.cmdline or "").lower().replace("/", "\\")
    return "slic_manager.py" in cmd


def _matches_service_command(cmd_low: str, service_key: str | None) -> bool:
    """Check whether a lowercased command line matches one of our service commands."""
    is_php = "php" in cmd_low
    patterns: dict[str, bool] = {
        "api": ("uvicorn" in cmd_low and "slicbot_api:app" in cmd_low)
        or "slicbot_api.py" in cmd_low,
        "web": is_php
        and (
            "artisan serve" in cmd_low
            or (" -s " in cmd_low and "portal_web" in cmd_low and "server.php" in cmd_low)
        ),
        "reverb": is_php and "artisan reverb:start" in cmd_low,
        "queue": is_php
        and ("artisan queue:listen" in cmd_low or "artisan queue:work" in cmd_low),
        "watch": is_php and "artisan slic:watch-rigs" in cmd_low,
        "vite": "portal_web" in cmd_low and "vite" in cmd_low,
    }
    if service_key is not None:
        return patterns.get(service_key, False)
    return any(patterns.values())


def process_belongs_to_project(
    proc: ProcInfo,
    *,
    service_key: str | None = None,
    root: Path = ROOT,
    own_pid: int | None = None,
    own_ppid: int | None = None,
) -> bool:
    """Decide whether a process is safe to end because it belongs to this project.

    Never returns True for this Manager, its parent, another SLIC Manager window,
    or any foreign process (even if it holds one of our ports).
    """
    me, parent = _own_pids()
    if own_pid is not None:
        me = own_pid
    if own_ppid is not None:
        parent = own_ppid
    if proc.pid <= 0 or proc.pid in (me, parent):
        return False
    cmd = (proc.cmdline or "").strip()
    if not cmd:
        return False
    cmd_low = cmd.lower().replace("/", "\\")
    if "slic_manager.py" in cmd_low:
        return False

    if _matches_service_command(cmd_low, service_key):
        return True

    # A process listening on one of our ports whose command line runs from this project folder.
    root_low = str(root).lower().replace("/", "\\").rstrip("\\")
    if proc.port is not None and root_low and root_low in cmd_low:
        return True

    return False


def _query_processes_ps(ps_script: str) -> list[ProcInfo]:
    """Run a small PowerShell query that prints JSON objects {pid, ppid, name, cmd, port?}."""
    if sys.platform != "win32":
        return []
    try:
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", ps_script],
            text=True,
            timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,
        ).strip()
    except Exception:
        return []
    if not out:
        return []
    try:
        raw = json.loads(out)
    except json.JSONDecodeError:
        return []
    items = raw if isinstance(raw, list) else [raw]
    result: list[ProcInfo] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            pid = int(item.get("pid") or 0)
            ppid = int(item.get("ppid") or 0)
        except (TypeError, ValueError):
            continue
        if pid <= 0:
            continue
        port_val = item.get("port")
        port = int(port_val) if isinstance(port_val, int) and port_val > 0 else None
        result.append(
            ProcInfo(
                pid=pid,
                ppid=ppid,
                name=str(item.get("name") or ""),
                cmdline=str(item.get("cmd") or ""),
                port=port,
            )
        )
    return result


def port_listeners_info(ports: list[int]) -> list[ProcInfo]:
    """Return ProcInfo for processes currently listening on any of `ports`."""
    clean = sorted({int(p) for p in ports if p and p > 0})
    if not clean:
        return []
    port_list = ",".join(str(p) for p in clean)
    script = (
        f"$ports = @({port_list}); "
        "$conns = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | "
        "Where-Object { $ports -contains $_.LocalPort }; "
        "$seen = @{}; $out = @(); "
        "foreach ($c in $conns) { "
        "  $k = \"$($c.LocalPort):$($c.OwningProcess)\"; if ($seen.ContainsKey($k)) { continue }; $seen[$k] = $true; "
        "  $p = Get-CimInstance Win32_Process -Filter \"ProcessId=$($c.OwningProcess)\" -ErrorAction SilentlyContinue; "
        "  $out += [pscustomobject]@{ pid=[int]$c.OwningProcess; ppid=[int]($p.ParentProcessId); "
        "    name=[string]($p.Name); cmd=[string]($p.CommandLine); port=[int]$c.LocalPort } "
        "}; "
        "if ($out.Count -gt 0) { $out | ConvertTo-Json -Compress }"
    )
    return _query_processes_ps(script)


def list_runtime_processes() -> list[ProcInfo]:
    """Return ProcInfo for running php/python/node processes (for workers and other Managers)."""
    script = (
        "$names = @('php.exe','python.exe','pythonw.exe','node.exe'); "
        "$procs = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | "
        "Where-Object { $names -contains $_.Name.ToLower() }; "
        "$out = foreach ($p in $procs) { "
        "  [pscustomobject]@{ pid=[int]$p.ProcessId; ppid=[int]$p.ParentProcessId; "
        "    name=[string]$p.Name; cmd=[string]$p.CommandLine; port=$null } "
        "}; "
        "if ($out) { @($out) | ConvertTo-Json -Compress }"
    )
    return _query_processes_ps(script)


def find_leftover_port_holders(
    keys: list[str], *, root: Path = ROOT
) -> tuple[list[ProcInfo], list[ProcInfo]]:
    """Inspect service ports for `keys`; return (project_leftovers, foreign_holders)."""
    port_to_key: dict[int, str] = {}
    for d in SERVICE_DEFS:
        if d.key in keys and d.port is not None:
            port_to_key[d.port] = d.key
    if not port_to_key:
        return [], []
    listeners = port_listeners_info(list(port_to_key.keys()))
    project: list[ProcInfo] = []
    foreign: list[ProcInfo] = []
    seen_pids: set[int] = set()
    for proc in listeners:
        if proc.pid in seen_pids:
            continue
        seen_pids.add(proc.pid)
        skey = port_to_key.get(proc.port or 0)
        if process_belongs_to_project(proc, service_key=skey, root=root):
            project.append(proc)
        else:
            foreign.append(proc)
    return project, foreign


def cleanup_leftovers(keys: list[str], *, root: Path = ROOT) -> CleanupResult:
    """Clean up leftover project processes for `keys` (ports + queue/watch workers).

    Never kills foreign processes or another SLIC Manager window.
    """
    res = CleanupResult()
    project_port_procs, foreign_procs = find_leftover_port_holders(keys, root=root)
    res.foreign.extend(foreign_procs)

    to_kill: dict[int, ProcInfo] = {p.pid: p for p in project_port_procs}
    affected_ports: set[int] = {p.port for p in project_port_procs if p.port}

    # Also check worker/watcher processes (no port) and any other SLIC Manager windows.
    worker_keys = [k for k in keys if k in ("queue", "watch")]
    runtimes = list_runtime_processes()
    for proc in runtimes:
        if is_another_manager(proc):
            res.other_managers.append(proc)
            continue
        if proc.pid in to_kill:
            continue
        if worker_keys and any(
            process_belongs_to_project(proc, service_key=wk, root=root) for wk in worker_keys
        ):
            to_kill[proc.pid] = proc

    for proc in to_kill.values():
        kill_tree(proc.pid)
        res.killed.append(proc)

    for port in sorted(affected_ports):
        if not wait_port_free(port, timeout=5.0):
            _, desc = port_listener(port)
            res.still_busy.append((port, desc))

    return res


# ---------------------------------------------------------------------------
# Service model
# ---------------------------------------------------------------------------


@dataclass
class ServiceDef:
    key: str
    title: str
    port: int | None
    cwd: Path
    # mode: "local" | "network" | "both"
    modes: set[str]
    build_command: Callable[["ManagerState"], list[str]]
    health: Callable[["ManagerState"], tuple[str, str]]  # (status, detail)
    watch_paths: list[Path] = field(default_factory=list)
    # restart group tags used by Apply changes
    tags: set[str] = field(default_factory=set)


@dataclass
class ServiceRuntime:
    process: subprocess.Popen | None = None
    pid: int = 0
    started_at: float | None = None
    log: list[str] = field(default_factory=list)
    status: str = "stopped"  # stopped | starting | running | unhealthy
    detail: str = ""
    last_exit: str = ""


class ManagerState:
    def __init__(self) -> None:
        self.mode = "local"  # local | network
        self.lan_ip: str | None = None
        self.services: dict[str, ServiceRuntime] = {}
        self.lock = threading.Lock()

    def env_for_mode(self) -> dict[str, str]:
        env = os.environ.copy()
        # Never copy nothing — just ensure we don't inject secrets from files.
        if self.mode == "network":
            ip = self.lan_ip or find_lan_ip() or "127.0.0.1"
            self.lan_ip = ip
            env["APP_URL"] = f"http://{ip}:8000"
            env["APP_DEBUG"] = "false"
            env["SLIC_LAN_MODE"] = "1"
            env["SERVER_HOST"] = "0.0.0.0"
            env["REVERB_SERVER_HOST"] = "0.0.0.0"
            env["REVERB_HOST"] = ip
            env["REVERB_PORT"] = "8080"
            env["REVERB_SCHEME"] = "http"
            env["VITE_REVERB_HOST"] = ip
            env["VITE_REVERB_PORT"] = "8080"
            env["VITE_REVERB_SCHEME"] = "http"
        else:
            env.pop("SLIC_LAN_MODE", None)
            # Leave user's shell/env alone for local; artisan serve uses localhost.
            env.setdefault("APP_URL", "http://127.0.0.1:8000")
            env.setdefault("REVERB_HOST", "localhost")
            env.setdefault("REVERB_PORT", "8080")
            env.setdefault("REVERB_SCHEME", "http")
            env.setdefault("VITE_REVERB_HOST", "localhost")
            env.setdefault("VITE_REVERB_PORT", "8080")
            env.setdefault("VITE_REVERB_SCHEME", "http")
        return env


def _cmd_api(state: ManagerState) -> list[str]:
    py = sys.executable or "python"
    return [
        py,
        "-m",
        "uvicorn",
        "slicbot_api:app",
        "--host",
        "127.0.0.1",
        "--port",
        "8510",
    ]


def _cmd_web(state: ManagerState) -> list[str]:
    host = "0.0.0.0" if state.mode == "network" else "127.0.0.1"
    return ["php", "artisan", "serve", f"--host={host}", "--port=8000"]


def _cmd_reverb(state: ManagerState) -> list[str]:
    host = "0.0.0.0" if state.mode == "network" else "0.0.0.0"
    return ["php", "artisan", "reverb:start", f"--host={host}", "--port=8080"]


def _cmd_queue(state: ManagerState) -> list[str]:
    # Must be > AskSlicbot::$timeout (330) and < DB_QUEUE_RETRY_AFTER (400).
    return ["php", "artisan", "queue:listen", "--tries=1", "--timeout=340"]


def _cmd_watch(state: ManagerState) -> list[str]:
    return ["php", "artisan", "slic:watch"]


def _cmd_vite(state: ManagerState) -> list[str]:
    # npm.cmd on Windows
    npm = "npm.cmd" if sys.platform == "win32" else "npm"
    return [npm, "run", "dev"]


def _health_api(state: ManagerState) -> tuple[str, str]:
    rt = state.services["api"]
    if rt.process is None:
        return "stopped", "not started"
    if rt.process.poll() is not None:
        return "stopped", f"exited ({rt.process.returncode})"
    if api_health_ok():
        return "running", "/health ok"
    return "unhealthy", "process up, /health failed"


def _health_web(state: ManagerState) -> tuple[str, str]:
    rt = state.services["web"]
    if rt.process is None:
        return "stopped", "not started"
    if rt.process.poll() is not None:
        return "stopped", f"exited ({rt.process.returncode})"
    url = "http://127.0.0.1:8000/up"
    if http_ok(url):
        return "running", "/up ok"
    return "unhealthy", "process up, /up failed"


def _health_reverb(state: ManagerState) -> tuple[str, str]:
    rt = state.services["reverb"]
    if rt.process is None:
        return "stopped", "not started"
    if rt.process.poll() is not None:
        return "stopped", f"exited ({rt.process.returncode})"
    if tcp_open("127.0.0.1", 8080):
        return "running", "TCP 8080 open"
    return "unhealthy", "process up, port 8080 closed"


def _health_process(key: str) -> Callable[[ManagerState], tuple[str, str]]:
    def check(state: ManagerState) -> tuple[str, str]:
        rt = state.services[key]
        if rt.process is None:
            return "stopped", "not started"
        if rt.process.poll() is not None:
            return "stopped", f"exited ({rt.process.returncode})"
        return "running", f"PID {rt.pid}"

    return check


def _health_vite(state: ManagerState) -> tuple[str, str]:
    rt = state.services["vite"]
    if rt.process is None:
        return "stopped", "not started"
    if rt.process.poll() is not None:
        return "stopped", f"exited ({rt.process.returncode})"
    answered = tcp_open_any(5173)
    if answered:
        return "running", f"TCP 5173 open on {answered}"
    return "unhealthy", "process up, port 5173 closed (tried 127.0.0.1, ::1, localhost)"


SERVICE_DEFS: list[ServiceDef] = [
    ServiceDef(
        key="api",
        title="SLICBOT API",
        port=8510,
        cwd=ROOT,
        modes={"local", "network"},
        build_command=_cmd_api,
        health=_health_api,
        watch_paths=[ROOT / "slicbot", ROOT / "slicbot_api.py"],
        tags={"api", "python"},
    ),
    ServiceDef(
        key="web",
        title="Web server",
        port=8000,
        cwd=PORTAL,
        modes={"local", "network"},
        build_command=_cmd_web,
        health=_health_web,
        watch_paths=[],  # PHP web serve needs nothing on code change
        tags={"web"},
    ),
    ServiceDef(
        key="reverb",
        title="Live updates",
        port=8080,
        cwd=PORTAL,
        modes={"local", "network"},
        build_command=_cmd_reverb,
        health=_health_reverb,
        watch_paths=[PORTAL / "app", PORTAL / "routes", PORTAL / "config"],
        tags={"php", "reverb"},
    ),
    ServiceDef(
        key="queue",
        title="Queue",
        port=None,
        cwd=PORTAL,
        modes={"local", "network"},
        build_command=_cmd_queue,
        health=_health_process("queue"),
        watch_paths=[PORTAL / "app", PORTAL / "routes", PORTAL / "config"],
        tags={"php", "queue"},
    ),
    ServiceDef(
        key="watch",
        title="Watcher",
        port=None,
        cwd=PORTAL,
        modes={"local", "network"},
        build_command=_cmd_watch,
        health=_health_process("watch"),
        watch_paths=[PORTAL / "app", PORTAL / "routes", PORTAL / "config"],
        tags={"php", "watch"},
    ),
    ServiceDef(
        key="vite",
        title="Vite dev server",
        port=5173,
        cwd=PORTAL,
        modes={"local"},
        build_command=_cmd_vite,
        health=_health_vite,
        watch_paths=[],
        tags={"vite"},
    ),
]


# ---------------------------------------------------------------------------
# Process runner
# ---------------------------------------------------------------------------


class ServiceController:
    def __init__(self, state: ManagerState, ui_queue: queue.Queue) -> None:
        self.state = state
        self.ui_queue = ui_queue
        for d in SERVICE_DEFS:
            state.services[d.key] = ServiceRuntime()

    def _append_log(self, key: str, line: str) -> None:
        rt = self.state.services[key]
        text = line.rstrip("\r\n")
        if not text:
            return
        rt.log.append(text)
        if len(rt.log) > LOG_KEEP:
            del rt.log[: len(rt.log) - LOG_KEEP]
        self.ui_queue.put(("log", key, text))

    def _reader(self, key: str, stream) -> None:
        try:
            for raw in iter(stream.readline, ""):
                self._append_log(key, raw)
        except Exception as exc:
            self._append_log(key, f"[log reader error] {exc}")
        finally:
            try:
                stream.close()
            except Exception:
                pass

    def start(self, key: str) -> str | None:
        d = next(s for s in SERVICE_DEFS if s.key == key)
        if self.state.mode not in d.modes:
            return f"{d.title} is not used in this mode."
        rt = self.state.services[key]
        if rt.process is not None and rt.process.poll() is None:
            return None  # already running

        if d.port is not None:
            busy, who = port_listener(d.port)
            if busy:
                return f"Port {d.port} is already in use by {who}. Stop that process first."

        cmd = d.build_command(self.state)
        env = self.state.env_for_mode()
        creation = 0
        if sys.platform == "win32":
            creation = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW

        self._append_log(key, f"[{_iso()}] starting: {' '.join(cmd)}")
        rt.status = "starting"
        rt.detail = "starting…"
        self.ui_queue.put(("status", key))

        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(d.cwd),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creation,
            )
        except FileNotFoundError as exc:
            rt.status = "stopped"
            rt.detail = f"command not found: {exc}"
            self._append_log(key, f"[error] {rt.detail}")
            self.ui_queue.put(("status", key))
            return rt.detail
        except Exception as exc:
            rt.status = "stopped"
            rt.detail = str(exc)
            self._append_log(key, f"[error] {exc}")
            self.ui_queue.put(("status", key))
            return str(exc)

        rt.process = proc
        rt.pid = proc.pid or 0
        rt.started_at = _now()
        rt.last_exit = ""
        threading.Thread(target=self._reader, args=(key, proc.stdout), daemon=True).start()
        self.ui_queue.put(("status", key))
        return None

    def stop(self, key: str, *, wait: bool = True) -> str | None:
        rt = self.state.services[key]
        d = next(s for s in SERVICE_DEFS if s.key == key)
        if rt.process is None or rt.process.poll() is not None:
            rt.process = None
            rt.pid = 0
            rt.started_at = None
            rt.status = "stopped"
            rt.detail = "stopped"
            self.ui_queue.put(("status", key))
            return None

        pid = rt.pid or rt.process.pid or 0
        self._append_log(key, f"[{_iso()}] stopping PID {pid}…")
        kill_tree(pid)
        if wait:
            if not wait_process_gone(pid):
                msg = f"{d.title}: process {pid} did not exit in time."
                self._append_log(key, f"[error] {msg}")
                return msg
            if d.port is not None and not wait_port_free(d.port):
                busy, who = port_listener(d.port)
                msg = f"{d.title}: port {d.port} still in use after stop ({who})."
                self._append_log(key, f"[error] {msg}")
                return msg

        rt.process = None
        rt.pid = 0
        rt.started_at = None
        rt.status = "stopped"
        rt.detail = "stopped"
        self.ui_queue.put(("status", key))
        return None

    def restart(self, key: str) -> str | None:
        err = self.stop(key, wait=True)
        if err:
            return err
        return self.start(key)

    def stop_all(self) -> list[str]:
        errors = []
        for d in reversed(SERVICE_DEFS):
            if self.state.mode not in d.modes:
                continue
            err = self.stop(d.key)
            if err:
                errors.append(err)
        return errors

    def start_all(self) -> list[str]:
        errors = []
        order = ["api", "reverb", "queue", "watch", "web", "vite"]
        for key in order:
            d = next(s for s in SERVICE_DEFS if s.key == key)
            if self.state.mode not in d.modes:
                continue
            err = self.start(key)
            if err:
                errors.append(err)
        return errors

    def refresh_health(self) -> None:
        for d in SERVICE_DEFS:
            if self.state.mode not in d.modes:
                rt = self.state.services[d.key]
                if rt.process is None:
                    rt.status = "stopped"
                    rt.detail = "hidden in this mode"
                continue
            rt = self.state.services[d.key]
            status, detail = d.health(self.state)
            # If we just started, allow a brief starting window.
            if (
                rt.process is not None
                and rt.process.poll() is None
                and status == "unhealthy"
                and rt.started_at
                and (_now() - rt.started_at) < 6
            ):
                status, detail = "starting", "waiting for health…"
            if status == "stopped" and rt.process is not None and rt.process.poll() is not None:
                if not rt.last_exit:
                    rt.last_exit = f"exited {_iso()} code {rt.process.returncode}"
                    self._append_log(d.key, f"[{_iso()}] process exited ({rt.process.returncode})")
                    # Dump last lines into detail for the row.
                    tail = "\n".join(rt.log[-LOG_SHOW:])
                    if tail:
                        self._append_log(d.key, "--- last log lines ---")
                detail = rt.last_exit or detail
                rt.process = None
                rt.pid = 0
                rt.started_at = None
            rt.status = status
            rt.detail = detail
            self.ui_queue.put(("status", d.key))


# ---------------------------------------------------------------------------
# Apply changes
# ---------------------------------------------------------------------------


class ApplyEngine:
    def __init__(self, controller: ServiceController, state: ManagerState) -> None:
        self.controller = controller
        self.state = state
        self.last_change_seen = 0.0
        self._pending_snapshot: dict[str, float] = {}

    def env_mtimes(self) -> float:
        return newest_mtime([ROOT / ".env", PORTAL / ".env"])

    def python_mtimes(self) -> float:
        return newest_mtime([ROOT / "slicbot", ROOT / "slicbot_api.py"])

    def php_mtimes(self) -> float:
        return newest_mtime([PORTAL / "app", PORTAL / "routes", PORTAL / "config"])

    def resources_mtimes(self) -> float:
        return newest_mtime([PORTAL / "resources"])

    def pending_for(self, key: str) -> bool:
        rt = self.state.services[key]
        if not rt.started_at:
            return False
        d = next(s for s in SERVICE_DEFS if s.key == key)
        env_m = self.env_mtimes()
        if env_m > rt.started_at:
            return True
        if "python" in d.tags and self.python_mtimes() > rt.started_at:
            return True
        if "php" in d.tags and self.php_mtimes() > rt.started_at:
            return True
        if key == "vite" and self.state.mode == "local" and self.resources_mtimes() > rt.started_at:
            # Vite hot-reloads; badge only if we want awareness — spec says do nothing.
            return False
        return False

    def any_pending(self) -> bool:
        return any(self.pending_for(d.key) for d in SERVICE_DEFS if self.state.mode in d.modes)

    def apply(self) -> str:
        restarted: list[str] = []
        rebuilt = False
        errors: list[str] = []

        env_m = self.env_mtimes()
        py_m = self.python_mtimes()
        php_m = self.php_mtimes()
        res_m = self.resources_mtimes()

        # .env → restart everything that is running / belongs in this mode
        if any(
            (self.state.services[d.key].started_at or 0) < env_m
            for d in SERVICE_DEFS
            if self.state.mode in d.modes and self.state.services[d.key].started_at
        ):
            for key in ["api", "reverb", "queue", "watch", "web", "vite"]:
                d = next(s for s in SERVICE_DEFS if s.key == key)
                if self.state.mode not in d.modes:
                    continue
                if self.state.services[key].started_at:
                    err = self.controller.restart(key)
                    if err:
                        errors.append(err)
                    else:
                        restarted.append(d.title)
            if self.state.mode == "network":
                ok, msg = self._build_assets()
                rebuilt = ok
                if not ok:
                    errors.append(msg)
            summary = self._summary(restarted, rebuilt, errors)
            return summary

        # Python → API
        api_rt = self.state.services["api"]
        if api_rt.started_at and py_m > api_rt.started_at:
            err = self.controller.restart("api")
            if err:
                errors.append(err)
            else:
                restarted.append("API")

        # PHP → queue, watcher, live updates (not web)
        for key, label in (("queue", "queue"), ("watch", "watcher"), ("reverb", "live updates")):
            rt = self.state.services[key]
            if rt.started_at and php_m > rt.started_at:
                err = self.controller.restart(key)
                if err:
                    errors.append(err)
                else:
                    restarted.append(label)

        # Resources
        if self.state.mode == "network":
            # Rebuild if resources newer than any running portal-side start, or simply if newer than last build marker.
            # Use web started_at as a proxy for "assets last applied", else always rebuild when pending.
            web_rt = self.state.services["web"]
            marker = web_rt.started_at or 0
            if res_m > marker:
                ok, msg = self._build_assets()
                rebuilt = ok
                if not ok:
                    errors.append(msg)
        # local mode: Vite handles it — do nothing

        if not restarted and not rebuilt and not errors:
            return "No changes needed."
        return self._summary(restarted, rebuilt, errors)

    def _build_assets(self) -> tuple[bool, str]:
        hot = PORTAL / "public" / "hot"
        if hot.exists():
            try:
                hot.unlink()
            except OSError as exc:
                return False, f"Could not remove public/hot: {exc}"
        env = self.state.env_for_mode()
        npm = "npm.cmd" if sys.platform == "win32" else "npm"
        creation = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        try:
            r = subprocess.run(
                [npm, "run", "build"],
                cwd=str(PORTAL),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=600,
                creationflags=creation,
            )
        except Exception as exc:
            return False, f"Asset build failed: {exc}"
        # Pipe a short note into web log
        self.controller._append_log("web", f"[{_iso()}] npm run build exit {r.returncode}")
        if r.returncode != 0:
            tail = (r.stderr or r.stdout or "").strip().splitlines()[-10:]
            return False, "Asset build failed:\n" + "\n".join(tail)
        return True, "ok"

    @staticmethod
    def _summary(restarted: list[str], rebuilt: bool, errors: list[str]) -> str:
        parts = []
        if restarted:
            parts.append("Restarted: " + ", ".join(restarted) + ".")
        if rebuilt:
            parts.append("Rebuilt assets.")
        if errors:
            parts.append("Errors: " + " | ".join(errors))
        return " ".join(parts) if parts else "No changes needed."


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------


DOT = {"stopped": "#c0392b", "starting": "#f39c12", "running": "#27ae60", "unhealthy": "#f39c12"}


# ---------------------------------------------------------------------------
# Users online (read-only view of portal_web/database/database.sqlite)
# ---------------------------------------------------------------------------


@dataclass
class OnlineUserRow:
    name: str
    username: str
    role: str
    ip_address: str
    is_this_pc: bool
    device: str
    last_activity: int
    last_active: str
    signed_in: str

    @property
    def ip_display(self) -> str:
        if not self.ip_address:
            return "—"
        return f"{self.ip_address} (this PC)" if self.is_this_pc else self.ip_address


def parse_device(user_agent: str | None) -> str:
    """Turn a raw User-Agent string into a short plain label like 'Chrome on Windows'."""
    ua = (user_agent or "").strip()
    if not ua:
        return "Unknown"

    if "Edg/" in ua or "EdgA/" in ua or "EdgiOS/" in ua or "Edge/" in ua:
        browser = "Edge"
    elif "OPR/" in ua or "Opera" in ua:
        browser = "Opera"
    elif "Firefox/" in ua or "FxiOS/" in ua:
        browser = "Firefox"
    elif "Chrome/" in ua or "CriOS/" in ua:
        browser = "Chrome"
    elif "Safari/" in ua:
        browser = "Safari"
    else:
        browser = "Browser"

    if "iPhone" in ua:
        os_name = "iPhone"
    elif "iPad" in ua:
        os_name = "iPad"
    elif "Android" in ua:
        os_name = "Android"
    elif "Windows" in ua:
        os_name = "Windows"
    elif "Macintosh" in ua or "Mac OS X" in ua:
        os_name = "macOS"
    elif "Linux" in ua:
        os_name = "Linux"
    else:
        os_name = ""

    return f"{browser} on {os_name}" if os_name else browser


def format_ago(last_activity: int | float | None, now: float | None = None) -> str:
    if last_activity is None:
        return "—"
    cur = time.time() if now is None else now
    diff = max(0, int(cur - float(last_activity)))
    if diff < 60:
        return f"{diff} s ago"
    if diff < 3600:
        return f"{diff // 60} min ago"
    return f"{diff // 3600} h ago"


def format_signed_in(last_login_at: str | None) -> str:
    text = (str(last_login_at) if last_login_at is not None else "").strip()
    if not text:
        return "—"
    return text.replace("T", " ")[:19]


def query_users_online(
    db_path: Path = PORTAL_DB,
    window_minutes: int = 5,
    *,
    now: float | None = None,
    local_ips: set[str] | None = None,
) -> tuple[list[OnlineUserRow], str | None]:
    """Read active signed-in sessions from the portal SQLite DB (read-only, never writes or locks).

    Never selects payload, password hashes, 2FA secrets, or e-mail addresses.
    """
    if not db_path.is_file():
        return [], "Portal database not found"

    cur_time = time.time() if now is None else now
    cutoff = int(cur_time - max(1, int(window_minutes)) * 60)
    own_ips = {"127.0.0.1", "::1", "localhost"}
    if local_ips is None:
        lan = find_lan_ip()
        if lan:
            own_ips.add(lan)
    else:
        own_ips.update(local_ips)

    uri = f"{db_path.resolve().as_uri()}?mode=ro"
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=1.0)
        cur = conn.execute(
            """
            SELECT
                u.name,
                u.username,
                u.role,
                s.ip_address,
                s.user_agent,
                s.last_activity,
                u.last_login_at
            FROM sessions AS s
            INNER JOIN users AS u ON u.id = s.user_id
            WHERE s.user_id IS NOT NULL
              AND s.last_activity >= ?
            ORDER BY s.last_activity DESC
            """,
            (cutoff,),
        )
        rows: list[OnlineUserRow] = []
        for name, username, role, ip_address, user_agent, last_activity, last_login_at in cur.fetchall():
            ip = (str(ip_address) if ip_address is not None else "").strip()
            act = int(last_activity) if last_activity is not None else 0
            rows.append(
                OnlineUserRow(
                    name=str(name or ""),
                    username=str(username or ""),
                    role=str(role or ""),
                    ip_address=ip,
                    is_this_pc=ip in own_ips,
                    device=parse_device(user_agent),
                    last_activity=act,
                    last_active=format_ago(act, now=cur_time),
                    signed_in=format_signed_in(last_login_at),
                )
            )
        return rows, None
    except sqlite3.OperationalError as e:
        msg = str(e).lower()
        if "locked" in msg or "busy" in msg:
            return [], "Database busy, retrying"
        return [], f"Could not read portal database: {e}"
    except sqlite3.Error as e:
        return [], f"Could not read portal database: {e}"
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def format_users_online_diagnostics(
    rows: list[OnlineUserRow],
    error: str | None,
    window_minutes: int,
) -> list[str]:
    """Plain-text summary for Copy diagnostics (intentionally omits Device / user_agent)."""
    lines = [f"=== Users online (last {window_minutes} min) ==="]
    if error:
        lines.append(error)
        return lines
    if not rows:
        lines.append("No one is signed in right now")
        return lines
    for r in rows:
        lines.append(
            f"- {r.name} (@{r.username}, {r.role}) | {r.ip_display} | last active {r.last_active} | signed in {r.signed_in}"
        )
    return lines


# ---------------------------------------------------------------------------
# Change password / role (through php artisan slic:user-password / slic:user-role)
# ---------------------------------------------------------------------------

USER_ROLES_FALLBACK = ("Driller", "Technician", "Admin")
USER_COMMAND_TIMEOUT_S = 60
AUDIT_TABLE_MISSING = (
    "The Activity log table (audit_logs) is missing, so the change could not be recorded.\n\n"
    "Run php artisan migrate in portal_web first."
)
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def portal_roles(user_model: Path = PORTAL / "app" / "Models" / "User.php") -> tuple[str, ...]:
    """The valid roles, read from User::ROLES so the list never drifts from the portal."""
    try:
        text = user_model.read_text(encoding="utf-8")
    except OSError:
        return USER_ROLES_FALLBACK
    m = re.search(r"const\s+ROLES\s*=\s*\[(.*?)\]", text, re.S)
    roles = tuple(re.findall(r"'([^']+)'", m.group(1))) if m else ()
    return roles or USER_ROLES_FALLBACK


def portal_has_audit_table(db_path: Path = PORTAL_DB) -> bool | None:
    """True/False whether audit_logs exists; None when the database cannot be read."""
    if not db_path.is_file():
        return None
    conn: sqlite3.Connection | None = None
    try:
        conn = _open_portal_db_ro(db_path)
        return conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'audit_logs'"
        ).fetchone() is not None
    except sqlite3.Error:
        return None
    finally:
        if conn is not None:
            conn.close()


def portal_admin_count(db_path: Path = PORTAL_DB) -> int | None:
    if not db_path.is_file():
        return None
    conn: sqlite3.Connection | None = None
    try:
        conn = _open_portal_db_ro(db_path)
        row = conn.execute("SELECT COUNT(*) FROM users WHERE role = 'Admin'").fetchone()
        return int(row[0]) if row else 0
    except sqlite3.Error:
        return None
    finally:
        if conn is not None:
            conn.close()


def change_password_args(username: str) -> list[str]:
    # The password itself goes through stdin, never on the command line.
    return ["slic:user-password", "--stdin", "--no-ansi", "--", username]


def change_role_args(username: str, role: str) -> list[str]:
    return ["slic:user-role", "--no-ansi", "--", username, role]


def run_user_command(
    args: list[str],
    stdin_text: str | None = None,
    secret: str | None = None,
    cwd: Path = PORTAL,
) -> tuple[bool, str]:
    """Run one artisan user command; returns (ok, the command's own message).

    stdin_text is handed over through a pipe only; it is never logged. If the command's
    output somehow contains the secret, it is masked before it is shown.
    """
    try:
        r = subprocess.run(
            ["php", "artisan", *args],
            cwd=str(cwd),
            input=stdin_text if stdin_text is not None else "",
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=USER_COMMAND_TIMEOUT_S,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
    except FileNotFoundError:
        return False, "PHP was not found. Install PHP or add it to PATH."
    except subprocess.TimeoutExpired:
        return False, f"The command did not finish within {USER_COMMAND_TIMEOUT_S} s."
    except OSError as e:
        return False, f"The command could not be started: {e.strerror or 'unknown error'}"
    text = _ANSI_RE.sub("", f"{r.stdout or ''}\n{r.stderr or ''}")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    message = "\n".join(lines[-6:]) or ("Done." if r.returncode == 0 else "The command failed.")
    if secret:
        message = message.replace(secret, "••••••")
    if "no such table" in message.lower() and "audit_logs" in message.lower():
        message = AUDIT_TABLE_MISSING
    return r.returncode == 0, message


# ---------------------------------------------------------------------------
# Activity log (read-only view of the portal's audit_logs table)
# ---------------------------------------------------------------------------


@dataclass
class ActivityRow:
    at_local: str
    username: str
    role: str
    action: str
    target: str
    result: str
    ip_address: str


def format_local_time(at_utc: str | None) -> str:
    """Laravel stores audit_logs.at in UTC ('YYYY-MM-DD HH:MM:SS'); show this PC's local time."""
    text = (at_utc or "").strip()
    if not text:
        return ""
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00").replace("T", " ")[:19])
    except ValueError:
        return text
    return dt.replace(tzinfo=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _open_portal_db_ro(db_path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True, timeout=1.0)


def query_activity(
    db_path: Path = PORTAL_DB,
    username: str | None = None,
    limit: int = ACTIVITY_LIMIT,
) -> tuple[list[ActivityRow], list[str], str | None]:
    """Latest Activity log rows (newest first), the user names for the filter, and an error message.

    Read-only; never selects the details column.
    """
    if not db_path.is_file():
        return [], [], "Portal database not found"
    conn: sqlite3.Connection | None = None
    try:
        conn = _open_portal_db_ro(db_path)
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'audit_logs'"
        ).fetchone()
        if not has_table:
            return [], [], "Activity log not set up yet (run php artisan migrate in portal_web)"
        users = [
            str(r[0])
            for r in conn.execute(
                "SELECT DISTINCT username FROM audit_logs WHERE username IS NOT NULL ORDER BY username"
            ).fetchall()
        ]
        sql = (
            "SELECT at, username, role, action, target, result, ip_address FROM audit_logs"
            + (" WHERE username = ?" if username else "")
            + " ORDER BY at DESC, id DESC LIMIT ?"
        )
        params: tuple = (username, int(limit)) if username else (int(limit),)
        rows = [
            ActivityRow(
                at_local=format_local_time(at),
                username=str(user or ""),
                role=str(role or ""),
                action=str(action or ""),
                target=str(target or ""),
                result=str(result or ""),
                ip_address=str(ip or ""),
            )
            for at, user, role, action, target, result, ip in conn.execute(sql, params).fetchall()
        ]
        return rows, users, None
    except sqlite3.OperationalError as e:
        msg = str(e).lower()
        if "locked" in msg or "busy" in msg:
            return [], [], "Database busy, retrying"
        return [], [], f"Could not read portal database: {e}"
    except sqlite3.Error as e:
        return [], [], f"Could not read portal database: {e}"
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


class SlicManagerApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("SLIC Manager")
        self.geometry("980x720")
        self.minsize(860, 600)

        self.state = ManagerState()
        self.ui_queue: queue.Queue = queue.Queue()
        self.controller = ServiceController(self.state, self.ui_queue)
        self.apply_engine = ApplyEngine(self.controller, self.state)

        self.mode_var = tk.StringVar(value="local")
        self.auto_apply_var = tk.BooleanVar(value=False)
        self.status_vars: dict[str, tk.StringVar] = {}
        self.pending_vars: dict[str, tk.StringVar] = {}
        self.dot_canvases: dict[str, tk.Canvas] = {}
        self.row_frames: dict[str, ttk.Frame] = {}
        self.log_text: scrolledtext.ScrolledText | None = None
        self.log_target = tk.StringVar(value="api")
        self.summary_var = tk.StringVar(value="")
        self.trouble_var = tk.StringVar(value="")
        self.battleship_status_var = tk.StringVar(value="Not tested yet")
        self.battleship_result_var = tk.StringVar(value="")
        self.battleship_step_vars: dict[str, tk.StringVar] = {
            "1": tk.StringVar(value="Step 1, reachable — waiting"),
            "2": tk.StringVar(value="Step 2, server answers — waiting"),
            "3": tk.StringVar(value="Step 3, key accepted — waiting"),
        }
        self.battleship_auto_var = tk.BooleanVar(value=True)
        self.battleship_result: BattleshipResult | None = None
        self._battleship_testing = False
        self.users_window_var = tk.StringVar(value="5 min")
        self.users_status_var = tk.StringVar(value="No one is signed in right now")
        self.activity_user_var = tk.StringVar(value=ACTIVITY_ALL_USERS)
        self.activity_status_var = tk.StringVar(value="")
        self._user_cmd_busy = False
        self._closing = False
        self._last_file_activity = 0.0

        self._build_ui()
        self._refresh_mode_rows()
        self.after(200, self._drain_queue)
        self.after(HEALTH_INTERVAL_MS, self._health_tick)
        self.after(AUTO_APPLY_POLL_MS, self._auto_apply_tick)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._refresh_troubleshooting()
        self._refresh_users_online()
        self.after(800, self._run_battleship_test)
        self.after(BATTLESHIP_RETEST_MS, self._battleship_auto_tick)
        self.after(USERS_ONLINE_REFRESH_MS, self._users_online_tick)

    # ----- UI construction -----

    def _build_ui(self) -> None:
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")

        ttk.Label(top, text="Mode:").pack(side="left")
        ttk.Radiobutton(
            top, text="This PC only", variable=self.mode_var, value="local", command=self._on_mode_change
        ).pack(side="left", padx=(4, 8))
        ttk.Radiobutton(
            top, text="Network", variable=self.mode_var, value="network", command=self._on_mode_change
        ).pack(side="left", padx=(0, 16))

        for text, cmd in (
            ("Start all", self._start_all),
            ("Stop all", self._stop_all),
            ("Restart all", self._restart_all),
            ("Build assets", self._build_assets),
            ("Apply changes", self._apply_changes),
        ):
            ttk.Button(top, text=text, command=cmd).pack(side="left", padx=2)

        ttk.Checkbutton(top, text="Auto-apply", variable=self.auto_apply_var).pack(side="left", padx=(10, 4))
        ttk.Button(top, text="Run firewall script…", command=self._run_firewall).pack(side="right")

        ttk.Label(self, textvariable=self.summary_var, foreground="#333").pack(fill="x", padx=10)

        body = ttk.Panedwindow(self, orient="vertical")
        body.pack(fill="both", expand=True, padx=8, pady=4)

        services = ttk.Frame(body, padding=4)
        body.add(services, weight=2)

        hdr = ttk.Frame(services)
        hdr.pack(fill="x")
        ttk.Label(hdr, text="Service", width=18).pack(side="left")
        ttk.Label(hdr, text="Port", width=8).pack(side="left")
        ttk.Label(hdr, text="Status", width=28).pack(side="left")
        ttk.Label(hdr, text="Actions").pack(side="left")

        self.services_box = ttk.Frame(services)
        self.services_box.pack(fill="both", expand=True)

        for d in SERVICE_DEFS:
            self._add_service_row(d)

        bottom = ttk.Frame(body, padding=4)
        body.add(bottom, weight=3)

        nb = ttk.Notebook(bottom)
        nb.pack(fill="both", expand=True)
        self.nb = nb

        log_tab = ttk.Frame(nb, padding=4)
        trouble_tab = ttk.Frame(nb, padding=4)
        users_tab = ttk.Frame(nb, padding=4)
        self.users_tab = users_tab
        activity_tab = ttk.Frame(nb, padding=4)
        self.activity_tab = activity_tab
        nb.add(log_tab, text="Live log")
        nb.add(trouble_tab, text="Troubleshooting")
        nb.add(users_tab, text="Users online (0)")
        nb.add(activity_tab, text="Activity")
        nb.bind("<<NotebookTabChanged>>", self._on_tab_changed)

        log_top = ttk.Frame(log_tab)
        log_top.pack(fill="x")
        ttk.Label(log_top, text="Show log for:").pack(side="left")
        ttk.Combobox(
            log_top,
            textvariable=self.log_target,
            values=[d.key for d in SERVICE_DEFS],
            width=12,
            state="readonly",
        ).pack(side="left", padx=4)
        ttk.Button(log_top, text="Clear view", command=self._clear_log_view).pack(side="left")

        self.log_text = scrolledtext.ScrolledText(log_tab, height=14, wrap="word", font=("Consolas", 9))
        self.log_text.pack(fill="both", expand=True, pady=4)
        self.log_text.configure(state="disabled")

        # --- Battleship (InfluxDB) ---
        bs = ttk.LabelFrame(trouble_tab, text="Battleship (InfluxDB)", padding=6)
        bs.pack(fill="x", pady=(0, 6))

        bs_row = ttk.Frame(bs)
        bs_row.pack(fill="x")
        self.battleship_dot = tk.Canvas(bs_row, width=14, height=14, highlightthickness=0)
        self.battleship_dot.pack(side="left", padx=(0, 6))
        self.battleship_dot.create_oval(2, 2, 12, 12, fill=DOT["stopped"], outline="", tags="dot")
        ttk.Label(bs_row, text="Battleship (InfluxDB)", width=22).pack(side="left")
        ttk.Label(bs_row, textvariable=self.battleship_status_var).pack(side="left", padx=(4, 12))
        ttk.Button(bs_row, text="Test battleship", command=self._run_battleship_test).pack(side="left")
        self.battleship_start_api_btn = ttk.Button(
            bs_row, text="Start SLICBOT API", command=lambda: self._start_one("api")
        )
        # Hidden until a test finds the API down.
        self.battleship_start_api_btn.pack_forget()

        for key in ("1", "2", "3"):
            ttk.Label(bs, textvariable=self.battleship_step_vars[key], justify="left").pack(
                fill="x", anchor="w", pady=1
            )
        ttk.Label(
            bs, textvariable=self.battleship_result_var, justify="left", wraplength=820
        ).pack(fill="x", anchor="w", pady=(4, 2))

        bs_opts = ttk.Frame(bs)
        bs_opts.pack(fill="x", pady=(2, 0))
        ttk.Checkbutton(
            bs_opts,
            text="Re-test every 60 seconds",
            variable=self.battleship_auto_var,
        ).pack(side="left")
        help_link = ttk.Label(
            bs_opts, text="Show setup help", foreground="#1a5fb4", cursor="hand2"
        )
        help_link.pack(side="left", padx=12)
        help_link.bind("<Button-1>", lambda _e: self._show_battleship_setup_help())

        ttk.Label(trouble_tab, textvariable=self.trouble_var, justify="left", anchor="nw").pack(
            fill="both", expand=True, anchor="nw"
        )
        tbtns = ttk.Frame(trouble_tab)
        tbtns.pack(fill="x")
        ttk.Button(tbtns, text="Refresh", command=self._refresh_troubleshooting).pack(side="left")
        ttk.Button(tbtns, text="Copy diagnostics", command=self._copy_diagnostics).pack(side="left", padx=6)
        ttk.Button(tbtns, text="Open colleague URL", command=self._open_url).pack(side="left")

        # --- Users online (pick a row to change that user's password or role) ---
        u_top = ttk.Frame(users_tab)
        u_top.pack(fill="x", pady=(0, 4))
        ttk.Label(u_top, text="Active within:").pack(side="left")
        u_win = ttk.Combobox(
            u_top,
            textvariable=self.users_window_var,
            values=[f"{m} min" for m in USERS_ONLINE_WINDOWS],
            width=9,
            state="readonly",
        )
        u_win.pack(side="left", padx=(4, 8))
        u_win.bind("<<ComboboxSelected>>", lambda _e: self._refresh_users_online())
        ttk.Button(u_top, text="Refresh", command=self._refresh_users_online).pack(side="left")
        ttk.Label(u_top, textvariable=self.users_status_var).pack(side="left", padx=(12, 0))
        self.user_role_btn = ttk.Button(
            u_top, text="Change role…", command=self._change_user_role, state="disabled"
        )
        self.user_role_btn.pack(side="right")
        self.user_password_btn = ttk.Button(
            u_top, text="Change password…", command=self._change_user_password, state="disabled"
        )
        self.user_password_btn.pack(side="right", padx=(0, 6))

        u_frame = ttk.Frame(users_tab)
        u_frame.pack(fill="both", expand=True)
        cols = ("name", "username", "role", "ip", "device", "last_active", "signed_in")
        self.users_tree = ttk.Treeview(u_frame, columns=cols, show="headings", selectmode="browse")
        self.users_tree.bind("<<TreeviewSelect>>", lambda _e: self._on_user_selected())
        headings = [
            ("name", "Name", 140),
            ("username", "Username", 110),
            ("role", "Role", 90),
            ("ip", "IP address", 150),
            ("device", "Device", 150),
            ("last_active", "Last active", 95),
            ("signed_in", "Signed in", 145),
        ]
        for col_id, label, width in headings:
            self.users_tree.heading(col_id, text=label, anchor="w")
            self.users_tree.column(col_id, width=width, minwidth=70, anchor="w")
        u_scroll = ttk.Scrollbar(u_frame, orient="vertical", command=self.users_tree.yview)
        self.users_tree.configure(yscrollcommand=u_scroll.set)
        self.users_tree.pack(side="left", fill="both", expand=True)
        u_scroll.pack(side="right", fill="y")

        # --- Activity (read-only, latest 200 rows) ---
        a_top = ttk.Frame(activity_tab)
        a_top.pack(fill="x", pady=(0, 4))
        ttk.Label(a_top, text="User:").pack(side="left")
        self.activity_user_box = ttk.Combobox(
            a_top,
            textvariable=self.activity_user_var,
            values=[ACTIVITY_ALL_USERS],
            width=22,
            state="readonly",
        )
        self.activity_user_box.pack(side="left", padx=(4, 8))
        self.activity_user_box.bind("<<ComboboxSelected>>", lambda _e: self._refresh_activity())
        ttk.Button(a_top, text="Refresh", command=self._refresh_activity).pack(side="left")
        ttk.Label(a_top, textvariable=self.activity_status_var).pack(side="left", padx=(12, 0))

        a_frame = ttk.Frame(activity_tab)
        a_frame.pack(fill="both", expand=True)
        a_cols = ("time", "user", "role", "action", "target", "result", "ip")
        self.activity_tree = ttk.Treeview(a_frame, columns=a_cols, show="headings", selectmode="none")
        for col_id, label, width in [
            ("time", "Time", 140),
            ("user", "User", 110),
            ("role", "Role", 80),
            ("action", "Action", 150),
            ("target", "Target", 190),
            ("result", "Result", 65),
            ("ip", "IP", 110),
        ]:
            self.activity_tree.heading(col_id, text=label, anchor="w")
            self.activity_tree.column(col_id, width=width, minwidth=60, anchor="w")
        a_scroll = ttk.Scrollbar(a_frame, orient="vertical", command=self.activity_tree.yview)
        self.activity_tree.configure(yscrollcommand=a_scroll.set)
        self.activity_tree.pack(side="left", fill="both", expand=True)
        a_scroll.pack(side="right", fill="y")

    def _add_service_row(self, d: ServiceDef) -> None:
        row = ttk.Frame(self.services_box, padding=2)
        row.pack(fill="x", pady=1)
        self.row_frames[d.key] = row

        canvas = tk.Canvas(row, width=14, height=14, highlightthickness=0)
        canvas.pack(side="left", padx=(0, 6))
        canvas.create_oval(2, 2, 12, 12, fill=DOT["stopped"], outline="")
        self.dot_canvases[d.key] = canvas

        ttk.Label(row, text=d.title, width=16).pack(side="left")
        ttk.Label(row, text=str(d.port) if d.port else "—", width=8).pack(side="left")

        sv = tk.StringVar(value="stopped")
        self.status_vars[d.key] = sv
        ttk.Label(row, textvariable=sv, width=28).pack(side="left")

        pv = tk.StringVar(value="")
        self.pending_vars[d.key] = pv
        ttk.Label(row, textvariable=pv, foreground="#b36b00", width=16).pack(side="left")

        ttk.Button(row, text="Start", width=8, command=lambda k=d.key: self._start_one(k)).pack(side="left", padx=1)
        ttk.Button(row, text="Stop", width=8, command=lambda k=d.key: self._stop_one(k)).pack(side="left", padx=1)
        ttk.Button(row, text="Restart", width=8, command=lambda k=d.key: self._restart_one(k)).pack(
            side="left", padx=1
        )
        ttk.Button(row, text="Log", width=6, command=lambda k=d.key: self._show_log(k)).pack(side="left", padx=1)

    # ----- mode -----

    def _on_mode_change(self) -> None:
        new_mode = self.mode_var.get()
        running = any(
            self.state.services[d.key].process and self.state.services[d.key].process.poll() is None
            for d in SERVICE_DEFS
        )
        if running and new_mode != self.state.mode:
            if not messagebox.askyesno(
                "Switch mode",
                "Switching mode stops services started by the manager, then you can Start all again.\n\nContinue?",
            ):
                self.mode_var.set(self.state.mode)
                return
            self.controller.stop_all()
        self.state.mode = new_mode
        if new_mode == "network":
            self.state.lan_ip = find_lan_ip()
            if not self.state.lan_ip:
                messagebox.showwarning("Network mode", "Could not find a LAN address. Check your network connection.")
        self._refresh_mode_rows()
        self._refresh_troubleshooting()
        self.summary_var.set(f"Mode: {'Network' if new_mode == 'network' else 'This PC only'}")

    def _refresh_mode_rows(self) -> None:
        for d in SERVICE_DEFS:
            row = self.row_frames[d.key]
            if self.state.mode in d.modes:
                row.pack(fill="x", pady=1)
            else:
                row.pack_forget()

    # ----- actions -----

    def _bg(self, work: Callable[[], None]) -> None:
        threading.Thread(target=work, daemon=True).start()

    def _start_one(self, key: str) -> None:
        def work() -> None:
            err = self.controller.start(key)
            if err:
                self.ui_queue.put(("message", "error", err))
            self.ui_queue.put(("summary", f"Started {key}" if not err else err))

        self._bg(work)

    def _stop_one(self, key: str) -> None:
        def work() -> None:
            err = self.controller.stop(key)
            res = cleanup_leftovers([key])
            msgs: list[str] = []
            if err:
                msgs.append(err)
            if res.foreign:
                for p in res.foreign:
                    msgs.append(
                        f"Port {p.port} is held by a foreign process: {p.label}. Left it alone."
                    )
            if res.still_busy:
                for port, desc in res.still_busy:
                    msgs.append(f"Port {port} is still in use after stop ({desc}).")
            if msgs:
                self.ui_queue.put(("message", "error", "\n".join(msgs)))
            self.ui_queue.put(("summary", res.format_summary(f"Stopped {key}." if not err else err)))
            if res.other_managers:
                self.ui_queue.put(("confirm_close_managers", res.other_managers))

        self._bg(work)

    def _restart_one(self, key: str) -> None:
        def work() -> None:
            err = self.controller.restart(key)
            if err:
                self.ui_queue.put(("message", "error", err))
            self.ui_queue.put(("summary", f"Restarted {key}" if not err else err))

        self._bg(work)

    def _start_all(self, *, checked_ports: bool = False) -> None:
        def work() -> None:
            mode_keys = [d.key for d in SERVICE_DEFS if self.state.mode in d.modes]
            if not checked_ports:
                project_holders, foreign_holders = find_leftover_port_holders(mode_keys)
                if foreign_holders:
                    lines = [
                        f"Port {p.port} is in use by a foreign process: {p.label}. Left it alone."
                        for p in foreign_holders
                    ]
                    self.ui_queue.put(("message", "error", "\n".join(lines)))
                    self.ui_queue.put(("summary", "Start all blocked by foreign process."))
                    return
                if project_holders:
                    self.ui_queue.put(("confirm_start_cleanup", project_holders))
                    return

            if self.state.mode == "network":
                # Match LAN bat: clear config, remove hot, build assets first.
                try:
                    subprocess.run(
                        ["php", "artisan", "config:clear"],
                        cwd=str(PORTAL),
                        env=self.state.env_for_mode(),
                        capture_output=True,
                        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
                    )
                except Exception:
                    pass
                ok, msg = self.apply_engine._build_assets()
                if not ok:
                    self.ui_queue.put(("message", "error", msg))
                    self.ui_queue.put(("summary", msg))
                    return
            errors = self.controller.start_all()
            if errors:
                self.ui_queue.put(("message", "error", "\n".join(errors)))
            self.ui_queue.put(("summary", "Start all finished." if not errors else "Start all had errors."))
            self.ui_queue.put(("trouble",))

        self._bg(work)

    def _stop_all(self) -> None:
        def work() -> None:
            errors = self.controller.stop_all()
            all_keys = [d.key for d in SERVICE_DEFS]
            res = cleanup_leftovers(all_keys)
            msgs = list(errors)
            for p in res.foreign:
                msgs.append(
                    f"Port {p.port} is held by a foreign process: {p.label}. Left it alone."
                )
            for port, desc in res.still_busy:
                msgs.append(f"Port {port} is still in use after stop ({desc}).")
            if msgs:
                self.ui_queue.put(("message", "error", "\n".join(msgs)))
            prefix = "Stopped." if not errors else "Stop all had errors."
            self.ui_queue.put(("summary", res.format_summary(prefix)))
            if res.other_managers:
                self.ui_queue.put(("confirm_close_managers", res.other_managers))

        self._bg(work)

    def _restart_all(self) -> None:
        def work() -> None:
            self.controller.stop_all()
            errors = self.controller.start_all()
            if errors:
                self.ui_queue.put(("message", "error", "\n".join(errors)))
            self.ui_queue.put(("summary", "Restart all finished." if not errors else "Restart all had errors."))

        self._bg(work)

    def _build_assets(self) -> None:
        def work() -> None:
            ok, msg = self.apply_engine._build_assets()
            if ok:
                self.ui_queue.put(("summary", "Rebuilt assets."))
            else:
                self.ui_queue.put(("message", "error", msg))
                self.ui_queue.put(("summary", msg))

        self._bg(work)

    def _apply_changes(self) -> None:
        def work() -> None:
            summary = self.apply_engine.apply()
            self.ui_queue.put(("summary", summary))
            self.ui_queue.put(("pending",))

        self._bg(work)

    def _run_firewall(self) -> None:
        messagebox.showinfo(
            "Firewall script",
            "This opens ports 8000 and 8080 for the local subnet on the Private profile only.\n"
            "It needs administrator rights.\n\n"
            "A UAC prompt should appear next.",
        )
        try:
            if sys.platform == "win32":
                subprocess.Popen(
                    ["powershell", "-NoProfile", "-Command", f"Start-Process -FilePath '{FIREWALL_BAT}' -Verb RunAs"],
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            else:
                subprocess.Popen([str(FIREWALL_BAT)])
        except Exception as exc:
            messagebox.showerror("Firewall", str(exc))
        self.after(2000, self._refresh_troubleshooting)

    def _show_log(self, key: str) -> None:
        self.log_target.set(key)
        self._render_log(key)

    def _clear_log_view(self) -> None:
        if self.log_text:
            self.log_text.configure(state="normal")
            self.log_text.delete("1.0", "end")
            self.log_text.configure(state="disabled")

    def _render_log(self, key: str) -> None:
        if not self.log_text:
            return
        lines = self.state.services[key].log[-LOG_KEEP:]
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.insert("end", "\n".join(lines) + ("\n" if lines else ""))
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _open_url(self) -> None:
        ip = self.state.lan_ip or find_lan_ip() or "127.0.0.1"
        url = f"http://{ip}:8000" if self.state.mode == "network" else "http://127.0.0.1:8000"
        webbrowser.open(url)

    # ----- troubleshooting / diagnostics -----

    def _refresh_troubleshooting(self) -> None:
        ip = find_lan_ip()
        self.state.lan_ip = ip or self.state.lan_ip
        profile = network_profile()
        fw8000 = firewall_rule_exists("SLIC Portal 8000")
        fw8080 = firewall_rule_exists("SLIC Portal live 8080")
        lines = []
        lines.append(f"Mode: {'Network' if self.state.mode == 'network' else 'This PC only'}")
        lines.append(f"This PC network address: {ip or '(none found)'}")
        if ip:
            lines.append(f"URL to give a colleague: http://{ip}:8000")
        lines.append(f"Windows network profile: {profile}")
        if profile.lower() == "public":
            lines.append("WARNING: Public profile — firewall rules for Private will not apply.")
            lines.append("Fix: Settings → Network → set profile to Private.")
        lines.append(f"Firewall rule 'SLIC Portal 8000': {'yes' if fw8000 else 'NO'}")
        lines.append(f"Firewall rule 'SLIC Portal live 8080': {'yes' if fw8080 else 'NO'}")
        lines.append("")
        lines.append("Port checks (from this PC):")
        for port in (8000, 8080, 8510):
            busy, who = port_listener(port)
            lines.append(f"  {port}: {'IN USE by ' + who if busy else 'free'}")
        lines.append("")
        lines.append("Service states:")
        for d in SERVICE_DEFS:
            if self.state.mode not in d.modes:
                continue
            rt = self.state.services[d.key]
            lines.append(f"  {d.title}: {rt.status} — {rt.detail}")
        self.trouble_var.set("\n".join(lines))

    def _run_battleship_test(self) -> None:
        if self._battleship_testing or self._closing:
            return
        self._battleship_testing = True
        self.battleship_status_var.set("Testing…")
        self.battleship_dot.itemconfigure("dot", fill=DOT["starting"])
        for key, label in (
            ("1", "reachable"),
            ("2", "server answers"),
            ("3", "key accepted"),
        ):
            self.battleship_step_vars[key].set(f"Step {key}, {label} — …")
        self.battleship_result_var.set("")

        def work() -> None:
            try:
                result = run_battleship_test()
            except Exception as exc:  # noqa: BLE001
                result = BattleshipResult(
                    overall="unhealthy",
                    message=redact_secrets(f"Battleship test failed: {exc}"),
                    steps=[
                        BattleshipStep("1", "Reachable", ok=False, detail="error"),
                        BattleshipStep("2", "Server answers"),
                        BattleshipStep("3", "Key accepted"),
                    ],
                    tested_at=_iso(),
                )
            self.ui_queue.put(("battleship", result))

        self._bg(work)

    def _paint_battleship(self, result: BattleshipResult) -> None:
        self._battleship_testing = False
        self.battleship_result = result
        self.battleship_dot.itemconfigure("dot", fill=DOT.get(result.overall, DOT["stopped"]))
        status_word = {
            "running": "Connected",
            "unhealthy": "Problem",
            "stopped": "Not tested",
            "starting": "Testing…",
        }.get(result.overall, result.overall)
        self.battleship_status_var.set(status_word)
        labels = {
            "1": "reachable",
            "2": "server answers",
            "3": "key accepted",
        }
        for step in result.steps:
            if step.ok is True:
                mark = "✓"
            elif step.ok is False:
                mark = "✗"
            else:
                mark = "—"
            detail = f" ({step.detail})" if step.detail else ""
            self.battleship_step_vars[step.key].set(
                f"Step {step.key}, {labels.get(step.key, step.label)} — "
                f"{mark} {step.ms:.0f} ms{detail}"
            )
        self.battleship_result_var.set(result.message)
        if result.api_down:
            self.battleship_start_api_btn.pack(side="left", padx=(8, 0))
        else:
            self.battleship_start_api_btn.pack_forget()

    def _battleship_auto_tick(self) -> None:
        if self._closing:
            return
        if self.battleship_auto_var.get():
            self._run_battleship_test()
        self.after(BATTLESHIP_RETEST_MS, self._battleship_auto_tick)

    def _show_battleship_setup_help(self) -> None:
        messagebox.showinfo(
            "Battleship setup",
            "Fill in these names in the project-root .env file:\n\n"
            "  SLIC_INFLUX_HOST\n"
            "  SLIC_INFLUX_DB\n"
            "  SLIC_PUBLIC_KEY\n"
            "  SLIC_SECRET_KEY\n\n"
            "Keys belong in .env only. This window never shows the current key values.\n"
            "Restart the SLICBOT API after changing .env, then use Test battleship.",
        )

    def _users_window_minutes(self) -> int:
        raw = self.users_window_var.get().split()[0] if self.users_window_var.get() else "5"
        try:
            val = int(raw)
        except ValueError:
            return 5
        return val if val in USERS_ONLINE_WINDOWS else 5

    def _on_tab_changed(self, _event: tk.Event | None = None) -> None:
        if self.nb.select() == str(self.users_tab):
            self._refresh_users_online()
        elif self.nb.select() == str(self.activity_tab):
            self._refresh_activity()

    def _refresh_activity(self) -> None:
        chosen = self.activity_user_var.get()
        user = None if chosen in ("", ACTIVITY_ALL_USERS) else chosen
        rows, users, err = query_activity(PORTAL_DB, username=user)

        for item in self.activity_tree.get_children():
            self.activity_tree.delete(item)
        if err:
            self.activity_status_var.set(err)
            return

        self.activity_user_box.configure(values=[ACTIVITY_ALL_USERS, *users])
        if user and user not in users:
            self.activity_user_var.set(ACTIVITY_ALL_USERS)
        if not rows:
            self.activity_status_var.set("No activity recorded yet")
            return
        self.activity_status_var.set(
            f"Latest {len(rows)} rows (newest first, this PC's local time). Read-only."
        )
        for r in rows:
            self.activity_tree.insert(
                "",
                "end",
                values=(r.at_local, r.username, r.role, r.action, r.target, r.result, r.ip_address),
            )

    def _refresh_users_online(self) -> None:
        window = self._users_window_minutes()
        own = {"127.0.0.1", "::1", "localhost"}
        lan = self.state.lan_ip or find_lan_ip()
        if lan:
            own.add(lan)
        rows, err = query_users_online(PORTAL_DB, window_minutes=window, local_ips=own)

        keep = self._selected_user()
        for item in self.users_tree.get_children():
            self.users_tree.delete(item)

        if err:
            self.nb.tab(self.users_tab, text="Users online")
            self.users_status_var.set(err)
            self._on_user_selected()
            return

        self.nb.tab(self.users_tab, text=f"Users online ({len(rows)})")
        if not rows:
            self.users_status_var.set("No one is signed in right now")
            self._on_user_selected()
            return

        noun = "session" if len(rows) == 1 else "sessions"
        self.users_status_var.set(f"{len(rows)} active {noun} (last {window} min)")
        reselect = None
        for r in rows:
            item = self.users_tree.insert(
                "",
                "end",
                values=(
                    r.name,
                    r.username,
                    r.role,
                    r.ip_display,
                    r.device,
                    r.last_active,
                    r.signed_in,
                ),
            )
            if reselect is None and keep is not None and r.username == keep[0]:
                reselect = item
        if reselect is not None:
            self.users_tree.selection_set(reselect)
        self._on_user_selected()

    # ----- change password / role -----

    def _selected_user(self) -> tuple[str, str] | None:
        """(username, role) of the picked row, or None."""
        tree = getattr(self, "users_tree", None)
        sel = tree.selection() if tree is not None else ()
        if not sel:
            return None
        values = tree.item(sel[0], "values")
        if len(values) < 3 or not str(values[1]).strip():
            return None
        return str(values[1]), str(values[2])

    def _on_user_selected(self) -> None:
        state = "normal" if self._selected_user() and not self._user_cmd_busy else "disabled"
        self.user_password_btn.configure(state=state)
        self.user_role_btn.configure(state=state)

    def _audit_ready(self) -> bool:
        has = portal_has_audit_table(PORTAL_DB)
        if has is None:
            messagebox.showerror("SLIC Manager", "The portal database could not be read.", parent=self)
            return False
        if not has:
            messagebox.showerror("SLIC Manager", AUDIT_TABLE_MISSING, parent=self)
            return False
        return True

    def _dialog(self, title: str) -> tk.Toplevel:
        win = tk.Toplevel(self)
        win.title(title)
        win.resizable(False, False)
        win.transient(self)
        win.grab_set()
        return win

    def _ask_new_password(self, username: str) -> str | None:
        """Masked, typed twice. The text is never shown, logged or put on a command line."""
        win = self._dialog("Change password")
        body = ttk.Frame(win, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=f"New password for {username}:").grid(row=0, column=0, columnspan=2, sticky="w")
        first = ttk.Entry(body, show="•", width=32)
        first.grid(row=1, column=0, columnspan=2, sticky="we", pady=(2, 8))
        ttk.Label(body, text="Type it again:").grid(row=2, column=0, columnspan=2, sticky="w")
        second = ttk.Entry(body, show="•", width=32)
        second.grid(row=3, column=0, columnspan=2, sticky="we", pady=(2, 4))
        error = tk.StringVar(value="")
        ttk.Label(body, textvariable=error, foreground="#c0392b").grid(row=4, column=0, columnspan=2, sticky="w")
        result: dict[str, str | None] = {"pw": None}

        def ok() -> None:
            a, b = first.get(), second.get()
            if not a:
                error.set("Type a new password.")
                return
            if a != b:
                error.set("The two passwords are not the same.")
                second.delete(0, "end")
                return
            result["pw"] = a
            win.destroy()

        btns = ttk.Frame(body)
        btns.grid(row=5, column=0, columnspan=2, sticky="e", pady=(8, 0))
        ttk.Button(btns, text="OK", command=ok).pack(side="left", padx=(0, 6))
        ttk.Button(btns, text="Cancel", command=win.destroy).pack(side="left")
        win.bind("<Return>", lambda _e: ok())
        win.bind("<Escape>", lambda _e: win.destroy())
        first.focus_set()
        self.wait_window(win)
        return result["pw"]

    def _ask_role(self, username: str, current: str, roles: tuple[str, ...]) -> str | None:
        win = self._dialog("Change role")
        body = ttk.Frame(win, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=f"{username} is {current or 'without a role'}. New role:").pack(anchor="w")
        choice = tk.StringVar(value=current if current in roles else roles[0])
        ttk.Combobox(body, textvariable=choice, values=list(roles), state="readonly", width=20).pack(
            anchor="w", pady=(4, 8)
        )
        result: dict[str, str | None] = {"role": None}

        def ok() -> None:
            result["role"] = choice.get()
            win.destroy()

        btns = ttk.Frame(body)
        btns.pack(anchor="e")
        ttk.Button(btns, text="OK", command=ok).pack(side="left", padx=(0, 6))
        ttk.Button(btns, text="Cancel", command=win.destroy).pack(side="left")
        win.bind("<Return>", lambda _e: ok())
        win.bind("<Escape>", lambda _e: win.destroy())
        self.wait_window(win)
        return result["role"]

    def _run_user_command(self, title: str, args: list[str], stdin_text: str | None = None, secret: str | None = None) -> None:
        self._user_cmd_busy = True
        self._on_user_selected()
        self.users_status_var.set(f"{title}: running…")

        def work() -> None:
            try:
                ok, message = run_user_command(args, stdin_text, secret)
            finally:
                self.ui_queue.put(("users_done",))
            self.ui_queue.put(("message", "info" if ok else "error", f"{title}\n\n{message}"))

        self._bg(work)

    def _change_user_password(self) -> None:
        picked = self._selected_user()
        if picked is None or self._user_cmd_busy or not self._audit_ready():
            return
        username = picked[0]
        password = self._ask_new_password(username)
        if password is None:
            return
        if not messagebox.askyesno(
            "Change password",
            f"Change the password for {username}?\n\nThe change is recorded in the Activity log.",
            parent=self,
        ):
            return
        self._run_user_command(
            "Change password", change_password_args(username), f"{password}\n{password}\n", secret=password
        )

    def _change_user_role(self) -> None:
        picked = self._selected_user()
        if picked is None or self._user_cmd_busy or not self._audit_ready():
            return
        username, current = picked
        new = self._ask_role(username, current, portal_roles())
        if new is None or new == current:
            return
        if current == "Admin" and new != "Admin":
            admins = portal_admin_count(PORTAL_DB)
            if admins is not None and admins <= 1:
                messagebox.showerror(
                    "Change role",
                    f"{username} is the last Admin. Make another user Admin first.",
                    parent=self,
                )
                return
        if not messagebox.askyesno(
            "Change role",
            f"Change {username} from {current} to {new}?\n\nThe change is recorded in the Activity log.",
            parent=self,
        ):
            return
        self._run_user_command("Change role", change_role_args(username, new))

    def _users_online_tick(self) -> None:
        if self._closing:
            return
        if self.nb.select() == str(self.users_tab):
            self._refresh_users_online()
        self.after(USERS_ONLINE_REFRESH_MS, self._users_online_tick)

    def _copy_diagnostics(self) -> None:
        self._refresh_troubleshooting()
        parts = [self.trouble_var.get(), ""]
        if self.battleship_result is not None:
            parts.extend(self.battleship_result.to_diag_lines())
        else:
            parts.append("Battleship (InfluxDB): (not tested yet)")
        parts.append("")
        window = self._users_window_minutes()
        own = {"127.0.0.1", "::1", "localhost"}
        lan = self.state.lan_ip or find_lan_ip()
        if lan:
            own.add(lan)
        u_rows, u_err = query_users_online(PORTAL_DB, window_minutes=window, local_ips=own)
        parts.extend(format_users_online_diagnostics(u_rows, u_err, window))
        parts.append("")
        parts.append("=== Last log lines (no secrets) ===")
        for d in SERVICE_DEFS:
            rt = self.state.services[d.key]
            parts.append(f"\n--- {d.title} ---")
            if not rt.log:
                parts.append("(no log)")
            else:
                for line in rt.log[-LOG_SHOW:]:
                    parts.append(self._redact(line))
        # Versions
        parts.insert(0, "=== SLIC Manager diagnostics ===")
        parts.insert(1, f"Time: {_iso()}")
        parts.insert(2, f"Python: {sys.version.split()[0]}")
        try:
            php_v = subprocess.check_output(
                ["php", "-v"],
                text=True,
                timeout=5,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            ).splitlines()[0]
            parts.insert(3, f"PHP: {php_v}")
        except Exception:
            parts.insert(3, "PHP: (unavailable)")
        text = redact_secrets("\n".join(parts))
        self.clipboard_clear()
        self.clipboard_append(text)
        self.summary_var.set("Diagnostics copied to clipboard.")

    @staticmethod
    def _redact(line: str) -> str:
        return redact_secrets(line)

    # ----- ticks -----

    def _drain_queue(self) -> None:
        try:
            while True:
                item = self.ui_queue.get_nowait()
                kind = item[0]
                if kind == "log":
                    _, key, text = item
                    if self.log_target.get() == key and self.log_text:
                        self.log_text.configure(state="normal")
                        self.log_text.insert("end", text + "\n")
                        self.log_text.see("end")
                        self.log_text.configure(state="disabled")
                elif kind == "status":
                    self._paint_status(item[1])
                elif kind == "summary":
                    self.summary_var.set(item[1])
                elif kind == "message":
                    _, level, msg = item
                    if level == "error":
                        messagebox.showerror("SLIC Manager", msg)
                    else:
                        messagebox.showinfo("SLIC Manager", msg)
                elif kind == "pending":
                    self._paint_pending()
                elif kind == "trouble":
                    self._refresh_troubleshooting()
                elif kind == "battleship":
                    self._paint_battleship(item[1])
                elif kind == "users_done":
                    self._user_cmd_busy = False
                    self._refresh_users_online()
                elif kind == "confirm_close_managers":
                    managers: list[ProcInfo] = item[1]
                    who = ", ".join(f"PID {m.pid}" for m in managers)
                    if messagebox.askyesno(
                        "Another SLIC Manager is running",
                        f"Another SLIC Manager is running ({who}).\n\nClose it?",
                        parent=self,
                    ):
                        def close_work(procs: list[ProcInfo] = managers) -> None:
                            for p in procs:
                                kill_tree(p.pid)
                            self.ui_queue.put(
                                ("summary", f"Closed other SLIC Manager ({who}).")
                            )

                        self._bg(close_work)
                elif kind == "confirm_start_cleanup":
                    holders: list[ProcInfo] = item[1]
                    lines = "\n".join(
                        f"- Port {p.port}: {p.label}" for p in holders
                    )
                    if messagebox.askyesno(
                        "Leftover services holding ports",
                        "An old copy of our own service is holding a port:\n\n"
                        f"{lines}\n\nEnd it and start?",
                        parent=self,
                    ):
                        def clean_and_start(procs: list[ProcInfo] = holders) -> None:
                            for p in procs:
                                kill_tree(p.pid)
                            for p in procs:
                                if p.port:
                                    wait_port_free(p.port, timeout=5.0)
                            self._start_all(checked_ports=True)

                        self._bg(clean_and_start)
                    else:
                        self.summary_var.set("Start all cancelled (ports still in use).")
                elif kind == "confirm_auto_apply":
                    if messagebox.askyesno(
                        "Auto-apply (Network mode)",
                        "File changes are ready to apply.\n\n"
                        "This may restart services and drop a colleague's session.\n\nApply now?",
                    ):
                        def work() -> None:
                            summary = self.apply_engine.apply()
                            self.ui_queue.put(("summary", "Auto-apply: " + summary))
                            self.ui_queue.put(("pending",))

                        threading.Thread(target=work, daemon=True).start()
                    else:
                        self.summary_var.set(
                            "Auto-apply skipped (Network confirmation declined)."
                        )
        except queue.Empty:
            pass
        if not self._closing:
            self.after(200, self._drain_queue)

    def _paint_status(self, key: str) -> None:
        rt = self.state.services[key]
        color = DOT.get(rt.status, DOT["stopped"])
        canvas = self.dot_canvases[key]
        canvas.delete("all")
        canvas.create_oval(2, 2, 12, 12, fill=color, outline="")
        label = rt.status
        if rt.detail:
            label = f"{rt.status}: {rt.detail}"
        self.status_vars[key].set(label[:48])
        self.pending_vars[key].set(
            "changes pending" if self.apply_engine.pending_for(key) else ""
        )

    def _paint_pending(self) -> None:
        for d in SERVICE_DEFS:
            self.pending_vars[d.key].set(
                "changes pending" if self.apply_engine.pending_for(d.key) else ""
            )

    def _health_tick(self) -> None:
        def work() -> None:
            try:
                self.controller.refresh_health()
                self.ui_queue.put(("pending",))
            except Exception:
                self.ui_queue.put(("log", "web", traceback.format_exc()))

        self._bg(work)
        if not self._closing:
            self.after(HEALTH_INTERVAL_MS, self._health_tick)

    def _auto_apply_tick(self) -> None:
        if self.auto_apply_var.get() and self.apply_engine.any_pending():
            newest = max(
                self.apply_engine.env_mtimes(),
                self.apply_engine.python_mtimes(),
                self.apply_engine.php_mtimes(),
                self.apply_engine.resources_mtimes(),
            )
            if newest > self._last_file_activity:
                self._last_file_activity = newest

            quiet_for = _now() - self._last_file_activity
            if quiet_for >= AUTO_APPLY_QUIET_S:
                self._last_file_activity = _now()
                if self.state.mode == "network":
                    self.ui_queue.put(("confirm_auto_apply",))
                else:
                    def work() -> None:
                        summary = self.apply_engine.apply()
                        self.ui_queue.put(("summary", "Auto-apply: " + summary))
                        self.ui_queue.put(("pending",))

                    self._bg(work)

        if not self._closing:
            self.after(AUTO_APPLY_POLL_MS, self._auto_apply_tick)

    def _on_close(self) -> None:
        running = any(
            self.state.services[d.key].process
            and self.state.services[d.key].process.poll() is None
            for d in SERVICE_DEFS
        )
        if running:
            answer = messagebox.askyesnocancel(
                "Close SLIC Manager",
                "Stop the services this manager started?\n\n"
                "Yes = stop them and quit\n"
                "No = leave them running and quit\n"
                "Cancel = stay open",
            )
            if answer is None:
                return
            self._closing = True
            if answer:
                self.controller.stop_all()
        else:
            self._closing = True
        self.destroy()


def main() -> int:
    if not PORTAL.is_dir():
        print(f"portal_web not found at {PORTAL}", file=sys.stderr)
        return 1
    app = SlicManagerApp()
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
