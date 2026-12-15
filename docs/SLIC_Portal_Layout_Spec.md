# SLIC Portal — Multi-Rig Layout Spec (for Cursor)

Build the SLIC Portal UI to this layout. Reference mockups are in `portal_layout_ref/` (`Main.dc.html`, `Rig.dc.html`, `Equipment.dc.html`). Those files are design mockups. Read their markup and inline styles for layout, spacing and colours, but do not copy their template syntax (`{{ }}`, `<sc-for>`, `<sc-if>`, `<x-dc>`). Rebuild them in the app's own stack.

All names, IPs and values in the mockups are sample data. `[##]` marks a value that must come from live data.

---

## 1. Hard rules (do not break)

1. **Read-only.** The portal never writes to a PLC or any device. No buttons, endpoints or code paths that write tags, force values, start or stop anything. Live values come only from SLICDB (written by the SLIC Collector), never from a direct PLC connection from the portal.
2. **Role filter.** Drillers never see PLC tag names or addresses (`TP1_Speed_Ref`, `%IW64`). They see panel labels in caps (TANK LEVEL, PUMP 1 SPEED REF). Electrician and engineer roles see both.
3. **The chat explains, it does not instruct.** Use the existing SLIC Core answer rules (prompt v6). The UI must not add "do this" buttons to answers.
4. Every question and answer goes to the question log, with rig, PLC scope, role, model, prompt version, values used and response time.
5. Uploading a knowledgebase document never touches a PLC. It only changes what SLIC Core can read.

---

## 2. Routes / screens

| Route | Screen | Purpose |
|---|---|---|
| `/` | Fleet overview | All rigs at a glance |
| `/rigs/{rig_id}` | Rig page, tab **PLC overview** (default) | Collector status and all PLCs on the rig |
| `/rigs/{rig_id}?tab=chat&scope={plc_id\|rig}` | Rig page, tab **Chat Bot** | Ask SLICBOT about this rig or one PLC |
| `/rigs/{rig_id}?tab=kb` | Rig page, tab **Knowledgebase** | Documents SLICBOT uses for this rig |
| `/rigs/{rig_id}/plcs/{plc_id}` | PLC detail | Live values, trend, program, alarms, connection |
| `/log` | Question log | Admin and engineer only (not mocked yet) |

There is **no separate chat page**. The chat lives inside each rig page.

---

## 3. Shared shell

- **Left sidebar** (220 px, navy `#14213D`):
  - "SLIC**Portal**" logo, with "Portal" in orange `#F28C3A`.
  - Links: Fleet overview, Rigs, Question log. Admin-only links: Packs & programs, Users & roles.
  - On rig and PLC pages, the rig list nests under Rigs with the current rig highlighted (orange left border). On the PLC page, that rig's PLCs nest under it.
  - Pinned to the bottom: "Read-only. SLICBOT never writes to a PLC or device."
- **Main area**: background `#EEF1F5`, padding 24 px 32 px, content in white cards (border `#DCE1EA`, radius 12 px).
- **Breadcrumb** above each H1: `Fleet / Rig 22 / TPC`.
- **Responsive**: on a phone the sidebar stacks above the content, tables scroll sideways inside their card, and buttons wrap.

### Design tokens

| Token | Value | Use |
|---|---|---|
| navy | `#14213D` | Sidebar, primary text, primary buttons, selected chips |
| navy-2 | `#22325A` | Active sidebar item |
| orange | `#E0701F` | Main action ("Ask"), active tab underline, alarm card border |
| orange-light | `#F28C3A` | Logo accent on navy |
| bg | `#EEF1F5` | Page background |
| card border | `#DCE1EA` | Cards |
| input border | `#CDD4E0` | Inputs, secondary buttons |
| muted text | `#4A5672` | Labels, captions |
| ok | bg `#E3F1E8`, text `#1D5A35` | OK / Online / Running |
| alarm | bg `#FFE7D3` / `#FFF1E6`, text `#8A3D06` | Alarm |
| offline | bg `#E6E9EF`, text `#3D475C` | Offline / no link |

