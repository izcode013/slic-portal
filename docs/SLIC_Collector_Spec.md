# SLIC Collector — build spec for Cursor

**Read this whole file before writing code.** It describes a new, small program. Build it in a new folder `slic_collector/` (its own package, not inside `app.py`). Reuse ideas from the bench app (`slicbot/plc.py`, `slicbot/samples.py`, `slicbot_tag_logging_template.json`) but do not import the Streamlit app.

---

## 1. What SLIC Collector is

SLICBOT is four parts (names may change):

| Part | Runs on | Job |
| --- | --- | --- |
| **SLIC Collector** (this spec) | The existing industrial PC on each rig (the one used to remote in to the PLC) | Read the PLC, log, buffer, upload |
| **SLIC Collector Status** (this spec) | Same IPC | Desktop `.exe` for on-site troubleshooting (not a server) |
| SLIC Portal | Linux server on AWS | ECS Technician / Admin website only (clients never use Portal) |
| SLIC Core | Linux server on AWS | AI, answer rules, role filter, question log |
| SLICDB | Linux server on AWS | Central TimescaleDB database |

SLIC Collector is two install pieces on the IPC:

**A. Background Windows service** (headless — no UI of its own). It:

1. Reads tag values from the rig's PLC(s) over **OPC UA, read-only**.
2. Decides what to keep using **per-tag logging rules** (on change, deadband, fixed rate, heartbeat).
3. Stores everything in a **local buffer** so nothing is lost when the internet drops.
4. **Uploads** batches to SLIC Core over HTTPS when online, and catches up after outages.
5. Sends a **health heartbeat** (rig online, last good PLC read, backlog size).
6. Writes a small **local status snapshot** the Status `.exe` can read (see §5.7).

**B. `SLIC Collector Status.exe`** — a separate desktop app ECS techs open when troubleshooting (Start menu / desktop shortcut). It is **not** a web server and does **not** use a localhost URL. It only reads local status, buffer, events, and logs.

Neither piece runs AI, serves a public website, talks to TIA Portal, or accepts inbound network connections.

---

## 2. Hard rules (never break these)

1. **Read-only.** No code path may write to a PLC or any device. No OPC UA `write_value`, `write_attributes`, method calls, or subscriptions that set values. Add a unit test that fails if any write method of `asyncua` is referenced in `slic_collector/`.
2. **Outbound only.** The Collector **service** opens no listening ports. It only makes outgoing HTTPS calls to SLIC Core and outgoing OPC UA connections to the PLC. The Status `.exe` also opens no listening ports.
3. **Never bridge networks.** Do not forward or route traffic between the PLC network and the rig/internet network. Do **not** ship a plant-facing OPC UA *server* inside the collector package unless a future optional gateway add-on is explicitly specified; default is PLC (or existing site OPC) already exposes OPC UA and the collector is a **client**.
4. **No TIA, no remote-access tools.** The Collector service runs under its **own Windows account** with no rights to TIA Portal, TeamViewer/LogMeIn, or the PLC project files.
5. **Secrets stay in the secrets file.** OPC UA password and SLIC Core API key are read from `secrets.env` (or the OS credential store). Never log, print, upload, or commit them. The Status `.exe` must not display secret values.
6. **Light on the IPC.** This PC is also used for remote troubleshooting. Target under 5 % CPU and under 300 MB RAM for the **service** in normal running. Never block or slow the remote-access software. The Status `.exe` may use more while open; it is on-demand only.
7. **Status UI is a desktop `.exe`, not a URL.** Prefer `SLIC Collector Status.exe` over `http://127.0.0.1` or a named host. No browser, no DNS, no accidental exposure on a plant NIC.

---

## 3. Where it runs

