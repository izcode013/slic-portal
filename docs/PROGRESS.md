# SLICBOT / SLIC Portal — progress log

Living document. **Update this file whenever meaningful work lands** (Portal, Collector, Core, packaging). Newest entries at the top of each section.

Related specs:

- [SLIC_Collector_Spec.md](SLIC_Collector_Spec.md) — IPC collector service + Status `.exe`
- Portal lives in `app.py` + `slicportal/` (Streamlit, `SLIC_PORTAL=1`)

---

## Product model (current)

| Piece | Who uses it | Where |
| --- | --- | --- |
| **SLIC Portal** | ECS Technicians / Admins only | AWS (clients never sign in) |
| **SLICBOT (client app)** | Drillers / clients | Client-facing; not Portal |
| **SLIC Collector** | Headless service on site IPC | Reads PLC OPC UA, buffers, uploads to Core |
| **SLIC Collector Status.exe** | ECS techs on the IPC | Desktop troubleshooting UI (not a URL) |
| **SLIC Core / SLICDB** | Backend | AWS (not built yet) |

### Dev vs final host

| Phase | Machine | PLC link |
| --- | --- | --- |
| **Develop / iterate now** | Office PC (this repo host) | OPC UA `opc.tcp://192.168.0.2:4840` — verified reachable; `RIG_ID=OFFICE` |
| **Final install test** | Site / bench IPC | Same PLC (or site PLC); install collector `.exe` + service there |

---

## Done

### 2026-12-09 — PLC connection loss notification

- Toast when a fleet rig goes Offline / comes Online (Portal ping, re-check ~30s).
- Toast when live OPC UA read starts failing / recovers.
- Amber bottom banner while the selected PLC (or OPC session) is down.

### 2026-12-09 — Settings → APIs (masked keys)

- Settings submenu: **General** | **APIs**.
- Shows masked Grok (`XAI_API_KEY`) and Claude (`ANTHROPIC_API_KEY`); Save / Update / Clear writes `.env` and refreshes live config (`slicbot/envfile.py`).
- Keys never shown in full in the UI.

### 2026-12-09 — Switch PLC client host to office PC

- `.env` / fleet: `RIG_ID=OFFICE`; notes that office PC talks to the bench PLC for development.
- Confirmed ping + OPC port + live snapshot (67 tags) from this PC.
- Bench IPC remains the target for the packaged collector `.exe` later — not used as the daily dev host.

### 2026-12-09 — Collector Status GUI prototype (source, not exe yet)

- Built runnable desktop UI: `python -m slic_collector.status_ui`
- **Dev localhost preview**: `python -m slic_collector.status_ui.web_dev` → http://127.0.0.1:8766/
- Layout: health badge, Service, Upload/buffer, Equipment table, Events, Log tail; Refresh / Copy summary / Open folders.
- Mock data in `slic_collector/status_ui/mock_status.json` for design review.
- Design notes: [SLIC_Collector_Status_UI.md](SLIC_Collector_Status_UI.md). PyInstaller packaging deferred.

### 2026-12-09 — Collector troubleshooting UI decision

- Chose **desktop `.exe`** (`SLIC Collector Status.exe`) over localhost web or a named host URL.
- Updated [SLIC_Collector_Spec.md](SLIC_Collector_Spec.md): service stays headless; Status app reads `data/status.json`, buffer, events, logs; no listening ports; build order + acceptance updated.
- Default package is **OPC UA client** to the PLC (or existing site OPC). Optional OPC *server* gateway on the IPC is out of scope unless specified later.

### 2026-12-09 — Chat organization for training / review

- Added first-class `conversations` table (`user_id` + `role` + rig/title/timestamps) in `slicbot/logdb.py` with legacy backfill.
- Chat history list/restore filtered by signed-in **user + role**.
- Group chat messages store **role**; feed shows `name · role`.
- Portal **Database** review buckets:
  - **Client / Driller chat** — SLICBOT Q&A for training review
  - **ECS Technician chat** — Portal Q&A + group chat (Admin with Technician)
- Review mode shows readable turns with who/role; Tables mode for raw SQLite.

### 2026-12-09 — Portal navigation & Status layout

- Left rail: **Chat** + **Rigs** primary; **Add rig** / **Database** under muted **Admin** group.
- Admin caption: single-line CSS; hidden when rail collapsed to icons.
- Rigs Status: uptime + edit/upload expanders open by default (user preference after initial collapse plan); Manage registry collapsed; tighter tab-to-content spacing.
- Empty-fleet CTAs: **Admin → Add rig**.

### Earlier Portal work (same push / prior sessions)

- Answer mode pill in ask bar (Responsive / Non-responsive).
- README notes with HTML newlines; PLC program upload on Status.
- Dedicated **Add rig** page (VPN host / OPC / program).
- **Database** browser over fleet / knowledge / chat / log SQLite.
- Fleet remember-rig, Online/Offline LEDs, tool tabs (Status / Logic / Chart / Tags / Chat history).

---

## In progress / next

| Item | Notes |
| --- | --- |
| **SLIC Collector** | **On hold (2026-12-09)** — site already has a working collector; do not build `slic_collector/` further until asked. Spec + Status UI prototype kept for reference only. |
| **Status.exe / localhost preview** | Paused with collector; prototype remains under `slic_collector/status_ui/` |
| **SLIC Core ingest API** | Deferred with collector |
| **Portal “online” from collector heartbeat** | Still ping-based today; revisit when integrating the existing collector |

---

## How to update this file

When you finish a chunk of work:

1. Add a dated bullet under **Done** (what changed, key paths).
2. Adjust **In progress / next** if the board moved.
3. If product rules changed (who can use Portal, packaging, etc.), update **Product model**.
4. Keep entries short; link to specs instead of duplicating them.
