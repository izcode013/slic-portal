"""Plain-language transfer-pump status from a live tag snapshot.

The sentences follow the TPC program: mode last-write-wins, the run output
is on only in mode 2, and the speed reference is a later overwrite.
"""

MODES = {
    0: "Local switches",
    1: "Driller's house PLC",
    2: "This PLC",
}

# Names a driller or rig manager sees. Technicians see the tag name instead.
PLAIN = {
    "TP1_VFD_Ready": "Pump 1 drive ready",
    "TP1_VFD_Running": "Pump 1 drive running",
    "TP1_Local_PLC": "Pump 1 switch, this PLC",
    "TP1_DH_PLC": "Pump 1 switch, driller's house",
    "TP1_VFD_Run": "Pump 1 run command",
    "TP2_VFD_Ready": "Pump 2 drive ready",
    "TP2_VFD_Running": "Pump 2 drive running",
    "TP2_Local_PLC": "Pump 2 switch, this PLC",
    "TP2_DH_PLC": "Pump 2 switch, driller's house",
    "TP2_VFD_Run": "Pump 2 run command",
    "TPC_Data.TP1_Mode": "Pump 1 who is in control",
    "TPC_Data.TP1_On": "Pump 1 turned on",
    "TPC_Data.TP1_Auto": "Pump 1 level control",
    "TPC_Data.TP1_Level_Run": "Pump 1 running for level",
    "TPC_Data.TP1_Set_Speed_RPM": "Pump 1 speed setpoint",
    "TPC_Data.TP1_Speed_Ref": "Pump 1 speed command",
    "TPC_Data.TP1_Speed_Fbk": "Pump 1 measured speed",
    "TPC_Data.TP1_Current_Fbk": "Pump 1 current",
    "TPC_Data.TP2_Mode": "Pump 2 who is in control",
    "TPC_Data.TP2_On": "Pump 2 turned on",
    "TPC_Data.TP2_Auto": "Pump 2 level control",
    "TPC_Data.TP2_Level_Run": "Pump 2 running for level",
    "TPC_Data.TP2_Set_Speed_RPM": "Pump 2 speed setpoint",
    "TPC_Data.TP2_Speed_Ref": "Pump 2 speed command",
    "TPC_Data.TP2_Speed_Fbk": "Pump 2 measured speed",
    "TPC_Data.TP2_Current_Fbk": "Pump 2 current",
    "TPC_Data.Tank_Level": "Tank level",
    "TPC_Data.Tank_Level_SP": "Tank setpoint",
    "TPC_Data.Tank_Start_Level": "Level control start",
    "TPC_Data.Tank_Stop_Level": "Level control stop",
    "TPC_Data.Tank_Level_Error": "Amount above setpoint",
    "TPC_Data.Level_Probe": "Level probe",
    "HMI.TP1_On": "Screen, pump 1 on",
    "HMI.TP2_On": "Screen, pump 2 on",
    "HMI.TP1_Level_Control": "Screen, pump 1 level control",
    "HMI.TP2_Level_Control": "Screen, pump 2 level control",
    "HMI.Tank_Set_Level": "Screen tank setpoint",
}

_MODE_TAGS = {"TPC_Data.TP1_Mode", "TPC_Data.TP2_Mode"}
_PERCENT_TAGS = {
    "TPC_Data.TP1_Speed_Ref", "TPC_Data.TP2_Speed_Ref",
    "TPC_Data.Tank_Level", "TPC_Data.Tank_Level_SP",
    "TPC_Data.Tank_Start_Level", "TPC_Data.Tank_Stop_Level",
    "HMI.Tank_Set_Level",
}
_RPM_TAGS = {
    "TPC_Data.TP1_Set_Speed_RPM", "TPC_Data.TP2_Set_Speed_RPM",
    "TPC_Data.TP1_Speed_Fbk", "TPC_Data.TP2_Speed_Fbk",
}
_AMP_TAGS = {"TPC_Data.TP1_Current_Fbk", "TPC_Data.TP2_Current_Fbk"}


