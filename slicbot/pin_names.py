"""Real pin names for GE PACSystems ladder instructions (RX3i reference).

Used by the connection-graph netlist and the SLIC readable ladder template.
Stored IR may still carry generic IN/IN1/Q labels from the importer; map by
pin order (inputs then outputs) to these names.
"""
from __future__ import annotations

# Instruction → (input pin names left→right / top→bottom, output pin names).
PIN_TABLE: dict[str, tuple[list[str], list[str]]] = {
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
    "PNIO_DEV_COMM": (["IN"], ["Q"]),
    "CALL": ([], []),
}


def named_pins(instruction: str, pins: list[dict]) -> list[dict]:
    """Return copies of pins with real names applied by order within each direction."""
    instr = str(instruction or "")
    table = PIN_TABLE.get(instr)
    out: list[dict] = []
    ins = [p for p in pins if isinstance(p, dict) and p.get("dir") != "out"]
    outs = [p for p in pins if isinstance(p, dict) and p.get("dir") == "out"]
    in_names = (table[0] if table else []) or [f"P{i + 1}" for i in range(len(ins))]
    out_names = (table[1] if table else []) or [f"Q{i + 1}" if i else "Q" for i in range(len(outs))]
    for i, pin in enumerate(ins):
        named = dict(pin)
        named["pin"] = in_names[i] if i < len(in_names) else f"P{i + 1}"
        out.append(named)
    for i, pin in enumerate(outs):
        named = dict(pin)
        named["pin"] = out_names[i] if i < len(out_names) else f"Q{i + 1}"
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
