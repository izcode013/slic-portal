# Ladder Import Spec (standing rules for every PLC program upload)

Status: active. Applies to **every** program imported into SLIC Portal, now and in future: Proficy (.SwxCF), TIA (Openness XML), STEP 7 Classic, L5X, PLCopen, and any new format. Every importer change and every new importer must follow this file. Cursor rule: `.cursor/rules/ladder-import.mdc`.

## 1. The goal

The portal's ladder view, and SlicBot's references to it, must match the vendor software **1:1**:

- same block names;
- same rung or network numbers (never renumber);
- same comment rungs and their text;
- same elements in the same logical order (never merge separate instructions into one box, never drop an element);
- **readable, not a pixel copy**: the default view uses the SLIC ladder template (section 8). It shows exactly the same logic, connections, rung numbers and operands, laid out cleanly. A "Vendor grid" toggle shows the raw vendor positions for checking.
- same wiring (series chains, parallel branches, EN→ENO);
- same operands per pin, with the tag address and description when known.

A technician looking at "AAHydraulicsAddressing rung 3" in the portal must find the same thing at rung 3 in Machine Edition.

## 2. Method: read the vendor's own layout, never rebuild it

1. **Use the source that holds the drawing**, not a cross-reference or a summary. If a format has both, the drawing wins. The cross-reference may only be used to check results (for example matching opcodes), never to create the layout.
2. **Keep the vendor's coordinates in the data.** Store the vendor's grid or x/y positions exactly in the IR (they prove the import is right and feed the optional vendor-grid view). The default **drawing** does not copy the vendor's look: it uses the SLIC readable template (section 8), laid out from the connection graph.
3. **Decode with a dump tool first.** For any new or changed format, write or update a dump tool that lists every record with byte offset, class or type, raw fields, decoded fields and position. Review the dump against a vendor screenshot before writing importer code.
4. **Unknown means visible.** An element the importer can't decode is shown as `unsupported: <type>` in its real position. Never skip or merge it.
5. **Read-only.** Importing, parsing and drawing never connect to or write to a PLC.

## 3. Common IR (versioned; one shape for all vendors)

Each block has:

- `layout_source`: `"exact"` (from the vendor drawing) or `"approximate"` (fallback);
- `grid`: `{rows, cols}` when the vendor uses a grid.

Each rung or network has:

- `number`: the vendor number, unchanged;
- `kind`: `"logic"` or `"comment"`, with the comment text kept in full (strip decoration such as `****` lines, keep the words);
- `elements[]`, each with:
  - `type`: contact (NO, NC, positive, negative), coil and coil kinds, function block, wire, comment, unsupported;
  - `row`, `col`, `width`, `height`;
  - `instruction`: vendor spelling, e.g. `MOVE_INT`;
  - `params`: e.g. the length "1";
  - `pins[]`, each with `pin` (`IN`, `Q`, `EN`, `ENO`, …) and an operand: `tag`, `address`, `description`, `literal`;
- `wires[]`: explicit pin-to-pin or cell-to-cell connections, including vertical branch links.

The old `branches`/`output` fields stay filled for existing callers until they are migrated.

## 4. Validation gates: run automatically on EVERY upload

The importer runs these checks on each block and stores the result with the program version. They are not just tests.