- Fonts: Inter for body text, Space Grotesk for headings and big numbers, JetBrains Mono for tag names.
- Touch targets are at least 44 px (field users may be wearing gloves).
- Status is always shown as **text plus colour** ("Alarm", "OK"), never colour alone.

---

## 4. Fleet overview (`/`)

- **Header**: "Fleet overview", a search box (searches rigs, PLCs and tags; the role filter applies), a role pill, and a green "Read-only" pill.
- **Summary tiles** (4 across, wrapping):
  - Rigs online (`5 / 6`)
  - PLCs reporting (`18 / 20`)
  - Active alarms (with the top one named)
  - Questions today
- **Filter buttons**: All / Online / Alarm / Offline.
- **Rig cards grid** (`auto-fill, minmax(320px, 1fr)`). Each card links to `/rigs/{id}` and shows:
  - rig name and site;
  - a status badge (Online / Alarm / Offline);
  - Collector state (Running / Buffering / No link) and last upload age;
  - one chip per PLC with its own status colour.
- **Rig status rule**:
  - Offline if the Collector's last upload is older than N minutes (config, default 5).
  - Otherwise Alarm if any PLC on the rig has an active alarm.
  - Otherwise Online.

---

## 5. Rig page (`/rigs/{rig_id}`)

**Header**: rig name and site, plus a compact "Collector: Running · Last upload: 8 s ago" shown on every tab.

**Tabs**: `PLC overview` | `Chat Bot` | `Knowledgebase`. The active tab has a 3 px orange underline. Keep the tab in the URL so links and the browser Back button work.

### 5.1 PLC overview tab
- **Site tiles**:
  - SLIC Collector (state and host)
  - Last upload to SLICDB
  - Local buffer (rows waiting)
  - Tags read (count across N PLCs)
- **PLC cards grid** (`minmax(320px, 1fr)`), one card per PLC in `rig.yaml`. Each card has:
  - name, CPU model and IP;
  - a status badge;
  - if the PLC has an active alarm, an orange banner with the alarm text and an orange card border;
  - 4 key values (configured per equipment YAML, shown with panel labels);
  - the value age;
  - an **Ask** button, which switches to the Chat Bot tab with `scope = this PLC`;
  - an **Open** button, which goes to the PLC detail page.
- An admin-only "+ Add PLC to this rig" link. It edits the rig config only, never the PLC.

### 5.2 Chat Bot tab
- **Left, chat panel**:
  - **Scope chips**: `Whole rig` plus one chip per PLC. The selected chip is navy. The scope limits which live values and knowledge documents SLIC Core gets.
  - **Answer style** select: Driller / Electrician / Engineer. It defaults to the user's role, and users can only pick roles they are allowed.
  - **Messages**:
    - user messages are navy bubbles on the right;
    - bot answers are light grey `#F4F6FA` bubbles on the left;
    - above each answer, a caption: `SLICBOT · {scope} · {style}`;
    - below each answer: response time and a **Flag this answer** link, which writes a flag to the question log.
  - **Input**:
    - the placeholder reads `Ask about {Rig} · {scope}…`;
    - the orange **Ask** button sends the question;
    - Enter also sends;
    - show a loading state while waiting (driller model is about 2–4 s).
- **Right, side panel**:
  - "Live values used": label and value pairs SLIC Core actually used for the last answer (returned by the API).
  - "Knowledge used": the documents it used.
  - The green read-only note.
- History: keep the last `HISTORY_TURNS` (4) turns per rig and scope in the session.

### 5.3 Knowledgebase tab
- Intro line: "What SLICBOT knows about Rig 22. Answers can only use what is listed here plus live values."
- A search box and a **+ Add document** button (admin and engineer only).
- **Filter chips**: All / Program pack / Panel labels / Manual / Rig notes.
- **Table** (scrolls sideways on narrow screens). Columns:
  - Document
  - Type (coloured pill)
  - PLC (or All)
  - Version
  - Updated
  - Used by bot (Yes/No)
