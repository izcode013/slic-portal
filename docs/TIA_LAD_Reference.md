# TIA Portal LAD reference for the SLICBOT app (V21, S7-1200)

Purpose: tell an AI coding assistant (Cursor) how Siemens ladder (LAD) networks are stored in a TIA Openness export (SimaticML XML) and how each element should be **drawn** in the SLICBOT app. Real exported examples are in `docs/samples/` (from the TPC transfer pump project). When this file and a sample disagree, **the sample wins**.

Sources, in order of trust:
1. `docs/samples/*.xml`: real exports. Truth for **XML Part names and pin names**.
2. `docs/S7-1200_Basic_Instructions.md` + `docs/manual_pages/p197.png … p292.png`: Siemens S7-1200 System Manual V4.7 (12/2024) chapter 9. Truth for **what each symbol looks like, its pins as shown in the editor, data types and behaviour**. Open the page image to see the symbol.
3. This file: summary and drawing rules.

Pin names as shown in the editor (manual) can differ in case/spelling from the XML pin names; always check a sample export before relying on a pin name in the parser.

---

## 1. Structure of an exported block

```
Document
 └─ SW.Blocks.FC | SW.Blocks.FB | SW.Blocks.OB | SW.Blocks.GlobalDB | SW.Blocks.InstanceDB
     ├─ AttributeList: Name, Number, ProgrammingLanguage (LAD/FBD/SCL), Interface (Sections/Member)
     └─ ObjectList
         ├─ MultilingualText CompositionName="Comment"  (block comment)
         └─ SW.Blocks.CompileUnit   (one per NETWORK, in order)
             ├─ AttributeList/NetworkSource/FlgNet
             │    ├─ Parts:  Access (operands) + Part (instructions) + Call (block calls)
             │    └─ Wires:  Wire = list of connections; FIRST connection is the source
             └─ ObjectList: MultilingualText "Title" and "Comment" (network title/comment)
```

Network numbers = position of the CompileUnit (1, 2, 3…). An empty `NetworkSource` = empty network.

### Wires
| XML | Meaning |
| --- | --- |
| `<Powerrail/>` | Left power rail (always TRUE) |
| `<NameCon UId="24" Name="in"/>` | Pin `in` of Part 24 |
| `<IdentCon UId="21"/>` | Operand (Access) 21 |
| `<OpenCon UId="30"/>` | Unconnected pin |

A wire is `source → sink1, sink2…`. One source feeding several `in` pins = **parallel branch start**. Pins listed under `<Negated Name="operand"/>` on a Part are inverted.

### Operands (`Access`)
| Scope | Example XML | Display |
| --- | --- | --- |
| GlobalVariable | `<Symbol><Component Name="TPC_Data"/><Component Name="TP1_Mode"/></Symbol>` | `"TPC_Data".TP1_Mode` |
| GlobalVariable (PLC tag) | `<Component Name="TP1_VFD_Ready"/>` | `"TP1_VFD_Ready"` (+ address `%I0.2` from tag table) |
| LocalVariable | `<Component Name="Level_Pct"/>` | `#Level_Pct` |
| LiteralConstant | `<ConstantType>Int</ConstantType><ConstantValue>2</ConstantValue>` | `2` |
| TypedConstant | `T#5S`, `16#FF` | as written |
| Absolute address | `<Address Area="Input" BitOffset="2" …/>` | `%I0.2` |

---

## 2. Element catalog: XML Part → symbol to draw

✔ = XML Part and pin names confirmed in our samples. 📖 = symbol and pins confirmed in the manual (page given), XML spelling still to confirm with a sample export. Others: verify both.