1. **Byte accounting**: the parser consumed every byte of the drawing stream. No unparsed gaps, and no odd-sized null padding.
2. **Grid accounting**: the number of slots or elements matches the container's declared count (e.g. a Proficy `CObArray` count equal to rows × cols).
3. **Rung starts**: every logic rung's first element sits in the first logic column next to the left rail (Proficy: column 1; column 0 is the rail and is always empty).
4. **Operand links**: every function block operand is linked to exactly one pin of one block, and every block pin that needs an operand has one. Use the vendor's stored links, not cell positions (Proficy: `LDDataInput` points to its `LDFunctionSegment` by object id, and the segment points to its `LDFunctionHead`).
5. **Cross-check**: per rung, the set of opcodes and operands equals the vendor cross-reference for that rung, when one exists. The drawing is the source of truth (section 2). Machine Edition can leave the cross-reference out of date when a rung is edited and saved without validating. If gates 1–4 and 6 pass, and every mismatch is an instruction that is in the drawing with a known instruction ID but missing from the cross-reference, the block is marked exact with the warning `cross-reference out of date: validate the project in Machine Edition`. Show that warning in the upload summary and on the block. Any other mismatch keeps the block approximate: an unknown instruction ID, an instruction that is in the cross-reference but not in the drawing, or operands that differ.
6. **No silent loss**: count of decoded elements + `unsupported` elements = count of records.
7. **Connectivity**: every logic rung's connection graph (section 8) has no dangling wire ends, every power element is reachable from the left rail, every power-flow side is connected, and every function data pin that has a stored operand is linked. Built by `slicbot/ladder_graph.py`.

Outcome:

- **All pass**: the block is marked `layout_source: "exact"`.
- **Any fail**: the block is marked `"approximate"`. The portal shows "Approximate layout: some rungs could not be read exactly" on that block, with the failed checks listed in Admin tools → Program versions. **SlicBot must not cite rung numbers from an approximate block** without saying the layout is approximate.

Upload summary shown to the admin after each import:

- blocks imported, exact vs approximate;
- unsupported element types with counts;
- blocks, rungs or tags changed since the previous version;
- cross-reference warnings on blocks marked exact because the drawing holds a known instruction the cross-reference does not list.

## 5. Golden tests (grow with each format)

`tests/golden/ladder/<vendor>/<project>/<block>.json` holds the expected rungs, generated from a human-checked vendor screenshot (kept next to it as a `.png`). `tests/test_ladder_golden.py` runs every golden file.

Rules:

- **New element type**: add a golden block that contains it, with its screenshot.
- **New format**: add at least 3 golden blocks: function blocks plus comment rungs; contacts, branches and coils; timers or compares.
- **Bug found in the portal view**: add the block as a golden test before fixing it.

## 6. Format notes

### GE / Emerson Proficy Machine Edition (`.SwxCF`, or a zip holding one)

