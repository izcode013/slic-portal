"""Instruction ids learned from past projects.

Controller families number their instructions differently, but all projects of one
family share the numbering. Ids confirmed from a project's cross-reference are kept
here, so the next program of that family is understood even where its own
cross-reference is missing (a project often has a cross-reference for only some blocks).

A family is applied to a project only when it agrees with what that project itself
proved (at least one shared id, no conflicting id), never on a guess.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

PATH = Path(__file__).resolve().parent / "data" / "instruction_ids.json"
_LOCK = threading.Lock()


def _load() -> dict:
    try:
        return json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"families": []}


def _agreement(ids: dict[str, str], learned: dict[int, str]) -> tuple[int, int]:
    same = clash = 0
    for key, name in learned.items():
        known = ids.get(str(key))
        if known is None:
            continue
        if known == name:
            same += 1
        else:
            clash += 1
    return same, clash


def resolve(learned: dict[int, str]) -> dict[int, str]:
    """Ids this project can rely on: every family that agrees with what the project
    proved (at least one shared id, no clash). Proven families come first and win;
    the vendor table (Machine Edition's instructions.xml) only fills the gaps."""
    fams = []
    for fam in _load().get("families", []):
        same, clash = _agreement(fam.get("ids", {}), learned)
        if clash == 0 and same > 0:
            fams.append((1 if fam.get("vendor") else 0, -same, fam["ids"]))
    out: dict[int, str] = {}
    for _, _, ids in sorted(fams, key=lambda f: (f[0], f[1]), reverse=True):  # weakest first
        out.update({int(k): v for k, v in ids.items()})
    return out


def remember(learned: dict[int, str], source: str) -> None:
    """Add this project's confirmed ids to the family it agrees with, or start a new one."""
    if not learned:
        return
    try:
        with _LOCK:
            data = _load()
            fams = data.setdefault("families", [])
            target = None
            best_same = 0
            for fam in fams:
                if fam.get("vendor"):
                    continue
                same, clash = _agreement(fam.get("ids", {}), learned)
                if clash == 0 and same > best_same:
                    target, best_same = fam, same
            if target is None:
                target = {"name": f"family from {source}", "ids": {}, "sources": []}
                fams.append(target)
            changed = False
            for key, name in learned.items():
                if target["ids"].get(str(key)) != name:
                    target["ids"][str(key)] = name
                    changed = True
            if source and source not in target["sources"]:
                target["sources"].append(source)
                changed = True
            if changed:
                tmp = PATH.with_suffix(".tmp")
                tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
                tmp.replace(PATH)
    except OSError:
        pass  # a read-only install still imports; it just does not remember
