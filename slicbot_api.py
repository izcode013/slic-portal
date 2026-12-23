"""Internal HTTP service so the Laravel portal can use the existing Python PLC + AI stack.

Laravel owns users, sessions and websockets; this service only answers Laravel. Every route
except /health needs the shared X-Slic-Token header (SLIC_API_TOKEN in .env).

Run:  python -m uvicorn slicbot_api:app --host 127.0.0.1 --port 8510
"""
from __future__ import annotations

import hmac
import importlib
import os
import re
import sys
import threading
import time
import uuid
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field, field_validator

from slicbot import ai, config, envfile, explain, ladder, logdb, plc, prefs, programs, progress, slic_cloud, xai_usage
from slicportal import fleet, fleetdb, identify, knowledge

PACK = "TPC"
API_TOKEN = os.getenv("SLIC_API_TOKEN", "").strip()
RIGS_TTL_S = 8.0

app = FastAPI(title="SLICBOT API", version="0.2.0")

# plc.* keeps one active OPC UA URL for the whole process; reads for different PLCs must not interleave.
_plc_lock = threading.Lock()
_rigs_lock = threading.Lock()
_rigs_cache: dict = {"rows": None, "at": 0.0}


def require_token(x_slic_token: str = Header(default="")) -> None:
    if not API_TOKEN:
        raise HTTPException(status_code=503, detail="SLIC_API_TOKEN is not set on the SLICBOT API.")
    if not hmac.compare_digest(x_slic_token.encode(), API_TOKEN.encode()):
        raise HTTPException(status_code=401, detail="Bad token.")


def _pack_name(row: dict | None, file_name: str = "") -> str:
    return programs.pack_for_plc(row, file_name)


def _pack_text(pack: str = PACK) -> tuple[str, str]:
    pack_path = config.PACKS_DIR / f"{pack}.md"
    text = pack_path.read_text(encoding="utf-8") if pack_path.exists() else ""
    operator = config.PACKS_DIR / f"{pack}_operator.md"
    if operator.exists():
        text += "\n\n" + operator.read_text(encoding="utf-8")
    version = (
        datetime.fromtimestamp(pack_path.stat().st_mtime).strftime("%Y-%m-%d")
        if pack_path.exists()
        else "none"
    )
    return text, version


def _invalidate_rigs() -> None:
    with _rigs_lock:
        _rigs_cache["rows"] = None
        _rigs_cache["at"] = 0.0


def _rigs_rows(force: bool = False) -> list[dict]:
    """Ping results for every PLC, cached briefly so several viewers share one sweep."""
    with _rigs_lock:
        fresh = time.monotonic() - _rigs_cache["at"] < RIGS_TTL_S
        if _rigs_cache["rows"] is not None and fresh and not force:
            return _rigs_cache["rows"]
        rows = fleetdb.record_checks(_apply_battleship(fleet.check_all()))  # battleship state first, so uptime follows it
        _rigs_cache.update(rows=rows, at=time.monotonic())
        return rows


def _apply_battleship(rows: list[dict]) -> list[dict]:
    from slicbot import live_values
    return live_values.apply_battleship(rows)


def _uptime_wording(p: dict) -> str:
    """Uptime text. For battleship-linked PLCs 'Live for 2 hours' becomes 'Receiving data for 2 hours'."""
    label = p.get("uptime_label") or ""
    if p.get("source") == "battleship":
        if label.startswith("Live for "):
            return "Receiving data for " + label[len("Live for "):]
        if label.startswith("Offline for "):
            return "No data for " + label[len("Offline for "):]
    return label


def _public_plc(p: dict) -> dict:
    plc_id = p.get("id") or ""
    pack = _pack_name(p)
    return {
        "id": plc_id,
        "rig_id": p.get("rig_id"),
        "name": p.get("name"),
        "host": p.get("host"),
        "opc_url": p.get("opc_url"),
        "notes": p.get("notes") or "",
        **{k: p.get(k) or "" for k in fleet.DETAIL_FIELDS},
        "online": bool(p.get("online")),
        "source": p.get("source") or "ping",
        "data_age_s": p.get("data_age_s"),
        "latency_ms": p.get("latency_ms"),
        "checked_at": p.get("checked_at"),
        "uptime_label": _uptime_wording(p),
        "uptime_seconds": p.get("uptime_seconds"),
        "program": programs.summary(plc_id, pack),
    }


def _group_rigs(rows: list[dict]) -> list[dict]:
    by_rig: dict[str, list[dict]] = {}
    for r in rows:
        rid = (r.get("rig_id") or "UNKNOWN").strip() or "UNKNOWN"
        by_rig.setdefault(rid, []).append(r)
    for rid in fleet.load_empty_rigs():
        by_rig.setdefault(rid, [])
    rigs = []
    for rid, plcs in sorted(by_rig.items(), key=lambda x: x[0].lower()):
        online_n = sum(1 for p in plcs if p.get("online"))
        rigs.append({
            "id": rid,
            "name": rid,
            "site": (plcs[0].get("notes") or "").split(".")[0] if plcs else "",
            "status": "Online" if online_n else "Offline",
            "plc_online": online_n,
            "plc_total": len(plcs),
            "plcs": [_public_plc(p) for p in plcs],
        })
    return rigs


def _summary(rigs: list[dict], rows: list[dict]) -> dict:
    try:
        q_today = logdb.count_questions_today()
    except Exception:
        q_today = 0
    return {
        "rigs_online": sum(1 for r in rigs if r["status"] == "Online"),
        "rigs_total": len(rigs),
        "plcs_online": sum(1 for p in rows if p.get("online")),
        "plcs_total": len(rows),
        "questions_today": q_today,
    }


# Words that show up in almost every question and never name a PLC.
_CHOICE_STOP = frozenset(
    "the and for why what how are was not you your this that with from about when does did "
    "can plc rig all any which where who its please show tell give short answer values live".split()
)


def _choice_words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) >= 3 and w not in _CHOICE_STOP}


def choose_plcs(question: str, rows: list[dict]) -> list[dict]:
    """Which PLCs to read for a question.

    A PLC whose name or notes appear in the question wins (so "top drive" does not also
    read the mud pumps). When the question names none of them, every online PLC is read
    and the answer uses the relevant one.
    """
    if not rows:
        return []
    question_l = question.lower()
    question_words = _choice_words(question)
    scored: list[tuple[int, dict]] = []
    for row in rows:
        name = row.get("name") or ""
        haystack = _choice_words(f"{name} {row.get('notes') or ''}")
        score = len(question_words & haystack)
        phrase = " ".join(w for w in re.findall(r"[a-z0-9]+", name.lower()) if len(w) >= 3)
        if phrase and phrase in question_l:
            score += 5
        scored.append((score, row))
    best = max(score for score, _ in scored)
    if best > 0:
        return [row for score, row in scored if score == best]
    online = [row for row in rows if row.get("online")]
    # Nothing in the question named a PLC, so read every one that answered the last ping.
    # If the whole rig is offline, still cover every PLC (no OPC read; each reports the miss).
    return online or rows


