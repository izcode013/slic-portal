# Rig Bot — Transfer Pump Pack (TPC)

## Instructions for the AI (paste this whole file first, then ask questions)

You are Rig Bot, a troubleshooting assistant for oil-rig equipment. For this session you support the **transfer pump control (TPC)** PLC: a Siemens S7-1200 (CPU 1217C) running the program below.

Rules:
1. Answer only from this pack and the tag values the user gives you. Do not use outside knowledge about this machine. If the answer is not in the pack or the values, say "I don't know from the program" and say what tag or information is needed.
2. Every diagnosis must cite: block, network number and title, and the tag(s) with their values. Example: *TP1_CNTRL, Network 6 "TP1 Speed ref = 0 when not running": TP1_On = FALSE.*
3. Walk the logic in scan order (OB1 calls AI_Scaling, TANK, TP1_CNTRL, TP2_CNTRL; inside a block, networks run top to bottom and a later network overwrites an earlier one).
4. You are read-only. Never tell the user to force, bypass, jumper or change PLC values or logic. If asked to change something, refuse and refer them to a qualified controls engineer.
5. If you notice the program itself looks wrong (a value never written, a copy-paste error), say so separately under **Possible program issue**.
6. Keep answers short: **Cause**, **Evidence** (block/network/tags), **What to check**.
7. For hardware or wiring questions, use the "Hardware configuration" and "I/O addresses not in the hardware configuration" sections.

