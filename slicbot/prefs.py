"""Technician choices saved on this PC. API keys live in .env (Settings → APIs)."""
import json
from datetime import datetime

from . import config

PATH = config.BASE_DIR / "slicbot_settings.json"
AI = ("grok", "claude")
DATABASES = ("timescale", "influx")


def load() -> dict:
    data = {
        "ai": config.AI_PROVIDER if config.AI_PROVIDER in AI else "grok",
        "database": "timescale",
        "chart_seconds": 300,
        "chart_start": None,
        "chart_end": None,
        "chart_points": None,
    }
    if PATH.exists():
        try:
            saved = json.loads(PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            saved = {}
        if saved.get("ai") in AI:
            data["ai"] = saved["ai"]
        if saved.get("database") in DATABASES:
            data["database"] = saved["database"]
        seconds = None
        if "chart_seconds" in saved:
            try:
                seconds = int(saved["chart_seconds"])
            except (TypeError, ValueError):
                seconds = None
        elif "chart_minutes" in saved:
            try:
                seconds = int(saved["chart_minutes"]) * 60
            except (TypeError, ValueError):
                seconds = None
        if seconds is not None and 1 <= seconds <= 14400:
            data["chart_seconds"] = seconds
        data["chart_start"] = _iso(saved.get("chart_start"))
        data["chart_end"] = _iso(saved.get("chart_end"))
        points = saved.get("chart_points")
        if isinstance(points, list):
            data["chart_points"] = [p for p in points if isinstance(p, str) and p.strip()]
    return data


def save(changes: dict) -> dict:
    data = load()
    data.update(changes)
    PATH.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return data


def active_ai() -> str:
    return load()["ai"]


def chart_range(now: datetime | None = None) -> tuple[datetime, datetime]:
    """Last chart start and end, or today from midnight to now."""
    now = now or datetime.now().astimezone()
    if now.tzinfo is None:
        now = now.astimezone()
    else:
        now = now.astimezone()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = now.replace(microsecond=0)
    saved = load()
    if saved["chart_start"]:
        start = datetime.fromisoformat(saved["chart_start"]).astimezone()
    if saved["chart_end"]:
        end = datetime.fromisoformat(saved["chart_end"]).astimezone()
    return start, end


def _iso(text):
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        datetime.fromisoformat(text)
    except ValueError:
        return None
    return text