def _find_plc(plc_id: str) -> dict | None:
    for p in _rigs_rows():
        if p.get("id") == plc_id:
            return p
    return None


LADDER_BLOCKS = ("OB1", "AI", "TANK", "TP1", "TP2")
# The rigs poller refreshes watched PLCs every few seconds; older readings are re-read.
LADDER_MAX_AGE_S = 20.0
_last_snap: dict[str, tuple[float, dict]] = {}


def _read_snapshot(row: dict | None) -> dict:
    with _plc_lock:
        if row:
            plc.set_url(row.get("opc_url") or "")
        return plc.read_snapshot(_pack_name(row), log=False)


STARTED_AT = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")


@app.get("/health")
def health():
    return {
        "ok": True,
        "started": STARTED_AT,          # when this API process started: proves a restart took effect
        "chat_live_source": "battleship",  # linked PLCs are not read directly any more
        "slic_cloud_configured": slic_cloud.configured(),
        "plc_url": plc.active_url(),
        "ai": prefs.active_ai(),
        "slic_cloud": slic_cloud.status(),
    }


@app.get("/cloud/influx/status", dependencies=[Depends(require_token)])
def cloud_influx_status():
    """Ping SLIC cloud InfluxDB 1.x with the read-only Access Key."""
    return slic_cloud.ping()


class BattleshipSwitchBody(BaseModel):
    connected: bool
    user: str = Field(default="", max_length=80)
    minutes: int = Field(default=slic_cloud.DEFAULT_DISCONNECT_MIN, ge=1, le=slic_cloud.MAX_DISCONNECT_MIN)


@app.get("/cloud/battleship", dependencies=[Depends(require_token)])
def battleship_state():
    """Whether SLICBOT is reading battleship, or is paused for troubleshooting."""
    d = slic_cloud.disconnected_state()
    return {"keys": slic_cloud.has_keys(), "connected": slic_cloud.configured(), "disconnected": d}


@app.post("/cloud/battleship", dependencies=[Depends(require_token)])
def battleship_switch(body: BattleshipSwitchBody):
    """Troubleshooting switch: stop (or resume) every battleship read.  Read-only either way; a pause ends by itself."""
    if not slic_cloud.has_keys():
        raise HTTPException(status_code=400, detail="Battleship is not configured in .env.")
    d = slic_cloud.set_connected(body.connected, body.user, body.minutes)
    _invalidate_rigs()
    return {"keys": True, "connected": slic_cloud.configured(), "disconnected": d}


@app.get("/cloud/influx/measurements", dependencies=[Depends(require_token)])
def cloud_influx_measurements():
    """Every battleship measurement (one per controller) with its last-data age and field count for the linked rig(s)."""
    from slicbot import live_values
    return live_values.discover()


@app.get("/cloud/influx/query", dependencies=[Depends(require_token)])
def cloud_influx_query(q: str, db: str | None = None):
    """Run a read-only InfluxQL statement against SLIC cloud (SELECT/SHOW/EXPLAIN). db = a rig database."""
    try:
        return slic_cloud.query(q, db=db)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/rigs", dependencies=[Depends(require_token)])
def rigs_status(force: bool = False):
    rows = _rigs_rows(force=force)
    rigs = _group_rigs(rows)
    return {"rigs": rigs, "summary": _summary(rigs, rows), "checked_at": datetime.now().isoformat()}


@app.get("/rigs/{rig_id}", dependencies=[Depends(require_token)])
def rig_detail(rig_id: str):
    rigs = _group_rigs(_rigs_rows())
    rig = next((r for r in rigs if r["id"] == rig_id), None)
    if rig is None:
        raise HTTPException(status_code=404, detail="Rig not found.")
    return rig


def _blank(value: object) -> object:
    """Laravel turns an empty form field into null. These fields are optional text."""
    return "" if value is None else value


class PlcDetails(BaseModel):
    equipment: str = Field(default="", max_length=fleet.DETAIL_MAX)
    manufacturer: str = Field(default="", max_length=fleet.DETAIL_MAX)
    model: str = Field(default="", max_length=fleet.DETAIL_MAX)
    part_number: str = Field(default="", max_length=fleet.DETAIL_MAX)
    serial_number: str = Field(default="", max_length=fleet.DETAIL_MAX)
    firmware: str = Field(default="", max_length=fleet.DETAIL_MAX)
    location: str = Field(default="", max_length=fleet.DETAIL_MAX)

    @field_validator(*fleet.DETAIL_FIELDS, mode="before")
    @classmethod
    def blank_detail(cls, value: object) -> object:
        return _blank(value)

    def details(self) -> dict:
        return {k: getattr(self, k) for k in fleet.DETAIL_FIELDS}


class PlcBody(PlcDetails):
    rig_id: str = Field(min_length=1, max_length=64)
    name: str = Field(default="", max_length=120)
    host: str = Field(default="", max_length=255)
    opc_url: str = Field(default="", max_length=300)
    notes: str = Field(default="", max_length=500)

    @field_validator("name", "host", "opc_url", "notes", mode="before")
    @classmethod
    def blank_text(cls, value: object) -> object:
        return _blank(value)


class RigCreate(BaseModel):
    """Create a rig shell; PLCs are added separately via POST /plcs."""
    rig_id: str = Field(min_length=1, max_length=64)


class RigRename(BaseModel):
    rig_id: str = Field(min_length=1, max_length=64)


def _rigs_error(err: str | None) -> None:
    if err:
        raise HTTPException(status_code=400, detail=err)


@app.post("/rigs", dependencies=[Depends(require_token)])
def rigs_add_rig(body: RigCreate):
    _rows, err = fleet.add_rig(body.rig_id)
    _rigs_error(err)
    _invalidate_rigs()
    return {"ok": True}


@app.patch("/rigs/{rig_id}", dependencies=[Depends(require_token)])
def rigs_rename_rig(rig_id: str, body: RigRename):
    _rows, err = fleet.rename_rig(rig_id, body.rig_id)
    _rigs_error(err)
    _invalidate_rigs()
    return {"ok": True}


@app.delete("/rigs/{rig_id}", dependencies=[Depends(require_token)])
def rigs_remove_rig(rig_id: str):
    _rows, err = fleet.remove_rig(rig_id)
    _rigs_error(err)
    _invalidate_rigs()
    return {"ok": True}


@app.post("/plcs", dependencies=[Depends(require_token)])
def rigs_add_plc(body: PlcBody):
    _rows, err, _created = fleet.add_plc(
        rig_id=body.rig_id, name=body.name, host=body.host, opc_url=body.opc_url, notes=body.notes,
        **body.details(),
    )
    _rigs_error(err)
    _invalidate_rigs()
    return {"ok": True}


