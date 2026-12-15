"""Time-series log of each PLC read, in InfluxDB 2.0 (Flux).

SQLite still keeps one row per input or output change. This bucket keeps every
sample from a successful read. A database that is down does not block the PLC read.
"""
import time
from datetime import datetime, timezone

from . import config

_status = "not configured"
_next_try = 0.0


def status() -> str:
    return _status


def history(start: datetime, end: datetime, seconds: int, tags: list[str]) -> tuple[list[tuple], str]:
    """Last numeric sample in each interval. Times come back in local time."""
    if not _configured():
        return [], "InfluxDB is not configured."
    if not tags:
        return [], "Pick at least one input or output."
    seconds = max(1, min(int(seconds), 14400))
    if start.tzinfo is None:
        start = start.astimezone()
    if end.tzinfo is None:
        end = end.astimezone()
    if end < start:
        return [], "The end is before the start."
    try:
        from influxdb_client import InfluxDBClient
    except ImportError:
        return [], "influxdb-client is not installed."
    flux = f'''
from(bucket: {_flux_str(config.INFLUX_BUCKET)})
  |> range(start: {start.astimezone(timezone.utc).isoformat()}, stop: {end.astimezone(timezone.utc).isoformat()})
  |> filter(fn: (r) => r._measurement == "plc_samples" and r._field == "value_num")
  |> filter(fn: (r) => contains(value: r.point, set: {_flux_list(tags)}))
  |> aggregateWindow(every: {seconds}s, fn: last, createEmpty: false)
  |> yield(name: "last")
'''
    try:
        with InfluxDBClient(
            url=config.INFLUX_URL,
            token=config.INFLUX_TOKEN,
            org=config.INFLUX_ORG,
            timeout=5000,
        ) as client:
            tables = client.query_api().query(flux, org=config.INFLUX_ORG)
    except Exception as e:
        return [], f"{type(e).__name__}: {e}"
    rows = []
    for table in tables:
        for item in table.records:
            when = item.get_time()
            point = item.values.get("point")
            value = item.get_value()
            if when is None or point is None or value is None:
                continue
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            rows.append((when.astimezone(), str(point), float(value)))
    rows.sort(key=lambda row: (row[0], row[1]))
    if not rows:
        return [], "No samples in that time range."
    return rows, ""


def record(snap: dict) -> int:
    """Insert one sample per tag. Returns how many points were written."""
    global _status, _next_try
    if not _configured():
        _status = "not configured"
        return 0
    if "error" in snap or not snap.get("values"):
        return 0
    if time.monotonic() < _next_try:
        return 0
    try:
        from influxdb_client import InfluxDBClient, Point
        from influxdb_client.client.write_api import SYNCHRONOUS
    except ImportError:
        _status = "influxdb-client is not installed"
        return 0
    when = _when(snap.get("time"))
    points = []
    for tag, value in snap["values"].items():
        number, flag = _fields(value)
        if number is None and flag is None:
            continue
        point = Point("plc_samples").tag("point", tag).time(when)
        if number is not None:
            point = point.field("value_num", float(number))
        if flag is not None:
            point = point.field("value_bool", bool(flag))
        point = point.field("value_text", str(value))
        points.append(point)
    if not points:
        return 0
    try:
        with InfluxDBClient(
            url=config.INFLUX_URL,
            token=config.INFLUX_TOKEN,
            org=config.INFLUX_ORG,
            timeout=5000,
        ) as client:
            with client.write_api(write_options=SYNCHRONOUS) as write_api:
                write_api.write(bucket=config.INFLUX_BUCKET, org=config.INFLUX_ORG, record=points)
        days = config.INFLUX_RETENTION_DAYS
        _status = f"logged {len(points)} points, kept {days} days"
        _next_try = 0.0
        return len(points)
    except Exception as e:
        _status = f"{type(e).__name__}: {e}"
        _next_try = time.monotonic() + 30
        return 0


# ---------- accounts and chat (own bucket with no expiry) ----------
_accounts_bucket_ready = False


def _accounts_bucket() -> str:
    return getattr(config, "INFLUX_ACCOUNTS_BUCKET", "slicbot_accounts")


