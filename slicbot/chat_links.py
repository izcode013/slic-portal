"""One-click links from a chat answer to the portal's History page (table or graph).

The model never writes URLs.  Links are built here from tags that are checked against the columns
battleship really logs, with an allow-listed time range, and always point inside the portal (relative path).
Read-only: a link only opens a page that shows logged values."""
from __future__ import annotations

import re
from urllib.parse import quote

from slicbot import xref

MAX_TAGS = 12
RANGES = ("15m", "1h", "6h", "24h", "7d")
_DEFAULT_RANGE = "1h"

_INTENT = re.compile(
    r"\b(graph|plot|chart|trend|history|historical|over time|table of|csv|export|"
    r"(?:last|past)\s+(?:\d+\s*)?(?:min|minute|hour|hr|day|week)s?)\b", re.I)
_ADDR = re.compile(
    r"(?<![A-Za-z0-9_.])(?:DI|DB)\s*\d+\s*\.\s*DB[XBWD]\s*\d+(?:\.[0-7])?(?![A-Za-z0-9_])|"
    r"(?<![A-Za-z0-9_.])%(?:AI|AQ|[RIQMGTSABCLK])\d{1,6}(?:\.\d+)?(?![A-Za-z0-9_])|"
    r"(?<![A-Za-z0-9_.])[IQM]\s*\d+\.[0-7](?![A-Za-z0-9_])|(?<![A-Za-z0-9_.])[IQM][BWD]\s*\d+(?![A-Za-z0-9_.])", re.I)
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
_RANGE_RULES = (
    ("15m", re.compile(r"\b15\s*(?:min|minute)s?\b|\bquarter hour\b", re.I)),
    ("7d", re.compile(r"\b7\s*days?\b|\b(?:a|one|this|last|past)\s+week\b", re.I)),
    ("24h", re.compile(r"\b24\s*(?:h|hr|hour)s?\b|\b(?:a|one|last|past)\s+day\b|\btoday\b|\byesterday\b", re.I)),
    ("6h", re.compile(r"\b6\s*(?:h|hr|hour)s?\b|\bsix hours?\b", re.I)),
    ("1h", re.compile(r"\b1\s*(?:h|hr|hour)\b|\b(?:an|one|last|past)\s+hour\b", re.I)),
)


def wants_history(question: str) -> bool:
    return bool(_INTENT.search(question or ""))


def pick_range(question: str) -> str:
    for key, rx in _RANGE_RULES:
        if rx.search(question or ""):
            return key
    return _DEFAULT_RANGE


def prefers_table(question: str) -> bool:
    q = question or ""
    return bool(re.search(r"\b(table|csv|export|spreadsheet)\b", q, re.I)) and not re.search(r"\b(graph|plot|chart|trend)\b", q, re.I)


def candidate_addresses(question: str, answer: str, ir: dict | None) -> list[str]:
    """Normalised addresses mentioned in the question first, then in the answer; tag names in the question count too."""
    out: list[str] = []

    def add(a: str) -> None:
        n = xref.norm_address(a)
        if n and n not in out:
            out.append(n)

    by_name = {}
    for t in (ir or {}).get("tags") or []:
        if isinstance(t, dict) and t.get("name") and t.get("address"):
            by_name.setdefault(str(t["name"]).lower(), t["address"])
    found = [(m.start(), m.group(0)) for m in _ADDR.finditer(question or "")]
    found += [(m.start(), by_name[m.group(0).lower()]) for m in _WORD.finditer(question or "") if m.group(0).lower() in by_name]
    for _, a in sorted(found):  # in the order the person wrote them
        add(a)
    for m in _ADDR.finditer(answer or ""):
        add(m.group(0))
    return out


_REFERS = re.compile(r"\b(these|those|them|they|all (?:of )?(?:the|these|those)|same|above|listed)\b", re.I)
_ALL = re.compile(r"\ball\b", re.I)


def build(question: str, answer: str, ir: dict | None, logged: dict, rig_id: str, plc_id: str,
          history: list | None = None) -> dict | None:
    """{'tags': [...], 'range': '1h', 'capped': bool, 'graph': path, 'table': path} or None when no link applies."""
    if not wants_history(question) or not rig_id or not plc_id or not logged:
        return None
    if len(str(rig_id)) > 80 or len(str(plc_id)) > 80 or "/" in str(rig_id) + str(plc_id) or ".." in str(rig_id) + str(plc_id):
        return None
    asked = [a for a in candidate_addresses(question, "", ir) if a in logged]
    # tags the person named are the graph; tags only mentioned in the answer are used when none were named
    cands = asked or [a for a in candidate_addresses(question, answer, ir) if a in logged]
    if not cands and _REFERS.search(question or ""):  # "these tags": take them from the last few turns of the chat
        for h in reversed((history or [])[-4:]):
            text = f"{h.get('q', '')}\n{h.get('a', '')}" if isinstance(h, dict) else ""
            for a in candidate_addresses(text, "", ir):
                if a in logged and a not in cands:
                    cands.append(a)
            if cands:
                break
    if not cands and _ALL.search(question or ""):  # "all tags": everything battleship logs for this PLC
        cands = sorted(logged)
    if not cands:
        return None
    capped = len(cands) > MAX_TAGS
    tags = cands[:MAX_TAGS]
    rng = pick_range(question)
    base = f"/rigs/{quote(str(rig_id), safe='')}/plcs/{quote(str(plc_id), safe='')}/tag-history?tags={quote(','.join(tags), safe=',.')}&range={rng}"
    return {"tags": tags, "range": rng, "capped": capped, "graph": base + "&view=graph", "table": base + "&view=table"}


_RANGE_LABEL = {"15m": "last 15 minutes", "1h": "last hour", "6h": "last 6 hours", "24h": "last 24 hours", "7d": "last 7 days"}


def markdown(link: dict, symbols: dict[str, str] | None = None, table_first: bool = False) -> str:
    n = len(link["tags"])
    what = f"{n} tag{'s' if n != 1 else ''}, {_RANGE_LABEL[link['range']]}"
    names = []
    for a in link["tags"][:4]:
        s = (symbols or {}).get(a)
        names.append(f"{s} ({a})" if s else a)
    items = [("Open graph", link["graph"]), ("Open table", link["table"])]
    if table_first:
        items.reverse()
    out = "\n\n" + "  ·  ".join(f"[{label} — {what}]({url})" for label, url in items)
    out += "\n\nTags in the link: " + ", ".join(names) + (f" and {n - 4} more" if n > 4 else "") + "."
    if link["capped"]:
        out += f" The History page shows at most {MAX_TAGS} tags, so only the first {MAX_TAGS} are included."
    return out
