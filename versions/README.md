# SLIC Portal / SLICBOT versions

Each version has a folder here with a README (what changed, what to test, what is still open).
The code itself is stored in git: every version is a tag (`v0.01`, `v0.02`, `v0.03`, ...).

| Version | Date | What it is |
|---|---|---|
| 0.01 | 2026-12-15 | Baseline before Claude took over the ladder back end |
| 0.02 | 2026-12-23 | Battleship history, chat graph links, live ladder values, History page |
| 0.03 | (next)     | In progress. Notes are filled in as work is done. |

## Go back to a version

Look at an old version without changing anything:

    git checkout v0.02

Come back to the newest work:

    git checkout master

Not covered by git (back these up separately): `.env` files, `portal_web/database/database.sqlite`,
`program_versions/`, `slicbot_live_map.json` is in git. See rigbot/Deployment_Security_Notes.md.

## Making a new version

1. Finish and test the work. Restart the SLICBOT API and rebuild the portal assets.
2. Fill in `versions/<new version>/README.md` and update the table above and `VERSION`.
3. `git add -A`, then `git commit -m "Version 0.x: short summary"`.
4. `git tag v0.x`
5. Copy `versions/_TEMPLATE.md` to a new folder for the next version.
