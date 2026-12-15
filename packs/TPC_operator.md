# Operator words for the TPC panel (hand-written, kept when the program pack is regenerated)

Use these exact panel labels when you tell anyone which way to turn the selector switch. Each pump (pump 1, pump 2) has its own selector switch with three positions. The HMI shows the same words.

| Switch position (printed on panel) | HMI shows | What it means | Program |
| --- | --- | --- | --- |
| LOCAL PLC | LOCAL PLC | Pump is controlled by the local PLC: the On/Off button, Level control / Manual speed and the settings on this screen work. | Input TPx_Local_PLC on, mode 2 |
| DH PLC | DH PLC | Pump is controlled by the DH (driller's house) PLC. The On button on this screen is cancelled. | Input TPx_DH_PLC on, mode 1 |
| LOCAL SWITCHES | LOCAL SWITCHES | Pump is operated from the local switches on the panel; PLC/HMI commands are not active. | Neither input on (mode 0 is also set when the drive is not ready) |

A pump only takes the On button and settings from this screen when its selector switch is on LOCAL PLC.
"LOCAL PLC", "DH PLC" and "LOCAL SWITCHES" are panel labels and may be used in driller answers, written exactly like that in capitals.

## Run signal vs. pump actually turning (important)

- The run signal to the drive is ON whenever the selector switch is on LOCAL PLC. It only enables the drive.
- On LOCAL PLC, how fast the pump is asked to turn is decided by the speed command (0-100 %). Speed command 0 % = pump stopped, even with the run signal on.
- So "run signal on, speed command 0 %" is NORMAL (for example level control waiting for the start level, or pump Off). It is not a fault and not a mismatch.
- Whether a pump is actually running: use the drive running signal from the drive (TPx_VFD_Running) first. On = the drive reports it is running; off = it reports it is not. This is the only reading that works in every switch position.
- The speed command only says what this PLC is asking for, and only matters on LOCAL PLC. On LOCAL SWITCHES or DH PLC this PLC is not in control, so a 0 % speed command does NOT mean the pump is stopped.
- If the drive running signal could not be read (NOT FOUND), say you can't confirm whether the pump is turning. Do not decide from the speed command unless the switch is on LOCAL PLC.

## Which way the selector switch is turned (important)

- Read the switch position from the switch inputs themselves: TPx_Local_PLC on = LOCAL PLC, TPx_DH_PLC on = DH PLC, both off = LOCAL SWITCHES.
- Do NOT work out the switch position from the mode number. Mode 0 is also forced when the drive is not ready, whichever way the switch is turned. So "mode 0 and drive not ready" does not mean the switch is on LOCAL SWITCHES.
- If the switch inputs could not be read, say the switch position is not known.
