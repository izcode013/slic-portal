# Cursor prompt: Proficy ladder 1:1 (and the method for every future upload)

Paste everything below the line into Cursor (project: `C:\_EXPORT\Project\SLIC_Portal`).

---

Read `docs/LADDER_IMPORT_SPEC.md` first. It is the standing method for every PLC program upload, and `.cursor/rules/ladder-import.mdc` applies it automatically. This task makes the Proficy `.SwxCF` path follow it and turns the checks into part of every import, so future uploads need no manual work.

## Already established (from `tools/_dump_aa.txt`)

- The `Data` stream of each LD block is an MFC `CArchive`. The first object is a `CObArray` with count 3844 = 124 rows × 31 cols (header `0x7C`, `0x1F`). **That array is the cell grid: slot index → row = i // cols, col = i % cols.** Nulls (WORD `0x0000`) are empty cells.
- The current dump drifts: rung 4 starts at col 8 and rung 6 at col 16, and several records show "zero pad: 1". Record lengths are off by a byte (check `LDFunctionHead`, and the extra word after the tag in `LDDataInput`), and some offsets at the end of the dump were never parsed.
- The byte after `F5` (`04`, `05`, `01`) is probably a wire-connection bitmask.

## Tasks, in order

1. **Fix `tools/dump_pme_ld.py`.**
   - Each record uses its exact length.
   - Nulls are whole WORDs.
   - Every line shows the slot index, row and column.
   - Nothing is left unparsed.
   - Read rows and cols from each file's header (no hard-coding).
   - Find `Document NN/LDBlocks` by name.
   - Accept a `.SwxCF` or a zip containing one.
2. **Pass the spec's validation gates (section 4) on `AAHydraulicsAddressing`:**
   - all 3844 slots accounted for;
   - every logic rung starts at col 1 (col 0 is the rail);
   - rungs 3/4 and 6/7 have identical column patterns;
   - each MOVE box's operands are linked to it by object id (input → segment → head), per spec section 6;
   - comment rungs take one full row each;
   - per-rung opcodes and operands equal the XRef.

   Show me the corrected dump before step 3.
3. **Decode the connection bitmask** and confirm it on a block with parallel branches (`PullDown` or `BreakOut`). Document it in spec section 6.
4. **Rewrite the Proficy importer on the grid** (`slicbot/importers/proficy.py`):
   - build the spec's IR (section 3) from slot positions and connection flags;
   - XRef is only for gate 5;
   - remove the single function-block accumulator that merges boxes.
5. **Make the gates part of every import, not just tests:**
   - Run all section 4 gates on every block of every uploaded program.
   - Store the results with the program version in `program_versions`.
   - Set `layout_source` to `exact` or `approximate`.
   - Show the upload summary to the admin (exact vs approximate blocks, unsupported types, changes since the last version).
   - Show the "Approximate layout" note on blocks that failed.
   - Make SlicBot's pack builder flag approximate blocks so answers don't cite their rung numbers as exact.
6. **Renderer** (`portal_web/resources/js/components/rig/plc-ladder.tsx`):
   - Draw the stored grid: PME rung numbers and comment rows.
   - One element per cell, each box separate.
   - Tag names with grey `%address`, no truncation.
   - The same layout when live values are shown.
7. **Golden tests** (spec section 5):
   - `tests/golden/ladder/proficy/Akita28_Hydraulics_v108/AAHydraulicsAddressing.json` plus its PME screenshot, with the table below;
   - add `PullDown` and a timers/compares block when I send their screenshots.
   - The test sample is `C:\_EXPORT\Akita 28\NEW_NEUTRON\HYDRAULICS_PLC\Akita28_Hydraulics_v108.zip`; copy it into `plc_programs/samples/`.
   - Note: the old `tests/` folder did not come across when the app moved to `SLIC_Portal`. Recreate `tests/` (copy the existing tests from `C:\_EXPORT\Project\SLICBOT\Claude outputs\slicbot_app\tests` first) so all old tests keep running.

## PME truth: AAHydraulicsAddressing

| Rung | Kind | Content |
|---|---|---|
| 1 | comment | "Use this block to address the Inputs and outputs" |
| 2 | comment | "Pressure Tranducer Inputs" |
| 3 | logic | 3 × MOVE_INT (len 1), chained EN→ENO: `AI1006→MainAir_AnInput`, `AI1005→MainHyd_AnIn`, `AI1001→RT_Pressure_AnInput` |
| 4 | logic | 3 × MOVE_INT: `AI1007→PD_Pressure_AnInput`, `AI1004→MU_Pressure_AnInput`, `AI1003→BO_Pressure_AnInput` |
| 5 | comment | "Console Gauges" |
| 6 | logic | 3 × MOVE_INT: `MainHyd_GaugeAnOut→AQ0005`, `MU_PressureGauge_AnOut→AQ0011`, `BO_PressureGauge_AnOut→AQ0009` |
| 7 | logic | 3 × MOVE_INT: `RT_Gauge_AnOut→AQ0007`, `MainAir_GaugeAnOutput→AQ0003`, `PD_PressureGauge_AnOut→AQ0015` |
| 8 | comment | "Console PLC Digital In/Out" |

The rungs after 8 hold contacts and coils (33 NO contacts, 2 NC contacts, 30 coils in this block). Include them in the golden test once their PME screenshot is added.

## Rules

- Follow `docs/LADDER_IMPORT_SPEC.md`. When you learn a format detail, update its section 6 in the same change.
- Read-only: never connect to or write to a PLC.
- Don't break TIA or L5X rendering.
- Checks: `python -m pytest tests`, `npx vp check --fix <files>`, `npm run types:check`, `npm run build`, `vendor\bin\pint <files>`, `php artisan test`.
