"""Real Grok usage and spend, read from xAI's Management API.

Needs XAI_MANAGEMENT_KEY (Grok Console -> Settings -> Management Keys). The team and the
portal's API key id come from GET https://api.x.ai/v1/api-key with XAI_API_KEY, so usage is
shown for the key SLIC Portal uses, not the whole team, whenever xAI reports it per key.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import config

_MGMT = "https://management-api.x.ai/v1"
_CACHE_SECONDS = 300
_cache: dict = {}

INPUT_TYPES = ("Prompt text tokens", "Cached prompt text tokens", "Prompt image tokens")
OUTPUT_TYPES = ("Completion text tokens", "Reasoning text tokens")


def management_key() -> str:
    return (os.getenv("XAI_MANAGEMENT_KEY", "") or "").strip()


def _tz() -> str:
    return (os.getenv("PORTAL_TIMEZONE", "") or "America/Chicago").strip()


def _request(url: str, key: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if body is not None else "GET", headers={
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "User-Agent": "slicbot",
    })
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read() or b"{}")
            detail = detail.get("error") or detail.get("message") or detail
        except ValueError:
            detail = e.reason
        raise ValueError(f"xAI said: {detail}") from e
    except urllib.error.URLError as e:
        raise ValueError(f"Could not reach xAI: {e.reason}") from e


def key_info() -> dict:
    """team_id, api_key_id and name of the portal's Grok key."""
    if not config.XAI_API_KEY:
        raise ValueError("Save the Grok key first.")
    return _request("https://api.x.ai/v1/api-key", config.XAI_API_KEY)


def usage(days: int = 30) -> dict:
    """Daily tokens and USD for the last `days` days, plus today / 7 day / period totals."""
    mkey = management_key()
    if not mkey:
        raise ValueError("Add an xAI management key to see usage from xAI.")
    cached = _cache.get(days)
    if cached and time.monotonic() - cached[0] < _CACHE_SECONDS:
        return cached[1]

    info = key_info()
    tz = _tz()
    now = datetime.now(ZoneInfo(tz))
    end = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    start = end - timedelta(days=days)
    body = {"analyticsRequest": {
        "timeRange": {
            "startTime": start.strftime("%Y-%m-%d %H:%M:%S"),
            "endTime": end.strftime("%Y-%m-%d %H:%M:%S"),
            "timezone": tz,
        },
        "timeUnit": "TIME_UNIT_DAY",
        "values": [
            {"name": "usd", "aggregation": "AGGREGATION_SUM"},
            {"name": "units", "aggregation": "AGGREGATION_SUM"},
        ],
        "groupBy": ["api_id", "unit_type"],
        "filters": [],
    }}
    data = _request(f"{_MGMT}/billing/teams/{info['team_id']}/usage", mkey, body)
    series = data.get("timeSeries") or []

    ids = {str(info.get("api_key_id") or ""), str(info.get("name") or "")} - {""}
    mine = [s for s in series if (s.get("group") or [""])[0] in ids]
    scope = "key" if mine else "team"
    if not mine:
        mine = series

    daily: dict[str, dict] = {}
    for s in mine:
        group = s.get("group") or []
        unit_type = group[1] if len(group) > 1 else ""
        for p in s.get("dataPoints") or []:
            day = str(p.get("timestamp", ""))[:10]
            vals = p.get("values") or [0, 0]
            d = daily.setdefault(day, {"date": day, "usd": 0.0, "tokens_in": 0, "tokens_out": 0})
            d["usd"] += float(vals[0] or 0)
            tokens = int(float(vals[1] or 0)) if len(vals) > 1 else 0
            if unit_type in OUTPUT_TYPES:
                d["tokens_out"] += tokens
            elif unit_type in INPUT_TYPES or "token" in unit_type.lower():
                d["tokens_in"] += tokens

    days_sorted = [daily[k] for k in sorted(daily)]
    today = now.strftime("%Y-%m-%d")
    week_start = (now - timedelta(days=6)).strftime("%Y-%m-%d")

    def total(rows: list[dict]) -> dict:
        return {
            "usd": round(sum(r["usd"] for r in rows), 4),
            "tokens_in": sum(r["tokens_in"] for r in rows),
            "tokens_out": sum(r["tokens_out"] for r in rows),
        }

    result = {
        "source": "xai",
        "scope": scope,
        "key_name": info.get("name") or "",
        "days": days,
        "daily": [{**r, "usd": round(r["usd"], 4)} for r in days_sorted],
        "today": total([r for r in days_sorted if r["date"] == today]),
        "week": total([r for r in days_sorted if r["date"] >= week_start]),
        "period": total(days_sorted),
        "incomplete": bool(data.get("limitReached")),
    }
    _cache[days] = (time.monotonic(), result)
    return result


def clear_cache() -> None:
    _cache.clear()