- Footer note: "Program packs come from the TIA export. Uploading a document never changes anything in a PLC."
- Clicking a row opens the document (read view). Admins can also turn "Used by bot" on or off and replace the file with a new version. Keep the old versions.

---

## 6. PLC detail (`/rigs/{rig_id}/plcs/{plc_id}`)

- **Header**: PLC name, `CPU · OPC UA read-only · program pack {name} {version}`. The orange button **Ask about this PLC** opens the rig page with `?tab=chat&scope={plc_id}`.
- **Active alarm banner** (orange), when there is one, with the start time.
- **Tabs**:
  - **Live**:
    - Values table: Panel label | Value | PLC tag (hidden for driller) | Age.
    - Next to it, a trend card for the main process value over the last 60 min from SLICDB. It draws the setpoint as a dashed line and any start/stop thresholds as dotted orange lines.
  - **Program**: the program pack's network list (`Block · Net N` and a one-line description). Read from the export, never from the live PLC.
  - **Alarms**: alarm history (time, text, active or cleared).
  - **Connection**:
    - OPC UA endpoint
    - access ("Read-only user, no write rights")
    - tags subscribed
    - equipment file (`equipment/tpc.yaml`)

---

## 7. Data the UI needs (API sketch)

All endpoints are **GET** except chat and knowledgebase changes. None of them reach a PLC.

| Endpoint | Returns |
|---|---|
| `GET /api/fleet` | Rigs, each with status, collector state, last upload, and PLCs with status |
| `GET /api/rigs/{rig}` | Rig info, collector/buffer/tag counts, PLC list with key values, alarms and value age |
| `GET /api/rigs/{rig}/plcs/{plc}/values` | Current values (label, value, tag, age). The tag is removed server-side for the driller role |
| `GET /api/rigs/{rig}/plcs/{plc}/trend?tag=&minutes=60` | Time series from SLICDB |
| `GET /api/rigs/{rig}/plcs/{plc}/program` | Program pack network list |
| `GET /api/rigs/{rig}/plcs/{plc}/alarms` | Alarm history |
| `POST /api/rigs/{rig}/ask` | In: `{question, scope, style}`. Out: `{answer, values_used[], docs_used[], model, prompt_version, ms, log_id}` |
| `POST /api/log/{log_id}/flag` | Flags an answer |
| `GET /api/rigs/{rig}/kb` | Document list |
| `POST /api/rigs/{rig}/kb` | Uploads a document (admin/engineer) |
| `PATCH /api/rigs/{rig}/kb/{doc}` | Turns "used by bot" on or off, or uploads a new version |

Do the role filtering **on the server**, not just by hiding columns in the UI.

---

## 8. If staying on Streamlit for now (bench app)

- Sidebar: `st.sidebar` (rig picker, then a PLC list under it).
- Rig page tabs: `st.tabs(["PLC overview", "Chat Bot", "Knowledgebase"])`.
- PLC cards: `st.columns` plus bordered `st.container(border=True)`.
- Chat: `st.chat_message` / `st.chat_input` with a scope `st.segmented_control` (or `st.radio(horizontal=True)`).
- Keep the existing dark-alert CSS fix from `app.py`.
- Moving to a proper web front end later means the same screens can reuse the same API.

---

## 9. Acceptance checks

- [ ] No code path in the portal can write to a PLC or device. Search the code for OPC UA write calls; there must be none in the portal.
- [ ] Driller role: no tag names or addresses in any API response or screen.
- [ ] Ask on a PLC card opens Chat Bot with that PLC selected.
- [ ] Tab state is kept in the URL, and Back works.
- [ ] A rig with no upload for over 5 min shows Offline on the fleet page.
- [ ] Every chat answer appears in the question log, including its scope and the values used.
- [ ] The layout works at 390 px wide (phone) with no sideways page scroll.
