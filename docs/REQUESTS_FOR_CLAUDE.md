# Requests for Claude (ladder back end)

Cursor adds a dated entry here when the UI needs something from Claude's area (see `.cursor/rules/work-split.mdc`).

| Date | Needed | Why / where in the UI | Status |
|---|---|---|---|
| 2026-12-15 | `GET /plcs/{id}/ladder?view=readable\|grid` (default `readable` once the template exists; `grid` = raw vendor cells). Ignore unknown values safely. | PLC ladder panel toggle “Readable / Vendor grid”. Laravel already forwards `view`. | Open |
| 2026-12-15 | Ladder JSON for the selected block: `layout_source` (`exact`\|`approximate`), `warning` (string, e.g. cross-reference out of date), and on each entry in `blocks[]`: `layout_source`, `warning` (optional). | Banners above the ladder iframe (“Approximate layout…” / cross-ref warning) and a mark on the block tab. | Open |
| 2026-12-15 | Prefer CSS hooks on the outer ladder page only if needed for theme; do not require the portal to restyle inner rung SVG. Dark is already passed as `dark=1`. | Panel light/dark container around the iframe. | Open (optional) |
| 2026-12-16 | Omit `gate_results` from `GET /plcs/{id}/programs` (keep `import_summary` slim; gate details belong on `/import-report` or a per-block endpoint). Right now each STEP 7 v4 version's `meta.json` adds ~320 KB of `gate_results` (~985 KB across 3 versions on Akita 28 MAIN). Laravel strips it defensively now, so the portal is already safe. | Admin → Programs page props (`AdminController::programs` & `storeProgram`). | Open |
| 2026-12-16 | Optional per-block JSON endpoint `GET /plcs/{id}/programs/blocks/{block}` returning `{key, name, kind, layout_source, warning, networks}` for one block on demand (for structured network inspection without HTML). Today the portal loads one block on demand via `GET /plcs/{id}/ladder?block=<key>`. | Admin → Programs block viewer (`GET /admin/plcs/{plc}/programs/block`) and Logic viewer. | Open (optional) |

## Deployment checklist

- [ ] **TEMPORARY dev tool, remove before rig deployment** — remove the dev-only "Restart API" button (`nav-user.tsx`), shared prop (`devApiRestart` in `HandleInertiaRequests.php` & `global.d.ts`), routes (`POST /dev/restart-api`, `GET /dev/api-health` in `routes/admin.php`), `DevApiController.php`, `SlicApi::health()`, `portal_web/scripts/touch_api.py`, `SLIC_API_RESTART_CMD` (`config/services.php`, `.env`, `.env.example`), `DevApiRestartTest.php`, and the `--reload` flags on `slicapi` in `AppServiceProvider.php`. (Day-to-day restarts on Windows should use `run_slic_manager.bat` / `tools/slic_manager.py` instead; the web button was left in place until this checklist item is done.)