def _yes(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "on", "yes"}
    return bool(value)


def _num(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _mode(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def pump_view(values: dict, pump: str) -> dict:
    """Status for TP1 or TP2."""
    mode = _mode(values.get(f"TPC_Data.{pump}_Mode"))
    ready = _yes(values.get(f"{pump}_VFD_Ready"))
    local = _yes(values.get(f"{pump}_Local_PLC"))
    dh = _yes(values.get(f"{pump}_DH_PLC"))
    run = _yes(values.get(f"{pump}_VFD_Run"))
    running = _yes(values.get(f"{pump}_VFD_Running"))
    on = _yes(values.get(f"TPC_Data.{pump}_On"))
    auto = _yes(values.get(f"TPC_Data.{pump}_Auto"))
    level_run = _yes(values.get(f"TPC_Data.{pump}_Level_Run"))
    speed_ref = _num(values.get(f"TPC_Data.{pump}_Speed_Ref"))
    speed_fbk = _num(values.get(f"TPC_Data.{pump}_Speed_Fbk"))
    setpoint = _num(values.get(f"TPC_Data.{pump}_Set_Speed_RPM"))
    start = values.get("TPC_Data.Tank_Start_Level")
    name = "Transfer pump 1" if pump == "TP1" else "Transfer pump 2"

    if running or speed_fbk > 1:
        state = "Running"
    elif mode == 2 and run and speed_ref > 0:
        state = "Commanded to run"
    else:
        state = "Stopped"

    return {
        "pump": pump,
        "name": name,
        "state": state,
        "mode": mode,
        "mode_label": MODES.get(mode, "No reading"),
        "run_on": run,
        "running": running,
        "speed_ref": speed_ref,
        "speed_fbk": speed_fbk,
        "raw": (
            f"{pump}_VFD_Ready={ready}  {pump}_Local_PLC={local}  {pump}_DH_PLC={dh}  "
            f"{pump}_VFD_Run={run}  TPC_Data.{pump}_Mode={mode}  "
            f"TPC_Data.{pump}_On={on}  TPC_Data.{pump}_Speed_Ref={speed_ref}"
        ),
        "summary": _summary(
            mode, ready, local, dh, run, running, on, auto, level_run,
            speed_ref, speed_fbk, setpoint, start,
        ),
    }


def _summary(mode, ready, local, dh, run, running, on, auto, level_run,
             speed_ref, speed_fbk, setpoint, start) -> str:
    if mode == 2:
        run_text = "on" if run else "off"
        if running or speed_fbk > 1:
            return (
                f"The drive reports {speed_fbk:.0f} RPM. This PLC is in control "
                f"and the run output is {run_text}."
            )
        if not on:
            return (
                f"This PLC is in control, so the run output is {run_text}. "
                f"The pump is off, so the speed reference is {speed_ref:.0f}%."
            )
        if auto and not level_run:
            start_text = start if start is not None else "the start level"
            return (
                f"This PLC is in control and level control is selected. "
                f"The pump waits until the tank rises above {start_text}. "
                f"The speed reference is {speed_ref:.0f}%."
            )
        if auto and level_run:
            return (
                f"This PLC is in control and level control is running. "
                f"The speed reference is {speed_ref:.0f}%."
            )
        return (
            f"This PLC is in control and manual speed is selected. "
            f"A setpoint of {setpoint:.0f} RPM gives a speed reference of {speed_ref:.0f}%."
        )
    if mode == 1:
        return (
            "The switch is on the driller's house PLC. "
            "This PLC turns its run output off and does not command the pump."
        )
    if mode == 0:
        if not ready and not local and not dh:
            return (
                "The drive is not ready and both switch inputs are off, "
                "so the pump stays on local switches. This PLC leaves the run output off."
            )
        return "The pump is on local switches. This PLC leaves the run output off."
    return "No mode was read for this pump."


def plain_label(tag: str) -> str:
    return PLAIN.get(tag, tag.replace("_", " "))


def plain_value(tag: str, value) -> str:
    """On/Off and words a driller can read. Technicians do not use this."""
    if value is None or value == "NOT FOUND":
        return "No reading"
    if tag in _MODE_TAGS:
        try:
            return MODES.get(int(value), str(value))
        except (TypeError, ValueError):
            return str(value)
    if isinstance(value, bool) or (isinstance(value, str) and value.strip().lower() in {"true", "false"}):
        return "On" if _yes(value) else "Off"
    if tag in _PERCENT_TAGS:
        return f"{_num(value):.0f}%"
    if tag in _RPM_TAGS:
        return f"{_num(value):.0f} RPM"
    if tag in _AMP_TAGS:
        return f"{_num(value):.0f} A"
    return str(value)


def plain_rows(values: dict) -> list[dict]:
    return [{"What": plain_label(tag), "Now": plain_value(tag, value)} for tag, value in values.items()]


def plain_snapshot_text(snap: dict) -> str:
    """Live state in driller words, for the screen and for the answer."""
    if "error" in snap:
        return f"The PLC could not be read ({snap['error']}). Say so in the answer."
    lines = [f"LIVE PUMP STATE read at {snap['time']} UTC (read-only)."]
    lines.append(
        "Talk in short rig sentences. Say 'it is not ready', not 'ready is off' or False. "
        "Do not use tag names."
    )
    lines += [f"{plain_label(tag)} = {plain_value(tag, value)}" for tag, value in snap["values"].items()]
    return "\n".join(lines)


def tank_view(values: dict) -> dict:
    return {
        "level": values.get("TPC_Data.Tank_Level"),
        "setpoint": values.get("TPC_Data.Tank_Level_SP"),
        "start": values.get("TPC_Data.Tank_Start_Level"),
        "stop": values.get("TPC_Data.Tank_Stop_Level"),
    }


def _pump_name(pump: str) -> str:
    return "Pump 1" if pump == "TP1" else "Pump 2"


def _running_now(values: dict, pump: str) -> bool:
    view = pump_view(values, pump)
    return view["running"] or view["speed_fbk"] > 1


def crew_marks(values: dict, pump: str) -> list[str]:
    """Short misses for the drawing. Empty when the pump is running."""
    if _running_now(values, pump):
        return []
    view = pump_view(values, pump)
    ready = _yes(values.get(f"{pump}_VFD_Ready"))
    on = _yes(values.get(f"TPC_Data.{pump}_On"))
    auto = _yes(values.get(f"TPC_Data.{pump}_Auto"))
    level_run = _yes(values.get(f"TPC_Data.{pump}_Level_Run"))
    marks = []
    if not ready:
        marks.append("Not made ready")
    if view["mode"] != 2:
        marks.append("Not switched over")
    elif not on:
        marks.append("Not turned on")
    elif auto and not level_run:
        marks.append("Waiting on the tank")
    elif view["speed_ref"] <= 0:
        marks.append("No speed given")
    else:
        marks.append("Not turning")
    return marks


def _mark_sentence(mark: str, plural: bool) -> str:
    if mark == "Not made ready":
        return "The drives were not made ready." if plural else "The drive was not made ready."
    if mark == "Not switched over":
        return "They were not switched over to run." if plural else "It was not switched over to run."
    if mark == "Not turned on":
        return "They were not turned on." if plural else "It was not turned on."
    if mark == "Waiting on the tank":
        return "They are waiting on the tank." if plural else "It is waiting on the tank."
    if mark == "No speed given":
        return "They were not given any speed." if plural else "It was not given any speed."
    return "They are not turning." if plural else "It is not turning."


def crew_sentence(values: dict, pump: str) -> str:
    """What a driller or rig manager hears about one pump."""
    name = _pump_name(pump)
    if _running_now(values, pump):
        return f"{name} is running."
    marks = crew_marks(values, pump)
    bits = [f"{name} is not running."]
    bits += [_mark_sentence(mark, plural=False) for mark in marks]
    return " ".join(bits)


def _tank_sentence(values: dict) -> str:
    tank = tank_view(values)
    try:
        level_n = float(tank["level"])
    except (TypeError, ValueError):
        level_n = None
    try:
        setpoint_n = float(tank["setpoint"])
    except (TypeError, ValueError):
        setpoint_n = None
    if level_n is None:
        level_words = "I can't see the tank."
    elif level_n <= 0:
        level_words = "The tank is empty."
    else:
        level_words = f"The tank is at {level_n:.0f}%."
    if setpoint_n is None:
        set_words = "I can't see the tank setting."
    elif setpoint_n <= 0:
        set_words = "A tank level was not set."
    else:
        set_words = f"The tank level is set to {setpoint_n:.0f}%."
    return f"{level_words} {set_words}"


def rig_brief(values: dict) -> str:
    """One or two sentences for the top of the crew chat."""
    first = crew_marks(values, "TP1")
    second = crew_marks(values, "TP2")
    running = (_running_now(values, "TP1"), _running_now(values, "TP2"))
    if running == (True, True):
        return "Both pumps are running."
    if running == (False, False) and first == second:
        missed = " ".join(_mark_sentence(mark, plural=True) for mark in first)
        return f"Both pumps are not running. {missed}".strip()
    return f"{crew_sentence(values, 'TP1')} {crew_sentence(values, 'TP2')}"


def offline_answer(snap: dict, technical: bool = False) -> str:
    """Answer from the live tags when no AI service is configured."""
    if "error" in snap:
        return f"The PLC could not be read. {snap['error']}"
    values = snap.get("values") or {}
    lines = [f"Read at {snap.get('time', '')} UTC."]
    for pump in ("TP1", "TP2"):
        view = pump_view(values, pump)
        lines.append(f"**{view['name']} — {view['state']} ({view['mode_label']})**")
        lines.append(view["summary"])
    tank = tank_view(values)
    lines.append(
        f"Tank level is {tank['level']}%. Setpoint is {tank['setpoint']}%. "
        f"Level control starts above {tank['start']}% and stops at {tank['stop']}%."
    )
    if technical:
        lines.append("Tags as read:")
        lines += [f"`{tag}` = {value}" for tag, value in values.items()]
        return "\n\n".join(lines)
    return rig_brief(values) + " " + _tank_sentence(values)


AI_UNAVAILABLE = "AI service not available"


def ai_connected() -> bool:
    """True when the answer service is enabled and a key is linked."""
    return ai_block_reason() is None


def ai_block_reason(crew: bool = False) -> str | None:
    """Why a question cannot be sent to the configured AI, or None when it can."""
    from . import config

    if not config.AI_ENABLED:
        return AI_UNAVAILABLE
    from . import prefs
    provider = prefs.active_ai()
    if provider == "claude" and not config.ANTHROPIC_API_KEY:
        return AI_UNAVAILABLE
    if provider == "grok" and not config.XAI_API_KEY:
        return AI_UNAVAILABLE
    return None


def ai_service_error(exc: BaseException, crew: bool = False) -> str:
    """Friendly message when an AI call fails. Coin detail is stored separately."""
    return AI_UNAVAILABLE


def ai_coin_status(exc: BaseException | None = None) -> str | None:
    """Coin line only while the AI service is connected (or after a connected call)."""
    if not ai_connected():
        return None
    if exc is None:
        return "Coins: available"
    text = f"{type(exc).__name__}: {exc}".lower()
    if any(
        word in text
        for word in (
            "402",
            "insufficient_quota",
            "insufficient credits",
            "credit",
            "billing",
            "spending limit",
            "payment required",
            "quota",
            "balance",
        )
    ):
        return "Coins: depleted / spending limit"
    return "Coins: unknown"
