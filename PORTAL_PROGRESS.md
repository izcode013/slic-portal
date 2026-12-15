# SLIC Portal — Progress Summary

_Last updated: December 10, 2026_

The SLIC Portal started as a Streamlit app (`app.py`). It has been rebuilt as a
Laravel + React + shadcn web app with live updates over websockets, while the
existing Python code (PLC reads, SlicBot AI, knowledge base) keeps running as a
small API service behind it.

---

## 1. Architecture

| Part | Technology | Where | Port |
| --- | --- | --- | --- |
| Web app (UI, login, users) | Laravel 13, Inertia 3, React 19, shadcn/ui, Tailwind | `portal_web/` | 8000 via launcher (8001 while testing) |
| Live updates | Laravel Reverb (websockets) + Laravel Echo | `portal_web/` | 8080 |
| PLC / AI service | Python FastAPI (`slicbot_api.py`) | `slicbot_app/` | 8510 (local only) |

- **Laravel owns user accounts.** Username login, Technician and Admin roles,
  an access code for registering, and an import of the old Streamlit accounts
  (old password hashes upgrade on first login).
- **Python owns the plant side.** Fleet and PLC data, live tag reads, SlicBot
  chat answers, the knowledge base, API keys and AI usage logs. Laravel talks to
  it with a shared token (`app/Services/SlicApi.php`).
- **Websockets carry three things:**
  - `FleetUpdated`: rig and PLC online status, from the `WatchFleet` poller.
  - `PlcLiveUpdated`: live tag values while a PLC is being watched.
  - `ChatMessageUpdated`: SlicBot answers, produced by the `AskSlicbot` queue job.
- **Starting it:** `run_portal_web.bat` starts the web server, Reverb, the
  queue worker, the fleet poller, the frontend build and the Python API
  together. Stop the old Streamlit or `web/` server first, because it uses the
  same ports.

---

## 2. Pages and features

### Sidebar

- The SLIC Portal logo goes to the Rigs page. The collapse button appears when
  you hover over the logo.
- Search box at the top filters rigs as you type.
- Each rig has a status dot, an online/total PLC count, and a **PLC
  dropdown**:
  - Clicking a **rig name** opens that rig's **Overview**.
  - Clicking a **PLC** in the dropdown opens the PLCs tab with that PLC
    highlighted and its live tag values showing.
  - The rig you're on opens its dropdown automatically.
- Your user menu sits at the bottom, with Settings and Admin tools (Admin only).

### Rigs page (home)

- Fleet data bar: rigs online, PLCs online, questions today.
- Search box for rigs, sites or PLCs, plus status filters.
- Rig cards with green or red borders for online or offline. The whole card is
  clickable.

### Rig page

- Header with the rig name, an Online/Offline badge and the site. The empty top
  bar is hidden on desktop so the content starts at the top.
- Full-width tabs (**Overview · PLCs · SlicBot**). The selected tab is
  highlighted.
- **Overview:** status cards (status, PLCs online, site, documents) and a PLC
  table with **bold equipment**. Clicking a row opens that PLC's live values.
- **PLCs:** one card per PLC.
  - Each card shows the name, **large bold equipment**, IP, uptime, ping and a
    labeled hardware grid (manufacturer, model/CPU, part number, serial number,
    firmware, location).
  - Clicking a card header opens its **Live tag values**. These refresh over
    websockets while open.
  - An opened or selected PLC widens to the full row and gets a highlight ring.
- **SlicBot:** the AI chat.
  - SlicBot reads every PLC on the rig and picks the ones relevant to the
    question.
  - Dropdowns for response speed, text size and answer type (Tech or Driller).
    They open upwards.
  - The input grows as you type. A stop button cancels an answer in progress.
- **Knowledge base:** a side panel listing the rig's PDFs, manuals and
  drawings.
  - Each file can be downloaded, opened in a new browser tab, or opened in a
    split screen next to the chat.

### Settings

Profile, Security (password, two-factor) and Appearance (light or dark mode
using shadcn themes, saved per user). Settings has a side nav.

### Admin tools (`/admin`, Admin only)

Admin tools has its own page, with a side nav like Settings.

- **AI settings**
  - API keys for Grok (xAI), Claude (Anthropic) and the xAI management key.
  - Each key can be saved, tested and removed. Keys are always shown masked.
  - **Token usage bar under Grok:** today, this week and 30 days, a daily
    chart, and the split between input and output tokens.
    - With the xAI management key, the figures come from xAI billing for the
      portal's own key.
    - Without it, they are the portal's own estimate.
- **Rig Management**
  - Add, edit and remove rigs and PLCs.
  - PLC fields: equipment, manufacturer, model, part number, serial number,
    firmware, location, notes, and the host and OPC URL used to connect.
  - **Screenshot prefill:** upload a PLC screenshot (up to 3 MB) and Grok fills
    in the fields.
    - The image goes straight to the AI and is never saved to disk.
  - Rig icons: upload a photo or choose one of 10 default icons.

---

## 3. UI polish (Streamlit era, carried over)

- Cleaner, techy look with green and red status everywhere, tighter spacing,
  centered icons and a thin scrollbar.
- Oil-derrick rig icon. The search icon in the collapsed sidebar expands the
  sidebar and focuses the search box.
- The sidebar header (logo, search, collapse) stays fixed while the rig list
  scrolls.
- Claude-style chat width that leaves room for a document opened beside it.
- Smooth page transitions and sidebar animation, with button jitter and layout
  shifts during loading removed.
- The hard-reset button and the separate data bars were replaced by the cleaner
  layout above.

---

## 4. Fixes along the way

- **xAI key rejected:** the key started with `Xai-` instead of `xai-`. It was
  corrected in `.env`.
- **"SLICBOT API is not reachable":** shown when the Python service is down or
  restarting. Saving no longer crashes; it shows this message instead.
- **Image uploads over 2 MB failing:** PHP's upload limit was the cause. Images
  are now sent as base64 JSON, up to 3 MB.
- **Different colors in Firefox and Edge:** fixed by moving to the shadcn
  light and dark themes.

---

## 5. Checks

- `npx vp check --fix <files>`: formatting and lint (keeps the project's
  single-quote style).
- `npm run types:check` and `npm run build`.
- `vendor\bin\pint <files>` and `php artisan test`: 68 tests, 59 passing and 9
  skipped. The 13 Admin tools tests all pass.
- UI changes were checked in the browser on the **ECS LAB** rig (S7-1200 at
  192.168.0.2, Transfer Pump).

---

## 6. Open items

- Add an xAI management key to see real billing numbers, and confirm the xAI
  usage parsing against it.
- Add a price for the Claude model so its cost isn't shown as $0.
- Optional: capitalize "AI Settings" to match "Rig Management".