### Bit logic
| Part Name | LAD symbol (draw as) | Pins | Meaning |
| --- | --- | --- | --- |
| `Contact` ✔ | `─┤ ├─` operand above | in, operand, out | Normally open: passes power if operand = 1 |
| `Contact` + `Negated operand` ✔ | `─┤/├─` | in, operand, out | Normally closed: passes power if operand = 0 |
| `PContact` 📖 p202 | `─┤P├─`, operand above, M_BIT below | in, operand, bit, out | Positive edge (0→1); `bit` = edge memory (M_BIT) |
| `NContact` 📖 p202 | `─┤N├─` | in, operand, bit, out | Negative edge (1→0) |
| `PBox` / `NBox` (P_TRIG / N_TRIG) 📖 p202 | box `P_TRIG` / `N_TRIG`, M_BIT below | CLK, Q | Edge on power flow |
| `NotContact` 📖 p198 | `─┤NOT├─` | in, out | Invert power flow |
| `Coil` ✔ | `─( )─` | in, operand | Assign: operand = power flow |
| `Coil` + Negated | `─(/)─` | in, operand | Assign inverted |
| `SCoil` ✔ | `─(S)─` | in, operand | Set (latch) when powered |
| `RCoil` ✔ | `─(R)─` | in, operand | Reset (unlatch) when powered |
| `PCoil` / `NCoil` 📖 p202 | `─(P)─` / `─(N)─` | in, operand, bit | Pulse coil on rising / falling edge |
| `SetBf` / `ResetBf` 📖 p200 | `─(SET_BF)─` / `─(RESET_BF)─`, n below | in, operand, n | Set / reset n bits from operand |
| `O` ✔ | (no symbol) | in1…inN, out | **OR**: joins parallel branches; draw as vertical branch lines |
| `Sr` / `Rs` 📖 p200 | box `SR` / `RS`, operand (INOUT bit) above | SR: S, R1, Q · RS: R, S1, Q | Flip-flop; the input ending in 1 is dominant |

### Compare (box or contact style, power passes if true)
| Part Name | Symbol | Pins |
| --- | --- | --- |
| `Eq` ✔ | `==` with type (Int) | pre, in1, in2, out |
| `Ne` ✔ | `<>` | pre, in1, in2, out |
| `Gt` ✔ / `Lt` | `>` / `<` | pre, in1, in2, out |
| `Ge` / `Le` ✔ | `>=` / `<=` | pre, in1, in2, out |
| `InRange` / `OutRange` 📖 p216 | box `IN_RANGE` / `OUT_RANGE` | pre, MIN, VAL, MAX, out |
| `Ok` / `NotOk` 📖 p217 | contact `─┤OK├─` / `─┤NOT_OK├─` | in, operand, out | Real value valid / invalid |

`pre` = incoming power. Data type comes from `<TemplateValue Name="SrcType">Int</TemplateValue>`.

### Move and math (boxes with EN / ENO)
| Part Name | Box title | Pins |
| --- | --- | --- |
| `Move` ✔ | `MOVE` | en, in, out1…outN (Card = number of outputs) |
| `Calc` ✔ | `CALCULATE` + `<Equation>` text e.g. `IN1 * IN2 / IN3` | en, in1…inN, out |
| `Add` / `Sub` / `Mul` / `Div` ✔(Sub, Add) | `ADD` / `SUB` / `MUL` / `DIV` | en, in1, in2(…), out |
| `Round` ✔ | `ROUND` | en, in, out |
| `Mod`, `Neg`, `Abs`, `Min`, `Max`, `Limit` 📖 p221–224 | as named | en, IN / IN1…, (LIMIT: MN, IN, MX), out |
| `Inc` / `Dec` 📖 p222 | `INC` / `DEC` | en, IN/OUT (one in-out pin) |
| `Sqr`, `Sqrt`, `Ln`, `Exp`, `Sin`, `Cos`, `Tan`, `Expt`, `Frac` 📖 p225 | as named | en, IN (EXPT: IN1, IN2), out |
| `Convert` 📖 p258 | `CONV` (from type to type shown in title) | en, IN, OUT |
| `Trunc`, `Ceil`, `Floor` 📖 p262–263 | as named | en, IN, OUT |
| `NormX` / `ScaleX` 📖 p263 | `NORM_X` / `SCALE_X` | en, MIN, VALUE, MAX, OUT |
| `And` / `Or` / `Xor` (word logic), `Inv` 📖 p287–288 | `AND` / `OR` / `XOR` / `INV` | en, IN1, IN2(…), OUT |
| `Sel`, `Mux`, `Demux` 📖 p289 | `SEL` / `MUX` / `DEMUX` | SEL: en, G, IN0, IN1, OUT · MUX: en, K, IN0…INn, ELSE, OUT |
| `Shr`, `Shl`, `Ror`, `Rol` 📖 p291–292 | as named | en, IN, N, OUT |
| `Jump`, `JumpN`, `Label`, `Return` 📖 p268–271 | `─(JMP)─` / `─(JMPN)─` label name above, label box at rung start, `─(RET)─` | in, (label name) |

