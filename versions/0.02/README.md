# Version 0.02  (2026-12-23)

## Summary
Battleship (SLIC cloud) becomes the only live and history source. Technicians can ask SLICBOT about the last
hour, get one-click graph links, see live values on the ladder, and look at exact logged history in the portal.
Read-only: nothing here writes to a PLC or to battleship.

## Added / changed
- Battleship reader: newest row plus `LAST(*)` so every logged field is seen; one database per rig; pause switch API.
- Top Drive PLC linked to battleship (`GE_1_TopDrive`); tools to list measurements and compare battleship with the program.
- Chat: answers "what happened in the last hour" from battleship history; follow-ups like "try again" keep the window;
  tags named in the question are always reported; Open graph / Open table links built by the server (GE and Siemens addresses).
- Technician style no longer says "ask a controls engineer".
- History page: carried-forward values, min/max band, step lines for bits, exact Raw values with milliseconds,
  float32 noise collapsed in bucketed intervals, CSV unchanged (blank = no change logged).
- Ladder (Proficy): live values on inputs, outputs, contacts and coils; output label overlaps fixed.
- Programs: temporary "Delete all" (moves to a recoverable trash folder); no sample blocks for a PLC without a program.
- Tools: `battleship_measurements.py`, `compare_battleship_program.py`, `battleship_rate.py`, `history_check.py`.
- Manager: Stop all / Start all clean up leftover processes.

## To do before using it
- Restart the SLICBOT API; `npm run build` in `portal_web`; hard refresh.
- `php artisan migrate` in `portal_web` (the audit_logs table is still pending).

## How it was tested
- Python tests (`pytest tests`): 165 passed, 10 skipped, 2 deselected (Openness importer samples).
- Checked on the rig data from the PC: `battleship_rate.py` and `history_check.py` output.

## Known issues / still open
- Battleship holds about 1.5 rows/s for the Main PLC and one burst per ~6.5 s for the Top Drive (expected ~10/s: ask the logger owner).
- `%R01064` is logged twice per cycle by two writers (32-bit and 64-bit values).
- Hydraulics, Fox 6 and ECS Lab PLCs are not linked to battleship yet.
- Deployment checklist items still open: see rigbot/Deployment_Security_Notes.md.
- Pending Cursor work: History table sort by time, auto-apply of the History controls, hide Decimals in Raw.