@app.patch("/plcs/{plc_id}", dependencies=[Depends(require_token)])
def rigs_update_plc(plc_id: str, body: PlcBody):
    _rows, err = fleet.update_plc(
        plc_id,
        rig_id=body.rig_id,
        name=body.name,
        host=body.host,
        opc_url=body.opc_url,
        notes=body.notes,
        **body.details(),
    )
    _rigs_error(err)
    _invalidate_rigs()
    return {"ok": True}


class IdentifyBody(BaseModel):
    image_base64: str = Field(min_length=16, max_length=14_000_000)
    mime: str = Field(pattern=r"^image/(png|jpeg|webp)$")


@app.post("/plcs/identify", dependencies=[Depends(require_token)])
def rigs_identify_plc(body: IdentifyBody):
    try:
        return identify.identify(body.image_base64, body.mime)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Grok request failed: {e}") from e


@app.delete("/plcs/{plc_id}", dependencies=[Depends(require_token)])
def rigs_remove_plc(plc_id: str):
    if not any(p.get("id") == plc_id for p in fleet.load()):
        raise HTTPException(status_code=404, detail="That PLC was not found.")
    fleet.remove_plc(plc_id)
    _invalidate_rigs()
    return {"ok": True}


_API_KEYS = {name: (label, help_text) for name, label, help_text in envfile.API_ENV_KEYS}
_KEY_PROVIDER = {"XAI_API_KEY": "grok", "ANTHROPIC_API_KEY": "claude"}


def _api_key_name(name: str) -> str:
    if name not in _API_KEYS:
        raise HTTPException(status_code=404, detail="Unknown API key.")
    return name


class ApiKeyBody(BaseModel):
    value: str = Field(min_length=8, max_length=300, pattern=r"^[A-Za-z0-9._:\-]+$")


@app.get("/settings/api-keys", dependencies=[Depends(require_token)])
def api_keys():
    keys = []
    for name, (label, help_text) in _API_KEYS.items():
        value = envfile.current_api_value(name)
        keys.append({
            "name": name,
            "label": label,
            "help": help_text,
            "set": bool(value),
            "masked": envfile.mask_secret(value) if value else "",
            "usage": logdb.usage_summary(_KEY_PROVIDER[name]) if name in _KEY_PROVIDER else None,
        })
    return {"keys": keys}


@app.get("/settings/ai-usage/grok", dependencies=[Depends(require_token)])
def grok_usage(days: int = 30):
    """Grok usage reported by xAI itself. 400 with a readable message when it cannot be read."""
    try:
        return xai_usage.usage(max(1, min(days, 90)))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.put("/settings/api-keys/{name}", dependencies=[Depends(require_token)])
def api_key_save(name: str, body: ApiKeyBody):
    envfile.upsert_env_key(_api_key_name(name), body.value)
    xai_usage.clear_cache()
    return {"ok": True}


@app.delete("/settings/api-keys/{name}", dependencies=[Depends(require_token)])
def api_key_clear(name: str):
    envfile.clear_env_key(_api_key_name(name))
    xai_usage.clear_cache()
    return {"ok": True}


@app.post("/settings/api-keys/{name}/test", dependencies=[Depends(require_token)])
def api_key_test(name: str):
    """Ask the provider to list models with the saved key. Nothing is sent but the key."""
    value = envfile.current_api_value(_api_key_name(name))
    if not value:
        return {"ok": False, "detail": "No key is saved."}
    try:
        if name == "XAI_MANAGEMENT_KEY":
            xai_usage.clear_cache()
            xai_usage.usage(1)
        elif name == "XAI_API_KEY":
            from openai import OpenAI
            OpenAI(api_key=value, base_url="https://api.x.ai/v1", timeout=20).models.list()
        else:
            import anthropic
            anthropic.Anthropic(api_key=value, timeout=20).models.list(limit=1)
    except Exception as e:
        body = getattr(e, "body", None)
        if isinstance(body, dict):
            err = body.get("error")
            detail = err.get("message") if isinstance(err, dict) else err
        else:
            detail = body
        return {"ok": False, "detail": str(detail or e)[:300]}
    return {"ok": True, "detail": "The key works."}


# Same order as ai._PLAIN_PATTERNS.
_FILTER_LABELS = (
    "Tag names (TP1_CNTRL, VFD_Ready)",
    "Addresses (%I0.0, %Q0.2, %IW104)",
    "Data blocks (DB1)",
    "Program blocks (OB1, FB1, FC2)",
    "Pump and lamp codes (TP1, BP2)",
    "Network shorthand (N5)",
    "Network numbers (Network 6)",
    "Modes (mode 0/1/2)",
    "Controls words (VFD, OPC, SP)",
    "PLC (except the LOCAL PLC / DH PLC panel labels)",
    "Set point, tag, latch",
    "Raw values (TRUE, False, NOT FOUND)",
    "A \"For the electrician:\" heading",
)


class FilterTestBody(BaseModel):
    text: str = Field(min_length=1, max_length=8000)


def _sentences(text: str) -> int:
    return len([s for s in re.split(r"(?<=[.!?])\s+|\n+", text or "") if re.search(r"\w", s)])


@app.get("/admin/answer-filter", dependencies=[Depends(require_token)])
def answer_filter():
    """The Driller wording filter, its fallback messages, and how recent plain answers fared."""
    patterns = [p.pattern for p in ai._PLAIN_PATTERNS]
    rules = [
        {"label": _FILTER_LABELS[i] if i < len(_FILTER_LABELS) else "", "pattern": pattern}
        for i, pattern in enumerate(patterns)
    ]
    recent = []
    for q in logdb.recent_questions(300):
        if ai.style_for(q.get("role")) not in ai.PLAIN_STYLES:
            continue
        answer = q.get("answer_text") or ""
        recent.append({
            "id": q.get("question_id"),
            "asked_at": q.get("asked_at"),
            "user": q.get("user_name"),
            "role": q.get("role"),
            "question": q.get("question_text") or "",
            "answer": answer,
            "tech_notes": q.get("tech_notes") or "",
            "model": q.get("model"),
            "status": q.get("status"),
            "sentences": _sentences(answer),
            "leaked": ai.plain_violations(answer),
            "fallback": "empty" if answer == ai.EMPTY_ANSWER else "safe" if answer == ai.SAFE_ANSWER else None,
            "raw_logged": "[SLICBOT]" in (q.get("tech_notes") or ""),
        })
        if len(recent) >= 25:
            break
    return {
        "prompt_version": config.PROMPT_VERSION,
        "technical_roles": sorted(ai.TECHNICAL_ROLES),
        "rules": rules,
        "retry_note": ai.RETRY_NOTE,
        "safe_answer": ai.SAFE_ANSWER,
        "empty_answer": ai.EMPTY_ANSWER,
        "recent": recent,
    }