`DisabledENO="true"` = draw the box without an ENO output.

### Timers and counters (IEC, need an instance)
| Part Name | Box | Pins |
| --- | --- | --- |
| `TON` 📖 p204 | `TON` box, "Time" under the title | IN, PT, Q, ET |
| `TOF` 📖 p204 | `TOF` (off-delay) | IN, PT, Q, ET |
| `TP` 📖 p204 | `TP` (pulse) | IN, PT, Q, ET |
| `TONR` 📖 p204 | `TONR` (retentive) | IN, R, PT, Q, ET |
| timer coils 📖 p204 | `─(TON)─` etc., instance DB above, preset tag below | in, instance, PT |
| `CTU` 📖 p211 | `CTU` box, "Int" under the title | CU, R, PV, Q, CV |
| `CTD` 📖 p211 | `CTD` | CD, LD, PV, Q, CV |
| `CTUD` 📖 p211 | `CTUD` | CU, CD, R, LD, PV, QU, QD, CV |

The instance (DB or multi-instance) is shown above the box, e.g. `"IEC_Timer_0_DB"`.

### Block calls
| XML | Draw as |
| --- | --- |
| `<Call><CallInfo Name="TANK" BlockType="FC">` ✔ | Box titled `%FC1 "TANK"` with EN / ENO |
| `<CallInfo … BlockType="FB"><Instance><Component Name="AI_Scaling_DB"/>` ✔ | Box `%FB1 "AI_Scaling"`, instance `%DB3 "AI_Scaling_DB"` above |

---

## 3. Operand address syntax (S7-1200)
| Area | Examples | Notes |
| --- | --- | --- |
| Inputs | `%I0.2`, `%IB0`, `%IW64`, `%ID100` | `:P` suffix = read the physical input directly (`%I0.2:P`) |
| Outputs | `%Q0.2`, `%QW64` | |
| Bit memory | `%M1.0`, `%MW10`, `%MD20` | |
| Data block | `"TPC_Data".TP1_Mode` (optimized, symbolic only), `%DB1.DBX0.0` / `DBW` / `DBD` (non-optimized) | |
| Local | `#Name` | block interface Temp / Static / Input / Output |
| Constants | `2`, `47.0`, `TRUE`, `T#3S`, `16#FF`, `'text'` | |

Data types: Bool, Byte, Word, DWord, SInt, Int, DInt, USInt, UInt, UDInt, Real, LReal, Time, String, plus UDTs and arrays.

---

## 4. How to render a network in the app
1. Title row: `Network N: <Title>` then the comment (grey, multi-line).
2. Left power rail as a vertical line; logic flows left → right.
3. Build the graph from Wires: start at `Powerrail`, follow each Part's `out` to the next `in`.
4. Series elements on one rung; an `O` part closes parallel branches (draw each input branch on its own row, joined by vertical lines).
5. Operand text above each contact/coil (symbolic name), with the absolute address and tag comment below in small grey text.
6. Boxes (MOVE, CALCULATE, compare, timers, calls): rectangle with the title on top, input pins on the left, outputs on the right, EN top-left / ENO top-right.
7. Coils end the rung at the right (right rail optional, TIA hides it).
8. **Live values** (from SLICBOT OPC UA read): colour a contact/coil green when its operand is TRUE (power flow), grey when FALSE; show numeric values next to box pins, like TIA's online monitoring.
9. Unknown Part names: draw a generic box with the Part name and its pins, never drop it silently.

Also see `tia_to_text.py` (in the SLICBOT folder) which already walks these XML files and turns each network into text logic; reuse its parsing.
