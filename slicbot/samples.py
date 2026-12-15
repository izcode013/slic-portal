"""Sample log writes to TimescaleDB and InfluxDB 2.0 together.

Settings still pick which one the chart reads from.
"""
from datetime import datetime

from . import prefs


def active() -> str:
    return prefs.load()["database"]


def label() -> str:
    return "InfluxDB 2.0" if active() == "influx" else "TimescaleDB"


def status() -> str:
    from . import influx, timescale
    return f"TimescaleDB: {timescale.status()} · InfluxDB: {influx.status()}"


def record(snap: dict) -> int:
    """Write the same sample to both databases. Returns the larger write count."""
    from . import influx, timescale
    left = timescale.record(snap)
    right = influx.record(snap)
    return max(left, right)


def history(start: datetime, end: datetime, seconds: int, tags: list[str]) -> tuple[list[tuple], str]:
    if active() == "influx":
        from . import influx
        return influx.history(start, end, seconds, tags)
    from . import timescale
    return timescale.history(start, end, seconds, tags)
