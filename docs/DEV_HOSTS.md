# Dev hosts — office PC vs site IPC

## Now (development)

- **Machine:** office PC (where this repo runs).
- **PLC:** `opc.tcp://192.168.0.2:4840` (SLICBOT server interface).
- **Identity:** `RIG_ID=OFFICE` in `.env` and Portal fleet.
- **Status UI preview:** http://127.0.0.1:8766/
- **Portal / Streamlit:** run locally on the office PC; they read the PLC over the office network link.

## Later (final test)

- **Machine:** site / bench IPC.
- **Install:** collector Windows service + `SLIC Collector Status.exe`.
- **Identity:** use the real site `rig_id` in collector `config/rig.yaml` (not `OFFICE`).
- Do not rely on the localhost Status preview on the IPC — use the `.exe`.

## Switching back

To point this checkout at another PLC, change only:

```env
PLC_URL=opc.tcp://<host>:4840
RIG_ID=<label>
```

and update the matching row in `slic_portal_fleet.json` if you use Portal.