@app.post("/admin/answer-filter/test", dependencies=[Depends(require_token)])
def answer_filter_test(body: FilterTestBody):
    """Run text through the same split, check and strip steps a Driller answer goes through."""
    answer, notes = ai.split_reply(body.text)
    found = ai.plain_violations(answer)
    stripped = ai.strip_technical(answer) if found else answer
    return {
        "answer": answer,
        "tech_notes": notes,
        "violations": found,
        "result": stripped or ai.SAFE_ANSWER,
        "sentences": _sentences(stripped or ai.SAFE_ANSWER),
    }


# slicbot.plc is left out: its event-loop thread and lock must outlive a reload.
_RELOADABLE = (
    "slicbot.config", "slicbot.prefs", "slicbot.envfile", "slicbot.tia_xml", "slicbot.iodb",
    "slicbot.explain", "slicbot.pin_names", "slicbot.ladder_graph", "slicbot.ladder_readable",
    "slicbot.ladder", "slicbot.logdb", "slicbot.ai", "slicbot.xai_usage", "slicbot.programs",
    "slicbot.logic_ir", "slicbot.import_report", "slicbot.logic_pack", "slicbot.instruction_registry", "slicbot.ladder_gates",
    "slicbot.importers.base", "slicbot.importers.detect", "slicbot.importers.proficy_ld",
    "slicbot.importers.proficy", "slicbot.importers.tia", "slicbot.importers.l5x",
    "slicbot.importers.plcopen", "slicbot.importers",
    "slicportal.fleet", "slicportal.fleetdb", "slicportal.knowledge", "slicportal.identify",
)


@app.post("/admin/hard-reset", dependencies=[Depends(require_token)])
def hard_reset():
    """Drop the PLC session, reload SLICBOT code from disk, clear caches, and re-check the rigs."""
    with _plc_lock:
        try:
            if plc._loop is not None:
                plc._call(plc._drop())
            session = "dropped"
        except Exception as e:
            session = f"could not be closed cleanly ({e})"
    reloaded, failed = [], []
    for name in _RELOADABLE:
        mod = sys.modules.get(name)
        if mod is None:
            continue
        try:
            importlib.reload(mod)
            reloaded.append(name)
        except Exception as e:
            failed.append(f"{name}: {e}")
    _invalidate_rigs()
    _last_snap.clear()
    xai_usage.clear_cache()
    rows = _rigs_rows(force=True)
    return {
        "ok": not failed,
        "plc_session": session,
        "reloaded": reloaded,
        "failed": failed,
        "plcs_total": len(rows),
        "plcs_online": sum(1 for r in rows if r.get("online")),
    }


@app.get("/plcs/{plc_id}/snapshot", dependencies=[Depends(require_token)])
def plc_live(plc_id: str):
    row = _find_plc(plc_id)
    if row is None:
        raise HTTPException(status_code=404, detail="PLC not found.")
    if row.get("battleship"):
        from slicbot import live_values
        d = live_values.fetch(plc_id)
        return {"plc_id": plc_id, "online": bool(row.get("online")), "source": "battleship",
                "time": d.get("time_ms"), "values": d.get("values") or {}, **({"error": d["error"]} if d.get("error") else {})}
    if not row.get("online"):
        # An unreachable PLC holds the OPC read for the full PLC_TIMEOUT; only read ones that answer ping.
        return {"plc_id": plc_id, "online": False, "error": "PLC did not answer the last ping."}
    snap = _read_snapshot(row)
    if not snap.get("error"):
        _last_snap[plc_id] = (time.monotonic(), snap)
    out = {"plc_id": plc_id, "online": True, "time": snap.get("time"), "values": snap.get("values") or {}}
    if snap.get("error"):
        out["error"] = snap["error"]
    else:
        try:
            out["live_text"] = ai.live_text(snap)
        except Exception:
            out["live_text"] = ""
    return out


def _drawable_logic(plc_id: str) -> bool:
    """True when this PLC has IR networks or Openness XML the ladder can draw."""
    from slicbot import logic_ir
    ir = programs.logic_document(plc_id)
    if logic_ir.has_networks(ir):
        return True
    folder = programs.xml_dir(plc_id)
    return bool(folder and any(folder.glob("*.xml")))


def _ladder_blocks(ir: dict | None) -> list[dict]:
    """Block picker entries: Proficy LD names from IR, else the built-in TIA sheets."""
    from slicbot import logic_ir
    if ir and logic_ir.has_networks(ir):
        out = []
        for b in ir.get("blocks") or []:
            if not isinstance(b, dict) or not b.get("key"):
                continue
            out.append({"id": b["key"], "label": b.get("name") or b["key"]})
        if out:
            return out
    return [{"id": b, "label": b} for b in LADDER_BLOCKS]


def _ensure_proficy_ir(plc_id: str, ir: dict | None) -> dict | None:
    """Rebuild Proficy IR from the stored .SwxCF when an older upload has no logic.json."""
    from slicbot import logic_ir
    from slicbot.importers import proficy as proficy_imp

    if logic_ir.has_networks(ir):
        return ir
    try:
        current = programs.active_id(plc_id)
        if not current:
            return ir
        project = programs._plc_dir(plc_id) / current / "project"
        if not project.is_dir():
            return ir
        swx = next((p for p in project.iterdir() if p.suffix.lower() in {".swxcf", ".swx"}), None)
        if swx is None:
            return ir
        built = proficy_imp.ir_from_swxcf(swx.read_bytes(), file_name=swx.name)
        logic_ir.write(programs._plc_dir(plc_id) / current / "logic.json", built)
        meta_path = programs._plc_dir(plc_id) / current / "meta.json"
        meta = programs._read_meta(programs._plc_dir(plc_id) / current)
        meta["has_logic_ir"] = logic_ir.has_networks(built)
        meta["convert_message"] = (
            f"Proficy LD extract: {len(built.get('blocks') or [])} blocks "
            f"(rebuilt from {swx.name})."
        )
        programs._write_json(meta_path, meta)
        return built
    except Exception:
        return ir


