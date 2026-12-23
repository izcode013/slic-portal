# Proficy Machine Edition reference files

Copied (read-only) from the Machine Edition install, `Proficy Machine Edition\fxVersaPro\`, on 2026-12-15. Purpose: make reading uploaded programs easier. Nothing here is executed; the importer reads the derived JSON in `slicbot/data/`.

| File | What it is | Used by |
|---|---|---|
| `instructions.xml` | Instruction table: id, name, LD and IL spelling, operand help. Holds both numbering styles (ids like 89 GT_INT and ids 409+ like 426 GT_INT_LD_70). | Source of the vendor family in `slicbot/data/instruction_ids.json` |
| `gefinstr.bin`, `gf2instr.bin`, `gf7instr.bin`, `gfpinstr.bin`, `gfsinstr.bin` | The same table per CPU family in binary form, 742 to 745 entries each, including ids the XML lacks (615 SCALE_DINT, 745 PNIO_DEV_COMM). Each record: id, name, LD string, then input pin names, then output pin names. | Names and pin names (`slicbot/data/vendor_pins.json`) |
| `fxvpinstlayout.xml`, `fxvpinstlayout1.xml` | Data layout of function-block instances (TON, TOF, counters...): element names, types, I/O positions. | Reference (timer/counter instance data) |
| `fxvplocallogicset.xml`, `fxvpmotionblockset.xml`, `PASBlockData.xml`, `fxVPPACILInlineInstructions.xml`, `STInstructionSet.xml` | Local-logic, motion, process-automation, inline IL and Structured Text instruction sets. | Reference |
| `ILOperators.bin`, `ILCompilerDefinitions.bin` | IL operator and compiler tables. | Reference |
| `SystemVars_30.dat`, `SystemVars_70.dat` | System reference names, for example `%S00001 FST_SCN`. Converted to `slicbot/data/system_references.json`. | Describing %S addresses |
| `cpudef.dat` | Per-CPU limits and attributes (max blocks, labels, subroutines...). | Reference |

## How ids and pins were derived

- Binary record layout: a little-endian 32-bit id, then a length-prefixed name. The id sits directly before the name. 591 of 606 XML entries matched this rule.
- Ladder name = the XML `ldString` when present, else the binary name without `_LD`, `_LD_70` or `_70`. Entries marked IL-only are skipped.
- Every id proven from a project cross-reference or Machine Edition screenshot (33, 36, 39, 42, 72, 73, 80, 83, 89, 91, 93, 95, 97, 99, 103) and every id the importer already used (45 to 745) agrees with the table.
- Pin names kept only where at least 3 of the 5 binary tables agree and the names are clean; all 43 that overlap the trusted `PIN_TABLE` agree exactly, and `PIN_TABLE` still wins.

## How to extend

When a project has an instruction id the table does not know (shown as `unsupported: head N ID_x` and counted in the import report), look it up here first. If it is absent, use a Machine Edition screenshot or the project's cross-reference, and add it with `instruction_registry.remember`.

Regenerate after a Machine Edition upgrade by copying the new files over these and re-running the extraction described above.
