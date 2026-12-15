# SLIC Collector Status — GUI design

Prototype of the on-IPC troubleshooting desktop app. **Run from source now; package to `.exe` later.**

## Run

### Localhost preview (recommended while designing)

From the repo root (`slicbot_app`):

```bat
python -m slic_collector.status_ui.web_dev
```

Open **http://127.0.0.1:8766/** (loopback only; override with `SLIC_STATUS_PORT`). Auto-reload is off by default here (it was dropping connections); after UI code edits, restart `python -m slic_collector.status_ui.web_dev` then refresh the browser. Mock JSON changes are picked up on the next page poll without a restart.

### Desktop window (closer to the future .exe)

```bat
python -m slic_collector.status_ui
```

Both use bundled mock data (`slic_collector/status_ui/mock_status.json`) until a real `C:\SLICBOT\collector\data\status.json` exists.

## Window layout

```text
┌─────────────────────────────────────────────────────────────┐
│ SLIC Collector Status              [ Healthy / Degraded… ] │
│ Rig RIG-07 · v0.1.0-dev · mock data                         │
│ [Refresh] [Copy summary] [Open logs] [Open config]          │
├──────────────────────┬──────────────────────────────────────┤
│ Service              │ Upload / buffer                      │
│  state, uptime,      │  core host, last upload,             │
│  status written      │  buffer size, unsent, oldest         │
├──────────────────────┴──────────────────────────────────────┤
│ Equipment (OPC UA)                                          │
│  ID | Name | Link UP/DOWN | Last good read | Last error     │
├────────────────────────────┬────────────────────────────────┤
│ Recent events              │ Log tail                       │
└────────────────────────────┴────────────────────────────────┘
```

## Design choices

- **Desktop window (tkinter)** — no browser, no localhost URL.
- **Industrial palette** — cool grey panels, deep green accent; status badge green / amber / red.
- **Mock-first** — iterate layout with realistic degraded PLC + backlog sample.
- **Read-only** — refresh local files only; secrets redacted in log tail; no OPC/Core calls from the UI.

## Code

| Path | Role |
| --- | --- |
| `slic_collector/status_ui/app.py` | Window |
| `slic_collector/status_ui/status_read.py` | Load/format status |
| `slic_collector/status_ui/mock_status.json` | Design sample |

## Later (exe)

`scripts/build_status_exe.ps1` + PyInstaller → `bin\SLICCollectorStatus.exe` per [SLIC_Collector_Spec.md](SLIC_Collector_Spec.md) §5.7.