- **Host:** the existing site IPC on each rig. Assume **Windows 10/11** today; keep the code OS-neutral (pathlib, no `C:\` literals) so it also runs on Linux later.
- **Runtime:** Python 3.12, installed in its own virtual environment under the install folder.
- **Service:** installed as a Windows service that starts at boot and restarts on crash (use NSSM or WinSW; provide the install/uninstall scripts).
- **Folders (outside the code, survive upgrades):**

```text
C:\SLICBOT\collector\
├─ app\<version>\              installed code, one folder per version
├─ bin\                        SLICCollectorStatus.exe (shortcut on Desktop / Start)
├─ config\                     rig.yaml, equipment\*.yaml   (editable per site)
├─ secrets\secrets.env         OPC UA password, SLIC Core API key (ACL: service account only)
├─ data\buffer.sqlite          local buffer
├─ data\status.json            latest health snapshot for the Status.exe (no secrets)
└─ logs\                       collector logs, rotated daily, keep 30 days
```

---

## 4. Configuration

### `config/rig.yaml`

```yaml
rig_id: RIG-07                 # matches SLICDB rigs.rig_id
timezone: America/Regina       # display only; all stored times are UTC
core:
  url: https://slicbot.example.ca/api/v1   # SLIC Core ingest base URL (placeholder)
  upload_every_s: 10
  batch_max_rows: 5000
  heartbeat_every_s: 30
buffer:
  max_size_gb: 20              # oldest SENT rows purged first; never purge unsent unless over this cap
  keep_sent_days: 7
equipment: [TPC]               # one file per entry in config/equipment/
```

### `config/equipment/<ID>.yaml`

One file per PLC / machine. Start from `slicbot_tag_logging_template.json` and convert it to this shape:

```yaml
id: TPC
name: Transfer pump control
plc:
  endpoint: opc.tcp://192.168.0.2:4840
  namespace_uri: http://SLICBOT          # server interface namespace on the PLC
  security: none                         # bench only; rigs: Basic256Sha256 + SignAndEncrypt
  user_env: TPC_OPC_USER                 # names of keys in secrets.env
  pass_env: TPC_OPC_PASS
  poll_ms: 500                           # base poll rate; rules decide what is stored
  io_alias_prefix: SLIC_                 # I/O tags are published as SLIC_<name>
defaults:
  heartbeat_s: 300
tags:
  - name: TP1_VFD_Ready
    mode: on_change
  - name: TPC_Data.TP1_Mode
    mode: on_change
  - name: TPC_Data.TP1_Set_Speed_RPM
    mode: on_change
  - name: TPC_Data.Tank_Level
    mode: deadband
    deadband: 1
    heartbeat_s: 60
  - name: TPC_Data.TP1_Speed_RPM
    mode: fixed_rate
    running_tag: TP1_VFD_Running
    rate_running_s: 0.5
    rate_stopped_s: 0           # 0 = on change only while stopped
    summarize: avg_min_max
    burst: true
burst_capture:
  buffer_s: 60
  save_before_s: 30
  save_after_s: 30
  triggers:
    - { type: tag_true, tag: TP1_VFD_Fault }
    - { type: drop_percent, tag: TPC_Data.TP1_Speed_RPM, percent: 30, within_s: 2 }
    - { type: above, tag: TPC_Data.TP1_Speed_RPM, value: 1850 }
```

Validate all config at start-up (use pydantic). On a bad file, log a clear message naming the file and field, and refuse to start.

---

## 5. Modules to build

```text
slic_collector/
├─ __main__.py        entry point: load config, start tasks, handle shutdown
├─ config.py          load + validate rig.yaml, equipment/*.yaml, secrets.env
├─ opcua_reader.py    one persistent read-only OPC UA session per PLC
├─ rules.py           per-tag logging rules engine (pure functions, no I/O)
├─ burst.py           rolling buffer + trigger detection
├─ buffer.py          SQLite local buffer (WAL mode)
├─ uploader.py        batches unsent rows to SLIC Core, retries, backoff
├─ health.py          heartbeat payload, counters, write data/status.json
├─ events.py          connect/disconnect/start/stop/gap events
├─ logsetup.py        rotating file logs, no secrets
└─ status_ui/         desktop troubleshooting app (packaged as .exe)
     ├─ __main__.py   entry for Status.exe
     ├─ app.py        window: health, backlog, events, log tail, config check
     └─ status_read.py  read status.json + buffer.sqlite + logs (read-only)
tests/
scripts/              install_service.ps1, uninstall_service.ps1, update.ps1, build_status_exe.ps1
tools/                mock_core_server.py, sim_plc_server.py
```

### 5.1 `opcua_reader.py`

Reuse the bench approach from `slicbot/plc.py`:

- Keep **one session open** per PLC; reconnect on error with backoff (1 s, 2 s, 5 s, 10 s, 30 s max).
- Resolve each tag's node id **once** and cache it. Bench naming rules: DB tags as `"DB"."Tag"` (try quoted, plain, fully quoted); I/O tags as `SLIC_<name>`; namespace looked up from `namespace_uri`.
- Read **all tags in one batch call** (`read_attributes` / `read_values`) every `poll_ms`.
- Return `(timestamp_utc, tag, value, quality)` per tag. A bad status is a value with `quality="bad"`, not an exception.
- Only read. See hard rule 1.

### 5.2 `rules.py` (pure logic, fully unit-tested)

Given the previous stored value/time and the new reading, decide whether to store:

| mode | Store when |
| --- | --- |
| `on_change` | value differs from last stored, or `heartbeat_s` elapsed |
| `deadband` | `abs(new - last) >= deadband`, or heartbeat elapsed |
| `fixed_rate` | `rate_running_s` elapsed while `running_tag` is true; while stopped use `rate_stopped_s` (0 = on change + heartbeat) |

- `summarize: avg_min_max`: when polling faster than the store rate, store avg/min/max over the interval instead of a single sample.
- Always store every tag once on start and after every PLC reconnect.
- Bad quality: store one `quality=bad` row on the transition, then follow heartbeat.

### 5.3 `burst.py`

- Keep a rolling in-memory buffer (`buffer_s`) of every reading for tags with `burst: true`.
- On a trigger, save `save_before_s` from the buffer plus the next `save_after_s` at full poll rate, tagged with a `burst_id`.
- Write a `burst` event with the trigger that fired.

### 5.4 `buffer.py` (SQLite, WAL mode)

```sql
CREATE TABLE samples (
  id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL,              -- UTC ISO 8601, ms precision
  equipment_id TEXT NOT NULL,
  tag TEXT NOT NULL,
  value_num REAL, value_bool INTEGER, value_text TEXT,
  quality TEXT NOT NULL DEFAULT 'good',
  kind TEXT NOT NULL DEFAULT 'sample',   -- sample | summary | burst
  vmin REAL, vmax REAL,                  -- for summaries
  burst_id TEXT,
  batch_id TEXT                          -- NULL until sent
);
CREATE TABLE events (
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, equipment_id TEXT,
  type TEXT NOT NULL,      -- collector_start | collector_stop | plc_connect | plc_disconnect | gap | burst | config_error
  detail TEXT, batch_id TEXT
);
CREATE INDEX ix_samples_unsent ON samples(batch_id, id);
```

- Writes are batched in one transaction per poll cycle.
- Purge: delete **sent** rows older than `keep_sent_days`; only if over `max_size_gb`, delete oldest unsent rows and write a `gap` event saying so.

### 5.5 `uploader.py`

- Every `upload_every_s`: take up to `batch_max_rows` unsent rows (samples + events), assign a new `batch_id` (UUID), POST to SLIC Core, mark them sent only on HTTP 200/201.
- Retry with exponential backoff (up to 5 min) when offline or on 5xx; keep logging locally meanwhile.
- Batches are **idempotent**: SLIC Core ignores a `batch_id` it already has, so a re-send after a timeout is safe.
- Send oldest first so history arrives in order after an outage.

### 5.6 `health.py`

Every `heartbeat_every_s`:

1. POST a small status to SLIC Core: collector version, uptime, per-PLC connected/last good read time/last error, buffer size, unsent rows, oldest unsent timestamp. SLIC Portal uses this to show "rig online" and "last updated".
2. **Also** write the same payload (no secrets) to `data/status.json` atomically so `SLIC Collector Status.exe` can refresh without talking to the network.

### 5.7 `status_ui/` → `SLIC Collector Status.exe`

On-demand **Windows desktop app** for ECS technicians (RDP / on-site). Not a browser app; not bound to a localhost port.

**Shows (read-only):**

- Service running / stopped (query Windows service state).
- Collector version, uptime, last status write time.
- Per PLC: connected?, last good read, last error text.
- Buffer: file size, unsent row count, oldest unsent timestamp.
- Recent `events` from `buffer.sqlite` (connect/disconnect/gap/burst/config_error).
- Tail of the latest log file (redact any line that looks like a secret).
- Config validation summary (reload `rig.yaml` / equipment YAML with the same pydantic checks; report errors without starting the service).

**Actions allowed:**

- Open `logs\` and `config\` folders in Explorer.
- Copy status summary to clipboard (for tickets).
- Refresh now.
- Optional later: “Restart collector service” only if the logged-in Windows user has rights (document; do not require it for v1).

**Actions forbidden:** write PLC tags, edit `secrets.env` in the UI, upload, change Core URL without editing files, open listening ports.

**Packaging:** PyInstaller (or equivalent) → `bin\SLICCollectorStatus.exe`. Installer creates a Start menu + Desktop shortcut. Service keeps running when the Status window is closed.

**UI toolkit:** prefer a small native-feeling stack that packages cleanly on Windows (e.g. customtkinter / PySide6 — pick one in implementation and stick to it). Keep the window simple: one screen with sections, dark-friendly for plant PCs.

---

## 6. SLIC Core ingest API (contract)

SLIC Core is not built yet. Build `tools/mock_core_server.py` (FastAPI) that implements this contract, stores what it receives in a local file, and can simulate outages (returns 503 on demand), so the Collector can be tested end to end.

**Auth:** header `Authorization: Bearer <rig API key>` (one key per rig, from `secrets.env`). HTTPS only (allow `http://localhost` for the mock).

`POST {core.url}/ingest`

```json
{
  "rig_id": "RIG-07",
  "collector_version": "0.1.0",
  "batch_id": "6f1c0a0e-...",
  "samples": [
    {"ts": "2026-12-09T18:05:00.500Z", "equipment_id": "TPC", "tag": "TPC_Data.TP1_Speed_RPM",
     "value": 1446.0, "quality": "good", "kind": "summary", "min": 1440.0, "max": 1450.0}
  ],
  "events": [
    {"ts": "2026-12-09T18:04:10Z", "equipment_id": "TPC", "type": "plc_connect", "detail": ""}
  ]
}
```

Responses: `200 {"accepted": n, "duplicate": false}`, `200 {"duplicate": true}` for a repeated `batch_id`, `401` bad key (stop and log, do not retry fast), `413` batch too big (halve and retry), `5xx` retry with backoff.

`POST {core.url}/health` with the health payload from 5.6.

---

## 7. Testing

- **Unit tests** (`pytest`): every rule in `rules.py`, burst triggers, buffer purge, uploader retry/idempotency, config validation errors, and the **read-only check** (no asyncua write calls anywhere in `slic_collector/`).
- **Status UI tests:** `status_read` parses a fixture `status.json` and a small buffer DB; asserts secrets never appear in the rendered summary.
- **Simulated PLC:** `tools/sim_plc_server.py` using `asyncua`'s server, publishing the TPC tags with the same names as the bench (`SLIC_` I/O aliases, `"TPC_Data"."..."`). It should ramp `TP1_Speed_RPM`, toggle `TP1_VFD_Running`, and drop the connection on demand.
- **End-to-end test:** sim PLC → Collector → mock Core. Kill the mock Core for 10 minutes, restart it, and check that every row arrives exactly once and in order.
- **Bench test:** run against the real S7-1200 (192.168.0.2, SLICBOT server interface) with forced inputs, and compare stored changes with the TIA watch table.

---

## 8. Build order

1. `config.py` + example `rig.yaml` / `equipment/TPC.yaml` + validation tests.
2. `opcua_reader.py` against `sim_plc_server.py`, then against the bench PLC.
3. `rules.py` with full unit tests.
4. `buffer.py`, wired to reader + rules (runs fully offline).
5. `mock_core_server.py` + `uploader.py` + `health.py` (including `data/status.json`); outage test.
6. `burst.py` and events.
7. `status_ui/` + `build_status_exe.ps1` → `SLICCollectorStatus.exe`; manual check on a Windows PC.
8. Service scripts (`install_service.ps1`, `update.ps1` that installs a new version folder and can roll back) + Start menu shortcut for Status.exe.
9. README: install steps for a site IPC, config reference, troubleshooting with Status.exe.

Also keep [`docs/PROGRESS.md`](PROGRESS.md) updated whenever collector (or Portal) work lands.

---

## 9. Acceptance checklist

- [ ] Runs as a Windows service under its own account; restarts after reboot and crash.
- [ ] Reads all configured TPC tags from the bench PLC; no write calls exist in the code (test passes).
- [ ] Logging rules behave per section 5.2 (unit tests pass).
- [ ] With internet unplugged for 1 hour, logging continues; after reconnect all data uploads once, in order.
- [ ] PLC unplugged: `plc_disconnect` event, `quality=bad`, automatic reconnect, `plc_connect` event, full value write after reconnect.
- [ ] CPU under 5 % and RAM under 300 MB on the site IPC during normal running (service).
- [ ] No secrets in logs, uploads, Status.exe UI, or the repository.
- [ ] Health heartbeat shows last good read time and backlog; `data/status.json` updates.
- [ ] `SLIC Collector Status.exe` opens without a browser, shows PLC/upload health and backlog, and does not listen on a port.

---

## 10. Out of scope (do not build)

AI calls, answer rules or filters, a **networked / localhost web UI** for the collector, user accounts, TIA Portal / Openness integration, writing to the PLC, remote control of the IPC from the Status app (beyond optional local service restart later), packaging a full OPC UA *server* into the collector by default.
