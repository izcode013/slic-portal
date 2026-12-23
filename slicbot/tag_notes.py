"""Plain-language notes about tags (what a value is, its units), written by people at the rig.

Stored per PLC in the portal's own folder (plc_programs/<plc>/tag_notes.json), keyed by the normalised address so a note
survives a new program version.  Notes are read by the portal (Tags table) and given to SlicBot as data.  They are never
sent to a PLC or any device.  Only the note text, units, who and when are kept."""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path

from slicbot import programs
from slicbot.xref import norm_address

MAX_NOTE = 300
MAX_UNITS = 16
MAX_NOTES = 5000
_ADDR_OK = re.compile(r"^(?:DB\d+\.DB[XBWD]\d+(?:\.[0-7])?|[IQM][BWD]?\d+(?:\.[0-7])?|P[IQ][BWD]\d+)$")
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_lock = threading.Lock()


class NoteError(ValueError):
    """A problem the person can fix; the text is safe to show."""


def _file(plc_id: str) -> Path:
    return programs._plc_dir(plc_id) / "tag_notes.json"


def _clean(text: str, limit: int) -> str:
    return " ".join(_CTRL.sub(" ", str(text or "")).split())[:limit]


def load(plc_id: str) -> dict:
    try:
        data = json.loads(_file(plc_id).read_text(encoding="utf-8"))
    except (OSError, ValueError, programs.ProgramError):
        return {}
    notes = data.get("notes") if isinstance(data, dict) else None
    return notes if isinstance(notes, dict) else {}


def save_note(plc_id: str, address: str, note: str, units: str, user: str) -> dict:
    """Add, change or (when both note and units are empty) remove one note.  Returns the stored entry or {}."""
    key = norm_address(address)
    if not _ADDR_OK.match(key):
        raise NoteError("That is not a valid tag address.")
    note, units = _clean(note, MAX_NOTE), _clean(units, MAX_UNITS)
    with _lock:
        notes = load(plc_id)
        if not note and not units:
            notes.pop(key, None)
            entry: dict = {}
        else:
            if key not in notes and len(notes) >= MAX_NOTES:
                raise NoteError("Too many tag notes for this PLC.")
            entry = {"note": note, "units": units, "updated_by": _clean(user, 60) or "unknown",
                     "updated_at": int(time.time())}
            notes[key] = entry
        path = _file(plc_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tag_notes_", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"notes": notes}, fh, ensure_ascii=False, indent=1, sort_keys=True)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    return entry


def label(entry: dict | None) -> str:
    """One line for the chat: 'Block position (ft)'."""
    if not entry:
        return ""
    text = entry.get("note") or ""
    return f"{text} ({entry['units']})" if entry.get("units") and text else (text or f"units: {entry.get('units')}")
