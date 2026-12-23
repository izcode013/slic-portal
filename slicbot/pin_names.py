"""Real pin names for GE PACSystems ladder instructions (RX3i reference).

Used by the connection-graph netlist and the SLIC readable ladder template.
Stored IR may still carry generic IN/IN1/Q labels from the importer; map by
pin order (inputs then outputs) to these names.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

# Instruction → (input pin names left→right / top→bottom, output pin names).
PIN_TABLE: dict[str, tuple[list[str], list[str]]] = {
    # Real / double compares share the INT layout; timers and counters name their
    # preset and the instance variable drawn on the box.
    "GT_REAL": (["IN1", "IN2"], ["Q"]), "GE_REAL": (["IN1", "IN2"], ["Q"]),
    "LT_REAL": (["IN1", "IN2"], ["Q"]), "LE_REAL": (["IN1", "IN2"], ["Q"]),
    "EQ_REAL": (["IN1", "IN2"], ["Q"]), "NE_REAL": (["IN1", "IN2"], ["Q"]),
    "GT_DINT": (["IN1", "IN2"], ["Q"]), "GE_DINT": (["IN1", "IN2"], ["Q"]),
    "LT_DINT": (["IN1", "IN2"], ["Q"]), "LE_DINT": (["IN1", "IN2"], ["Q"]),
    "EQ_DINT": (["IN1", "IN2"], ["Q"]), "NE_DINT": (["IN1", "IN2"], ["Q"]),
    "TMR_TENTHS": (["PV"], ["Q"]), "ONDTR_TENTHS": (["PV"], ["Q"]),
    "OFDT_TENTHS": (["PV"], ["Q"]), "UPCTR": (["PV"], ["Q"]), "DNCTR": (["PV"], ["Q"]),
    "SCALE_INT": (["IHI", "ILO", "OHI", "OLO", "IN"], ["OUT"]),
    "SCALE_DINT": (["IHI", "ILO", "OHI", "OLO", "IN"], ["OUT"]),
    "RANGE_INT": (["L1", "L2", "IN"], ["Q"]),
    "MOVE_INT": (["IN"], ["Q"]),
    "MOVE_BOOL": (["IN"], ["Q"]),
    "MOVE_WORD": (["IN"], ["Q"]),
    "MOVE_DINT": (["IN"], ["Q"]),
    "MOVE_REAL": (["IN"], ["Q"]),
    "ADD_INT": (["IN1", "IN2"], ["Q"]),
    "SUB_INT": (["IN1", "IN2"], ["Q"]),
    "MUL_INT": (["IN1", "IN2"], ["Q"]),
    "DIV_INT": (["IN1", "IN2"], ["Q"]),
    "ADD_DINT": (["IN1", "IN2"], ["Q"]),
    "SUB_DINT": (["IN1", "IN2"], ["Q"]),
    "MUL_DINT": (["IN1", "IN2"], ["Q"]),
    "DIV_DINT": (["IN1", "IN2"], ["Q"]),
    "ADD_REAL": (["IN1", "IN2"], ["Q"]),
    "SUB_REAL": (["IN1", "IN2"], ["Q"]),
    "MUL_REAL": (["IN1", "IN2"], ["Q"]),
    "DIV_REAL": (["IN1", "IN2"], ["Q"]),
    "GT_INT": (["IN1", "IN2"], ["Q"]),
    "GE_INT": (["IN1", "IN2"], ["Q"]),
    "LT_INT": (["IN1", "IN2"], ["Q"]),
    "LE_INT": (["IN1", "IN2"], ["Q"]),
    "EQ_INT": (["IN1", "IN2"], ["Q"]),
    "NE_INT": (["IN1", "IN2"], ["Q"]),
    "SWAP_WORD": (["IN"], ["Q"]),
    "DINT_TO_INT": (["IN"], ["Q"]),
    "INT_TO_REAL": (["IN"], ["Q"]),
    "REAL_TO_INT": (["IN"], ["Q"]),
    "REAL_TO_DINT": (["IN"], ["Q"]),
    "DINT_TO_REAL": (["IN"], ["Q"]),
    "PNIO_DEV_COMM": (["IN"], ["Q"]),
    "CALL": ([], []),
}


class _PinTable(dict):
    """PIN_TABLE entries win; instructions it does not list fall back to the pin names
    read from Machine Edition's own instruction tables (data/vendor_pins.json)."""

    _vendor: dict | None = None

    @classmethod
    def vendor(cls) -> dict:
        if cls._vendor is None:
            try:
                path = Path(__file__).resolve().parent / "data" / "vendor_pins.json"
                raw = json.loads(path.read_text(encoding="utf-8")).get("pins", {})
                cls._vendor = {k: (list(v[0]), list(v[1])) for k, v in raw.items()}
            except (OSError, ValueError, IndexError, TypeError):
                cls._vendor = {}
        return cls._vendor

    def get(self, key, default=None):
        found = dict.get(self, key)
        if found is None:
            found = self.vendor().get(key)
        return default if found is None else found


PIN_TABLE = _PinTable(PIN_TABLE)


def pin_index(name: str) -> int:
    """Physical pin row from the importer's generic name: IN/Q = 0, IN4/Q4 = 4."""
    m = re.fullmatch(r"(?:IN|Q|OUT)(\d*)", str(name or ""))
    return int(m.group(1)) if m and m.group(1) else 0


def named_pins(instruction: str, pins: list[dict]) -> list[dict]:
    """Return copies of pins with real names, placed by their physical pin row.

    A pin fed by another box has no operand, so list order is not pin order:
    the importer's generic name (IN, IN1, IN4...) carries the row.
    """
    instr = str(instruction or "")
    table = PIN_TABLE.get(instr)
    out: list[dict] = []
    for pin in pins:
        if not isinstance(pin, dict):
            continue
        idx = pin.get("index")
        if idx is None:
            idx = pin_index(pin.get("pin"))
        idx = int(idx)
        named = dict(pin)
        named["index"] = idx
        names = (table[1] if pin.get("dir") == "out" else table[0]) if table else []
        if idx < len(names):
            named["pin"] = names[idx]
        elif pin.get("dir") == "out":
            named["pin"] = "Q" if idx == 0 else f"Q{idx}"
        else:
            named["pin"] = f"IN{idx}" if idx else "IN"
        out.append(named)
    return out


def format_pin_operands(instruction: str, pins: list[dict]) -> str:
    """Compact `L1=5200, L2=32767, IN=MU_AnInScaled` for netlist text."""
    parts = []
    for pin in named_pins(instruction, pins):
        op = pin.get("operand") or {}
        value = op.get("tag") if op.get("tag") not in (None, "") else op.get("literal")
        if value in (None, ""):
            continue
        parts.append(f"{pin.get('pin')}={value}")
    return ", ".join(parts)
