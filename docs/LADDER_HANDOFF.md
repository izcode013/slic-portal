# Ladder handoff — Cursor → Claude (Cowork)

Date: 2026-12-15. From this point Claude owns the ladder **back end**; Cursor owns the ladder **page** (`portal_web/`). See `.cursor/rules/work-split.mdc`.

## Current `IMPORTER_VERSION`

**`8`** — set on `slicbot/logic_ir.py` and each importer module (`proficy`, `proficy_ld`, `tia`, `l5x`, `plcopen`, `importers/__init__.py`). Stamped into `logic.json` / `meta.json` with `refreshed_at` on upload and Refresh logic.

## Files created or changed (ladder work)

### Importers / IR
| File | Role |
|---|---|
| `slicbot/importers/proficy_ld.py` | Proficy `.SwxCF` LD grid parser → IR elements/wires; head-code → instruction IDs; `IMPORTER_VERSION` |
| `slicbot/importers/proficy.py` | Project import, `ir_from_swxcf`, ST blocks (`ST:MAVG`), XRef attach, gates |
| `slicbot/importers/tia.py`, `l5x.py`, `plcopen.py`, `__init__.py` | Other vendors + shared `IMPORTER_VERSION` |
| `slicbot/logic_ir.py` | Common IR read/write/validate; `IMPORTER_VERSION`; sheet helpers for the renderer |

### Graph / gates / pins
| File | Role |
|---|---|
| `slicbot/ladder_graph.py` | **New.** Connection graph (netlist) from elements + Proficy connect bits; `format_netlist`, `check_connectivity` (gate 7) |
| `slicbot/ladder_gates.py` | Upload/refresh gates 1–7; stale-XRef exception on gate 5; gate 7 = Connectivity |
| `slicbot/pin_names.py` | **New.** Real PACSystems pin names (`SCALE_INT` → IHI/ILO/OHI/OLO/IN/OUT, `RANGE_INT` → L1/L2/IN/Q, …) for netlist text and the future readable template |

### Drawing (still Claude’s area)
| File | Role |
|---|---|
| `slicbot/ladder.py` | Ladder HTML. Proficy uses `_render_grid` (vendor-cell look). TIA/L5X keep branches/output. Non-LD (ST) as text. **Readable template layout not built yet** (prompt sections 2–4). |

### Programs / API (touched for refresh + packs)
| File | Role |
|---|---|
| `slicbot/programs.py` | Upload, `refresh_logic`, `pack_for_plc`, importer stamps, `reload_reader` |
| `slicbot_api.py` | `POST /plcs/{id}/program/refresh`; hard-reset reload list includes importers + `logic_ir`; pack derivation; ladder GET unchanged aside from IR usage |

### Tools
| File | Role |
|---|---|
| `tools/dump_pme_ld.py` | Dump Proficy LD Data stream for a block |
| `tools/print_rung.py` | **New.** Print a rung netlist as text (`python tools/print_rung.py <plc\|zip> <block> <rung>`) |
| `tools/rebuild_programs.py` | CLI refresh all / `--plc <id>` |

### Spec / rules / tests / goldens
| File | Role |
|---|---|
| `docs/LADDER_IMPORT_SPEC.md` | Standing rules; gate 5 stale-XRef; gate 7; §6 Proficy notes; §7 versions; §8 SLIC readable template (spec only) |
| `docs/CURSOR_PROMPT_*.md` | Working prompts (grid importer, render cleanup, readable template) |
| `.cursor/rules/ladder-import.mdc` | Points ladder work at the spec |
| `tests/test_ladder_golden.py` | Golden IR checks (incl. BreakOut / stale XRef) |
| `tests/test_ladder_render_proficy.py` | Position checks + Playwright PNGs for the **current** grid renderer |
| `tests/test_refresh_logic.py` | Refresh matches fresh upload; failed refresh leaves `logic.json` |
| `tests/golden/ladder/proficy/Akita28_Hydraulics_v108/*.json` | IR goldens |
| `tests/golden/ladder/proficy/Akita28_Hydraulics_v108/render/*.png` | Render snapshots |

### Portal (Cursor keeps owning these)
Refresh logic button, Laravel route/controller, SlicApi client, `plc-overview.tsx` / types — already in `portal_web/`. Ladder **panel** redesign continues on Cursor’s side after this handoff.

## Gate 7 findings (open — Claude to fix)

**MakeUp rung 6** (Akita 28 Hydraulics stored program):

- Main path found:  
  `RAIL → NO HydraulicESD → NO MU_In_JS_Enable → RANGE_INT(L1=5200, L2=32767, IN=MU_AnInScaled) → NO MU_Out_JS_Enable`
- Parallel disable path:  
  `NC MU_In_JS_Enable → NC MU_Out_JS_Enable → MOVE_INT(IN=0, Q=MU_ControlScaled) → NC HydraulicESD`
- **Unreachable from the rail** (connection bits / wire cells point at empty neighbours):
  - `SCALE_INT(… OUT=MU_ControlScaled)` (positive scale)
  - `RANGE_INT(L1=-5900, …)` and its `SCALE_INT`
  - `RANGE_INT(L1=5200, L2=-5900, …)` (deadband)
- Many **dangling wire ends** (e.g. `(12,1)→(13,1)`, `(13,5)→(14,5)`, `(13,7)→(13,6)`, …).

Do **not** hide this in the drawing. Fix the decoder (then bump `IMPORTER_VERSION`), re-check with `tools/print_rung.py … MakeUp 6`.

**MakeUp rung 4** netlist is clean:  
`RAIL → SCALE_INT(IHI=14250, ILO=1900, OHI=32767, OLO=-32767, IN=MU_JStick_An_In, OUT=MU_AnInScaled)`.

## Half-finished / not started

1. **SLIC readable ladder template** (`docs/CURSOR_PROMPT_Ladder_Readable_Template.md` sections 2–5): layout from the graph, element templates, Readable vs Vendor grid in the **API**, tests/`test_ladder_graph.py`, netlist goldens, MakeUp Playwright PNGs. Spec §8 describes the target; drawing still uses the vendor-cell grid renderer.
2. **Gate 7 decoder fix** for MakeUp rung 6 (and any other blocks that fail connectivity) — **Claude**.
3. **Pin names in stored IR**: importer still emits generic `IN`/`IN1`/`Q`; `pin_names.py` remaps at netlist/display time. Optionally stamp real names into IR on import (bump version).
4. **Ladder API `view=readable|grid`** and structured `layout_source` / `warning` on the ladder JSON — requested in `docs/REQUESTS_FOR_CLAUDE.md` for the UI toggle and banners.
5. BreakOut PME screenshot beside the golden (user was going to attach; not stored).
6. Driller golden cases intentionally left failing / unchanged from earlier ladder-only work.

## How to run checks (Claude)

```text
cd C:\_EXPORT\Project\SLIC_Portal
python -m pytest tests
python tools/print_rung.py a66de168-9a84-439e-96cc-d605583116c4 MakeUp 6
```

After an importer change: user presses **Refresh logic** (or `tools/rebuild_programs.py`). Drawing-only: Hard reset.
