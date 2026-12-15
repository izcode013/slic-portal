# Requests for Claude (ladder back end)

Cursor adds a dated entry here when the UI needs something from Claude's area (see `.cursor/rules/work-split.mdc`).

| Date | Needed | Why / where in the UI | Status |
|---|---|---|---|
| 2026-12-15 | `GET /plcs/{id}/ladder?view=readable\|grid` (default `readable` once the template exists; `grid` = raw vendor cells). Ignore unknown values safely. | PLC ladder panel toggle “Readable / Vendor grid”. Laravel already forwards `view`. | Open |
| 2026-12-15 | Ladder JSON for the selected block: `layout_source` (`exact`\|`approximate`), `warning` (string, e.g. cross-reference out of date), and on each entry in `blocks[]`: `layout_source`, `warning` (optional). | Banners above the ladder iframe (“Approximate layout…” / cross-ref warning) and a mark on the block tab. | Open |
| 2026-12-15 | Prefer CSS hooks on the outer ladder page only if needed for theme; do not require the portal to restyle inner rung SVG. Dark is already passed as `dark=1`. | Panel light/dark container around the iframe. | Open (optional) |