@app.get("/plcs/{plc_id}/ladder", dependencies=[Depends(require_token)])
def plc_ladder(plc_id: str, block: str = "", dark: bool = False, crew: bool = False, view: str = "readable"):
    """Ladder for one program block. Proficy uses LD block names from the .SwxCF IR."""
    row = _find_plc(plc_id)
    if row is None:
        raise HTTPException(status_code=404, detail="PLC not found.")
    summary = programs.summary(plc_id, _pack_name(row))
    ir = programs.logic_document(plc_id)
    if summary.get("format") == "proficy_project":
        ir = _ensure_proficy_ir(plc_id, ir)
    blocks = _ladder_blocks(ir)
    block_ids = {b["id"] for b in blocks}
    which = (block or "").strip()
    # Only allow blocks that belong to this PLC's program (never mix TIA sheets into Proficy).
    if which not in block_ids:
        which = blocks[0]["id"] if blocks else "OB1"
    if not summary.get("has_program") and not _drawable_logic(plc_id):
        return {
            "plc_id": plc_id,
            "error": "This PLC has no program yet. Upload one under Admin → Programs.",
            "program": summary,
            "blocks": [],  # never list the built-in sample sheets for a PLC that has no program
        }
    if summary.get("format") == "proficy_project" and not _drawable_logic(plc_id):
        return {
            "plc_id": plc_id,
            "error": (
                "Proficy / Machine Edition project is stored, but no LD rungs were extracted yet. "
                "Re-upload the .SwxCF, or from Machine Edition use "
                "Export All Blocks to Folder and upload that XML zip."
            ),
            "program": summary,
            "blocks": blocks,
        }
    values: dict = {}
    snap_time = None
    matched = 0
    if row.get("online") and not row.get("battleship"):  # battleship PLCs are coloured by the live poll, no direct read
        cached = _last_snap.get(plc_id)
        if cached and time.monotonic() - cached[0] < LADDER_MAX_AGE_S:
            snap = cached[1]
        else:
            snap = _read_snapshot(row)
            if snap.get("error"):
                return {"plc_id": plc_id, "error": snap["error"], "program": summary, "blocks": blocks}
            _last_snap[plc_id] = (time.monotonic(), snap)
        values = snap.get("values") or {}
        snap_time = snap.get("time")
        matched = sum(1 for tag in ladder._ADDR if values.get(tag) not in (None, "NOT FOUND"))
    # Proficy IR only — do not fall back to TIA sample sheets.
    folder = None if summary.get("format") in {"proficy_project", "plcopen_xml", "l5x"} else programs.xml_dir(plc_id)
    view = "grid" if (view or "").strip().lower() == "grid" else "readable"
    page, height = ladder.sheet_html(values, which, crew=crew, dark=dark, folder=folder, ir=ir, view=view)
    drawn = {}
    try:
        from slicbot import logic_ir

        drawn = logic_ir.block_for_sheet(ir, which) or {}
    except Exception:
        drawn = {}
    return {
        "view": view,
        "layout_source": drawn.get("layout_source") or "",
        "warning": drawn.get("warning") or "",
        "plc_id": plc_id,
        "block": which,
        "blocks": blocks,
        "time": snap_time,
        "matched": matched,
        "html": page,
        "height": height,
        "program": summary,
        "offline": not bool(row.get("online")),
    }


@app.get("/plc/snapshot", dependencies=[Depends(require_token)])
def plc_snapshot(opc_url: str | None = None):
    snap = _read_snapshot({"opc_url": opc_url} if opc_url else None)
    if "error" in snap:
        raise HTTPException(status_code=502, detail=snap["error"])
    return snap


def _public_doc(d: dict) -> dict:
    return {
        k: d.get(k) for k in ("id", "title", "file_name", "mime", "size_bytes", "rig_id", "notes", "uploaded_at")
    } | {"size_label": knowledge.format_size(d.get("size_bytes"))}


@app.get("/knowledge", dependencies=[Depends(require_token)])
def knowledge_list(rig_id: str | None = None):
    docs = knowledge.list_docs(rig_id=rig_id, limit=200)
    return {"docs": [_public_doc(d) for d in docs]}


@app.post("/knowledge", dependencies=[Depends(require_token)])
async def knowledge_add(
    request: Request,
    file_name: str,
    title: str = "",
    rig_id: str = "",
    notes: str = "",
    uploaded_by: str = "",
):
    """The request body is the PDF itself."""
    row, err = knowledge.add_pdf(
        data=await request.body(),
        file_name=file_name,
        title=title,
        rig_id=rig_id,
        notes=notes,
        uploaded_by=uploaded_by,
    )
    if err:
        raise HTTPException(status_code=400, detail=err)
    return {"doc": _public_doc(row)}


def _program_plc(plc_id: str) -> dict:
    row = _find_plc(plc_id)
    if row is None:
        raise HTTPException(status_code=404, detail="PLC not found.")
    return row


def _zip_response(name: str, data: bytes) -> Response:
    return Response(content=data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/plcs/{plc_id}/program-tags", dependencies=[Depends(require_token)])
def program_tags(plc_id: str, live: int = 0):
    """Tags from the PLC's active uploaded program.  With live=1 each tag also says whether a live value is coming in."""
    row = _program_plc(plc_id)
    try:
        out = programs.program_tags(plc_id, plc_name=str(row.get("name") or plc_id))
    except programs.ProgramError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if out.get("has_program"):
        from slicbot import tag_notes, xref as _xref
        notes = tag_notes.load(plc_id)
        for t in out["tags"]:
            n = notes.get(_xref.norm_address(t.get("address") or ""))
            t["note"], t["units"] = (n.get("note", ""), n.get("units", "")) if n else ("", "")
    if out.get("has_program"):  # where each tag is used: blocks + network numbers (one pass, ~0.1 s)
        from slicbot import xref
        index = xref.usage_index(programs.logic_document(plc_id))
        for t in out["tags"]:
            t["used_in"] = xref.used_in(index, t.get("address") or "", t.get("name") or "")
    if live and out.get("has_program"):
        from slicbot import live_values
        out["live"] = live_values.merge_tags(out["tags"], live_values.fetch(plc_id), programs.logic_document(plc_id))
        out["count"] = len(out["tags"])
    return out


@app.get("/plcs/{plc_id}/live-values", dependencies=[Depends(require_token)])
def plc_live_values(plc_id: str, items: int = 0):
    """Newest logged values for this PLC from SLIC cloud (read-only, one fixed query, cached 2 s)."""
    from slicbot import live_values
    _program_plc(plc_id)
    out = dict(live_values.fetch(plc_id))
    if items and out.get("ok") and out.get("values"):  # only when asked: it costs about a second
        out["items"] = live_values.describe(out["values"], programs.logic_document(plc_id))
    return out


def _history(plc_id: str, tags: str, from_ms: int, to_ms: int, step: str, hold: bool = True):
    from slicbot import history
    _program_plc(plc_id)
    try:
        return history.fetch(plc_id, [t for t in (tags or "").split(",") if t.strip()], from_ms, to_ms, step,
                             ir=programs.logic_document(plc_id), hold=hold)
    except history.HistoryError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))


@app.get("/plcs/{plc_id}/history", dependencies=[Depends(require_token)])
def plc_history(plc_id: str, tags: str = "", from_ms: int = 0, to_ms: int = 0, step: str = "auto", hold: int = 1):
    """Logged values of the chosen tags between two times (read-only, bucketed, capped). Used for the graph.

    hold=1 (default) carries each tag's last logged value forward, because the logger writes only on change."""
    return _history(plc_id, tags, from_ms, to_ms, step, bool(hold))