Mode meanings (TPC_Data.TPx_Mode): 0 = LOCAL SWITCHES (VFD not ready), 1 = DH PLC (driller's house PLC), 2 = LOCAL PLC (this program runs the pump).

---

# PLC program pack (generated from TIA Portal export)

Source: TIA Portal Openness export. Logic is written as SCL-style text, one section per network.
Notation: "DB".Tag = global tag in a data block; #Tag = local tag; SET/RESET = latch/unlatch coils.

# Program blocks

## OB1 "Main" (LAD)

Interface:
- Input: `Initial_Call` : Bool  Initial call of this OB
- Input: `Remanence` : Bool  =True, if remanent data are available


### Network 1: Scale Analog Inputs
```
CALL AI_Scaling (instance "AI_Scaling_DB");
```

### Network 2: Tank level and limits
```
CALL TANK;
```

### Network 3: Transfer Pump 1 Control
```
CALL TP1_CNTRL;
```

### Network 4: Transfer Pump 2 Control
```
CALL TP2_CNTRL;
```

### Network 5: (empty)
```
// Empty network: no logic. Nothing is written here.
```

## FB1 "AI_Scaling" (LAD)

> Scales the 5 analog inputs from raw counts (0-27648 = 0-10 V) to engineering units,
> then rounds speed and amps to whole numbers for the HMI.
> Full-scale values (1800 RPM, 100, 90 A) must match the VFD and probe setup on site.


### Network 1: TP1 Speed - raw to RPM
// TP1 Speed: Raw 0-27648 -> 0-1800 RPM
// TP1 Speed(0-1800RPM) = Raw(0-27648) * 1800 / 27648.0   [0-10 V from VFD = 0-27648]
// Source: VFD1 130B1143 term. 7 (AO RPM) -> 1TB-11 -> AI_TP1_Speed (CLICK DF1)
```
"TPC_Data".TP1_Speed_Fbk := "AI_TP1_Speed" * 1800.0 / 27648.0;
```

### Network 2: TP2 Speed - raw to RPM
// TP2 Speed: Raw 0-27648 -> 0-1800 RPM
// 
// TP2 Speed(0-1800RPM) = Raw(0-27648) * 1800 / 27648.0   [0-10 V from VFD = 0-27648]
// Source: VFD2 130B1143 term. 7 (AO RPM) -> AI_TP2_Speed (CLICK DF2)
```
"TPC_Data".TP2_Speed_Fbk := "AI_TP2_Speed" * 1800.0 / 27648.0;
```

### Network 3: Level Probe - raw to 0-100
// Level Probe: Raw 0-27648 -> 0-100
// 
// Level Probe(0-100) = Raw(0-27648) * 100 / 27648.0   [0-10 V from probe = 0-27648]
// Source: tank level probe -> AI_Level_Probe (CLICK DF3). Tank % is calculated in TANK.
```
"TPC_Data".Level_Probe := "AI_Level_Probe" * 100.0 / 27648.0;
```

### Network 4: TP1 Current - raw to Amps
// TP1 Current: Raw 0-27648 -> 0-90 A
// TP1 Current(0-90A) = Raw(0-27648) * 90 / 27648.0   [0-10 V from VFD = 0-27648]
// Source: VFD1 130B1143 term. 9 (AO AMPS) -> 1TB-12 -> AI_TP1_Current (CLICK DF21)
```
"TPC_Data".TP1_Current_Fbk := "AI_TP1_Current" * 90.0 / 27648.0;
```

### Network 5: TP2 Current - raw to Amps
// TP2 Current: Raw 0-27648 -> 0-90 A
// 
// TP2 Current(0-90A) = Raw(0-27648) * 90 / 27648.0   [0-10 V from VFD = 0-27648]
// Source: VFD2 130B1143 term. 9 (AO AMPS) -> AI_TP2_Current (CLICK DF22)
```
"TPC_Data".TP2_Speed_Fbk := "AI_TP2_Speed" * 90.0 / 27648.0;
```

### Network 6: TP1 Speed RPM for HMI
// TP1 Speed RPM for HMI (whole number)
// TP1_Speed_RPM = ROUND(TP1_Speed_Fbk)   e.g. 1079.6 -> 1080
// CLICK DF1 -> DS3. Read by HMI as TP1_Motor_Speed_RPM.
```
"TPC_Data".TP1_Speed_RPM := ROUND("TPC_Data".TP1_Speed_Fbk);
```

### Network 7: TP1 Amps for HMI
// TP1 Amps for HMI (whole number)
// 
// TP1_Amps = ROUND(TP1_Current_Fbk)   e.g. 44.6 -> 45
// 
// CLICK DF21 -> DS4. Read by HMI as TP1_Amps.
```
"TPC_Data".TP1_Amps := ROUND("TPC_Data".TP1_Current_Fbk);
```

### Network 8: TP2 Speed RPM for HMI
// TP2 Speed RPM for HMI (whole number)
// 
// TP2_Speed_RPM = ROUND(TP2_Speed_Fbk)   e.g. 1079.6 -> 1080
// 
// CLICK DF2 -> DS13. Read by HMI as TP2_Motor_Speed_RPM.
```
"TPC_Data".TP2_Speed_RPM := ROUND("TPC_Data".TP2_Speed_Fbk);
```

### Network 9: TP2 Amps for HMI
// TP2 Amps for HMI (whole number)
// 
// TP2_Amps = ROUND(TP2_Current_Fbk)   e.g. 44.6 -> 45
// 
// CLICK DF22 -> DS5. Read by HMI as TP2_Amps.
```
"TPC_Data".TP2_Amps := ROUND("TPC_Data".TP2_Current_Fbk);
```

## FC1 "TANK" (LAD)

> Tank level and level-control limits (CLICK subroutine TANK).
>    Level % from the probe, start/stop levels from the set level, and the level error used for Auto speed. Deadband set to 5 and -3.

Interface:
- Temp: `Level_Pct` : Real  Tank level % with decimals, before rounding


### Network 1: Tank Level %
// Tank level %: Level_Probe(0-100) * 100 / 53.334, rounded to whole %
// Probe value 53.334 = 100 % tank (CLICK scaling - confirm on site). CLICK DS61.
```
#Level_Pct := "TPC_Data".Level_Probe * 100.0 / 53.334;
"TPC_Data".Tank_Level := ROUND(#Level_Pct);
```

### Network 2: Start Level = set + 5
// Start level = set level + 5 (CLICK DS6)
// Level control starts the pump when the tank goes ABOVE this level.
```
"TPC_Data".Tank_Start_Level := "TPC_Data".Tank_Level_SP + 5;
```

### Network 3: Stop Level = set - 3
// Stop level = set level - 3 (CLICK DS7)
// Level control stops the pump when the tank falls to this level or below.
```
"TPC_Data".Tank_Stop_Level := "TPC_Data".Tank_Level_SP - 3;
```

### Network 4: Level Error - above set level
// Level error = level - set level, when the tank is ABOVE the set level (CLICK DS8)
// e.g. set 40 %, level 46 % -> error 6. Used for Auto speed: 47 + 3.33 x error.
```
IF "TPC_Data".Tank_Level > "TPC_Data".Tank_Level_SP THEN "TPC_Data".Tank_Level_Error := "TPC_Data".Tank_Level - "TPC_Data".Tank_Level_SP; END_IF;
```

### Network 5: Level Error = 1 - at or below set level
// Level error = 1 when the tank is AT or BELOW the set level (CLICK DS8)
// Keeps Auto speed at about 50 % until the tank reaches the stop level.
```
IF "TPC_Data".Tank_Level <= "TPC_Data".Tank_Level_SP THEN "TPC_Data".Tank_Level_Error := 1; END_IF;
```

## FC2 "TP1_CNTRL" (LAD)

> Transfer pump 1 control (CLICK subroutine TP1 CNTRL).
> Mode from the cabinet switch, On/Off and Manual/Level control from the HMI, run output and speed reference to VFD 1.


### Network 1: TP1 Mode 0 - VFD not ready (LOCAL SWITCHES)
// Mode 0 = LOCAL SWITCHES when the VFD is not ready (CLICK rung 5)
```
IF NOT "TP1_VFD_Ready" THEN "TPC_Data".TP1_Mode := 0; END_IF;
```

### Network 2: TP1 Mode 1 - DH PLC switch
// Mode 1 = DH PLC when the DH PLC switch input is on (CLICK rung 6)
```
IF "TP1_DH_PLC" THEN "TPC_Data".TP1_Mode := 1; END_IF;
```

### Network 3: TP1 Mode 2 - LOCAL PLC switch
// Mode 2 = LOCAL PLC when the PLC switch input is on (CLICK rung 7)
// Only in mode 2 does this program run the pump.
```
IF "TP1_Local_PLC" THEN "TPC_Data".TP1_Mode := 2; END_IF;
```

### Network 4: TP1 Cancel On outside PLC mode
// Not in LOCAL PLC (mode <> 2) -> cancel TP1 On (CLICK rung 8)
// Stops the pump restarting by surprise when the switch goes back to PLC.
```
IF "TPC_Data".TP1_Mode <> 2 THEN "TPC_Data".TP1_On := FALSE; END_IF;  // RESET (unlatch)
```

### Network 5: TP1 VFD run output
// VFD run output: closed only in LOCAL PLC (mode = 2) (CLICK rungs 9 and 11)
// Drive is enabled in PLC mode; the speed reference decides how fast (0 % = stopped).
```
"TP1_VFD_Run" := "TPC_Data".TP1_Mode = 2;
```

### Network 6: TP1 Speed ref = 0 when not running
// Speed ref = 0 % when: not in PLC mode, OR pump Off, OR Level control waiting for the start level (CLICK rung 10)
// Networks below overwrite it when the pump should run (last write wins).
```
IF ("TPC_Data".TP1_Mode <> 2 OR NOT "TPC_Data".TP1_On OR ("TPC_Data".TP1_Auto AND NOT "TPC_Data".TP1_Level_Run)) THEN "TPC_Data".TP1_Speed_Ref := 0.0; END_IF;
```

### Network 7: TP1 Manual speed
// Manual speed: speed ref % = set speed RPM * 100 / 1800 (CLICK rung 12)
// Only in PLC mode, pump On, Manual selected (Auto off). e.g. 900 RPM -> 50 %.
```
IF "TPC_Data".TP1_Mode = 2 AND "TPC_Data".TP1_On AND NOT "TPC_Data".TP1_Auto THEN "TPC_Data".TP1_Speed_Ref := "TPC_Data".TP1_Set_Speed_RPM * 100.0 / 1800.0; END_IF;
```

### Network 8: TP1 Level control run latch
// Level control latch: SET above the start level, RESET at or below the stop level (CLICK rung 13)
// Between the two levels the latch holds, so the pump does not cycle on/off.
```
IF "TPC_Data".TP1_Mode = 2 AND "TPC_Data".TP1_On AND "TPC_Data".TP1_Auto AND "TPC_Data".Tank_Level > "TPC_Data".Tank_Start_Level THEN "TPC_Data".TP1_Level_Run := TRUE; END_IF;  // SET (latch)
IF "TPC_Data".TP1_Mode = 2 AND "TPC_Data".TP1_On AND "TPC_Data".TP1_Auto AND "TPC_Data".Tank_Level <= "TPC_Data".Tank_Stop_Level THEN "TPC_Data".TP1_Level_Run := FALSE; END_IF;  // RESET (unlatch)
```

### Network 9: TP1 Clear level latch (fix)
// Clear the level latch when level control is not active (not in CLICK - added fix)
// Not PLC mode, OR pump Off, OR Manual -> reset, so a new Level run waits for the start level.
```
IF ("TPC_Data".TP1_Mode <> 2 OR NOT "TPC_Data".TP1_On OR NOT "TPC_Data".TP1_Auto) THEN "TPC_Data".TP1_Level_Run := FALSE; END_IF;  // RESET (unlatch)
```

### Network 10: TP1 Level speed
// Level speed: speed ref % = 47 + level error x 10/3 (CLICK rung 14: 47 + DS8 x 5 x 2/3)
// About 50 % at the set level, +3.33 % per % of tank above it. On the Temp list - may be tuned on site.
```
IF "TPC_Data".TP1_Mode = 2 AND "TPC_Data".TP1_On AND "TPC_Data".TP1_Auto AND "TPC_Data".TP1_Level_Run THEN "TPC_Data".TP1_Speed_Ref := 47.0 + "TPC_Data".Tank_Level_Error * 10.0/3.0; END_IF;
```

## FC3 "TP2_CNTRL" (LAD)

> Transfer pump 2 control (CLICK subroutine TP2 CNTRL).
> Mode from the cabinet switch, On/Off and Manual/Level control from the HMI, run output and speed reference to VFD 2.


### Network 1: TP2 Mode 0 - VFD not ready (LOCAL SWITCHES)
// Mode 0 = LOCAL SWITCHES when the VFD is not ready (CLICK rung 5)
```
IF NOT "TP2_VFD_Ready" THEN "TPC_Data".TP2_Mode := 0; END_IF;
```

### Network 2: TP2 Mode 1 - DH PLC switch
// Mode 1 = DH PLC when the DH PLC switch input is on (CLICK rung 6)
```
IF "TP2_DH_PLC" THEN "TPC_Data".TP2_Mode := 1; END_IF;
```

### Network 3: TP2 Mode 2 - LOCAL PLC switch
// Mode 2 = LOCAL PLC when the PLC switch input is on (CLICK rung 7)
// Only in mode 2 does this program run the pump.
```
IF "TP2_Local_PLC" THEN "TPC_Data".TP2_Mode := 2; END_IF;
```

### Network 4: TP2 Cancel On outside PLC mode
// Not in LOCAL PLC (mode <> 2) -> cancel TP2 On (CLICK rung 8)
// Stops the pump restarting by surprise when the switch goes back to PLC.
```
IF "TPC_Data".TP2_Mode <> 2 THEN "TPC_Data".TP2_On := FALSE; END_IF;  // RESET (unlatch)
```

### Network 5: TP2 VFD run output
// VFD run output: closed only in LOCAL PLC (mode = 2) (CLICK rungs 9 and 11)
// Drive is enabled in PLC mode; the speed reference decides how fast (0 % = stopped).
```
"TP2_VFD_Run" := "TPC_Data".TP2_Mode = 2;
```

### Network 6: TP2 Speed ref = 0 when not running
// Speed ref = 0 % when: not in PLC mode, OR pump Off, OR Level control waiting for the start level (CLICK rung 10)
// Networks below overwrite it when the pump should run (last write wins).
```
IF ("TPC_Data".TP2_Mode <> 2 OR NOT "TPC_Data".TP2_On OR ("TPC_Data".TP2_Auto AND NOT "TPC_Data".TP2_Level_Run)) THEN "TPC_Data".TP2_Speed_Ref := 0.0; END_IF;
```

### Network 7: TP2 Manual speed
// Manual speed: speed ref % = set speed RPM * 100 / 1800 (CLICK rung 12)
// Only in PLC mode, pump On, Manual selected (Auto off). e.g. 900 RPM -> 50 %.
```
IF "TPC_Data".TP2_Mode = 2 AND "TPC_Data".TP2_On AND NOT "TPC_Data".TP2_Auto THEN "TPC_Data".TP2_Speed_Ref := "TPC_Data".TP2_Set_Speed_RPM * 100.0 / 1800.0; END_IF;
```

### Network 8: TP2 Level control run latch
// Level control latch: SET above the start level, RESET at or below the stop level (CLICK rung 13)
// Between the two levels the latch holds, so the pump does not cycle on/off.
```
IF "TPC_Data".TP2_Mode = 2 AND "TPC_Data".TP2_On AND "TPC_Data".TP2_Auto AND "TPC_Data".Tank_Level > "TPC_Data".Tank_Start_Level THEN "TPC_Data".TP2_Level_Run := TRUE; END_IF;  // SET (latch)
IF "TPC_Data".TP2_Mode = 2 AND "TPC_Data".TP2_On AND "TPC_Data".TP2_Auto AND "TPC_Data".Tank_Level <= "TPC_Data".Tank_Stop_Level THEN "TPC_Data".TP2_Level_Run := FALSE; END_IF;  // RESET (unlatch)
```

### Network 9: TP2 Clear level latch (fix)
// Clear the level latch when level control is not active (not in CLICK - added fix)
// Not PLC mode, OR pump Off, OR Manual -> reset, so a new Level run waits for the start level.
```
IF ("TPC_Data".TP2_Mode <> 2 OR NOT "TPC_Data".TP2_On OR NOT "TPC_Data".TP2_Auto) THEN "TPC_Data".TP2_Level_Run := FALSE; END_IF;  // RESET (unlatch)
```

### Network 10: TP2 Level speed
// Level speed: speed ref % = 47 + level error x 10/3 (CLICK rung 14: 47 + DS8 x 5 x 2/3)
// About 50 % at the set level, +3.33 % per % of tank above it. On the Temp list - may be tuned on site.
```
IF "TPC_Data".TP2_Mode = 2 AND "TPC_Data".TP2_On AND "TPC_Data".TP2_Auto AND "TPC_Data".TP2_Level_Run THEN "TPC_Data".TP2_Speed_Ref := 47.0 + "TPC_Data".Tank_Level_Error * 10.0/3.0; END_IF;
```

# Data blocks

## DB3 "AI_Scaling_DB"

| Tag | Type | Start value | Comment |
| --- | --- | --- | --- |

## DB2 "Booster_Data"

| Tag | Type | Start value | Comment |
| --- | --- | --- | --- |
| `"Booster_Data".BP1_Running` | Bool |  | C301 - booster "PLC X001" - BP1 running |
| `"Booster_Data".BP1_HOA_Hand` | Bool |  | C302 - booster “PLC X002” - BP1 switch in HAND |
| `"Booster_Data".BP1_HOA_Auto` | Bool |  | C303 - booster “PLC X003” - BP1 switch in AUTO |
| `"Booster_Data".BP2_Running` | Bool |  | C304 - booster “PLC X004” - BP2 running |
| `"Booster_Data".BP2_HOA_Hand` | Bool |  | C305 - booster “PLC X005” - BP2 switch in HAND |
| `"Booster_Data".BP2_HOA_Auto` | Bool |  | C306 - booster “PLC X006” - BP2 switch in AUTO |
| `"Booster_Data".BP1_HOA` | Int |  | DS63 - BP1 switch 0 off, 1 hand, 2 auto |
| `"Booster_Data".BP2_HOA` | Int |  | DS64 - BP2 switch 0 off, 1 hand, 2 auto |
| `"Booster_Data".TP1_Running_To_Booster` | Bool |  | C311 - to booster “PLC Y001” - TP1 running |
| `"Booster_Data".TP2_Running_To_Booster` | Bool |  | C312 - to booster “PLC Y002” - TP2 running |
| `"Booster_Data".Booster_PLC_Online` | Bool |  | C320 - comms to booster PLC OK |
| `"Booster_Data".BP1_Alarm` | Bool |  | C321 - BP1 did not start in 2 s |
| `"Booster_Data".BP2_Alarm` | Bool |  | C322 - BP2 did not start in 2 s |
| `"Booster_Data".Boost_Write_ErrCode` | Word |  | DS216 - Modbus error code, write |
| `"Booster_Data".Boost_Read_ErrCode` | Word |  | DS217 - Modbus error code, read |

## DB10 "HMI"

| Tag | Type | Start value | Comment |
| --- | --- | --- | --- |
| `"HMI".TP1_On` | Bool |  | HMI writes - TP1 On / Off |
| `"HMI".TP1_Level_Control` | Bool |  | HMI writes - 1 Level control, 0 Manual speed |
| `"HMI".TP2_On` | Bool |  | HMI writes - TP2 On / Off |
| `"HMI".TP2_Level_Control` | Bool |  | HMI writes - 1 Level control, 0 Manual speed |
| `"HMI".TP1_Set_Speed_RPM` | Int |  | HMI writes - TP1 speed 0-1800 RPM |
| `"HMI".TP2_Set_Speed_RPM` | Int |  | HMI writes - TP2 speed 0-1800 RPM |
| `"HMI".Tank_Set_Level` | Int |  | HMI writes - tank set level 0-100 % |
| `"HMI".TP1_VFD_Ready` | Bool |  | HMI reads - TP1 VFD ready |
| `"HMI".TP1_VFD_Running` | Bool |  | HMI reads - TP1 VFD running |
| `"HMI".TP2_VFD_Ready` | Bool |  | HMI reads - TP2 VFD ready |
| `"HMI".TP2_VFD_Running` | Bool |  | HMI reads - TP2 VFD running |
| `"HMI".BP1_Running` | Bool |  | HMI reads - booster pump 1 running |
| `"HMI".BP2_Running` | Bool |  | HMI reads - booster pump 2 running |
| `"HMI".BP1_Alarm` | Bool |  | HMI reads - BP1 failed to start |
| `"HMI".BP2_Alarm` | Bool |  | HMI reads - BP2 failed to start |
| `"HMI".Booster_PLC_Online` | Bool |  | HMI reads - comms to booster PLC OK |
| `"HMI".TP1_Level_Run` | Bool |  | HMI reads - TP1 running under level control |
| `"HMI".TP2_Level_Run` | Bool |  | HMI reads - TP2 running under level control |
| `"HMI".TP1_Mode` | Int |  | HMI reads - TP1 mode |
| `"HMI".TP2_Mode` | Int |  | HMI reads - TP2 mode |
| `"HMI".TP1_Motor_Speed_RPM` | Int |  | HMI reads - TP1 motor speed RPM |
| `"HMI".TP1_Amps` | Int |  | HMI reads - TP1 motor amps |
| `"HMI".TP2_Motor_Speed_RPM` | Int |  | HMI reads - TP2 motor speed RPM |
| `"HMI".TP2_Amps` | Int |  | HMI reads - TP2 motor amps |
| `"HMI".Tank_Level` | Int |  | HMI reads - tank level % |
| `"HMI".Tank_Start_Level` | Int |  | HMI reads - level control start level |
| `"HMI".Tank_Stop_Level` | Int |  | HMI reads - level control stop level |
| `"HMI".BP1_HOA` | Int |  | HMI reads - BP1 switch 0 off, 1 hand, 2 auto |
| `"HMI".BP2_HOA` | Int |  | HMI reads - BP2 switch 0 off, 1 hand, 2 auto |
| `"HMI".Boost_Write_ErrCode` | Int |  | HMI reads - booster write error code |
| `"HMI".Boost_Read_ErrCode` | Int |  | HMI reads - booster read error code |
| `"HMI".TP1_Speed_Ref_Pct` | Real |  | HMI reads - TP1 speed reference % |
| `"HMI".TP2_Speed_Ref_Pct` | Real |  | HMI reads - TP2 speed reference % |

## DB1 "TPC_Data"

| Tag | Type | Start value | Comment |
| --- | --- | --- | --- |
| `"TPC_Data".TP1_On` | Bool |  | C101 - TP1 On from HMI |
| `"TPC_Data".TP1_Auto` | Bool |  | C102 - TP1 0 = Manual speed, 1 = Level control |
| `"TPC_Data".TP2_On` | Bool |  | C201 - TP2 On from HMI |
| `"TPC_Data".TP2_Auto` | Bool |  | C202 - TP2 0 = Manual speed, 1 = Level control |
| `"TPC_Data".TP1_Set_Speed_RPM` | Int |  | DS161 - TP1 manual speed 0-1800 RPM |
| `"TPC_Data".TP2_Set_Speed_RPM` | Int |  | DS261 - TP2 manual speed 0-1800 RPM |
| `"TPC_Data".Tank_Level_SP` | Int |  | DS62 - tank set level 0-100 % |
| `"TPC_Data".TP1_Mode` | Int |  | DS151 - 0 LOCAL SWITCHES, 1 DH PLC, 2 LOCAL PLC |
| `"TPC_Data".TP2_Mode` | Int |  | DS251 - same for TP2 |
| `"TPC_Data".TP1_Level_Run` | Bool |  | C10 - TP1 level control run latch |
| `"TPC_Data".TP2_Level_Run` | Bool |  | C9 - TP2 level control run latch |
| `"TPC_Data".Tank_Level` | Int |  | DS61 - tank level % |
| `"TPC_Data".Tank_Start_Level` | Int |  | DS6 - set level + 5 |
| `"TPC_Data".Tank_Stop_Level` | Int |  | DS7 - set level - 3 |
| `"TPC_Data".Tank_Level_Error` | Int |  | DS8 - level minus set level (1 at or beow) |
| `"TPC_Data".TP1_Speed_Fbk` | Real |  | DF1 - TP1 speed 0-1800 RPM |
| `"TPC_Data".TP2_Speed_Fbk` | Real |  | DF2 - TP2 speed 0-1800 RPM |
| `"TPC_Data".Level_Probe` | Real |  | DF3 - level probe 0-100 |
| `"TPC_Data".TP1_Current_Fbk` | Real |  | DF21 - TP1 current 0-90 A |
| `"TPC_Data".TP2_Current_Fbk` | Real |  | DF22 - TP2 current 0-90 A |
| `"TPC_Data".TP1_Speed_Ref` | Real |  | DF11 - TP1 speed ref 0-100 % |
| `"TPC_Data".TP2_Speed_Ref` | Real |  | DF12 - TP2 speed ref 0-100 % |
| `"TPC_Data".TP1_Speed_RPM` | Int |  | DS3 - TP1 speed for HMI |
| `"TPC_Data".TP1_Amps` | Int |  | DS4 - TP1 amps for HMI |
| `"TPC_Data".TP2_Speed_RPM` | Int |  | DS13 - TP2 speed for HMI |
| `"TPC_Data".TP2_Amps` | Int |  | DS5 - TP2 amps for HMI |

# Program facts checked from the export (written vs never written)

Every network in every block is shown in this pack; there is no hidden logic. Use these facts directly.

Outputs to the field that NO network writes (they stay at 0 / off):
- `"AQ_TP1_Speed_Ref"` %QW100: TP1 speed reference to VFD 1. `"TPC_Data".TP1_Speed_Ref` is calculated (TP1_CNTRL Networks 6, 7, 10) but never copied to this output, and %QW100 is not in the hardware configuration. So VFD 1 gets a run command but no speed reference from the PLC.
- `"AQ_TP2_Speed_Ref"` %QW102: same for TP2 / VFD 2.
- `"BP1_Lamp"` %Q0.0 and `"BP2_Lamp"` %Q0.1: booster pump lamps, never written.

Values that NO network writes:
- `"TPC_Data".TP2_Current_Fbk`: AI_Scaling Network 5 writes `TP2_Speed_Fbk` instead (copy-paste error), so TP2 amps stay 0 and TP2 speed feedback is overwritten with a current-scaled value.
- The whole `"HMI"` data block: nothing copies values between `"HMI"` and `"TPC_Data"`.
- The whole `"Booster_Data"` data block: no booster logic or comms is programmed.

Inputs that are read by no network: `"TP1_VFD_Running"` %I0.0, `"TP2_VFD_Running"` %I0.1 (no run-feedback check).

The tank level probe `"AI_Level_Probe"` is on %IW64 (built-in analog input 0), so tank level is a live reading. The other analog inputs (%IW100, %IW102, %IW106, %IW108: speeds and currents) are not in the hardware configuration (the analog module is at %IW64-%IW67), so speed and current feedback read 0.

# PLC tag tables

## Tag table "Analog"

| Tag | Address | Type | Comment |
| --- | --- | --- | --- |
| `"AI_TP1_Speed"` | %IW100 | Int | Analog in 0-10 V = 0-27648, TP1 speed 0-1800 RPM (CLICK DF1) |
| `"AI_TP2_Speed"` | %IW102 | Int | Analog in 0-10 V = 0-27648, TP1 speed 0-1800 RPM (CLICK DF1) |
| `"AI_Level_Probe"` | %IW64 | Int | Analog in, tank level probe (CLICK DF3) |
| `"AI_TP1_Current"` | %IW106 | Int | Analog in, TP1 current 0-90 A (CLICK DF21) |
| `"AI_TP2_Current"` | %IW108 | Int | Analog in, TP2 current 0-90 A (CLICK DF22) |
| `"AQ_TP1_Speed_Ref"` | %QW100 | Int | Analog out 0-27648, TP1 speed ref 0-100 % (CLICK DF11) |
| `"AQ_TP2_Speed_Ref"` | %QW102 | Int | Analog out, TP2 speed ref 0-100 % (CLICK DF12) |

## Tag table "Default tag table"

| Tag | Address | Type | Comment |
| --- | --- | --- | --- |
| `"System_Byte"` | %MB1 | Byte |  |
| `"FirstScan"` | %M1.0 | Bool |  |
| `"DiagStatusUpdate"` | %M1.1 | Bool |  |
| `"AlwaysTRUE"` | %M1.2 | Bool |  |
| `"AlwaysFALSE"` | %M1.3 | Bool |  |
| `"Clock_Byte"` | %MB100 | Byte |  |
| `"Clock_10Hz"` | %M100.0 | Bool |  |
| `"Clock_5Hz"` | %M100.1 | Bool |  |
| `"Clock_2.5Hz"` | %M100.2 | Bool |  |
| `"Clock_2Hz"` | %M100.3 | Bool |  |
| `"Clock_1.25Hz"` | %M100.4 | Bool |  |
| `"Clock_1Hz"` | %M100.5 | Bool |  |
| `"Clock_0.625Hz"` | %M100.6 | Bool |  |
| `"Clock_0.5Hz"` | %M100.7 | Bool |  |

## Tag table "Inputs"

| Tag | Address | Type | Comment |
| --- | --- | --- | --- |
| `"TP1_VFD_Running"` | %I0.0 | Bool | CLICK X001 - TP1 VFD running |
| `"TP2_VFD_Running"` | %I0.1 | Bool | CLICK X002 - TP2 VFD running |
| `"TP1_VFD_Ready"` | %I0.2 | Bool | CLICK X003 - TP1 VFD ready |
| `"TP2_VFD_Ready"` | %I0.3 | Bool | CLICK X004 - TP2 VFD ready |
| `"TP1_Local_PLC"` | %I0.4 | Bool | CLICK X005 - TP1 mode switch LOCAL PLC |
| `"TP1_DH_PLC"` | %I0.5 | Bool | CLICK X006 - TP1 mode switch DH PLC |
| `"TP2_Local_PLC"` | %I0.6 | Bool | CLICK X007 - TP2 mode switch LOCAL PLC |
| `"TP2_DH_PLC"` | %I0.7 | Bool | CLICK X008 - TP2 mode switch DH PLC |

## Tag table "Outputs"

| Tag | Address | Type | Comment |
| --- | --- | --- | --- |
| `"BP1_Lamp"` | %Q0.0 | Bool | CLICK Y001 - booster pump 1 lamp |
| `"BP2_Lamp"` | %Q0.1 | Bool | CLICK Y002 - booster pump 2 lamp |
| `"TP1_VFD_Run"` | %Q0.2 | Bool | CLICK Y003 - TP1 VFD run (PLC control) |
| `"TP2_VFD_Run"` | %Q0.3 | Bool | CLICK Y004 - TP2 VFD run (PLC control) |

# Hardware configuration

| Device | Module | Article | Firmware | Slot | I/O | Address range | IP |
| --- | --- | --- | --- | --- | --- | --- | --- |
| S7-1200 station_1 | Rack_0 | Rack | V1.0 | 0 |  |  |  |
| S7-1200 station_1 | PLC_1 | 6ES7 217-1AG40-0XB0 | V4.5 | 1 |  |  |  |
| S7-1200 station_1 | PROFINET interface_1 |  |  | 32768 | Diagnosis |  | 192.168.0.2 |
| S7-1200 station_1 | Port_1 |  |  | 32769 | Diagnosis |  |  |
| S7-1200 station_1 | Port_2 |  |  | 32770 | Diagnosis |  |  |
| S7-1200 station_1 | HSC_1 |  |  | 16 | Input | %IB1000..%IB1003 |  |
| S7-1200 station_1 | HSC_2 |  |  | 17 | Input | %IB1004..%IB1007 |  |
| S7-1200 station_1 | HSC_3 |  |  | 18 | Input | %IB1008..%IB1011 |  |
| S7-1200 station_1 | HSC_4 |  |  | 19 | Input | %IB1012..%IB1015 |  |
| S7-1200 station_1 | HSC_5 |  |  | 20 | Input | %IB1016..%IB1019 |  |
| S7-1200 station_1 | HSC_6 |  |  | 21 | Input | %IB1020..%IB1023 |  |
| S7-1200 station_1 | AI 2/AQ 2_1 |  |  | 2 | Input | %IB64..%IB67 |  |
| S7-1200 station_1 | AI 2/AQ 2_1 |  |  | 2 | Output | %QB64..%QB67 |  |
| S7-1200 station_1 | DI 14/DQ 10_1 |  |  | 1 | Input | %IB0..%IB1 |  |
| S7-1200 station_1 | DI 14/DQ 10_1 |  |  | 1 | Output | %QB0..%QB1 |  |
| S7-1200 station_1 | Pulse_1 |  |  | 32 | Output | %QB1000..%QB1001 |  |
| S7-1200 station_1 | Pulse_2 |  |  | 33 | Output | %QB1002..%QB1003 |  |
| S7-1200 station_1 | Pulse_3 |  |  | 34 | Output | %QB1004..%QB1005 |  |
| S7-1200 station_1 | Pulse_4 |  |  | 35 | Output | %QB1006..%QB1007 |  |

# I/O addresses not in the hardware configuration
These tags point to inputs/outputs that no configured module provides; they will read 0 / do nothing:
- `"AI_TP1_Speed"` at %IW100: no module in the hardware configuration covers this address
- `"AI_TP2_Speed"` at %IW102: no module in the hardware configuration covers this address
- `"AI_TP1_Current"` at %IW106: no module in the hardware configuration covers this address
- `"AI_TP2_Current"` at %IW108: no module in the hardware configuration covers this address
- `"AQ_TP1_Speed_Ref"` at %QW100: no module in the hardware configuration covers this address
- `"AQ_TP2_Speed_Ref"` at %QW102: no module in the hardware configuration covers this address

# Tags not used by any program logic
These tags are defined but no network reads or writes them (check: HMI-only, comms, or not yet programmed):
- `"Booster_Data".BP1_Running`
- `"Booster_Data".BP1_HOA_Hand`
- `"Booster_Data".BP1_HOA_Auto`
- `"Booster_Data".BP2_Running`
- `"Booster_Data".BP2_HOA_Hand`
- `"Booster_Data".BP2_HOA_Auto`
- `"Booster_Data".BP1_HOA`
- `"Booster_Data".BP2_HOA`
- `"Booster_Data".TP1_Running_To_Booster`
- `"Booster_Data".TP2_Running_To_Booster`
- `"Booster_Data".Booster_PLC_Online`
- `"Booster_Data".BP1_Alarm`
- `"Booster_Data".BP2_Alarm`
- `"Booster_Data".Boost_Write_ErrCode`
- `"Booster_Data".Boost_Read_ErrCode`
- `"HMI".TP1_On`
- `"HMI".TP1_Level_Control`
- `"HMI".TP2_On`
- `"HMI".TP2_Level_Control`
- `"HMI".TP1_Set_Speed_RPM`
- `"HMI".TP2_Set_Speed_RPM`
- `"HMI".Tank_Set_Level`
- `"HMI".TP1_VFD_Ready`
- `"HMI".TP1_VFD_Running`
- `"HMI".TP2_VFD_Ready`
- `"HMI".TP2_VFD_Running`
- `"HMI".BP1_Running`
- `"HMI".BP2_Running`
- `"HMI".BP1_Alarm`
- `"HMI".BP2_Alarm`
- `"HMI".Booster_PLC_Online`
- `"HMI".TP1_Level_Run`
- `"HMI".TP2_Level_Run`
- `"HMI".TP1_Mode`
- `"HMI".TP2_Mode`
- `"HMI".TP1_Motor_Speed_RPM`
- `"HMI".TP1_Amps`
- `"HMI".TP2_Motor_Speed_RPM`
- `"HMI".TP2_Amps`
- `"HMI".Tank_Level`
- `"HMI".Tank_Start_Level`
- `"HMI".Tank_Stop_Level`
- `"HMI".BP1_HOA`
- `"HMI".BP2_HOA`
- `"HMI".Boost_Write_ErrCode`
- `"HMI".Boost_Read_ErrCode`
- `"HMI".TP1_Speed_Ref_Pct`
- `"HMI".TP2_Speed_Ref_Pct`
- `"TP1_VFD_Running"`
- `"TP2_VFD_Running"`
- `"BP1_Lamp"`
- `"BP2_Lamp"`