- `.SwxCF` is an OLE compound file. Each LD block lives at `Document NN/LDBlocks/<Block>/` with the streams `Header`, `Data`, `Properties` and `XRef`. Find `Document NN` by name; don't hard-code the number.
- `XRef` = zip of `LDXREF.TMP` (cross-reference). **Check only (gate 5).**
- `Data` = **the drawing**, an MFC `CArchive` serialization:
  - **New class:** `FF FF`, then schema (WORD), then name length (WORD), then the ASCII name.
  - **Known class:** a WORD `0x8000 | class index`.
  - **Null object** (empty cell): WORD `0x0000`.
  - **The first object is a `CObArray`: the cell grid.** Its count = rows × cols. The header holds rows (`0x7C` = 124) and cols (`0x1F` = 31) in the AAHydraulicsAddressing sample; read them from each file, don't hard-code. **Slot index → row = i // cols, col = i % cols.**
  - **Classes seen so far:** `LDComment`, `LDShuntHorz`, `LDFunctionHead`, `LDFunctionSegment`, `LDDataInput`, `LDDataOutput`, `LDContactNO`, `LDContactNC`, `LDCoilNO`, `LDCall`, `LDCoilSet`, `LDCoilReset`, `LDContactPtransIEC`. Add each new class to the dump tool and to a golden test when it is first met.
  - **Links, not positions, tie operands to boxes.** `LDFunctionSegment` holds the object id of its `LDFunctionHead` (AAHydraulicsAddressing: segments hold `0x09`, `0x0E`, `0x12` = head objects #9, #14, #18). The WORD after the tag in `LDDataInput` is the object id of its `LDFunctionSegment` (`0x0B`, `0x0F`, `0x13` = segments #11, #15, #19; rung 4 `0x1E` = segment #30). `LDDataOutput` has no object id of its own. The output that immediately follows an `LDDataInput` belongs to the same segment as that input. Confirmed on PullDown: the first SCALE_INT has five segments (#14–#18, head #12). Literal `32767` links to segment #14, and the following output `PD_Press_Ref` belongs to that segment. Later inputs link to their own segments (`0` → #15, `0` → #17, `PD_Console_Pot` → #18). MOVE boxes pair the same way: `29490` → segment #47, then `PD_Speed_An_Out`. The cells the operands are stored in (the row below, packed left to right) are storage only: draw operands at their box's pins, as PME does.
  - **Grid columns:** column 0 is the left rail and always empty; logic starts at column 1; coils are right-justified at column 10 in this project (PME setting "Coil Justification Column").
  - **Connection byte** is the second byte of the cell body. Bit `0x01` = linked left, `0x02` = linked up, `0x04` = linked right, `0x08` = linked down. Confirmed on PullDown: `04` = right only (first wire after the rail), `05` = left+right, `01` = left only, `0A` = up+down (vertical wire `fa 0a` at row 2 col 7, between the segment above and the function head below; also row 12 col 3 and row 13 col 2), `06` = up+right (branch end `f6 06` at row 14 col 2, above `fa 0a`, turning right into the parallel path), `0D` = left+right+down (`fd 0d` at row 1 col 2 and row 14 col 12), `0C` = right+down (`fd 0c` on the NO contact at row 11 col 2 and the NC contact at row 17 col 2, opening the downward branch). `0B` = left+up+down and `03` = left+up appear on CommCheck branch rows.
  - Tag ids such as `0x3011` resolve through the project tag map (name, `%address`, description).
  - Record lengths used by `tools/dump_pme_ld.py`:
    - `CObArray` count is a WORD. Slot index `i` is row `i // cols`, column `i % cols`.
    - `LDComment`: 4-byte lead, then a string (`FF FF`, style WORD, length, text). Lengths of 255 or more use the `FF` escape plus a WORD length.
    - `LDShuntHorz`: 4 bytes.
    - `LDFunctionHead`: 6 bytes.
    - `LDFunctionSegment`: 7 bytes when the next slot follows immediately. Otherwise a type byte, a DWORD, one flag byte, then either `FF FF FF FF` or a parameter (`FF FF 0A FF`, DWORD, length-prefixed text). MOVE length `1` uses this parameter.
    - `LDDataInput` with a tag: 16 bytes, including the WORD after the tag id. A literal input is `44 04 01 00 0A FF`, a DWORD, a length-prefixed text value, and a WORD. A REAL literal uses `0B` instead of `0A`, then an 8-byte double, the length-prefixed text, and the segment WORD.
    - A bit reference uses `01 FF` at body bytes 4–5, then the tag, then `0A FF`, a DWORD, and the bit index text. `LDDataInput` still ends with the segment WORD.
    - `LDDataOutput`, `LDContactNO`, `LDContactNC`, `LDCoilNO`, `LDCoilSet`, and `LDCoilReset`: 14 bytes.
    - `LDContactPtransIEC`: 30 bytes (the 14-byte contact body plus a 16-byte instance id).
    - `LDCall`: 68 bytes when the connection byte is `00`, and 64 bytes when the call has a left link. The DWORD after `08 FF` is the call ordinal. Target names are the block ids stored in the Data header (`16 00` plus the block id WORD), in ordinal order.
    - Grid rows and cols are DWORDs in the header. Use the pair whose product equals the `CObArray` count, preferring the later pair when both match. A trailing `00 00` WORD may follow the last slot. Trailing zero bytes after the array are padding.
    - Function instruction names come from the `LDFunctionHead` family and the segment payload. Bytes 4–5 of the head are a little-endian family code. The payload is the PME instruction ID. The family must own that ID; an ID outside its family is shown as `unsupported: head <code> <name>`.
    - Head codes seen in `Akita28_Hydraulics_v108`, with the instruction ID and name:
      - Head `1` (move and conversion): `233` MOVE_WORD, `235` MOVE_INT, `237` MOVE_BOOL, `541` SWAP_WORD, `409` DINT_TO_INT, `208` INT_TO_REAL, `187` REAL_TO_INT.
      - Head `2` (math, compare, and PNIO): `45` ADD_INT, `47` SUB_INT, `49` MUL_INT, `51` DIV_INT, `74` MUL_REAL, `75` DIV_REAL, `426` GT_INT, `430` GE_INT, `434` LT_INT, `438` LE_INT, `745` PNIO_DEV_COMM.
      - Head `3` (range): `442` RANGE_INT.
      - Head `5` (scale): `347` SCALE_INT, `615` SCALE_DINT.
    - Instruction ID `51` is DIV_INT. The same head bytes `f5 05 01 00 02 00` and payload `51` appear on Tugger1Hetronic, Tugger2Hetronic, BreakOut rung 7, and MakeUp rung 7. BreakOut rung 7 is ADD_INT, then DIV_INT with literal `6`, then MUL_INT with literal `10`. The v108 cross-reference for BreakOut and MakeUp rung 7 lists ADD_INT, MUL_INT, and NOCON, and omits DIV_INT. Version History.txt records the Breakout and Makeup max speed setpoint changes in v108. Gate 5 treats that omitted known instruction as an out-of-date cross-reference.
    - `LDContactPtransIEC` is the positive transition contact `PTCON`. `LDContactNtransIEC` is the negative transition contact `NTCON`.
    - An `LDDataOutput` at the end of a function chain does not follow an `LDDataInput`. It belongs to the `LDFunctionSegment` immediately to its left, skipping horizontal wires. BreakOut rung 7 stores `BO_mA_Command` that way, and Tugger1Hetronic stores `Tug1AnOut` that way.
    - Each CALL is its own rung, including calls stored side by side on one grid row. An empty row between two comment rows is a blank rung and keeps its number.
    - A previously written object can appear again as its object index WORD, with no new body.
  - In `AAHydraulicsAddressing`, column 0 of each used row is an empty slot. The first element of a logic row is at column 1, and coils sit at column 10. Comment objects sit at column 1 and occupy that one row with the rest of the row empty.
  - Some logic rows place the first contact at column 2 (`PullDown` rungs 4 and 5). A CALL split from a shared row keeps the call's stored column. Gate 3 passes when column 0 is empty and the rung starts at column 1, or starts further right only when that rung has no element in column 1.
- Rung numbering: as shown in PME. Comment rungs count as rungs.
- Dump tool: `tools/dump_pme_ld.py <SwxCF|zip> <Block>`.
- The `.xml` inside a PME project zip is a target manifest only (targets, models, PME version). Use it for metadata.

### Rendering: Proficy

The Proficy grid renderer (`slicbot/ladder.py`, `_render_grid`) draws from stored `elements` / `wires` only. Rules:

- **Fixed cell grid.** One cell width/height constant (~100 px wide). Element x = column × cell width; y = row × cell height. Rung width = column count × cell width; the sheet scrolls sideways. Light dots mark cell corners.
- **Rails and wires.** Solid left rail. Horizontal wires join element edges at the rung wire height. Vertical branches use connection bits `0x02` (up) and `0x08` (down). No gaps between a wire and the element it joins.
- **Function box.** Exactly one cell wide (ignore a multi-cell head width for the box itself; still carry power across owned cells). Height = title + one pin row per segment. Title as PME shows it (`MOVE INT`, `CALL …`). Parameter centred. Pin names inside at the edges (`IN`/`Q`/…). Power enters the top-left pin row and leaves the top-right.
- **Operands.** Outside the box, beside the pin, on a short wire: inputs left of `IN`, outputs right of `Q`. Tag (or literal) with `%address` in grey under it. Never above or inside the box. Sit in the gap cells between boxes; wrap or shrink long names rather than overlap.
- **Contacts and coils.** Drawn symbols (`| |`, `|/|`, `( )`, …), not ASCII runs. Tag above the symbol, `%address` below, centred on the cell. Coils stay at their stored column.
- **`CALL`.** Box in its cell with the target name; a sole CALL on a rung is drawn in column 1 so split side-by-side calls stack like PME. Clicking opens that block.
- **Comment rungs.** Comment icon plus a dotted purple line with the text centred (PME comment colour).
- **Rung height.** Rows used × cell height, plus stretch for tall function boxes. No large empty padding.
- **Live values.** When online, show next to operands without shifting layout; offline `NA` stays small.

### Siemens TIA Portal (Openness / SimaticML)

Networks and their numbers come from the export. LAD/FBD parts keep their UId and wires. SCL/STL are kept as text with line numbers.

### Siemens STEP 7 Classic

Generated `.AWL` sources plus the symbol table `.SDF`. Networks are numbered as in SIMATIC Manager.

### Rockwell L5X

Rungs come from the `<Rung Number>` elements, with the comment text kept. Ladder text is kept as it appears in the file.

## 8. SLIC ladder template (default drawing, all vendors)

1. **Connection graph first.** From the IR, build each rung as a netlist: left rail, then elements joined by wires, with series and parallel paths, ending at coils or the right side. Every wire end must connect to an element, another wire or the rail. A new gate (**gate 7: connectivity**) fails the block if any wire end dangles, any element can't be reached from the left rail, or any element has an unconnected power-flow side.
2. **Layout from the graph, not from vendor cells.**
   - Series elements run left to right on the rung's main line.
   - Parallel branches stack below, joined by clean vertical lines at the split and join points.
   - Columns are packed tight (no empty vendor cells).
   - Coils and the last outputs are right-aligned to a common end line on every rung.
3. **Function boxes:**
   - fixed width;
   - title is the instruction name;
   - the parameter shown small under the title;
   - pin rows evenly spaced, with the real pin names for that instruction (from the vendor's instruction reference, e.g. GE `SCALE_INT`: IHI, ILO, OHI, OLO, IN → OUT; `RANGE_INT`: L1, L2, IN → Q). Never generic `IN1`/`IN2`.
   - Power flow enters at EN (top row) and leaves at ENO.
4. **Operands line up with their pin:**
   - inputs right-aligned in a fixed gutter left of the box, on the pin's row, joined by a short stub;
   - outputs left-aligned right of the box, on the pin's row;
   - name in bold, `%address` small grey below;
   - literals as a small grey value chip.
   - Text never sits on a wire and never overlaps other text: wrap or ellipsis with the full name in a tooltip.
5. **Contacts and coils:** proper symbols, with the name above and the address below, centred on the element.
6. **Rung chrome:**
   - rung number at the left;
   - a comment rung is shown as a note card attached above the rung it describes, keeping its own rung number;
   - rung height fits its content;
   - wide rungs scroll sideways inside the rung, never clipped.
7. **Live values:** state colours on contacts and coils, and values as chips next to operands, without moving the layout.

## 7. Where this lives

- This file: `docs/LADDER_IMPORT_SPEC.md`.
- The Cursor rule `.cursor/rules/ladder-import.mdc` points every importer, IR, ladder and pack-builder change at this file.
- When a format note changes (a new class decoded, the bitmask confirmed), update section 6 in the same change.
- Each importer has an `IMPORTER_VERSION`, written into `logic.json` and `meta.json` with `refreshed_at`. Any change that affects importer output must bump that importer's version and `logic_ir.IMPORTER_VERSION`.
