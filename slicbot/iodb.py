"""Input and output list for the transfer pumps.

The point list is fixed from the TPC program. A reading is stored only when
that point's value changes, in the same SQLite file as the question log.
"""
import sqlite3

from . import config

# tag, direction, address, description
POINTS = [
    ("TP1_VFD_Running", "input", "%I0.0", "Pump 1 drive running"),
    ("TP2_VFD_Running", "input", "%I0.1", "Pump 2 drive running"),
    ("TP1_VFD_Ready", "input", "%I0.2", "Pump 1 drive ready"),
    ("TP2_VFD_Ready", "input", "%I0.3", "Pump 2 drive ready"),
    ("TP1_Local_PLC", "input", "%I0.4", "Pump 1 switch, this PLC"),
    ("TP1_DH_PLC", "input", "%I0.5", "Pump 1 switch, driller's house"),
    ("TP2_Local_PLC", "input", "%I0.6", "Pump 2 switch, this PLC"),
    ("TP2_DH_PLC", "input", "%I0.7", "Pump 2 switch, driller's house"),
    ("BP1_Lamp", "output", "%Q0.0", "Booster pump 1 lamp"),
    ("BP2_Lamp", "output", "%Q0.1", "Booster pump 2 lamp"),
    ("TP1_VFD_Run", "output", "%Q0.2", "Pump 1 run command"),
    ("TP2_VFD_Run", "output", "%Q0.3", "Pump 2 run command"),
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS io_points (
  tag         TEXT PRIMARY KEY,
  direction   TEXT NOT NULL,
  address     TEXT NOT NULL,
  description TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS io_readings (
  reading_id INTEGER PRIMARY KEY AUTOINCREMENT,
  read_at    TEXT NOT NULL,
  tag        TEXT NOT NULL REFERENCES io_points(tag),
  value      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_io_readings_tag ON io_readings(tag, reading_id);
"""


def _conn():
    c = sqlite3.connect(config.LOG_DB)
    c.executescript(SCHEMA)
    c.executemany(
        """INSERT INTO io_points (tag, direction, address, description) VALUES (?,?,?,?)
           ON CONFLICT(tag) DO UPDATE SET
             direction=excluded.direction,
             address=excluded.address,
             description=excluded.description""",
        POINTS,
    )
    return c


def _text(value) -> str:
    if isinstance(value, bool):
        return "True" if value else "False"
    return str(value)


def record(snap: dict) -> int:
    """Store I/O points whose value changed. Returns how many rows were added."""
    if "error" in snap:
        return 0
    values = snap.get("values") or {}
    when = snap.get("time") or ""
    added = 0
    with _conn() as c:
        for tag, _direction, _address, _description in POINTS:
            if tag not in values:
                continue
            text = _text(values[tag])
            previous = c.execute(
                "SELECT value FROM io_readings WHERE tag=? ORDER BY reading_id DESC LIMIT 1",
                (tag,),
            ).fetchone()
            if previous and previous[0] == text:
                continue
            c.execute(
                "INSERT INTO io_readings (read_at, tag, value) VALUES (?,?,?)",
                (when, tag, text),
            )
            added += 1
    return added


def latest() -> list[dict]:
    """One row per point, with the newest stored value."""
    with _conn() as c:
        rows = c.execute(
            """SELECT p.direction, p.address, p.tag, p.description, r.value, r.read_at
               FROM io_points p
               LEFT JOIN io_readings r ON r.reading_id = (
                 SELECT reading_id FROM io_readings
                 WHERE tag = p.tag ORDER BY reading_id DESC LIMIT 1
               )
               ORDER BY p.direction, p.address"""
        ).fetchall()
    return [
        {
            "Direction": direction,
            "Address": address,
            "Tag": tag,
            "Description": description,
            "Value": "" if value is None else value,
            "Last change": "" if read_at is None else read_at,
        }
        for direction, address, tag, description, value, read_at in rows
    ]


def changes(limit: int = 30) -> list[dict]:
    """Newest stored changes, newest first."""
    with _conn() as c:
        rows = c.execute(
            """SELECT r.read_at, p.address, r.tag, r.value
               FROM io_readings r JOIN io_points p USING (tag)
               ORDER BY r.reading_id DESC LIMIT ?""",
            (limit,),
        ).fetchall()
    return [
        {"Time": read_at, "Address": address, "Tag": tag, "Value": value}
        for read_at, address, tag, value in rows
    ]
