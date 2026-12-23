"""What SLICBOT is doing right now for one question, so the portal can show real status lines while it waits.

Only real steps are recorded (nothing is made up or timed): the API calls step() as it reaches each stage of
building the answer.  Kept in memory, per request id, for a few minutes; it holds short text only (PLC, tag and
block names), never values, questions or answers.  Costs a dictionary write per step."""
from __future__ import annotations

import re
import threading
import time

TTL_S = 900
MAX_ENTRIES = 200
MAX_STEPS = 20
_ID_OK = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_lock = threading.Lock()
_runs: dict[str, dict] = {}


def valid(rid: str | None) -> bool:
    return bool(rid) and bool(_ID_OK.match(str(rid)))


def _prune(now: float) -> None:
    for k in [k for k, v in _runs.items() if now - v["touched"] > TTL_S]:
        _runs.pop(k, None)
    while len(_runs) > MAX_ENTRIES:
        _runs.pop(min(_runs, key=lambda k: _runs[k]["touched"]), None)


def start(rid: str | None) -> None:
    if not valid(rid):
        return
    now = time.time()
    with _lock:
        _prune(now)
        _runs[str(rid)] = {"started": now, "touched": now, "done": False, "steps": []}


def step(rid: str | None, text: str) -> None:
    """Add a status line.  Never raises."""
    if not valid(rid):
        return
    try:
        now = time.time()
        with _lock:
            run = _runs.get(str(rid))
            if run is None or run["done"]:
                return
            line = " ".join(str(text).split())[:140]
            if run["steps"] and run["steps"][-1]["text"] == line:
                return
            run["steps"] = (run["steps"] + [{"t": round(now - run["started"], 1), "text": line}])[-MAX_STEPS:]
            run["touched"] = now
    except Exception:  # noqa: BLE001 - status lines must never break an answer
        pass


def done(rid: str | None) -> None:
    if not valid(rid):
        return
    with _lock:
        run = _runs.get(str(rid))
        if run:
            run["done"] = True
            run["touched"] = time.time()


def get(rid: str) -> dict:
    now = time.time()
    with _lock:
        run = _runs.get(rid)
        if run is None:
            return {"known": False, "done": False, "elapsed_s": 0, "steps": []}
        return {"known": True, "done": run["done"], "elapsed_s": round(now - run["started"], 1),
                "steps": list(run["steps"])}
