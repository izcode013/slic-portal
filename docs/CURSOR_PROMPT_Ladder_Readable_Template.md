# Cursor prompt: SLIC readable ladder template (replaces the PME look-alike)

Paste everything below the line into Cursor (project `C:\_EXPORT\Project\SLIC_Portal`). Attach the MakeUp screenshot.

---

Change of direction: **don't copy Machine Edition's look.** The current Proficy drawing (see the MakeUp screenshot) is hard to read:
- rungs look disconnected, with floating vertical wire stubs and wires that end nowhere;
- operands don't line up with their pins, and literals are drawn on top of wires;
- pin names are generic `IN1`–`IN4` instead of the real ones.

Build our own clean template. It must show **exactly the same logic** (same rung numbers, elements, connections and operands), laid out for readability.

Read `docs/LADDER_IMPORT_SPEC.md`, especially the new **section 8 (SLIC ladder template)** and **gate 7 (connectivity)**. `.cursor/rules/ladder-import.mdc` is updated too. Keep the importer and the stored grid as they are. This is a new layout and drawing layer on top of them.

## 1. Connection graph (the core fix)

- Write `slicbot/ladder_graph.py`. It turns a rung's IR (elements + wires + Proficy connection bits) into a **netlist**:
  - nodes = left rail, element pins (contact left/right, box EN/ENO and data pins, coil), and junctions;
  - edges = wires.
- Merge wire cells into straight connections, so a run of `LDShuntHorz` cells becomes one edge.
- Turn the vertical links (`0x02` up, `0x08` down) into explicit branch split and join junctions.
- **Gate 7: connectivity.** It runs on every import and refresh, and fails the block (making it approximate) if:
  - any wire end dangles;
  - any element can't be reached from the left rail;
  - any element's power-flow side is unconnected;
  - any function-box data pin with a stored operand isn't linked.
- The floating stubs in the MakeUp screenshot mean the current wire and bit decoding is wrong somewhere. Find it with this gate and fix the decoder (then bump `IMPORTER_VERSION`) rather than hiding it in the drawing.
- Add `tools/print_rung.py <plc|zip> <block> <rung>`. It prints the netlist as text, e.g.
  `RAIL → NO HydraulicESD → NO MU_In_JS_Enable → RANGE_INT(L1=5200, L2=32767, IN=MU_AnInScaled) → Q … ; branch …`
  Show me MakeUp rungs 4 and 6 this way before doing the drawing.

## 2. Layout from the graph (not from PME cells)

- Lay out by series and parallel structure.
  - Main path left to right.
  - Parallel branches stacked underneath, with a clean vertical line at the split and at the join.
  - Branches are as wide as their longest path; shorter ones get a straight wire to the join.
- Pack the columns tight, with no empty vendor cells.
- Coils, and the final element on each rung, are right-aligned to one common end line across the block, like a right rail.
- Each column is as wide as its widest label (within limits), so names fit without overlapping.
- Wide rungs scroll sideways inside the rung and are never clipped.

## 3. Element templates

**Function box**
- Fixed width (~150 px). Instruction name as the title (`SCALE_INT`), the parameter (e.g. `1`) small under it.
- One pin row per pin, evenly spaced. EN at the top left, ENO at the top right.
- **Real pin names per instruction.** Add a table `slicbot/pin_names.py` for GE PACSystems instructions, using the RX3i instruction reference:

  | Instruction | Input pins | Output pin |
  |---|---|---|
  | `SCALE_INT`/`SCALE_DINT` | IHI, ILO, OHI, OLO, IN | OUT |
  | `RANGE_INT` | L1, L2, IN | Q |
  | `MOVE_*` | IN | Q |
  | `ADD/SUB/MUL/DIV_*` | IN1, IN2 | Q |
  | compares (`GT_INT` …) | IN1, IN2 | Q |

  Add the others met in the sample (`SWAP_WORD`, `DINT_TO_INT`, `INT_TO_REAL`, `REAL_TO_INT`, `PNIO_DEV_COMM`, `CALL`). Check each against the reference manual. If unsure, show the pin index (`P1`, `P2`) rather than inventing a name. Map stored pin numbers to these names.

**Operands**
- Each on its pin's row.
- Inputs right-aligned in a fixed gutter just left of the box, joined by a short stub to the pin.
- Outputs left-aligned just right of the box.
- Name in bold, `%address` in small grey on the line below.
- Literals as a small grey chip (e.g. `5200`), never drawn on a wire.
- Text never overlaps a wire or other text. Long names wrap to 2 lines, then ellipsis with a full-name tooltip.

**Contacts and coils**
- Clear symbols (NO, NC, coil, set/reset, edge), on the wire line.
- Name above, `%address` below, centred.

**Rung chrome**
- Rung number at the left.
- A comment rung is a note card above the rung it describes, keeping its own rung number.
- Rung height fits its content with even spacing.

**Live values** (PLC online)
- Contact and coil state colours (green = true, grey = false).
- Value chips next to operands.
- Nothing moves when live values appear. `NA` stays small.

## 4. Views

- **Default: "Readable"**, the template above.
- **Toggle: "Vendor grid"**, the raw stored positions, for checking an import. It can stay simple.
- Same data for both. SlicBot keeps citing vendor rung numbers.
- TIA and L5X move to the same template later. Don't change them in this task.

## 5. Tests

- `tests/test_ladder_graph.py`: gate 7 passes on every LD block in the Akita 28 sample (or the failing blocks are reported, with the dangling wire's rung and cell).
- Netlist goldens for:
  - `AAHydraulicsAddressing` rung 3: `RAIL → MOVE_INT(IN=AI1006, Q=MainAir_AnInput) → MOVE_INT(…) → MOVE_INT(…)`, chained EN→ENO;
  - `AAJoysticksDirection` rungs 4 and 5;
  - `MakeUp` rungs 4 and 6, once I confirm their netlists against PME;
  - `PullDown` rung 4 (the parallel NO/NC branch).
- Render checks on the HTML/SVG output:
  - every operand's y equals its pin's y;
  - input text ends left of the box and output text starts right of it;
  - no text overlaps a wire or other text;
  - no dangling wire segments;
  - coils right-aligned to the same x within a block.
- Save Playwright PNGs of `_MAIN`, `AAHydraulicsAddressing`, `AAJoysticksDirection`, `PullDown` and `MakeUp` to `tests/golden/ladder/proficy/Akita28_Hydraulics_v108/render/` and show them to me.

## Rules

- Read-only.
- Never merge or drop elements; unknown types are drawn as `unsupported: <type>` boxes.
- Record any decoder fix in spec section 6, and bump `IMPORTER_VERSION`.
- Checks: `python -m pytest tests`, `npx vp check --fix <files>`, `npm run types:check`, `npm run build`.
- After an importer change I press **Refresh logic**. After a drawing-only change, Hard reset.