@app.get("/plcs/{plc_id}/history.csv", dependencies=[Depends(require_token)])
def plc_history_csv(plc_id: str, tags: str = "", from_ms: int = 0, to_ms: int = 0, step: str = "auto", tz: str = "UTC"):
    from slicbot import history
    data = _history(plc_id, tags, from_ms, to_ms, step, hold=False)
    row = _program_plc(plc_id)
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", str(row.get("name") or plc_id)).strip("_") or "plc"
    stamp = datetime.fromtimestamp(data["from_ms"] / 1000, tz=timezone.utc).strftime("%Y%m%d-%H%M")
    return Response(content=history.to_csv(data, tz), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{safe}-history-{stamp}.csv"'})


class TagNoteBody(BaseModel):
    address: str = Field(max_length=40)
    note: str = Field(default="", max_length=600)
    units: str = Field(default="", max_length=40)
    user: str = Field(default="", max_length=80)


@app.get("/plcs/{plc_id}/tag-notes", dependencies=[Depends(require_token)])
def get_tag_notes(plc_id: str):
    """Notes people wrote about tags of this PLC (what a value is, its units). Read-only for the PLC itself."""
    from slicbot import tag_notes
    _program_plc(plc_id)
    return {"notes": tag_notes.load(plc_id)}


@app.put("/plcs/{plc_id}/tag-notes", dependencies=[Depends(require_token)])
def put_tag_note(plc_id: str, body: TagNoteBody):
    """Add, change or remove (empty note and units) one tag note. Stored in the portal folder only."""
    from slicbot import tag_notes
    _program_plc(plc_id)
    try:
        entry = tag_notes.save_note(plc_id, body.address, body.note, body.units, body.user)
    except tag_notes.NoteError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"ok": True, "address": tag_notes.norm_address(body.address), "entry": entry}


@app.get("/plcs/{plc_id}/program/search", dependencies=[Depends(require_token)])
def program_search(plc_id: str, q: str = ""):
    """Symbol search + where-used for the active program: name or address in, address and uses out. Read-only."""
    from slicbot import xref
    _program_plc(plc_id)
    query = (q or "").strip()
    if len(query) < 2:
        raise HTTPException(status_code=400, detail="Type at least 2 characters.")
    ir = programs.logic_document(plc_id)
    if not ir:
        raise HTTPException(status_code=400, detail="This PLC has no program yet. Upload one under Admin → Programs.")
    return xref.search(ir, query)


