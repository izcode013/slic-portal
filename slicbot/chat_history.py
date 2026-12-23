"""Answer "what happened in the last hour" from battleship history.

The rig logs a field only when its value changes, so a window summary is, per field: how many changes were
logged, the lowest/highest value, and the first/last value.  Read-only (SELECT only), always filtered by
rig_id and a time window.  Nothing here writes to a PLC or to battleship.
"""
from __future__ import annotations

import re
import time

from slicbot import live_values, slic_cloud
from slicbot.xref import norm_address

MAX_WINDOW_MIN = 7 * 24 * 60
MAX_LINES = 60
_UNIT = {"m": 1, "h": 60, "d": 1440, "w": 10080}
_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
_WIN = re.compile(
    r"\b(?:last|past|previous|in the last|over the last|within the last)\s+"
    r"(?:(\d+(?:\.\d+)?|an?|one|two|three|four|five|six)\s+)?"
    r"(min(?:ute)?s?|h(?:ou)?rs?|hours?|days?|weeks?)\b", re.I)
_TODAY = re.compile(r"\b(today|this morning|since midnight)\b", re.I)
_ACTIVITY = re.compile(r"\b(what|happen\w*|chang\w*|doing|done|did|been|activity|trip\w*|fault\w*|alarm\w*|flip\w*|toggl\w*|went|go)\b", re.I)


def window_minutes(question: str) -> int | None:
    """Length of the look-back the question asks for, in minutes (None when it asks about now)."""
    q = question or ""
    m = _WIN.search(q)
    if m:
        n = m.group(1)
        num = 1.0 if n is None else float(_WORDS.get(n.lower(), n)) if not n.replace(".", "").isdigit() else float(n)
        u = m.group(2).lower()
        unit = _UNIT["m"] if u.startswith("min") else _UNIT["h"] if u.startswith("h") else _UNIT["d"] if u.startswith("day") else _UNIT["w"]
        return max(1, min(MAX_WINDOW_MIN, int(num * unit)))
    if _TODAY.search(q):
        t = time.localtime()
        return max(30, min(1440, t.tm_hour * 60 + t.tm_min))
    return None


def wants_window(question: str) -> int | None:
    mins = window_minutes(question)
    if mins and _ACTIVITY.search(question or ""):
        return mins
    return None


_FOLLOW = re.compile(r"\b(again|retry|try|same|still|that|those|top drive|drawworks|mud pump\w*|main plc|hydraulics?)\b", re.I)


def wants_window_in_chat(question: str, history: list | None = None) -> int | None:
    """Like wants_window, but a short follow-up ("try again", "the Top Drive") reuses the window asked before."""
    mins = wants_window(question)
    if mins or window_minutes(question):
        return mins
    if len((question or "").split()) <= 8 and _FOLLOW.search(question or ""):
        for h in reversed((history or [])[-4:]):
            q = str(h.get("q", "")) if isinstance(h, dict) else ""
            m = wants_window(q)
            if m:
                return m
    return None


def _stmt(m: dict, fn: str, a_ms: int, b_ms: int) -> str:
    return (f'SELECT {fn}(*) FROM "{m["measurement"]}" WHERE "rig_id" = \'{m["rig_id"]}\' '
            f"AND time >= {int(a_ms)}ms AND time <= {int(b_ms)}ms")


def _parse(body: dict, fn: str) -> dict[str, float]:
    out: dict[str, float] = {}
    pre = fn.lower() + "_"
    for res in body.get("results") or []:
        if res.get("error"):
            raise RuntimeError(str(res["error"]))
        for s in res.get("series") or []:
            cols = s.get("columns") or []
            for row in (s.get("values") or [])[:1]:
                for c, v in zip(cols, row):
                    if c.startswith(pre) and v is not None:
                        out[norm_address(c[len(pre):])] = float(v)
    return out


def _num(v: float | None) -> str:
    if v is None:
        return "?"
    return str(int(v)) if float(v).is_integer() else f"{v:.3f}".rstrip("0").rstrip(".")


def summarize(plc_id: str, ir: dict | None, minutes: int, now_ms: int | None = None, focus: list[str] | None = None) -> str:
    m = live_values.mapping(plc_id)
    if not m or not slic_cloud.configured():
        return ""
    b = int(now_ms if now_ms is not None else time.time() * 1000)
    a = b - minutes * 60_000
    label = f"{minutes} min" if minutes < 120 else (f"{minutes / 60:g} h" if minutes < 2880 else f"{minutes / 1440:g} days")
    head = f"BATTLESHIP HISTORY for the last {label} (read-only; {time.strftime('%H:%M', time.localtime(a / 1000))} to {time.strftime('%H:%M', time.localtime(b / 1000))} rig-PC time). "
    db = slic_cloud.rig_database(m["rig_id"])
    got: dict[str, dict[str, float]] = {}
    try:
        for fn in ("COUNT", "MIN", "MAX", "FIRST", "LAST"):
            got[fn] = _parse(slic_cloud.query(_stmt(m, fn, a, b), timeout=25.0, db=db), fn)
    except RuntimeError as exc:
        return head + "It could not be read right now (" + live_values._clean(str(exc))[:160] + "). Say the history is unavailable."
    counts = got["COUNT"]
    if not counts:
        return (head + "Nothing was logged in this window: no tag changed value, or the rig was not logging. "
                "Say so; do not guess what happened.")
    rows = sorted(counts.items(), key=lambda kv: -kv[1])
    shown = rows[:MAX_LINES]
    # Tags the question names are always reported, even when they are not among the busiest ones.
    focus = [a for a in (focus or []) if a]
    quiet = [a for a in focus if a not in counts]
    for a in focus:
        if a in counts and a not in dict(shown):
            shown.append((a, counts[a]))
    names = {}
    try:
        for r in live_values.describe({addr: None for addr, _ in shown}, ir):
            names[r["address"]] = r.get("symbol") or ""
    except Exception:  # noqa: BLE001
        pass
    lines = []
    asked = set(focus)
    for addr, n in shown:
        lo, hi = got["MIN"].get(addr), got["MAX"].get(addr)
        f, l = got["FIRST"].get(addr), got["LAST"].get(addr)
        sym = f" [{names[addr]}]" if names.get(addr) else ""
        rng = f"range {_num(lo)} to {_num(hi)}"
        if lo is not None and hi is not None and lo != hi and _num(lo) == _num(hi):
            rng = f"range {lo:.6g} to {hi:.6g} (a tiny wobble, about {hi - lo:.2g})"  # rounding would hide it
        lines.append(f"{addr}{sym}: {int(n)} logged changes; first {_num(f)}, last {_num(l)}; {rng}"
                     + ("  <- asked about" if addr in asked else ""))
    for a in quiet:
        try:
            nm = live_values.describe({a: None}, ir)[0].get("symbol") or ""
        except Exception:  # noqa: BLE001
            nm = ""
        lines.append(f"{a}{' [' + nm + ']' if nm else ''}: NO change was logged in this window (it kept its previous value the whole time)"
                     "  <- asked about")
    foot = (f"\n{len(rows)} addresses logged at least one change in the window"
            + (f"; the {len(shown)} busiest are listed" if len(rows) > len(shown) else "")
            + ". Addresses not listed logged no change (they kept their previous value). "
              "A bit that went 0 to 1 and back has range 0 to 1 and first/last may both be 0. "
              "Describe what the readings show and which machine functions they belong to; if a register's meaning is not given, say so.")
    return head + "Each tag is logged only when it changes.\n" + "\n".join(lines) + foot
