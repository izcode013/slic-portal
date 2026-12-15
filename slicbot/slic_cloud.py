"""Read-only access to SLIC cloud InfluxDB 1.x (InfluxQL).

Credentials and host come from the third-party Access Key package:
  SLIC_INFLUX_HOST, SLIC_PUBLIC_KEY, SLIC_SECRET_KEY, SLIC_INFLUX_DB

This is separate from the local InfluxDB 2.0 sample log in slicbot.influx.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from slicbot import config


def configured() -> bool:
    return bool(config.SLIC_INFLUX_HOST and config.SLIC_PUBLIC_KEY and config.SLIC_SECRET_KEY)


def status() -> str:
    if not configured():
        return "SLIC cloud InfluxDB is not configured."
    return f"SLIC cloud InfluxDB 1.x @ {config.SLIC_INFLUX_HOST} db={config.SLIC_INFLUX_DB}"


def query(influxql: str, *, epoch: str = "ms", timeout: float = 30.0) -> dict[str, Any]:
    """Run a read-only InfluxQL statement. Returns the InfluxDB 1.x JSON body."""
    if not configured():
        raise RuntimeError("SLIC cloud InfluxDB is not configured.")
    sql = (influxql or "").strip()
    if not sql:
        raise ValueError("Query is empty.")
    # Soft guard: refuse obvious non-read statements.
    head = sql.split(None, 1)[0].upper()
    if head not in {"SELECT", "SHOW", "EXPLAIN"}:
        raise ValueError("Only SELECT, SHOW, and EXPLAIN are allowed on this key.")

    host = config.SLIC_INFLUX_HOST.rstrip("/")
    params = urllib.parse.urlencode({
        "db": config.SLIC_INFLUX_DB,
        "u": config.SLIC_PUBLIC_KEY,
        "p": config.SLIC_SECRET_KEY,
        "epoch": epoch,
        "q": sql,
    })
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
    """Lightweight connectivity check: SHOW MEASUREMENTS with a short timeout."""
    if not configured():
        return {"ok": False, "configured": False, "error": "Not configured."}
    try:
        body = query("SHOW MEASUREMENTS", timeout=15.0)
        names = _measurement_names(body)
        return {
            "ok": True,
            "configured": True,
            "host": config.SLIC_INFLUX_HOST,
            "database": config.SLIC_INFLUX_DB,
            "measurements": len(names),
            "sample": names[:20],
        }
    except Exception as exc:  # noqa: BLE001 - surfaced to callers as status
        return {
            "ok": False,
            "configured": True,
            "host": config.SLIC_INFLUX_HOST,
            "database": config.SLIC_INFLUX_DB,
            "error": str(exc),
        }


def _measurement_names(body: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for result in body.get("results") or []:
        for series in result.get("series") or []:
            for row in series.get("values") or []:
                if row:
                    out.append(str(row[0]))
    return out