def _accounts_client():
    """Client for the accounts bucket, which is created once with no retention limit.

    The sample bucket drops data after INFLUX_RETENTION_DAYS, so users and chat live apart.
    """
    global _accounts_bucket_ready
    from influxdb_client import InfluxDBClient
    client = InfluxDBClient(
        url=config.INFLUX_URL, token=config.INFLUX_TOKEN, org=config.INFLUX_ORG, timeout=5000,
    )
    if not _accounts_bucket_ready:
        try:
            buckets = client.buckets_api()
            if buckets.find_bucket_by_name(_accounts_bucket()) is None:
                orgs = client.organizations_api().find_organizations(org=config.INFLUX_ORG)
                buckets.create_bucket(bucket_name=_accounts_bucket(), org_id=orgs[0].id)
            _accounts_bucket_ready = True
        except Exception:
            client.close()
            raise
    return client


def _write_accounts(points) -> str:
    if not _configured():
        return "InfluxDB is not configured."
    try:
        from influxdb_client.client.write_api import SYNCHRONOUS
        with _accounts_client() as client:
            with client.write_api(write_options=SYNCHRONOUS) as write_api:
                write_api.write(bucket=_accounts_bucket(), org=config.INFLUX_ORG, record=points)
        return ""
    except ImportError:
        return "influxdb-client is not installed."
    except Exception as e:
        return f"{type(e).__name__}: {e}"


def save_user(user: dict) -> str:
    """Write one account (the newest point per username wins). Returns "" when saved."""
    try:
        from influxdb_client import Point
    except ImportError:
        return "influxdb-client is not installed."
    point = (
        Point("slicbot_users").tag("username", user["username"])
        .field("display_name", user["display_name"])
        .field("password_hash", user["password_hash"])
        .field("role", user["role"])
        .field("created_at", user.get("created_at") or "")
        .time(datetime.now(timezone.utc))
    )
    return _write_accounts([point])


def find_user(username: str) -> dict | None:
    if not _configured():
        return None
    flux = f'''
from(bucket: {_flux_str(_accounts_bucket())})
  |> range(start: 0)
  |> filter(fn: (r) => r._measurement == "slicbot_users" and r.username == {_flux_str(username)})
  |> last()
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
'''
    try:
        with _accounts_client() as client:
            tables = client.query_api().query(flux, org=config.INFLUX_ORG)
    except Exception:
        return None
    best = None
    for table in tables:
        for item in table.records:
            if best is None or item.get_time() > best.get_time():
                best = item
    if best is None or not best.values.get("password_hash"):
        return None
    v = best.values
    return {
        "username": username, "display_name": v.get("display_name") or username,
        "password_hash": v["password_hash"], "role": v.get("role") or "",
        "created_at": v.get("created_at") or "",
    }


def save_chat(row: dict) -> str:
    """Write one question and answer at the time it was asked. Returns "" when saved."""
    try:
        from influxdb_client import Point
    except ImportError:
        return "influxdb-client is not installed."
    point = (
        Point("slicbot_chat")
        .tag("rig_id", row.get("rig_id") or "")
        .tag("question_id", str(row["question_id"]))
        .tag("conversation_id", row.get("conversation_id") or "")
        .tag("username", row.get("username") or "")
        .tag("role", row.get("role") or "")
        .field("question", row.get("question") or "")
        .field("answer", row.get("answer") or "")
        .field("model", row.get("model") or "")
        .field("status", row.get("status") or "")
        .field("machine", row.get("machine") or "")
        .time(_when(row.get("asked_at")))
    )
    return _write_accounts([point])


def _configured() -> bool:
    return bool(config.INFLUX_URL and config.INFLUX_TOKEN and config.INFLUX_ORG and config.INFLUX_BUCKET)


def _when(text) -> datetime:
    if not text:
        return datetime.now(timezone.utc)
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return datetime.now(timezone.utc)


def _fields(value):
    if isinstance(value, bool):
        return (1.0 if value else 0.0), value
    try:
        return float(value), None
    except (TypeError, ValueError):
        return None, None


def _flux_str(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _flux_list(items: list[str]) -> str:
    return "[" + ", ".join(_flux_str(item) for item in items) + "]"