@app.get("/plcs/{plc_id}/program-tags.csv", dependencies=[Depends(require_token)])
def program_tags_csv(plc_id: str):
    """CSV of the active program tags, for software that reads those tags from the PLC."""
    row = _program_plc(plc_id)
    try:
        name, data = programs.program_tags_csv(plc_id, plc_name=str(row.get("name") or plc_id))
    except programs.ProgramError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return Response(
        content=data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@app.post("/plcs/{plc_id}/program/refresh", dependencies=[Depends(require_token)])
def program_refresh(plc_id: str):
    """Rebuild logic for the active stored program. Reads stored files only."""
    row = _program_plc(plc_id)
    try:
        result = programs.refresh_logic(plc_id, row=row)
        _invalidate_rigs()
        return result
    except programs.ProgramError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/plcs/{plc_id}/import-report", dependencies=[Depends(require_token)])
def program_import_report(plc_id: str, text: bool = False):
    """What the importer understood about the active program (written on every import)."""
    from fastapi.responses import PlainTextResponse
    from slicbot import import_report

    _program_plc(plc_id)
    current = programs.active_id(plc_id)
    if not current:
        raise HTTPException(status_code=404, detail="Upload a program first.")
    folder = programs._plc_dir(plc_id) / current
    report = import_report.read_report(folder)
    if report is None:
        # Older upload: build it from the stored logic.
        from slicbot import logic_ir
        ir = logic_ir.read(folder / "logic.json")
        report = import_report.write_beside(folder, ir) if ir else None
    if report is None:
        raise HTTPException(status_code=404, detail="No import report for this program.")
    if text:
        return PlainTextResponse(import_report.render_text(report))
    return report


@app.get("/plcs/{plc_id}/programs", dependencies=[Depends(require_token)])
def programs_list(plc_id: str):
    """Every program version uploaded for this PLC, newest first, and which one it uses."""
    row = _program_plc(plc_id)
    try:
        return {**programs.listing(plc_id), "plc_name": row.get("name"), "rig_id": row.get("rig_id"),
                "pack": _pack_name(row)}
    except programs.ProgramError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/plcs/{plc_id}/programs", dependencies=[Depends(require_token)])
async def programs_upload(
    plc_id: str,
    request: Request,
    file_name: str,
    notes: str = "",
    uploaded_by: str = "",
    activate: bool = True,
):
    """The request body is the file: a .zip/.rar of the TIA export (and pack), one .xml, or a pack .md."""
    row = _program_plc(plc_id)
    try:
        result = programs.upload(plc_id, _pack_name(row, file_name), file_name, await request.body(),
                               uploaded_by=uploaded_by or "web", notes=notes, activate=activate)
        _invalidate_rigs()
        return result
    except programs.ProgramError as e:
        raise HTTPException(status_code=400, detail=str(e))


class DeleteProgramsBody(BaseModel):
    confirm: str = Field(default="", max_length=40)
    user: str = Field(default="", max_length=80)


@app.post("/plcs/{plc_id}/programs/delete-all", dependencies=[Depends(require_token)])
def programs_delete_all(plc_id: str, body: DeleteProgramsBody):
    """Temporary admin tool: remove all program versions, the tag list and the tag notes of one PLC.

    Moves them to program_versions/_deleted (recoverable by hand).  The portal checks the admin's password first."""
    _program_plc(plc_id)
    if body.confirm != "DELETE ALL":
        raise HTTPException(status_code=400, detail='Send confirm = "DELETE ALL".')
    try:
        out = programs.delete_all(plc_id, by=body.user)
    except programs.ProgramError as e:
        raise HTTPException(status_code=400, detail=str(e))
    _invalidate_rigs()
    return out


@app.get("/plcs/{plc_id}/programs/template/download", dependencies=[Depends(require_token)])
def programs_download_template(plc_id: str):
    """A starter zip (docs/samples + pack) to upload as this PLC's first program. Not used live."""
    row = _program_plc(plc_id)
    try:
        return _zip_response(*programs.download_template(_pack_name(row)))
    except programs.ProgramError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/plcs/{plc_id}/programs/{version_id}/activate", dependencies=[Depends(require_token)])
def programs_activate(plc_id: str, version_id: str, by: str = ""):
    """Use a stored version for this PLC (also how a revert is done)."""
    _program_plc(plc_id)
    try:
        result = programs.switch(plc_id, version_id, by=by or "web")
        _invalidate_rigs()
        return result
    except programs.ProgramError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/plcs/{plc_id}/programs/{version_id}/download", dependencies=[Depends(require_token)])
def programs_download(plc_id: str, version_id: str):
    _program_plc(plc_id)
    try:
        return _zip_response(*programs.download(plc_id, version_id))
    except programs.ProgramError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.delete("/knowledge/{doc_id}", dependencies=[Depends(require_token)])
def knowledge_remove(doc_id: str):
    err = knowledge.delete_doc(doc_id)
    if err:
        raise HTTPException(status_code=404, detail=err)
    return {"ok": True}


@app.get("/knowledge/{doc_id}/file", dependencies=[Depends(require_token)])
def knowledge_file(doc_id: str):
    doc = knowledge.get_doc(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    path = knowledge.file_path(doc)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="File is missing.")
    return FileResponse(path, media_type=doc.get("mime") or "application/pdf", filename=doc.get("file_name"))


class AskRequest(BaseModel):
    question: str = Field(default="", max_length=4000)
    role: str = "Technician"
    user_name: str = "web"
    conversation_id: str | None = None
    request_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{8,64}$")  # lets the portal show live status lines
    history: list[dict] = Field(default_factory=list)
    opc_url: str | None = None
    rig_id: str | None = None
    plc_id: str | None = None
    # responsive may ask one clarifying question; non_responsive answers in one shot (faster).
    response_mode: str | None = None
    # Optional pasted screenshot (not stored by the API; Laravel may keep a copy for history).
    image_base64: str | None = Field(default=None, max_length=14_000_000)
    image_mime: str | None = Field(default=None, pattern=r"^image/(png|jpeg|webp)$")


_IMAGE_LOG_COLUMN_READY = False


def _ensure_image_log_column() -> None:
    """questions.image_attached: 1 when a picture came with the question (never the picture itself)."""
    global _IMAGE_LOG_COLUMN_READY
    if _IMAGE_LOG_COLUMN_READY:
        return
    with logdb._conn() as c:
        logdb._ensure_column(c, "questions", "image_attached", "INTEGER DEFAULT 0")
    _IMAGE_LOG_COLUMN_READY = True


def _fallback(snaps: list[dict], role: str, provider: str) -> dict:
    technical = ai.canonical_role(role) in ai.TECHNICAL_ROLES
    parts = []
    for snap in snaps:
        body = explain.offline_answer(snap, technical)
        if len(snaps) > 1:
            body = f"**{snap.get('name') or 'PLC'}**\n\n{body}"
        parts.append(body)
    offline = "\n\n".join(parts)
    return {
        "answer": f"{explain.AI_UNAVAILABLE}\n\n{offline}",
        "tech_notes": "",
        "model": config.MODELS.get(provider, provider),
        "provider": provider,
        "tokens_in": 0,
        "tokens_out": 0,
        "cost_usd": 0.0,
        "latency_ms": 0,
        "cache_hit": False,
    }


def _read_for_question(rows: list[dict]) -> tuple[list[dict], str]:
    """Read each chosen PLC and label its values so the answer can say which one it used."""
    snaps: list[dict] = []
    blocks: list[str] = []
    for row in rows:
        name = row.get("name") or row.get("id") or "PLC"
        host = row.get("host") or ""
        where = f"{name} ({host})" if host else name
        from slicbot import chat_context, live_values
        if row.get("id") and live_values.mapping(str(row["id"])) and slic_cloud.configured():
            # Linked to battleship: its logged values are the only live source (no direct PLC read).
            pid = str(row["id"])
            text = chat_context.battleship_text(pid, programs.logic_document(pid)) or \
                "BATTLESHIP LIVE VALUES: not available right now. The current state is UNKNOWN."
            snaps.append({"error": "values come from battleship logging", "name": name, "plc_id": pid, "battleship": True})
            blocks.append(f"=== {where} ===\n{text}")
            continue
        if row.get("online") is False:
            snap = {"error": "PLC did not answer the last ping."}
        else:
            snap = _read_snapshot(row if row.get("opc_url") or row.get("id") else None)
        snap = {**snap, "name": name, "plc_id": row.get("id")}
        snaps.append(snap)
        blocks.append(f"=== {where} ===\n{ai.live_text(snap)}")
    if len(snaps) > 1:
        intro = (
            "Several PLCs on this rig were read. Answer from the PLC the question is about "
            "and name that PLC. Leave the others out of the answer.\n\n"
        )
    elif snaps:
        intro = f"These values are from {snaps[0]['name']}.\n\n"
    else:
        intro = ""
    return snaps, intro + "\n\n".join(blocks)


def _add_battleship_context(rows: list[dict], live_text: str, pack_text: str, question: str, rid: str | None = None, history: list | None = None) -> tuple[str, str]:
    """Give the answer the battleship values and a lookup of anything the question names. Never raises."""
    try:
        from slicbot import chat_context, live_values
        for row in rows:
            pid = str(row.get("id") or "")
            if not pid:
                continue
            ir = programs.logic_document(pid)
            data = live_values.fetch(pid)
            bt = "" if live_values.mapping(pid) and slic_cloud.has_keys() else chat_context.battleship_text(pid, ir, data)
            if bt:
                label = f"=== {row.get('name') or pid} ===\n" if len(rows) > 1 else ""
                live_text = f"{live_text}\n\n{label}{bt}"
            try:  # "what happened in the last hour": summarise the logged changes in that window
                from slicbot import chat_history, chat_links
                mins = chat_history.wants_window_in_chat(question, history)
                if mins and live_values.mapping(pid) and slic_cloud.configured():
                    progress.step(rid, "Reading the logged history for the last " + (f"{mins} min" if mins < 120 else f"{mins / 60:g} h"))
                    ht = chat_history.summarize(pid, ir, mins, focus=chat_links.candidate_addresses(question, "", ir))
                    if ht:
                        live_text = f"{live_text}\n\n{ht}"
            except Exception:  # noqa: BLE001
                pass
            try:
                named = chat_context._queries(question, ir) if ir else []
            except Exception:  # noqa: BLE001
                named = []
            if named:
                progress.step(rid, "Looking up in the program: " + ", ".join(named[:4]))
            sym = chat_context.symbol_text(question, ir, data.get("values") if data.get("ok") else None, pid)
            if sym:
                pack_text = f"{pack_text}\n\n{sym}" if pack_text else sym
            vl = chat_context.values_logic_text(question, pid, ir, data, programs.logic_pack_doc(pid))
            if vl:
                progress.step(rid, "Reading the logic where the logged values are used")
                pack_text = f"{pack_text}\n\n{vl}" if pack_text else vl
        guide = chat_context.portal_guide(question)
        if guide:
            progress.step(rid, "Checking the portal guide")
            pack_text = f"{pack_text}\n\n{guide}" if pack_text else guide
    except Exception:  # noqa: BLE001 - extra context must never break an answer
        pass
    return live_text, pack_text


@app.get("/chat/progress/{request_id}", dependencies=[Depends(require_token)])
def chat_progress(request_id: str):
    """Status lines for a question that is being answered (in memory, short text only)."""
    if not progress.valid(request_id):
        raise HTTPException(status_code=400, detail="Invalid request id.")
    return progress.get(request_id)


@app.post("/chat/ask", dependencies=[Depends(require_token)])
def chat_ask(body: AskRequest):
    question = (body.question or "").strip()
    has_image = bool(body.image_base64 and body.image_mime)
    if not question and not has_image:
        raise HTTPException(status_code=400, detail="Type a question or attach an image.")
    if not question:
        question = "What does this image show that is relevant to this rig or its PLCs?"
    if body.image_base64 and not body.image_mime:
        raise HTTPException(status_code=400, detail="image_mime is required with image_base64.")
    if body.image_mime and not body.image_base64:
        raise HTTPException(status_code=400, detail="image_base64 is required with image_mime.")

    rid = body.request_id
    progress.start(rid)
    progress.step(rid, "Reading your question" + (" and the picture" if has_image else ""))
    rows: list[dict] = []
    if body.plc_id:
        found = _find_plc(body.plc_id)
        if found is not None:
            rows = [found]
    elif body.rig_id:
        on_rig = [p for p in _rigs_rows() if p.get("rig_id") == body.rig_id]
        rows = choose_plcs(question, on_rig)
    if not rows and body.opc_url:
        rows = [{"opc_url": body.opc_url, "name": "PLC", "online": True}]
    if rows:
        progress.step(rid, "Working on: " + ", ".join(str(r.get("name") or "PLC") for r in rows[:3]))
    packs: list[str] = []
    versions: list[str] = []
    pack_parts: list[str] = []
    for row in rows:
        pack = _pack_name(row)
        # Each PLC uses only its own uploaded program; there is no shared pack between PLCs.
        own = programs.pack_text(str(row.get("id") or ""), pack, question) if row.get("id") else None
        if not own:
            continue
        key = f"{pack}@{row.get('id')}"
        if key in packs:
            continue
        packs.append(key)
        text, version = own
        versions.append(f"{row.get('name') or pack}:{version}")
        if text:
            heading = f"{pack} ({row.get('name')})" if len(rows) > 1 else pack
            pack_parts.append(f"## {heading}\n{text}" if len(rows) > 1 else text)
    pack_text = "\n\n".join(pack_parts)
    pack_version = ", ".join(versions)[:80] or "none"
    progress.step(rid, "Selecting the parts of the program that match your question")
    progress.step(rid, "Reading the latest values logged from the rig")
    snaps, live_text = _read_for_question(rows)
    if not snaps:
        snaps = [{"error": "This rig has no PLCs.", "name": "PLC"}]
        live_text = ai.live_text(snaps[0])
    live_text, pack_text = _add_battleship_context(rows, live_text, pack_text, question, rid, body.history)
    snap = snaps[0]
    provider = prefs.active_ai()
    conv_id = body.conversation_id or str(uuid.uuid4())
    role = body.role or "Technician"

    if explain.ai_block_reason():
        res, status = _fallback(snaps, role, provider), "no_ai"
    else:
        progress.step(rid, "Asking the AI to write the answer (the slowest step, up to about a minute)")
        try:
            res = ai.ask(
                question, pack_text, live_text, body.history or [],
                provider=provider, role=role,
                response_mode=body.response_mode or "non_responsive",
                image_base64=body.image_base64 if has_image else None,
                image_mime=body.image_mime if has_image else None,
            )
            status = "answered"
        except Exception:
            res, status = _fallback(snaps, role, provider), "error"
    progress.done(rid)
    try:  # every address in the answer reads as TagName (Address); wording only, never changes a value
        from slicbot import chat_context
        ir_main = programs.logic_document(str(rows[0].get("id"))) if rows and rows[0].get("id") else None
        if ir_main and isinstance(res.get("answer"), str):
            res["answer"] = chat_context.annotate_addresses(res["answer"], chat_context.symbol_map(ir_main))
    except Exception:  # noqa: BLE001
        pass

    link = None
    link_note = ""
    try:  # one-click History link; built here from checked tags, never written by the AI
        from slicbot import chat_context, chat_links, history, live_values
        if not chat_links.wants_history(question):
            link_note = "no graph/table wording in the question"
        elif not (rows and rows[0].get("id")):
            link_note = "no PLC selected"
        else:
            # the first PLC on this chat that is linked to battleship (the chat may cover several PLCs)
            row_l = next((r for r in rows if r.get("id") and live_values.mapping(str(r["id"]))), rows[0])
            pid = str(row_l["id"])
            m = live_values.mapping(pid)
            if m is None or not slic_cloud.configured():
                link_note = f"PLC {row_l.get('name')} not linked to battleship, or battleship not configured"
            else:
                ir_l = programs.logic_document(pid)
                logged = history.logged_columns(pid, m)
                link = chat_links.build(question, res["answer"], ir_l, logged,
                                        str(row_l.get("rig_id") or body.rig_id or ""), pid, body.history)
                if link:
                    res["answer"] += chat_links.markdown(link, chat_context.symbol_map(ir_l), chat_links.prefers_table(question))
                else:
                    link_note = (f"no link built (logged columns: {len(logged)}, history turns: {len(body.history or [])}, "
                                 f"rig_id={str(row_l.get('rig_id') or body.rig_id or '')[:60]!r}, plc_id={pid[:60]!r}, "
                                 f"first logged: {sorted(logged)[:3]})")
    except Exception as exc:  # noqa: BLE001
        link, link_note = None, "error: " + str(exc)[:200]
    if link_note:
        print(f"[history-link] none: {link_note}", flush=True)

    rig_id = body.rig_id or (rows[0].get("rig_id") if rows else None) or config.RIG_ID
    _ensure_image_log_column()
    logdb.ensure_conversation(conv_id, user_id=body.user_name or "web", role=role, rig_id=rig_id, title=question)
    qid = logdb.log_question(
        conversation_id=conv_id,
        rig_id=rig_id,
        user_name=body.user_name,
        role=role,
        machine=", ".join(s.get("name") or "PLC" for s in snaps)[:80],
        pack_version=pack_version,
        question_text=question,
        tag_snapshot=snap,
        answer_text=res["answer"],
        status=status,
        provider=res["provider"],
        model=res["model"],
        prompt_version=ai.prompt_version(role),
        tokens_in=res["tokens_in"],
        tokens_out=res["tokens_out"],
        cost_usd=res["cost_usd"],
        latency_ms=res["latency_ms"],
        cache_hit=int(res["cache_hit"]),
        tech_notes=res.get("tech_notes") or "",
        image_attached=int(has_image),
    )
    return {
        "conversation_id": conv_id,
        "question_id": qid,
        "answer": res["answer"],
        "tech_notes": res.get("tech_notes") or "",
        "live_text": live_text,
        "live_time": snap.get("time"),
        "model": res["model"],
        "provider": res["provider"],
        "latency_ms": res["latency_ms"],
        "status": status,
        "values": snap.get("values") or {},
        "history_link": link,
        "history_link_note": link_note,
    }
