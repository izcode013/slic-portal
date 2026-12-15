"""SLICBOT for drillers, technicians, and admins. Run with: streamlit run app.py"""
import base64
import hashlib
import hmac
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import streamlit as st

import importlib

from slicbot import (
    accounts, ai, config, diagram, envfile, explain, iodb, ladder, logdb, plc, prefs,
    refresh, samples,
)

# SLIC Portal = same technician UI template on another port (see slic_portal_app.py).
PORTAL = os.getenv("SLIC_PORTAL", "").strip().lower() in {"1", "true", "yes", "on"}
if PORTAL:
    import sys as _sys
    from pathlib import Path as _Path

    # runpy keeps cached imports. Reload only when portal source files change
    # (or helpers are missing) — reloading on every rerun made the UI sluggish.
    # Stamp lives on sys.modules because app.py globals reset each Streamlit run.
    _portal_mods = (
        "slicportal.fleet",
        "slicportal.fleetdb",
        "slicportal.groupchat",
        "slicportal.knowledge",
        "slicportal.portal_ui",
    )
    _portal_root = _Path(__file__).resolve().parent / "slicportal"
    _portal_mtimes = tuple(
        (_portal_root / f"{name.split('.', 1)[1]}.py").stat().st_mtime_ns
        if (_portal_root / f"{name.split('.', 1)[1]}.py").exists()
        else 0
        for name in _portal_mods
    )
    _portal_cache = _sys.modules.setdefault("_slic_portal_reload_cache", {})
    _need_portal_reload = (
        _portal_cache.get("mtimes") != _portal_mtimes
        or "slicportal.portal_ui" not in _sys.modules
        or not hasattr(
            _sys.modules.get("slicportal.portal_ui", object()), "show_fleet_overview"
        )
        or not hasattr(
            _sys.modules.get("slicportal.fleetdb", object()), "record_checks"
        )
        or not hasattr(
            _sys.modules.get("slicportal.knowledge", object()), "list_docs"
        )
    )
    if _need_portal_reload:
        for _name in _portal_mods:
            importlib.reload(importlib.import_module(_name))
        _portal_cache["mtimes"] = _portal_mtimes
    fleet = importlib.import_module("slicportal.fleet")
    fleetdb = importlib.import_module("slicportal.fleetdb")
    groupchat = importlib.import_module("slicportal.groupchat")
    knowledge = importlib.import_module("slicportal.knowledge")
    portal_ui = importlib.import_module("slicportal.portal_ui")

# Reload order: config first, then readers, then UI helpers. ladder/refresh last so they
# pick up the new tia_xml and plc.
_SLICBOT_RELOAD = (
    "slicbot.config", "slicbot.prefs", "slicbot.envfile", "slicbot.tia_xml", "slicbot.iodb",
    "slicbot.samples", "slicbot.plc", "slicbot.ladder", "slicbot.refresh", "slicbot.explain",
    "slicbot.logdb", "slicbot.ai", "slicbot.diagram", "slicbot.accounts",
)


def _reload_slicbot() -> None:
    """Drop the PLC session and reload slicbot modules from disk (a process restart for code)."""
    import sys
    old_plc = sys.modules.get("slicbot.plc")
    if old_plc is not None:
        try:
            if getattr(old_plc, "_loop", None) is not None:
                old_plc._call(old_plc._drop())
        except Exception:
            pass
    for name in _SLICBOT_RELOAD:
        mod = sys.modules.get(name)
        if mod is not None:
            importlib.reload(mod)
    global accounts, ai, config, diagram, envfile, explain, iodb, ladder, logdb, plc, prefs
    global refresh, samples
    accounts = sys.modules["slicbot.accounts"]
    ai = sys.modules["slicbot.ai"]
    config = sys.modules["slicbot.config"]
    diagram = sys.modules["slicbot.diagram"]
    envfile = sys.modules["slicbot.envfile"]
    explain = sys.modules["slicbot.explain"]
    iodb = sys.modules["slicbot.iodb"]
    ladder = sys.modules["slicbot.ladder"]
    logdb = sys.modules["slicbot.logdb"]
    plc = sys.modules["slicbot.plc"]
    prefs = sys.modules["slicbot.prefs"]
    refresh = sys.modules["slicbot.refresh"]
    samples = sys.modules["slicbot.samples"]


# The running app keeps the old modules until this script reruns. Reload once.
if not config.INFLUX_URL:
    config = importlib.reload(config)
if not hasattr(prefs, "chart_range"):
    prefs = importlib.reload(prefs)
if not hasattr(explain, "AI_UNAVAILABLE"):
    explain = importlib.reload(explain)
if (
    not hasattr(logdb, "chat_list")
    or not hasattr(logdb, "recent_questions")
    or not hasattr(logdb, "ensure_conversation")
    or not hasattr(logdb, "list_conversations_for_roles")
):
    logdb = importlib.reload(logdb)
if not hasattr(ai, "plain_violations") or not hasattr(ai, "normalize_response_mode"):
    ai = importlib.reload(ai)
if getattr(plc, "_session_kept", 0) != 5:
    plc = importlib.reload(plc)
if getattr(ladder, "_rungs", 0) < 15 or not hasattr(ladder, "USE_XML"):
    ladder = importlib.reload(ladder)

ROOT = Path(__file__).resolve().parent
LOGO = ROOT / "assets" / "slicbot-logo.png"
LOGO_DARK = ROOT / "assets" / "slicbot-logo-dark.png"
NEUTRON = ROOT / "assets" / "ecs-rig-logo.png"  # company logo in the page header (ECS RIG)
NEUTRON_LIGHT = NEUTRON  # one artwork for both themes (it has its own white background)
ICON = ROOT / "assets" / "slicbot-icon.png"
RAIL_ICON = ROOT / "assets" / "slicbot-rail-icon.png"
RAIL_ICON_LIGHT = ROOT / "assets" / "slicbot-rail-icon-light.png"

PACK = "TPC"
ROLES = ["Driller", "Technician", "Admin"]
# SLIC Portal is ECS-only (company technicians/admins). Clients never sign in here.
PORTAL_ROLES = ["Technician", "Admin"]
TECH_SUGGESTIONS = [
    "Why isn't transfer pump 1 running?",
    "What can make the TP1 run output turn on?",
    "Why is the TP1 speed reference 0?",
    "What is the tank level doing?",
]

st.set_page_config(
    page_title="SLIC Portal" if PORTAL else "SLICBOT",
    page_icon=str(ICON),
    layout="wide",
    initial_sidebar_state="expanded",
)

if st.session_state.pop("hard_reset", False):
    _reload_slicbot()
    if PORTAL:
        # Drop portal reload stamp so the next import picks up disk changes.
        import sys as _sys_hr
        _sys_hr.modules.pop("_slic_portal_reload_cache", None)
        for _name in (
            "slicportal.fleet",
            "slicportal.fleetdb",
            "slicportal.groupchat",
            "slicportal.knowledge",
            "slicportal.portal_ui",
        ):
            try:
                importlib.reload(importlib.import_module(_name))
            except Exception:
                pass
    try:
        st.cache_data.clear()
        st.cache_resource.clear()
    except Exception:
        pass
    st.session_state.hard_reset_notice = True

_COOKIE_NS = "slicportal" if PORTAL else "slicbot"
_ACCESS_COOKIE = f"{_COOKIE_NS}_access"
_ROLE_COOKIE = f"{_COOKIE_NS}_role"  # old cookie, only cleared now
_USER_COOKIE = f"{_COOKIE_NS}_user"
_THEME_COOKIE = f"{_COOKIE_NS}_theme"
_SCREEN_COOKIE = f"{_COOKIE_NS}_screen"
_LOGIC_COOKIE = f"{_COOKIE_NS}_logic"
_CONV_COOKIE = f"{_COOKIE_NS}_conv"
_RIG_COOKIE = f"{_COOKIE_NS}_rig"  # last Portal rig/PLC id
_CONV_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_RIG_ID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.I,
)
_REMEMBER_SECONDS = 60 * 60 * 24 * 30
_SCREENS = ("pumps", "diagram", "chart", "logic", "tags", "settings", "log", "questions") + (
    ("fleet", "rig", "plc", "add_rig", "database") if PORTAL else ()
)
_TECH_ONLY_SCREENS = ("diagram", "chart", "logic", "tags", "log", "questions") + (
    ("fleet", "rig", "plc", "add_rig", "database") if PORTAL else ()
)
_PORTAL_NAME_COOKIE = "slicportal_display"
_LOGIC_KEYS = ("OB1", "AI", "TANK", "TP1", "TP2")
_LOGIC_NAMES = ("OB1 Main", "AI_Scaling", "TANK", "TP1_CNTRL", "TP2_CNTRL")


def _cookie_map() -> dict:
    try:
        return dict(st.context.cookies)
    except Exception:
        return {}


def _remembered_account() -> dict | None:
    """Account this browser stayed signed in with (signed cookie), or None."""
    saved = _cookie_map()
    name = (saved.get(_USER_COOKIE) or "").strip().lower()
    token = saved.get(_ACCESS_COOKIE, "")
    if not name or not token:
        return None
    if not hmac.compare_digest(token, accounts.remember_token(name)):
        return None
    user = accounts.find_user(name)
    if not user or user["role"] not in ROLES:
        return None
    return user


def _browser_cookie(script: str) -> None:
    # Absolute zero-size host so cookie scripts never shove the layout on refresh.
    st.html(
        f"""
        <style>
        [data-testid="stElementContainer"]:has(.slic-remember) {{
            display: none !important;
            height: 0 !important;
            margin: 0 !important;
            padding: 0 !important;
            overflow: hidden !important;
        }}
        </style>
        <div class="slic-remember" hidden style="position:absolute;width:0;height:0;overflow:hidden"></div>
        <script>{script}</script>
        """,
        unsafe_allow_javascript=True,
    )


def _store_remembered_access(username: str) -> None:
    name = (username or "").strip().lower()
    if not name or not accounts.USERNAME_RE.fullmatch(name):
        return
    token = accounts.remember_token(name)
    saved = _cookie_map()
    # Skip rewrite when already current — avoids injecting cookie HTML on every refresh.
    if saved.get(_ACCESS_COOKIE) == token and saved.get(_USER_COOKIE) == name:
        return
    _browser_cookie(
        "document.cookie = "
        f"'{_ACCESS_COOKIE}={token}; Max-Age={_REMEMBER_SECONDS}; Path=/; SameSite=Lax';"
        "document.cookie = "
        f"'{_USER_COOKIE}={name}; Max-Age={_REMEMBER_SECONDS}; Path=/; SameSite=Lax';"
    )


def _clear_remembered_access() -> None:
    _browser_cookie(
        "document.cookie = "
        f"'{_ACCESS_COOKIE}=; Max-Age=0; Path=/; SameSite=Lax';"
        "document.cookie = "
        f"'{_USER_COOKIE}=; Max-Age=0; Path=/; SameSite=Lax';"
        "document.cookie = "
        f"'{_ROLE_COOKIE}=; Max-Age=0; Path=/; SameSite=Lax';"
        "document.cookie = "
        f"'{_CONV_COOKIE}=; Max-Age=0; Path=/; SameSite=Lax';"
        "document.cookie = "
        f"'{_RIG_COOKIE}=; Max-Age=0; Path=/; SameSite=Lax';"
    )


def _cookie_theme() -> str:
    raw = (_cookie_map().get(_THEME_COOKIE) or "").lower()
    return raw if raw in ("light", "dark") else ""


def _cookie_screen() -> str:
    raw = (_cookie_map().get(_SCREEN_COOKIE) or "").strip().lower()
    return raw if raw in _SCREENS else ""


def _cookie_logic() -> str:
    raw = (_cookie_map().get(_LOGIC_COOKIE) or "").strip().upper()
    return raw if raw in _LOGIC_KEYS else ""


def _query_get(name: str) -> str:
    try:
        raw = st.query_params.get(name, "")
    except Exception:
        return ""
    if isinstance(raw, (list, tuple)):
        raw = raw[0] if raw else ""
    return str(raw or "").strip()


def _screen_for_role(name: str, role_name: str | None = None) -> str:
    """Clamp a saved screen to what this role can open."""
    pick = (name or "").strip().lower()
    # Portal: old slicbot tools / global chat → Rigs overview or rig chat.
    if PORTAL and pick in ("diagram", "chart", "logic", "tags", "questions"):
        return "fleet"
    if PORTAL and pick in ("pumps", "group"):
        rid = (st.session_state.get("portal_rig_id") or "").strip()
        if rid:
            st.session_state.portal_rig_tab = "chat"
            return "rig"
        return "fleet"
    if pick not in _SCREENS:
        return "fleet" if PORTAL else "pumps"
    role = role_name if role_name is not None else st.session_state.get("role")
    if pick in _TECH_ONLY_SCREENS and role not in ("Technician", "Admin"):
        return "fleet" if PORTAL else "pumps"
    return pick


def _saved_screen(role_name: str | None = None) -> str:
    """Restore last page from URL, then cookie, then Rigs / Chat."""
    default = "fleet" if PORTAL else "pumps"
    return _screen_for_role(_query_get("s") or _cookie_screen() or default, role_name)


def _store_screen(name: str, *, touch_query: bool = True, touch_cookie: bool = True) -> None:
    """Save last screen. touch_query/cookie=False on boot — URL/cookie writes cause a visible jitter."""
    pick = _screen_for_role(name)
    if touch_query:
        try:
            if _query_get("s") != pick:
                st.query_params["s"] = pick
        except Exception:
            pass
    if touch_cookie and _cookie_screen() != pick:
        _browser_cookie(
            "document.cookie = "
            f"'{_SCREEN_COOKIE}={pick}; Max-Age={_REMEMBER_SECONDS}; Path=/; SameSite=Lax';"
        )


def _store_logic(which: str) -> None:
    pick = which if which in _LOGIC_KEYS else "TP1"
    try:
        if _query_get("logic") != pick:
            st.query_params["logic"] = pick
    except Exception:
        pass
    if _cookie_logic() != pick:
        _browser_cookie(
            "document.cookie = "
            f"'{_LOGIC_COOKIE}={pick}; Max-Age={_REMEMBER_SECONDS}; Path=/; SameSite=Lax';"
        )


def _saved_logic() -> str:
    raw = (_query_get("logic") or _cookie_logic() or st.session_state.get("logic_which") or "TP1").upper()
    return raw if raw in _LOGIC_KEYS else "TP1"


def _load_user_theme() -> None:
    """Once per signed-in user, adopt the appearance they last picked."""
    uname = st.session_state.get("username") or ""
    if not uname or st.session_state.get("_theme_user") == uname:
        return
    st.session_state._theme_user = uname
    try:
        saved = accounts.get_pref(uname, "theme")
    except Exception:
        saved = None
    if saved in ("light", "dark"):
        st.session_state.slic_theme = saved


def theme_type() -> str:
    """Active appearance: user pref, session override, then cookie, then Streamlit, else dark."""
    _load_user_theme()
    pick = st.session_state.get("slic_theme")
    if pick in ("light", "dark"):
        return pick
    saved = _cookie_theme()
    if saved:
        st.session_state.slic_theme = saved
        return saved
    try:
        kind = st.context.theme.type
        if kind in ("light", "dark"):
            st.session_state.slic_theme = kind
            return kind
    except Exception:
        pass
    st.session_state.slic_theme = "dark"
    return "dark"


def app_logo() -> Path:
    return LOGO_DARK if theme_type() == "dark" else LOGO


def neutron_logo() -> Path:
    if theme_type() == "light" and NEUTRON_LIGHT.exists():
        return NEUTRON_LIGHT
    return NEUTRON


def _img_data_uri(path: Path) -> str:
    raw = path.read_bytes()
    mime = "image/jpeg" if path.suffix.lower() in (".jpg", ".jpeg") else "image/png"
    return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")


RAIL_OPEN = "20rem"
RAIL_CLOSED = "4.5rem"
KB_OPEN = "20rem"
KB_CLOSED = "2.75rem"
_RAIL_BG = "#14213D" if PORTAL else "#000000"
# Portal palette = shadcn/ui "neutral" tokens (ui.shadcn.com/themes).
_SHADCN = {
    "dark": {
        "bg": "#0A0A0A",
        "panel": "#171717",
        "text": "#FAFAFA",
        "muted": "#A1A1A1",
        "border": "#262626",
        "chat_bg": "#171717",
        "chat_border": "#2E2E2E",
        "chat_text": "#FAFAFA",
        "chat_ph": "#737373",
        "chat_btn": "#262626",
        "ask_btn_bg": "#E5E5E5",
        "ask_btn_fg": "#171717",
        "pill_bg": "#171717",
        "pill_border": "#2E2E2E",
        "top_rule": "#262626",
        "rail_bg": "#171717",
        "rail_hover": "#262626",
        "rail_text": "#FAFAFA",
        "rail_border": "#262626",
        "rail_toggle": "#FAFAFA",
        "rail_active": "#262626",
    },
    "light": {
        "bg": "#FFFFFF",
        "panel": "#FFFFFF",
        "text": "#0A0A0A",
        "muted": "#737373",
        "border": "#E5E5E5",
        "chat_bg": "#FFFFFF",
        "chat_border": "#E5E5E5",
        "chat_text": "#0A0A0A",
        "chat_ph": "#A1A1A1",
        "chat_btn": "#FFFFFF",
        "ask_btn_bg": "#171717",
        "ask_btn_fg": "#FAFAFA",
        "pill_bg": "#FFFFFF",
        "pill_border": "#E5E5E5",
        "top_rule": "#E5E5E5",
        "rail_bg": "#FAFAFA",
        "rail_hover": "#F5F5F5",
        "rail_text": "#0A0A0A",
        "rail_border": "#E5E5E5",
        "rail_toggle": "#0A0A0A",
        "rail_active": "#F5F5F5",
    },
}
def _ask_colors(pal: dict) -> tuple[str, str]:
    return (pal["ask_btn_bg"], pal["ask_btn_fg"]) if PORTAL else ("#C8102E", "#FFFFFF")


_THEME = _SHADCN if PORTAL else {
    "dark": {
        "bg": "#212121",
        "panel": "#2C2C2C",
        "text": "#F3F3F3",
        "muted": "#B8B8B8",
        "border": "#4A4A4A",
        "chat_bg": "#2C2C2C",
        "chat_border": "#5C5C5C",
        "chat_text": "#F3F3F3",
        "chat_ph": "#A3A3A3",
        "chat_btn": "#3A3A3A",
        "ask_btn_bg": "#C8102E",
        "ask_btn_fg": "#FFFFFF",
        "pill_bg": "#2C2C2C",
        "pill_border": "#4A4A4A",
        "top_rule": "rgba(255,255,255,0.08)",
        "rail_bg": _RAIL_BG,
        "rail_hover": "rgba(255,255,255,0.08)",
        "rail_text": "#FFFFFF",
        "rail_border": "#2F2F2F",
        "rail_toggle": "#FFFFFF",
        "rail_active": "rgba(255,255,255,0.10)",
    },
    # Portal: navy rail + cool gray page. SLICBOT: cream + black rail.
    "light": {
        "bg": "#EEF1F5" if PORTAL else "#F6F3E8",
        "panel": "#FFFFFF" if PORTAL else "#EFEADF",
        "text": "#111111",
        "muted": "#6B7280",
        "border": "#DCE1EA" if PORTAL else "#E4DFD2",
        "chat_bg": "#FFFFFF" if PORTAL else "#FFFEF8",
        "chat_border": "#DCE1EA" if PORTAL else "#E4DFD2",
        "chat_text": "#111111",
        "chat_ph": "#9CA3AF",
        "chat_btn": "#FFFFFF" if PORTAL else "#FFFEF8",
        "ask_btn_bg": "#E0701F" if PORTAL else "#111111",
        "ask_btn_fg": "#FFFFFF",
        "pill_bg": "#FFFFFF" if PORTAL else "#FFFEF8",
        "pill_border": "#DCE1EA" if PORTAL else "#E4DFD2",
        "top_rule": "rgba(0,0,0,0.06)",
        "rail_bg": _RAIL_BG,
        "rail_hover": "rgba(255,255,255,0.08)",
        "rail_text": "#FFFFFF",
        "rail_border": "#2F2F2F",
        "rail_toggle": "#FFFFFF",
        "rail_active": "rgba(255,255,255,0.10)",
    },
}


def _refresh_uptime_labels(rows: list) -> list:
    """Recompute Live/Offline-for labels from stored since timestamps."""
    out = []
    for row in rows or []:
        online = bool(row.get("online"))
        up = fleetdb.get_uptime(row.get("id") or "")
        since = (
            (row.get("online_since") or up.get("online_since"))
            if online
            else (row.get("offline_since") or up.get("offline_since"))
        )
        label = fleetdb.uptime_label(online=online, since=since)
        out.append({
            **row,
            "online_since": up.get("online_since") or row.get("online_since"),
            "offline_since": up.get("offline_since") or row.get("offline_since"),
            "last_uptime_secs": up.get("last_uptime_secs")
            if up.get("last_uptime_secs") is not None
            else row.get("last_uptime_secs"),
            "uptime_seconds": up.get("current_seconds") or row.get("uptime_seconds") or 0,
            "uptime_label": label,
        })
    return out


def _ensure_portal_status(force: bool = False) -> list:
    """Cached ICMP status for Portal fleet (used by top bar + Fleet page)."""
    if not PORTAL:
        return []
    now = time.monotonic()
    last = float(st.session_state.get("portal_status_mono") or 0)

    def adopt(raw: list, at: float) -> None:
        st.session_state.portal_status = fleetdb.record_checks(raw)
        _now = datetime.now().astimezone()
        st.session_state.portal_checked_local = _now.strftime("%I:%M:%S %p")
        st.session_state.portal_checked_stamp = _now.strftime("%Y-%m-%d %H:%M:%S")
        st.session_state.portal_status_mono = at
        _notify_fleet_connection_changes(st.session_state.portal_status)

    if force or st.session_state.get("portal_status") is None:
        adopt(fleet.check_all(), now)
    else:
        # Re-check every 30 s off the page thread: pinging offline PLCs waits out each
        # timeout, which blocked every page load. Show the last result until it lands.
        rows, at = fleet.background_result(last)
        if rows is not None:
            adopt(rows, at)
        elif (now - last) >= 30:
            fleet.refresh_in_background()
    return _refresh_uptime_labels(st.session_state.get("portal_status") or [])


def _notify_fleet_connection_changes(rows: list) -> None:
    """Toast when a rig goes Offline (or comes back Online)."""
    if not PORTAL:
        return
    prev = st.session_state.get("plc_online_map") or {}
    current = {}
    lost: list[str] = []
    restored: list[str] = []
    for row in rows or []:
        rid = (row.get("id") or row.get("rig_id") or "").strip()
        if not rid:
            continue
        online = bool(row.get("online"))
        current[rid] = online
        was = prev.get(rid)
        label = row.get("rig_id") or row.get("name") or row.get("host") or rid
        if was is True and not online:
            lost.append(str(label))
        elif was is False and online:
            restored.append(str(label))
    st.session_state.plc_online_map = current
    # First load: seed map only — no spam toasts for already-offline rigs.
    if not prev:
        if any(not v for v in current.values()):
            offline_names = [
                (r.get("rig_id") or r.get("name") or r.get("host") or "?")
                for r in (rows or [])
                if not r.get("online")
            ]
            if offline_names:
                st.session_state.plc_conn_banner = (
                    "PLC offline: " + ", ".join(offline_names[:4])
                    + ("…" if len(offline_names) > 4 else "")
                )
        return
    for name in lost:
        st.toast(f"PLC connection lost — {name}", icon="⚠️")
    for name in restored:
        st.toast(f"PLC connection restored — {name}", icon="✅")
    if lost:
        st.session_state.plc_conn_banner = "PLC connection lost — " + ", ".join(lost[:4])
        if len(lost) > 4:
            st.session_state.plc_conn_banner += "…"
    elif restored and not any(not v for v in current.values()):
        st.session_state.pop("plc_conn_banner", None)


def _notify_opc_connection(snap: dict | None) -> None:
    """Toast + banner when the live OPC UA session fails or recovers."""
    snap = snap or {}
    has_err = bool(snap.get("error"))
    prev = st.session_state.get("plc_opc_had_error")
    st.session_state.plc_opc_had_error = has_err
    detail = (snap.get("error") or "").strip()
    if has_err:
        msg = "PLC connection lost (OPC UA)"
        if detail:
            short = detail if len(detail) <= 120 else detail[:117] + "…"
            msg = f"{msg}: {short}"
        st.session_state.plc_conn_banner = msg
        if prev is False or prev is None:
            # None on first error still notify once users have had a good read,
            # or when first read fails after sign-in with prior good cookie state.
            if prev is False or st.session_state.get("plc_opc_ever_ok"):
                st.toast("PLC connection lost", icon="⚠️")
            elif prev is None and has_err:
                st.toast("PLC not reachable", icon="⚠️")
    else:
        st.session_state.plc_opc_ever_ok = True
        if prev is True:
            st.toast("PLC connection restored", icon="✅")
            # Keep fleet offline banner if ping still says down; clear OPC-only banner.
            banner = st.session_state.get("plc_conn_banner") or ""
            if banner.startswith("PLC connection lost (OPC") or banner.startswith("PLC not reachable"):
                st.session_state.pop("plc_conn_banner", None)


def show_plc_connection_banner() -> None:
    """Persistent notice when a PLC link is down (fleet ping and/or OPC)."""
    # The Portal shows PLC state on the rig cards and the status bar instead.
    if PORTAL:
        return

    msg = (st.session_state.get("plc_conn_banner") or "").strip()
    if not msg:
        return
    st.markdown(
        f"""
        <style>
        .slic-plc-foot {{
            position: fixed !important;
            left: {RAIL_OPEN} !important;
            right: 0 !important;
            bottom: 0 !important;
            z-index: 1000007 !important;
            min-height: 2.55rem !important;
            display: flex !important;
            align-items: center !important;
            justify-content: center !important;
            padding: 0.45rem 1rem !important;
            box-sizing: border-box !important;
            background: #b45309 !important;
            color: #FFFFFF !important;
            font-size: 0.92rem !important;
            font-weight: 600 !important;
            text-align: center !important;
            pointer-events: none !important;
        }}
        html.slic-rail-collapsed .slic-plc-foot {{
            left: {RAIL_CLOSED} !important;
        }}
        /* Stack above chat bottom when AI banner is also present */
        [data-testid="stElementContainer"]:has(.slic-ai-foot) ~ [data-testid="stElementContainer"]:has(.slic-plc-foot) .slic-plc-foot,
        [data-testid="stElementContainer"]:has(.slic-plc-foot):has(+ [data-testid="stElementContainer"] .slic-ai-foot) .slic-plc-foot {{
            bottom: 2.75rem !important;
        }}
        [data-testid="stElementContainer"]:has(.slic-plc-foot) {{
            position: fixed !important;
            left: 0 !important;
            right: 0 !important;
            bottom: 0 !important;
            height: 0 !important;
            min-height: 0 !important;
            margin: 0 !important;
            padding: 0 !important;
            overflow: visible !important;
            border: none !important;
            background: transparent !important;
            z-index: 1000007 !important;
        }}
        </style>
        <div class="slic-plc-foot">{_fleet_html_escape(msg)}</div>
        """,
        unsafe_allow_html=True,
    )


def _fleet_html_escape(text: str) -> str:
    return (
        (text or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _fleet_option_label(row: dict) -> str:
    """Dropdown label — display name only (no rig id / IP)."""
    name = (row.get("name") or "").strip()
    if name:
        return name
    return (row.get("rig_id") or "UNKNOWN").strip()


def _portal_signed_in() -> bool:
    return bool(PORTAL and st.session_state.get("username"))


def _portal_topbar_active() -> bool:
    """Data bar is shown on the Rigs (home) page only."""
    return _portal_signed_in() and (st.session_state.get("screen") or "fleet") == "fleet"


def _portal_no_header() -> bool:
    """Portal pages other than Rigs have no top header at all."""
    return _portal_signed_in() and not _portal_topbar_active()


def _portal_topbar_height() -> str:
    """CSS height for Portal header when status strip is shown."""
    if _portal_no_header():
        return "0rem"
    return "5.15rem" if _portal_topbar_active() else "4.15rem"


def _fleet_status_html() -> str:
    """Portal top-header status: Connected + Last Update + summary tiles."""
    if not _portal_signed_in():
        return ""
    try:
        rows = _ensure_portal_status()
    except Exception:
        rows = st.session_state.get("portal_status") or []
    if not _portal_topbar_active():
        return ""
    cards = portal_ui.group_by_rig(rows)
    sm = portal_ui.rigs_summary(cards, rows)
    n_on = int(sm.get("plcs_online") or 0)
    connected = n_on > 0
    last_full = (
        st.session_state.get("portal_checked_stamp")
        or st.session_state.get("portal_checked_local")
        or "—"
    )
    conn_cls = "ok" if connected else "bad"
    conn_label = "Connected" if connected else "Offline"
    tiles = [
        ("Rigs online", f"{sm['rigs_online']} / {sm['rigs_total']}", f"{sm['rigs_total'] - sm['rigs_online']} offline"),
        ("PLCs reporting", f"{sm['plcs_online']} / {sm['plcs_total']}", "over ping checks"),
        ("Active alarms", "—", "placeholder"),
        ("Questions today", str(sm["questions_today"]), ""),
    ]
    tile_html = "".join(
        f'<div class="slic-top-tile">'
        f'<div class="label">{_fleet_html_escape(lab)}</div>'
        f'<div class="value">{_fleet_html_escape(str(val))}</div>'
        f'<div class="sub">{_fleet_html_escape(sub)}</div></div>'
        for lab, val, sub in tiles
    )
    return (
        f'<div class="slic-portal-top-status">'
        f'<div class="slic-portal-conn-row">'
        f'<span class="slic-portal-conn {conn_cls}">'
        f'<span class="dot" aria-hidden="true"></span>{conn_label}</span>'
        f'<span class="slic-portal-last">Last Update: '
        f'<b>{_fleet_html_escape(str(last_full))}</b></span>'
        f'</div>'
        f'<div class="slic-portal-top-tiles">{tile_html}</div>'
        f"</div>"
    )


def show_portal_topbar_fleet() -> None:
    """Legacy top-bar rig chrome — status is rendered in brand_header for Portal."""
    if not PORTAL or not st.session_state.get("username"):
        return
    return
    rows = _ensure_portal_status()
    selected = _fleet_selected()
    selected_id = (selected or {}).get("id") or ""
    online_rows = sorted(
        [r for r in rows if r.get("online")],
        key=lambda r: ((r.get("name") or "").lower(), r.get("rig_id") or ""),
    )
    offline_rows = sorted(
        [r for r in rows if not r.get("online")],
        key=lambda r: ((r.get("name") or "").lower(), r.get("rig_id") or ""),
    )
    n_on = len(online_rows)
    n_off = len(offline_rows)

    none_label = "Select rig"
    # Status light lives in the option text so it stays on the selected value.
    led_on = "🟢"
    led_off = "🔴"
    label_map: dict[str, dict] = {}
    labels: list[str] = []
    used: set[str] = set()

    def _add_row(r: dict, online: bool) -> None:
        base = _fleet_option_label(r)
        name = base
        if name in used:
            rid = (r.get("rig_id") or r.get("id") or "")[:8]
            name = f"{base} ({rid})" if rid else f"{base} · {len(used)}"
        used.add(name)
        lab = f"{led_on if online else led_off} {name}"
        labels.append(lab)
        label_map[lab] = r

    for r in online_rows:
        _add_row(r, True)
    for r in offline_rows:
        _add_row(r, False)

    opts = [none_label] + labels
    default = none_label
    if selected_id:
        for lab, row in label_map.items():
            if row.get("id") == selected_id:
                default = lab
                break

    # Drop legacy dual-dropdown session keys.
    st.session_state.pop("portal_top_online", None)
    st.session_state.pop("portal_top_offline", None)
    st.session_state.pop("_fleet_clear_online", None)
    st.session_state.pop("_fleet_clear_offline", None)
    if st.session_state.get("portal_top_rig") not in opts:
        st.session_state.portal_top_rig = default

    t = _THEME[theme_type()]
    tip = f"{n_on} Online · {n_off} Offline"
    counts_html = (
        f'<span class="slic-top-fleet-counts">'
        f'<span class="slic-count-on">{n_on}</span> Online'
        f' · '
        f'<span class="slic-count-off">{n_off}</span> Offline'
        f"</span>"
    )

    st.markdown(
        f"""
        <style>
        .st-key-slic_top_fleet {{
            position: fixed !important;
            top: 0.85rem !important;
            right: 8.25rem !important;
            width: min(26rem, calc(100vw - 13rem)) !important;
            z-index: 1000010 !important;
            background: transparent !important;
            gap: 0.2rem !important;
            height: auto !important;
            min-height: 0 !important;
            margin: 0 !important;
            padding: 0 !important;
            overflow: visible !important;
            border: none !important;
        }}
        html:has(.st-key-slic_kb_rail) .st-key-slic_top_fleet,
        html.slic-kb-collapsed .st-key-slic_top_fleet {{
            right: 8.25rem !important;
            top: 0.85rem !important;
        }}
        .st-key-slic_top_fleet [data-testid="stElementContainer"]:has(.slic-top-fleet-host) {{
            display: none !important;
            height: 0 !important;
            min-height: 0 !important;
            margin: 0 !important;
            padding: 0 !important;
        }}
        .st-key-slic_top_fleet [data-testid="stHorizontalBlock"] {{
            gap: 0.45rem !important;
            align-items: center !important;
        }}
        .st-key-slic_top_fleet [data-testid="stColumn"] {{
            min-width: 0 !important;
        }}
        .st-key-slic_top_fleet [data-testid="stSelectbox"] {{
            margin: 0 !important;
            background: transparent !important;
            border: none !important;
            box-shadow: none !important;
        }}
        .st-key-slic_top_fleet [data-testid="stSelectbox"] > div,
        .st-key-slic_top_fleet [data-testid="stSelectbox"] > div > div {{
            background: transparent !important;
            background-color: transparent !important;
            border: none !important;
            box-shadow: none !important;
            outline: none !important;
            min-height: 0 !important;
            height: auto !important;
            padding: 0 !important;
            margin: 0 !important;
        }}
        .st-key-slic_top_fleet [data-testid="stSelectbox"] div[data-baseweb="select"] {{
            background: transparent !important;
            border: none !important;
            box-shadow: none !important;
        }}
        .st-key-slic_top_fleet [data-testid="stSelectbox"] div[data-baseweb="select"] > div {{
            background: {t["chat_bg"]} !important;
            background-color: {t["chat_bg"]} !important;
            border: 1px solid {t["chat_border"]} !important;
            border-radius: 6px !important;
            box-shadow: none !important;
            outline: none !important;
            min-height: 1.85rem !important;
            height: 1.85rem !important;
            padding-top: 0 !important;
            padding-bottom: 0 !important;
            padding-left: 0.45rem !important;
            padding-right: 0.35rem !important;
            transition: background-color 0.15s ease, border-color 0.15s ease !important;
        }}
        .st-key-slic_top_fleet,
        .st-key-slic_top_fleet *,
        .st-key-slic_top_fleet [data-testid="stSelectbox"],
        .st-key-slic_top_fleet [data-testid="stSelectbox"] *,
        .st-key-slic_top_fleet [data-baseweb="select"],
        .st-key-slic_top_fleet [data-baseweb="select"] *,
        .st-key-slic_top_fleet input {{
            cursor: pointer !important;
            user-select: none !important;
            -webkit-user-select: none !important;
            caret-color: transparent !important;
        }}
        .st-key-slic_top_fleet [data-testid="stSelectbox"] div[data-baseweb="select"] > div:hover,
        .st-key-slic_top_fleet [data-testid="stHorizontalBlock"]:has([data-testid="stSelectbox"]):hover
          [data-testid="stSelectbox"] div[data-baseweb="select"] > div {{
            background: {t["chat_btn"]} !important;
            background-color: {t["chat_btn"]} !important;
            border-color: {t["text"]} !important;
            box-shadow: none !important;
            outline: none !important;
            filter: brightness(1.08);
        }}
        .st-key-slic_top_fleet [data-testid="stSelectbox"] div[data-baseweb="select"] > div:focus,
        .st-key-slic_top_fleet [data-testid="stSelectbox"] div[data-baseweb="select"] > div:focus-within {{
            background: {t["chat_btn"]} !important;
            border-color: {t["text"]} !important;
            box-shadow: none !important;
            outline: none !important;
        }}
        .st-key-slic_top_fleet [data-testid="stSelectbox"] span,
        .st-key-slic_top_fleet [data-testid="stSelectbox"] div {{
            color: {t["text"]} !important;
            font-size: 0.8rem !important;
            font-weight: 600 !important;
            line-height: 1.2 !important;
        }}
        .st-key-slic_top_fleet [data-testid="stSelectbox"] svg {{
            width: 0.85rem !important;
            height: 0.85rem !important;
        }}
        .st-key-slic_top_fleet [data-testid="stElementContainer"],
        .st-key-slic_top_fleet [data-testid="stVerticalBlockBorderWrapper"] {{
            background: transparent !important;
            border: none !important;
            box-shadow: none !important;
        }}
        .st-key-slic_top_fleet [data-testid="stTooltipIcon"],
        .st-key-slic_top_fleet [data-testid="stWidgetLabel"] {{
            display: none !important;
        }}
        .slic-top-fleet-counts {{
            display: block !important;
            color: {t["muted"]} !important;
            font-size: 0.78rem !important;
            font-weight: 600 !important;
            line-height: 1.85rem !important;
            white-space: nowrap !important;
            padding-left: 0.15rem !important;
            user-select: none !important;
        }}
        .slic-top-fleet-counts .slic-count-on {{
            color: #22c55e !important;
            font-weight: 700 !important;
        }}
        .slic-top-fleet-counts .slic-count-off {{
            color: #ef4444 !important;
            font-weight: 700 !important;
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )
    with st.container(key="slic_top_fleet"):
        st.markdown('<div class="slic-top-fleet-host"></div>', unsafe_allow_html=True)
        dd_c, counts_c = st.columns([0.62, 0.38], gap="small")
        with dd_c:
            pick = st.selectbox(
                "Rigs",
                opts,
                key="portal_top_rig",
                label_visibility="collapsed",
                disabled=not labels,
                help=tip,
            )
        with counts_c:
            st.markdown(counts_html, unsafe_allow_html=True)
        st.html(
            f"""
            <script>
            (() => {{
              const host = document.querySelector('.st-key-portal_top_rig')
                || document.querySelector('.st-key-slic_top_fleet [data-testid="stSelectbox"]');
              if (!host) return;
              host.setAttribute("title", {tip!r});
              host.querySelectorAll("*").forEach((n) => n.setAttribute("title", {tip!r}));
            }})();
            </script>
            """,
            unsafe_allow_javascript=True,
        )

    if pick == none_label:
        if selected_id:
            _fleet_clear()
            st.rerun()
    elif pick in label_map:
        row = label_map[pick]
        if selected_id != row.get("id"):
            _fleet_pick_and_check(row)


def brand_header() -> None:
    """Neutron only in the page header — SLICBOT lives in the rail menu."""
    right_src = _img_data_uri(neutron_logo())
    kind = theme_type()
    t = _THEME[kind]
    dark = _THEME["dark"]
    light = _THEME["light"]
    status_html = _fleet_status_html()
    top_h = _portal_topbar_height()
    portal_hdr = "true" if _portal_topbar_active() else "false"
    # Portal databar: no ECS RIG logo for now (status fills the strip).
    logo_html = (
        ""
        if _portal_topbar_active()
        else f'<img class="slic-top-right" src="{right_src}" alt="ECS RIG" />'
    )
    st.markdown(
        f"""
        <style>
        :root {{
            --slic-chat-bg: {t["chat_bg"]};
            --slic-chat-border: {t["chat_border"]};
            --slic-chat-text: {t["chat_text"]};
            --slic-chat-ph: {t["chat_ph"]};
            --slic-ask-bg: {_ask_colors(t)[0]};
            --slic-ask-fg: {_ask_colors(t)[1]};
            --slic-pill-bg: {t["pill_bg"]};
            --slic-pill-border: {t["pill_border"]};
            --slic-text: {t["text"]};
            --slic-topbar-h: {top_h};
        }}
        /* Stop scrollbar show/hide from nudging the page on theme swap */
        html {{
            scrollbar-gutter: stable;
        }}
        /* Hard locks so focus never flips dark↔light chrome */
        html[data-slic-theme="dark"] {{
            color-scheme: dark;
            --slic-chat-bg: {dark["chat_bg"]};
            --slic-chat-border: {dark["chat_border"]};
            --slic-chat-text: {dark["chat_text"]};
            --slic-chat-ph: {dark["chat_ph"]};
            --slic-ask-bg: {_ask_colors(dark)[0]};
            --slic-ask-fg: {_ask_colors(dark)[1]};
            --slic-pill-bg: {dark["pill_bg"]};
            --slic-pill-border: {dark["pill_border"]};
            --slic-text: {dark["text"]};
        }}
        html[data-slic-theme="light"] {{
            color-scheme: light;
            --slic-chat-bg: {light["chat_bg"]};
            --slic-chat-border: {light["chat_border"]};
            --slic-chat-text: {light["chat_text"]};
            --slic-chat-ph: {light["chat_ph"]};
            --slic-ask-bg: {_ask_colors(light)[0]};
            --slic-ask-fg: {_ask_colors(light)[1]};
            --slic-pill-bg: {light["pill_bg"]};
            --slic-pill-border: {light["pill_border"]};
            --slic-text: {light["text"]};
        }}
        header[data-testid="stHeader"] {{
            display: block !important;
            visibility: visible !important;
            position: sticky !important;
            top: 0 !important;
            height: {top_h} !important;
            min-height: {top_h} !important;
            background: transparent !important;
            border: none !important;
            z-index: 1000007 !important;
            transform: none !important;
            pointer-events: none !important;
        }}
        header[data-testid="stHeader"] [data-testid="stToolbar"],
        header[data-testid="stHeader"] [data-testid="stDecoration"],
        header[data-testid="stHeader"] [data-testid="stStatusWidget"],
        header[data-testid="stHeader"] .stAppDeployButton {{
            display: none !important;
        }}
        [data-testid="stMain"] .block-container,
        [data-testid="stMainBlockContainer"],
        div.block-container {{
            padding-top: 0 !important;
        }}
        [data-testid="stMain"] {{
            padding-top: 0 !important;
            margin-top: 0 !important;
        }}
        /* Dark mode: force ALL tab labels white (Streamlit defaults to black) */
        html[data-slic-theme="dark"] [data-testid="stTabs"] button,
        html[data-slic-theme="dark"] [data-testid="stTabs"] button *,
        html[data-slic-theme="dark"] [data-testid="stTabs"] [role="tab"],
        html[data-slic-theme="dark"] [data-testid="stTabs"] [role="tab"] *,
        html[data-slic-theme="dark"] [data-baseweb="tab"],
        html[data-slic-theme="dark"] [data-baseweb="tab"] *,
        html[data-slic-theme="dark"] [data-baseweb="tab-list"] button,
        html[data-slic-theme="dark"] [data-baseweb="tab-list"] button *,
        html[data-slic-theme="dark"] [data-testid="stMain"] [data-testid="stTabs"] p {{
            color: #FFFFFF !important;
            -webkit-text-fill-color: #FFFFFF !important;
            opacity: 1 !important;
        }}
        .slic-topbar {{
            position: fixed !important;
            top: 0 !important;
            left: {RAIL_OPEN} !important;
            right: 0 !important; /* full width — never inset when Knowledge base opens */
            width: auto !important;
            height: {"auto" if _portal_topbar_active() else "4.15rem"} !important;
            min-height: {top_h} !important;
            z-index: 1000008 !important;
            display: flex !important;
            visibility: visible !important;
            opacity: 1 !important;
            align-items: center !important;
            justify-content: {"stretch" if _portal_topbar_active() else "flex-end"} !important;
            gap: 0.5rem !important;
            padding: {"0.28rem 0.65rem" if _portal_topbar_active() else "0 0.85rem"} !important;
            margin: 0 !important;
            pointer-events: none;
            background: {t["bg"]} !important;
            border-bottom: 1px solid {t["top_rule"]} !important;
            box-sizing: border-box !important;
            transition: left 0.22s ease !important;
            transform: none !important;
            overflow: visible !important;
        }}
        .slic-portal-top-status {{
            flex: 1 1 auto !important;
            width: 100% !important;
            min-width: 0 !important;
            display: flex !important;
            flex-direction: column !important;
            gap: 0.28rem !important;
            pointer-events: none !important;
        }}
        .slic-portal-conn-row {{
            display: flex !important;
            flex-wrap: nowrap !important;
            align-items: center !important;
            justify-content: space-between !important;
            gap: 0.5rem !important;
            font-size: 0.78rem !important;
            font-weight: 600 !important;
            line-height: 1 !important;
            color: {t["text"]} !important;
            -webkit-text-fill-color: {t["text"]} !important;
        }}
        .slic-portal-conn {{
            display: inline-flex !important;
            align-items: center !important;
            gap: 0.35rem !important;
            color: {t["text"]} !important;
            -webkit-text-fill-color: {t["text"]} !important;
        }}
        .slic-portal-conn .dot {{
            width: 0.45rem !important;
            height: 0.45rem !important;
            border-radius: 50% !important;
            display: inline-block !important;
            flex-shrink: 0 !important;
        }}
        .slic-portal-conn.ok .dot {{ background: #22C55E !important; }}
        .slic-portal-conn.bad .dot {{ background: #EF4444 !important; }}
        .slic-portal-last {{
            color: {t["muted"]} !important;
            -webkit-text-fill-color: {t["muted"]} !important;
            font-weight: 500 !important;
            font-size: 0.72rem !important;
            white-space: nowrap !important;
        }}
        .slic-portal-last b {{
            color: {t["text"]} !important;
            -webkit-text-fill-color: {t["text"]} !important;
            font-weight: 600 !important;
        }}
        .slic-portal-top-tiles {{
            display: grid !important;
            grid-template-columns: repeat(4, minmax(0, 1fr)) !important;
            gap: 0.35rem !important;
        }}
        .slic-top-tile {{
            background: {t["panel"]} !important;
            border: 1px solid {t["border"]} !important;
            border-radius: 0.5rem !important;
            padding: 0.22rem 0.45rem !important;
            min-width: 0 !important;
            color: {t["text"]} !important;
            -webkit-text-fill-color: {t["text"]} !important;
        }}
        .slic-top-tile .label {{
            font-size: 0.62rem !important;
            color: {t["muted"]} !important;
            -webkit-text-fill-color: {t["muted"]} !important;
            font-weight: 500 !important;
            line-height: 1.1 !important;
        }}
        .slic-top-tile .value {{
            font-family: "Space Grotesk", Inter, sans-serif !important;
            font-size: 0.95rem !important;
            font-weight: 700 !important;
            color: {t["text"]} !important;
            -webkit-text-fill-color: {t["text"]} !important;
            line-height: 1.15 !important;
            margin-top: 0.05rem !important;
        }}
        .slic-top-tile .sub {{
            font-size: 0.58rem !important;
            color: {t["muted"]} !important;
            -webkit-text-fill-color: {t["muted"]} !important;
            margin-top: 0 !important;
            white-space: nowrap !important;
            overflow: hidden !important;
            text-overflow: ellipsis !important;
            line-height: 1.1 !important;
        }}
        @media (max-width: 900px) {{
            .slic-portal-top-tiles {{
                grid-template-columns: repeat(2, minmax(0, 1fr)) !important;
            }}
        }}
        /* Keep host wrappers from clipping the fixed header */
        [data-testid="stElementContainer"]:has(.slic-topbar),
        [data-testid="stElementContainer"]:has(.slic-topbar) [data-testid="stMarkdown"],
        [data-testid="stElementContainer"]:has(.slic-topbar) [data-testid="stMarkdownContainer"] {{
            overflow: visible !important;
            transform: none !important;
            filter: none !important;
            contain: none !important;
        }}
        /* KB expand/collapse must not move the top header */
        html:has(.st-key-slic_kb_rail) .slic-topbar,
        html.slic-kb-collapsed .slic-topbar {{
            right: 0 !important;
            top: 0 !important;
        }}
        html.slic-rail-collapsed .slic-topbar {{
            left: {RAIL_CLOSED} !important;
        }}
        .slic-topbar img {{
            width: auto;
            object-fit: contain;
            display: block;
            margin: 0 !important;
            pointer-events: none;
        }}
        .slic-topbar .slic-top-right {{
            height: 2.55rem !important;
            border-radius: 4px !important;
            margin-left: 0.95rem !important;
        }}
        .slic-fleet-status {{
            display: flex !important;
            align-items: center !important;
            gap: 0.85rem !important;
            margin-left: auto !important;
            margin-right: 0 !important;
            pointer-events: auto !important;
            color: {t["text"]} !important;
            font-size: 1rem !important;
            font-weight: 600 !important;
            letter-spacing: 0.01em !important;
            white-space: nowrap !important;
            line-height: 1 !important;
        }}
        .slic-fleet-status .slic-led-group,
        .slic-fleet-status .slic-fleet-dd-wrap {{
            display: inline-flex !important;
            align-items: center !important;
            gap: 0.5rem !important;
            margin: 0 !important;
            cursor: pointer !important;
        }}
        .slic-fleet-status .slic-led {{
            width: 0.85rem !important;
            height: 0.85rem !important;
            border-radius: 50% !important;
            display: inline-block !important;
            flex-shrink: 0 !important;
            box-sizing: border-box !important;
        }}
        .slic-fleet-status .slic-led-on {{
            background: #22c55e !important;
            box-shadow: 0 0 0 2px rgba(34, 197, 94, 0.28), 0 0 10px rgba(34, 197, 94, 0.9) !important;
        }}
        .slic-fleet-status .slic-led-off {{
            background: #ef4444 !important;
            box-shadow: 0 0 0 2px rgba(239, 68, 68, 0.28), 0 0 10px rgba(239, 68, 68, 0.9) !important;
        }}
        .slic-fleet-status .slic-led-dim {{
            opacity: 0.35 !important;
            box-shadow: none !important;
        }}
        .slic-fleet-status .slic-fleet-dd {{
            appearance: none !important;
            -webkit-appearance: none !important;
            background-color: {t["chat_bg"]} !important;
            color: {t["text"]} !important;
            border: 1px solid {t["chat_border"]} !important;
            border-radius: 8px !important;
            min-width: 9.5rem !important;
            max-width: 16rem !important;
            height: 2.45rem !important;
            padding: 0 2rem 0 0.75rem !important;
            font-size: 1rem !important;
            font-weight: 600 !important;
            line-height: 1.2 !important;
            cursor: pointer !important;
            pointer-events: auto !important;
            background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='8' viewBox='0 0 12 8'%3E%3Cpath fill='{t["text"].replace("#", "%23")}' d='M1 1l5 5 5-5'/%3E%3C/svg%3E") !important;
            background-repeat: no-repeat !important;
            background-position: right 0.7rem center !important;
            background-size: 0.7rem !important;
        }}
        .slic-fleet-status .slic-fleet-dd:disabled {{
            opacity: 0.45 !important;
            cursor: default !important;
        }}
        .slic-fleet-status .slic-fleet-dd:focus {{
            outline: 2px solid rgba(200, 16, 46, 0.45) !important;
            outline-offset: 1px !important;
        }}
        /* Page surfaces follow Light/Dark toggle */
        [data-testid="stAppViewContainer"],
        [data-testid="stMain"],
        .stApp,
        [data-testid="stMain"] .block-container {{
            background: {t["bg"]} !important;
            color: {t["text"]} !important;
        }}
        [data-testid="stMain"] h1,
        [data-testid="stMain"] h2,
        [data-testid="stMain"] h3,
        [data-testid="stMain"] .stMarkdown {{
            color: {t["text"]} !important;
        }}
        [data-testid="stMain"] [data-testid="stCaption"],
        [data-testid="stMain"] small {{
            color: {t["muted"]} !important;
        }}
        /* Chat answers: full-strength text in both themes (no faded stale look) */
        [data-testid="stApp"] [data-testid="stChatMessage"],
        [data-testid="stApp"] [data-testid="stChatMessage"] p,
        [data-testid="stApp"] [data-testid="stChatMessage"] li,
        [data-testid="stApp"] [data-testid="stChatMessage"] span,
        [data-testid="stApp"] [data-testid="stChatMessage"] strong,
        [data-testid="stApp"] [data-testid="stChatMessage"] em,
        [data-testid="stApp"] [data-testid="stChatMessage"] h1,
        [data-testid="stApp"] [data-testid="stChatMessage"] h2,
        [data-testid="stApp"] [data-testid="stChatMessage"] h3,
        [data-testid="stApp"] [data-testid="stChatMessage"] h4,
        [data-testid="stApp"] [data-testid="stChatMessage"] [data-testid="stMarkdownContainer"] {{
            color: {t["text"]} !important;
            -webkit-text-fill-color: {t["text"]} !important;
            opacity: 1 !important;
        }}
        [data-testid="stApp"] [data-testid="stChatMessage"] [data-testid="stCaptionContainer"],
        [data-testid="stApp"] [data-testid="stChatMessage"] [data-testid="stCaptionContainer"] p {{
            color: {t["muted"]} !important;
            -webkit-text-fill-color: {t["muted"]} !important;
        }}
        [data-testid="stApp"] [data-testid="stChatMessage"] code {{
            color: {t["text"]} !important;
        }}
        [data-testid="stApp"] [data-testid="stChatMessage"] {{
            background: transparent !important;
        }}
        [data-testid="stApp"] [data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) {{
            background: {t["chat_btn"]} !important;
            border-radius: 0.75rem !important;
        }}
        /* While a question is answered, Streamlit keeps the old home screen as faded "stale"
           copies under the new content. Hide those once the page has left home mode. */
        html:not(.slic-home-mode) [data-stale="true"]:has(.slic-home-logo),
        html:not(.slic-home-mode) [data-stale="true"]:has(.slic-home-title),
        html:not(.slic-home-mode) [data-stale="true"]:has([data-testid="stForm"]) {{
            display: none !important;
        }}
        /* Chat page has no stMain wrapper, and Streamlit's own theme can disagree with the app's
           Light/Dark toggle, so code chips, code blocks, expanders and ratings are painted here. */
        [data-testid="stApp"] [data-testid="stChatMessage"] :not(pre) > code {{
            background: {t["chat_btn"]} !important;
            color: {t["text"]} !important;
            -webkit-text-fill-color: {t["text"]} !important;
        }}
        [data-testid="stApp"] [data-testid="stChatMessage"] [data-testid="stCode"],
        [data-testid="stApp"] [data-testid="stChatMessage"] [data-testid="stCode"] pre {{
            background: {t["chat_bg"]} !important;
        }}
        [data-testid="stApp"] [data-testid="stChatMessage"] [data-testid="stCode"] *,
        [data-testid="stApp"] [data-testid="stChatMessage"] pre,
        [data-testid="stApp"] [data-testid="stChatMessage"] pre code {{
            color: {t["text"]} !important;
            -webkit-text-fill-color: {t["text"]} !important;
        }}
        [data-testid="stApp"] [data-testid="stChatMessage"] [data-testid="stExpander"] details,
        [data-testid="stApp"] [data-testid="stChatMessage"] [data-testid="stExpander"] summary {{
            background: {t["chat_bg"]} !important;
            border-color: {t["chat_border"]} !important;
        }}
        [data-testid="stApp"] [data-testid="stChatMessage"] [data-testid="stExpander"] summary *,
        [data-testid="stApp"] [data-testid="stChatMessage"] [data-testid="stExpander"] summary svg {{
            color: {t["text"]} !important;
            fill: {t["text"]} !important;
            -webkit-text-fill-color: {t["text"]} !important;
        }}
        /* Expanders outside chat (e.g. Tag Values > Recent changes): panel colours, readable header */
        [data-testid="stMain"] [data-testid="stExpander"] details,
        [data-testid="stMain"] [data-testid="stExpander"] summary {{
            background: {t["panel"]} !important;
            border-color: {t["border"]} !important;
        }}
        [data-testid="stMain"] [data-testid="stExpander"] summary *,
        [data-testid="stMain"] [data-testid="stExpander"] summary svg,
        [data-testid="stMain"] [data-testid="stExpander"] [data-testid="stMarkdownContainer"] p {{
            color: {t["text"]} !important;
            fill: {t["text"]} !important;
            -webkit-text-fill-color: {t["text"]} !important;
        }}
        [data-testid="stApp"] [data-testid="stChatMessage"] [data-testid="stFeedback"] button,
        [data-testid="stApp"] [data-testid="stChatMessage"] [data-testid="stFeedback"] svg {{
            color: {t["muted"]} !important;
            fill: {t["muted"]} !important;
        }}
        /* Question box under the chat: locked to the viewport bottom while messages scroll */
        [data-testid="stApp"] [data-testid="stBottom"],
        [data-testid="stApp"] [data-testid="stBottom"] > div {{
            background: {t["bg"]} !important;
        }}
        [data-testid="stBottom"] {{
            position: fixed !important;
            left: {RAIL_OPEN} !important;
            right: 0 !important;
            bottom: 0 !important;
            z-index: 1000005 !important;
            width: auto !important;
            transform: none !important;
            filter: none !important;
            background: {t["bg"]} !important;
            pointer-events: auto !important;
            transition: left 0.22s ease, right 0.22s ease !important;
            box-sizing: border-box !important;
        }}
        html.slic-rail-collapsed [data-testid="stBottom"] {{
            left: {RAIL_CLOSED} !important;
        }}
        /* Shrink composer when Knowledge base rail is present */
        html:has(.st-key-slic_kb_rail) [data-testid="stBottom"] {{
            right: {KB_OPEN} !important;
        }}
        html.slic-kb-collapsed:has(.st-key-slic_kb_rail) [data-testid="stBottom"] {{
            right: {KB_CLOSED} !important;
        }}
        html:has(.st-key-slic_kb_rail) .slic-ai-foot {{
            right: {KB_OPEN} !important;
        }}
        html.slic-kb-collapsed:has(.st-key-slic_kb_rail) .slic-ai-foot {{
            right: {KB_CLOSED} !important;
        }}
        [data-testid="stBottomBlockContainer"] {{
            background: {t["bg"]} !important;
            padding-top: 0.35rem !important;
            padding-bottom: 0.65rem !important;
            max-width: 100% !important;
            transform: none !important;
            box-sizing: border-box !important;
        }}
        /* Keep in-flow chat input hosts from leaving a second composer in the message list */
        [data-testid="stMain"] .st-key-slic_chat_pane [data-testid="stChatInput"] {{
            display: none !important;
        }}
        [data-testid="stApp"] [data-testid="stChatInput"] > div,
        [data-testid="stApp"] [data-testid="stChatInput"] > div:focus,
        [data-testid="stApp"] [data-testid="stChatInput"] > div:focus-within,
        [data-testid="stApp"] [data-testid="stChatInput"] > div:hover {{
            position: relative !important;
            background: {t["chat_bg"]} !important;
            border: 1px solid {t["chat_border"]} !important;
            border-radius: 0.7rem !important;
            box-shadow: none !important;
            outline: none !important;
            min-height: 5.75rem !important;
            height: auto !important;
            padding: 0.7rem 5.5rem 2.45rem 0.9rem !important;
            box-sizing: border-box !important;
            align-items: flex-start !important;
        }}
        [data-testid="stApp"] [data-testid="stChatInput"] textarea {{
            background: transparent !important;
            color: {t["chat_text"]} !important;
            -webkit-text-fill-color: {t["chat_text"]} !important;
            caret-color: {t["chat_text"]} !important;
            margin-top: 0 !important;
            padding-top: 0.1rem !important;
            min-height: 1.5rem !important;
        }}
        [data-testid="stApp"] [data-testid="stChatInput"] textarea::placeholder {{
            color: {t["chat_ph"]} !important;
            -webkit-text-fill-color: {t["chat_ph"]} !important;
        }}
        [data-testid="stApp"] [data-testid="stChatMessage"] [data-testid="stChatMessageAvatarUser"],
        [data-testid="stApp"] [data-testid="stChatMessage"] [data-testid="stChatMessageAvatarAssistant"] {{
            color: #FFFFFF !important;
        }}
        /* Status messages (success / warning / error / info): readable in both themes */
        html[data-slic-theme="dark"] [data-testid="stAlert"]:has([data-testid="stAlertContentSuccess"]),
        html[data-slic-theme="dark"] [data-testid="stAlert"]:has([data-testid="stAlertContentSuccess"]) [role="alert"],
        html[data-slic-theme="dark"] [data-testid="stAlertContainer"]:has([data-testid="stAlertContentSuccess"]) {{
            background: #123524 !important; background-color: #123524 !important; border-color: #2E7D4F !important;
        }}
        html[data-slic-theme="dark"] [data-testid="stAlert"]:has([data-testid="stAlertContentSuccess"]) {{
            border: 1px solid #2E7D4F !important; border-radius: 8px;
        }}
        html[data-slic-theme="dark"] [data-testid="stAlert"]:has([data-testid="stAlertContentWarning"]),
        html[data-slic-theme="dark"] [data-testid="stAlert"]:has([data-testid="stAlertContentWarning"]) [role="alert"],
        html[data-slic-theme="dark"] [data-testid="stAlertContainer"]:has([data-testid="stAlertContentWarning"]) {{
            background: #3D3010 !important; background-color: #3D3010 !important; border-color: #A8841F !important;
        }}
        html[data-slic-theme="dark"] [data-testid="stAlert"]:has([data-testid="stAlertContentWarning"]) {{
            border: 1px solid #A8841F !important; border-radius: 8px;
        }}
        html[data-slic-theme="dark"] [data-testid="stAlert"]:has([data-testid="stAlertContentError"]),
        html[data-slic-theme="dark"] [data-testid="stAlert"]:has([data-testid="stAlertContentError"]) [role="alert"],
        html[data-slic-theme="dark"] [data-testid="stAlertContainer"]:has([data-testid="stAlertContentError"]) {{
            background: #451B22 !important; background-color: #451B22 !important; border-color: #B8323F !important;
        }}
        html[data-slic-theme="dark"] [data-testid="stAlert"]:has([data-testid="stAlertContentError"]) {{
            border: 1px solid #B8323F !important; border-radius: 8px;
        }}
        html[data-slic-theme="dark"] [data-testid="stAlert"]:has([data-testid="stAlertContentInfo"]),
        html[data-slic-theme="dark"] [data-testid="stAlert"]:has([data-testid="stAlertContentInfo"]) [role="alert"],
        html[data-slic-theme="dark"] [data-testid="stAlertContainer"]:has([data-testid="stAlertContentInfo"]) {{
            background: #172C42 !important; background-color: #172C42 !important; border-color: #2F6DA8 !important;
        }}
        html[data-slic-theme="dark"] [data-testid="stAlert"]:has([data-testid="stAlertContentInfo"]) {{
            border: 1px solid #2F6DA8 !important; border-radius: 8px;
        }}
        html[data-slic-theme="dark"] [data-testid="stAlertContentSuccess"],
        html[data-slic-theme="dark"] [data-testid="stAlertContentSuccess"] * {{
            color: #BDF2D2 !important;
        }}
        html[data-slic-theme="dark"] [data-testid="stAlertContentWarning"],
        html[data-slic-theme="dark"] [data-testid="stAlertContentWarning"] * {{
            color: #FFE58F !important;
        }}
        html[data-slic-theme="dark"] [data-testid="stAlertContentError"],
        html[data-slic-theme="dark"] [data-testid="stAlertContentError"] * {{
            color: #FFC2C8 !important;
        }}
        html[data-slic-theme="dark"] [data-testid="stAlertContentInfo"],
        html[data-slic-theme="dark"] [data-testid="stAlertContentInfo"] * {{
            color: #C4DEFF !important;
        }}
        html[data-slic-theme="light"] [data-testid="stAlertContentSuccess"],
        html[data-slic-theme="light"] [data-testid="stAlertContentSuccess"] * {{ color: #0B5D2E !important; }}
        html[data-slic-theme="light"] [data-testid="stAlertContentWarning"],
        html[data-slic-theme="light"] [data-testid="stAlertContentWarning"] * {{ color: #6B4E00 !important; }}
        html[data-slic-theme="light"] [data-testid="stAlertContentError"],
        html[data-slic-theme="light"] [data-testid="stAlertContentError"] * {{ color: #8A1020 !important; }}
        html[data-slic-theme="light"] [data-testid="stAlertContentInfo"],
        html[data-slic-theme="light"] [data-testid="stAlertContentInfo"] * {{ color: #0B4A80 !important; }}
        /* Chart / form widgets: drop Streamlit red chips, follow Light/Dark */
        [data-testid="stMain"] [data-testid="stMultiSelect"] [data-baseweb="select"] > div,
        [data-testid="stMain"] [data-testid="stMultiSelect"] [data-baseweb="select"] > div:hover,
        [data-testid="stMain"] [data-testid="stMultiSelect"] [data-baseweb="select"] > div:focus-within,
        [data-testid="stMain"] [data-testid="stMultiSelectTagsContainer"],
        [data-testid="stMain"] [data-testid="stMultiSelect"] [data-rac][role="group"] {{
            background: {t["chat_bg"]} !important;
            background-color: {t["chat_bg"]} !important;
            border-color: {t["chat_border"]} !important;
            box-shadow: none !important;
        }}
        html[data-slic-theme="light"] [data-testid="stMain"] [data-testid="stMultiSelectTagsContainer],
        html[data-slic-theme="light"] [data-testid="stMain"] [data-testid="stMultiSelect"] [data-rac][role="group"],
        html[data-slic-theme="light"] [data-testid="stMain"] [data-testid="stMultiSelect"] [data-baseweb="select"] > div {{
            background: #FFFFFF !important;
            background-color: #FFFFFF !important;
            border-color: {light["chat_border"]} !important;
        }}
        html[data-slic-theme="dark"] [data-testid="stMain"] [data-testid="stMultiSelectTagsContainer],
        html[data-slic-theme="dark"] [data-testid="stMain"] [data-testid="stMultiSelect"] [data-rac][role="group"],
        html[data-slic-theme="dark"] [data-testid="stMain"] [data-testid="stMultiSelect"] [data-baseweb="select"] > div {{
            background: {dark["chat_bg"]} !important;
            background-color: {dark["chat_bg"]} !important;
            border-color: {dark["chat_border"]} !important;
        }}
        /* Selectboxes (Settings: Answer service, Sample log) follow Dark mode */
        html[data-slic-theme="dark"] [data-testid="stMain"] [data-testid="stSelectbox"] [data-baseweb="select"] > div {{
            background: {dark["chat_bg"]} !important;
            background-color: {dark["chat_bg"]} !important;
            border-color: {dark["chat_border"]} !important;
        }}
        html[data-slic-theme="dark"] [data-testid="stMain"] [data-testid="stSelectbox"] [data-baseweb="select"] div,
        html[data-slic-theme="dark"] [data-testid="stMain"] [data-testid="stSelectbox"] [data-baseweb="select"] span,
        html[data-slic-theme="dark"] [data-testid="stMain"] [data-testid="stSelectbox"] input {{
            color: {dark["chat_text"]} !important;
            -webkit-text-fill-color: {dark["chat_text"]} !important;
        }}
        html[data-slic-theme="dark"] [data-baseweb="popover"] [data-baseweb="menu"],
        html[data-slic-theme="dark"] [data-baseweb="popover"] [data-baseweb="menu"] ul,
        html[data-slic-theme="dark"] [data-baseweb="popover"] [role="option"] {{
            background: {dark["chat_bg"]} !important;
            background-color: {dark["chat_bg"]} !important;
            color: {dark["chat_text"]} !important;
        }}
        html[data-slic-theme="dark"] [data-baseweb="popover"] [role="option"][aria-selected="true"],
        html[data-slic-theme="dark"] [data-baseweb="popover"] [role="option"]:hover {{
            background: {dark["chat_btn"]} !important;
            background-color: {dark["chat_btn"]} !important;
        }}
        [data-testid="stMain"] [data-testid="stMultiSelectTagsContainer"] > span[role="group"] > span,
        [data-testid="stMain"] [data-testid="stMultiSelectTagsContainer"] span[tabindex],
        [data-testid="stMain"] [data-testid="stMultiSelect"] span[data-baseweb="tag"],
        [data-testid="stMain"] [data-testid="stMultiSelect"] [data-baseweb="tag"] {{
            background: {t["chat_btn"]} !important;
            background-color: {t["chat_btn"]} !important;
            border: 1px solid {t["chat_border"]} !important;
            color: {t["text"]} !important;
            box-shadow: none !important;
        }}
        html[data-slic-theme="light"] [data-testid="stMain"] [data-testid="stMultiSelectTagsContainer"] > span[role="group"] > span,
        html[data-slic-theme="light"] [data-testid="stMain"] [data-testid="stMultiSelectTagsContainer"] span[tabindex] {{
            background: {light["chat_btn"]} !important;
            background-color: {light["chat_btn"]} !important;
            border: 1px solid {light["chat_border"]} !important;
            color: {light["text"]} !important;
        }}
        html[data-slic-theme="dark"] [data-testid="stMain"] [data-testid="stMultiSelectTagsContainer"] > span[role="group"] > span,
        html[data-slic-theme="dark"] [data-testid="stMain"] [data-testid="stMultiSelectTagsContainer"] span[tabindex] {{
            background: {dark["chat_btn"]} !important;
            background-color: {dark["chat_btn"]} !important;
            border: 1px solid {dark["chat_border"]} !important;
            color: {dark["text"]} !important;
        }}
        [data-testid="stMain"] [data-testid="stMultiSelectTagsContainer"] > span[role="group"] > span span,
        [data-testid="stMain"] [data-testid="stMultiSelectTagsContainer"] span[tabindex] span,
        [data-testid="stMain"] [data-testid="stMultiSelect"] span[data-baseweb="tag"] span,
        [data-testid="stMain"] [data-testid="stMultiSelect"] [data-baseweb="tag"] span {{
            color: {t["text"]} !important;
            background: transparent !important;
        }}
        html[data-slic-theme="light"] [data-testid="stMain"] [data-testid="stMultiSelectTagsContainer"] span {{
            color: {light["text"]} !important;
        }}
        html[data-slic-theme="dark"] [data-testid="stMain"] [data-testid="stMultiSelectTagsContainer"] span {{
            color: {dark["text"]} !important;
        }}
        [data-testid="stMain"] [data-testid="stMultiSelectTagsContainer"] svg,
        [data-testid="stMain"] [data-testid="stMultiSelect"] span[data-baseweb="tag"] svg,
        [data-testid="stMain"] [data-testid="stMultiSelect"] [data-baseweb="tag"] svg {{
            fill: {t["muted"]} !important;
            color: {t["muted"]} !important;
        }}
        [data-testid="stMain"] label,
        [data-testid="stMain"] [data-testid="stWidgetLabel"],
        [data-testid="stMain"] [data-testid="stWidgetLabel"] *,
        [data-testid="stMain"] [data-testid="stWidgetLabel"] p,
        [data-testid="stMain"] [data-testid="stWidgetLabel"] span,
        [data-testid="stMain"] [data-testid="stWidgetLabel"] div,
        [data-testid="stMain"] [data-testid="stNumberInput"] label,
        [data-testid="stMain"] [data-testid="stNumberInput"] [data-testid="stWidgetLabel"],
        [data-testid="stMain"] [data-testid="stNumberInput"] [data-testid="stWidgetLabel"] *,
        [data-testid="stMain"] [data-testid="stDateInput"] [data-testid="stWidgetLabel"],
        [data-testid="stMain"] [data-testid="stDateInput"] [data-testid="stWidgetLabel"] *,
        [data-testid="stMain"] [data-testid="stTimeInput"] [data-testid="stWidgetLabel"],
        [data-testid="stMain"] [data-testid="stTimeInput"] [data-testid="stWidgetLabel"] *,
        [data-testid="stMain"] [data-testid="stMultiSelect"] [data-testid="stWidgetLabel"],
        [data-testid="stMain"] [data-testid="stMultiSelect"] [data-testid="stWidgetLabel"] *,
        [data-testid="stMain"] [data-testid="stSelectbox"] [data-testid="stWidgetLabel"],
        [data-testid="stMain"] [data-testid="stSelectbox"] [data-testid="stWidgetLabel"] * {{
            color: {t["text"]} !important;
            -webkit-text-fill-color: {t["text"]} !important;
            opacity: 1 !important;
        }}
        html[data-slic-theme="dark"] [data-testid="stMain"] label,
        html[data-slic-theme="dark"] [data-testid="stMain"] [data-testid="stWidgetLabel"],
        html[data-slic-theme="dark"] [data-testid="stMain"] [data-testid="stWidgetLabel"] *,
        html[data-slic-theme="dark"] [data-testid="stMain"] [data-testid="stWidgetLabel"] p,
        html[data-slic-theme="dark"] [data-testid="stMain"] [data-testid="stWidgetLabel"] span,
        html[data-slic-theme="dark"] [data-testid="stMain"] [data-testid="stNumberInput"] label,
        html[data-slic-theme="dark"] [data-testid="stMain"] [data-testid="stNumberInput"] [data-testid="stWidgetLabel"] *,
        html[data-slic-theme="dark"] [data-testid="stMain"] [data-testid="stMultiSelect"] [data-testid="stWidgetLabel"] * {{
            color: {dark["text"]} !important;
            -webkit-text-fill-color: {dark["text"]} !important;
            opacity: 1 !important;
        }}
        html[data-slic-theme="light"] [data-testid="stMain"] label,
        html[data-slic-theme="light"] [data-testid="stMain"] [data-testid="stWidgetLabel"],
        html[data-slic-theme="light"] [data-testid="stMain"] [data-testid="stWidgetLabel"] * {{
            color: {light["text"]} !important;
            -webkit-text-fill-color: {light["text"]} !important;
            opacity: 1 !important;
        }}
        [data-testid="stMain"] [data-testid="stDateInput"] input,
        [data-testid="stMain"] [data-testid="stTimeInput"] input,
        [data-testid="stMain"] [data-testid="stNumberInput"] input,
        [data-testid="stMain"] [data-testid="stTextInput"] input {{
            background: {t["chat_bg"]} !important;
            background-color: {t["chat_bg"]} !important;
            color: {t["chat_text"]} !important;
            -webkit-text-fill-color: {t["chat_text"]} !important;
            border-color: {t["chat_border"]} !important;
            caret-color: {t["chat_text"]} !important;
        }}
        /* Streamlit 1.67 date/time use react-aria segments, not plain inputs */
        [data-testid="stMain"] [data-testid="stDateInputField"],
        [data-testid="stMain"] [data-testid="stTimeInputTimeDisplay"],
        [data-testid="stMain"] [data-testid="stDateInput"] > div > div,
        [data-testid="stMain"] [data-testid="stTimeInput"] > div > div,
        [data-testid="stMain"] [data-testid="stNumberInput"] > div > div,
        [data-testid="stMain"] [data-testid="stDateInput"] [data-baseweb="input"],
        [data-testid="stMain"] [data-testid="stTimeInput"] [data-baseweb="input"],
        [data-testid="stMain"] [data-testid="stNumberInput"] [data-baseweb="input"],
        [data-testid="stMain"] [data-testid="stNumberInput"] [data-testid="stNumberInputContainer"] {{
            background: {t["chat_bg"]} !important;
            background-color: {t["chat_bg"]} !important;
            border-color: {t["chat_border"]} !important;
            color: {t["chat_text"]} !important;
            -webkit-text-fill-color: {t["chat_text"]} !important;
            box-shadow: none !important;
        }}
        [data-testid="stMain"] [data-testid="stDateInput"] .react-aria-DateField,
        [data-testid="stMain"] [data-testid="stDateInput"] .react-aria-DateField span,
        [data-testid="stMain"] [data-testid="stDateInputFieldsScroller"] span,
        [data-testid="stMain"] [data-testid="stDateInputField"] span,
        [data-testid="stMain"] [data-testid="stTimeInput"] span[role="spinbutton"],
        [data-testid="stMain"] [data-testid="stTimeInputTimeDisplay"] span,
        [data-testid="stMain"] [data-testid="stNumberInput"] input {{
            color: {t["chat_text"]} !important;
            -webkit-text-fill-color: {t["chat_text"]} !important;
            caret-color: {t["chat_text"]} !important;
            background: transparent !important;
        }}
        /* Segment selection uses theme primary (brand red) — force blue highlight */
        [data-testid="stMain"] [data-testid="stDateInput"] span[role="spinbutton"][data-focused],
        [data-testid="stMain"] [data-testid="stDateInput"] span[role="spinbutton"][data-selected],
        [data-testid="stMain"] [data-testid="stDateInput"] [data-rac][data-focused],
        [data-testid="stMain"] [data-testid="stDateInputField"] span[data-focused],
        [data-testid="stMain"] [data-testid="stDateInputField"] span[data-selected],
        [data-testid="stMain"] [data-testid="stTimeInput"] span[role="spinbutton"][data-focused],
        [data-testid="stMain"] [data-testid="stTimeInput"] span[role="spinbutton"][data-selected],
        [data-testid="stMain"] [data-testid="stTimeInput"] [data-rac][data-focused],
        [data-testid="stMain"] [data-testid="stTimeInputTimeDisplay"] span[data-focused],
        [data-testid="stMain"] [data-testid="stTimeInputTimeDisplay"] span[data-selected],
        [data-testid="stMain"] [data-testid="stDateInput"] span[role="spinbutton"]:focus,
        [data-testid="stMain"] [data-testid="stTimeInput"] span[role="spinbutton"]:focus {{
            background: #2563EB !important;
            background-color: #2563EB !important;
            color: #FFFFFF !important;
            -webkit-text-fill-color: #FFFFFF !important;
            border-radius: 0.2rem !important;
            outline: none !important;
            box-shadow: none !important;
        }}
        [data-testid="stMain"] [data-testid="stDateInput"] span[role="spinbutton"]::selection,
        [data-testid="stMain"] [data-testid="stTimeInput"] span[role="spinbutton"]::selection,
        [data-testid="stMain"] [data-testid="stDateInputField"] span::selection,
        [data-testid="stMain"] [data-testid="stTimeInputTimeDisplay"] span::selection {{
            background: #2563EB !important;
            color: #FFFFFF !important;
        }}
        /* Control icons (calendar, clear, chevron, steppers) — brand red via currentColor */
        [data-testid="stMain"] [data-testid="stDateInputCalendarButton"],
        [data-testid="stMain"] [data-testid="stDateInputCalendarButton"] svg,
        [data-testid="stMain"] button[aria-label="Choose date"],
        [data-testid="stMain"] button[aria-label="Choose date"] svg,
        [data-testid="stMain"] [data-testid="stNumberInput"] button,
        [data-testid="stMain"] [data-testid="stNumberInput"] button svg,
        [data-testid="stMain"] [data-testid="stMultiSelect"] button[aria-label="Clear all"],
        [data-testid="stMain"] [data-testid="stMultiSelect"] button[aria-label="Clear all"] svg,
        [data-testid="stMain"] [data-testid="stMultiSelect"] button[aria-label="Open"],
        [data-testid="stMain"] [data-testid="stMultiSelect"] button[aria-label="Open"] svg,
        [data-testid="stMain"] [data-testid="stMultiSelect"] button[aria-label="Close"],
        [data-testid="stMain"] [data-testid="stMultiSelect"] button[aria-label="Close"] svg {{
            color: {t["ask_btn_bg"]} !important;
            opacity: 1 !important;
        }}
        [data-testid="stMain"] [data-testid="stNumberInput"] button {{
            background: {t["chat_btn"]} !important;
            border-color: {t["chat_border"]} !important;
        }}
        [data-testid="stMain"] button[kind="primary"],
        [data-testid="stMain"] button[kind="primaryFormSubmit"],
        [data-testid="stMain"] .stButton > button[kind="primary"] {{
            background: {t["ask_btn_bg"]} !important;
            background-color: {t["ask_btn_bg"]} !important;
            color: {t["ask_btn_fg"]} !important;
            border: none !important;
            box-shadow: none !important;
        }}
        [data-testid="stMain"] button[kind="primary"]:hover,
        [data-testid="stMain"] .stButton > button[kind="primary"]:hover {{
            background: {t["ask_btn_bg"]} !important;
            background-color: {t["ask_btn_bg"]} !important;
            color: {t["ask_btn_fg"]} !important;
            opacity: 0.92 !important;
            border: none !important;
        }}
        /* Hide Streamlit form helper ("Press Enter to submit form") */
        [data-testid="InputInstructions"],
        [data-testid="stForm"] [data-testid="stWidgetLabel"] {{
            display: none !important;
        }}
        /* Leave room above the locked bottom composer so the last message isn't hidden */
        .st-key-slic_chat_pane {{
            padding-bottom: 9.5rem !important;
        }}
        [data-testid="stChatInput"] {{
            background: transparent !important;
        }}
        [data-testid="stChatInput"] > div,
        [data-testid="stChatInput"] > div:focus,
        [data-testid="stChatInput"] > div:focus-within,
        [data-testid="stChatInput"] > div:hover {{
            position: relative !important;
            background: {t["chat_bg"]} !important;
            border: 1px solid {t["chat_border"]} !important;
            border-radius: 0.7rem !important;
            box-shadow: none !important;
            outline: none !important;
            min-height: 5.75rem !important;
            height: auto !important;
            padding: 0.7rem 5.5rem 2.45rem 0.9rem !important;
            box-sizing: border-box !important;
            align-items: flex-start !important;
        }}
        [data-testid="stChatInput"] textarea,
        [data-testid="stChatInput"] textarea:focus,
        [data-testid="stChatInput"] [contenteditable="true"],
        [data-testid="stChatInput"] [contenteditable="true"]:focus {{
            color: {t["chat_text"]} !important;
            caret-color: {t["chat_text"]} !important;
            background: transparent !important;
            box-shadow: none !important;
            outline: none !important;
        }}
        [data-testid="stChatInput"] textarea::placeholder {{
            color: {t["chat_ph"]} !important;
            opacity: 1 !important;
        }}
        [data-testid="stChatInput"] button {{
            position: absolute !important;
            right: 0.55rem !important;
            bottom: 0.4rem !important;
            background: {t["ask_btn_bg"]} !important;
            border: none !important;
            color: {t["ask_btn_fg"]} !important;
            z-index: 5 !important;
        }}
        /* Voice placeholder — bottom row, left of send */
        .slic-voice-btn {{
            position: absolute !important;
            right: 2.85rem !important;
            bottom: 0.4rem !important;
            width: 2rem !important;
            height: 2rem !important;
            min-width: 2rem !important;
            min-height: 2rem !important;
            padding: 0 !important;
            margin: 0 !important;
            border: none !important;
            border-radius: 0.45rem !important;
            background: {t["chat_btn"]} !important;
            color: {t["chat_text"]} !important;
            display: inline-flex !important;
            align-items: center !important;
            justify-content: center !important;
            cursor: pointer !important;
            z-index: 6 !important;
            box-shadow: none !important;
            line-height: 1 !important;
        }}
        .slic-voice-btn:hover {{
            filter: brightness(1.08);
        }}
        .slic-voice-btn:active {{
            filter: brightness(0.96);
        }}
        .slic-voice-btn svg {{
            width: 1.05rem !important;
            height: 1.05rem !important;
            fill: currentColor !important;
            display: block !important;
        }}
        .slic-voice-toast {{
            position: fixed !important;
            left: 50% !important;
            bottom: 7.5rem !important;
            transform: translateX(-50%) !important;
            z-index: 1000020 !important;
            background: {t["chat_btn"]} !important;
            color: {t["text"]} !important;
            border: 1px solid {t["chat_border"]} !important;
            border-radius: 0.5rem !important;
            padding: 0.45rem 0.85rem !important;
            font-size: 0.85rem !important;
            font-weight: 600 !important;
            pointer-events: none !important;
            opacity: 0;
            transition: opacity 0.18s ease !important;
        }}
        .slic-voice-toast.slic-voice-toast-show {{
            opacity: 1 !important;
        }}
        /* Cursor-style Answer mode pill — bottom-left inside the composer */
        .st-key-slic_mode_pill,
        .st-key-slic_mode_pill_home,
        .st-key-slic_chat_answer_mode,
        .st-key-slic_home_answer_mode {{
            width: fit-content !important;
            max-width: 15.5rem !important;
            min-width: 0 !important;
            flex: 0 0 auto !important;
            margin: 0 !important;
            padding: 0 !important;
            background: transparent !important;
        }}
        .st-key-slic_chat_answer_mode {{
            position: fixed !important;
            z-index: 1000004 !important;
            pointer-events: auto !important;
            bottom: auto !important;
        }}
        .st-key-slic_mode_pill [data-testid="stElementContainer"],
        .st-key-slic_mode_pill_home [data-testid="stElementContainer"],
        .st-key-slic_chat_answer_mode [data-testid="stElementContainer"],
        .st-key-slic_home_answer_mode [data-testid="stElementContainer"],
        .st-key-slic_mode_pill [data-testid="stVerticalBlock"],
        .st-key-slic_mode_pill_home [data-testid="stVerticalBlock"],
        .st-key-slic_chat_answer_mode [data-testid="stVerticalBlock"],
        .st-key-slic_home_answer_mode [data-testid="stVerticalBlock"],
        .st-key-slic_mode_pill [data-testid="stPopover"],
        .st-key-slic_mode_pill_home [data-testid="stPopover"],
        .st-key-slic_chat_answer_mode [data-testid="stPopover"],
        .st-key-slic_home_answer_mode [data-testid="stPopover"] {{
            width: fit-content !important;
            max-width: 15.5rem !important;
            min-width: 0 !important;
        }}
        .st-key-slic_mode_pill [data-testid="stPopoverButton"],
        .st-key-slic_mode_pill_home [data-testid="stPopoverButton"],
        .st-key-slic_chat_answer_mode [data-testid="stPopoverButton"],
        .st-key-slic_home_answer_mode [data-testid="stPopoverButton"] {{
            width: auto !important;
            min-height: 1.7rem !important;
            height: 1.7rem !important;
            border-radius: 999px !important;
            padding: 0 0.55rem 0 0.75rem !important;
            background: {"#4A4A4A" if theme_type() == "dark" else "#FFFFFF"} !important;
            border: 1px solid {"#D0D0D0" if theme_type() == "dark" else "#111111"} !important;
            color: {"#FFFFFF" if theme_type() == "dark" else "#111111"} !important;
            font-size: 0.82rem !important;
            font-weight: 600 !important;
            box-shadow: none !important;
            line-height: 1.2 !important;
        }}
        /* Open mode menu — compact panel, white labels */
        [data-testid="stPopoverBody"] {{
            background: {"#3A3A3A" if theme_type() == "dark" else "#FFFEF8"} !important;
            background-color: {"#3A3A3A" if theme_type() == "dark" else "#FFFEF8"} !important;
            border: 1px solid {"#E6E6E6" if theme_type() == "dark" else "#111111"} !important;
            border-radius: 0.45rem !important;
            box-shadow: 0 8px 20px rgba(0,0,0,0.5) !important;
            color: {"#FFFFFF" if theme_type() == "dark" else "#111111"} !important;
            width: max-content !important;
            min-width: 0 !important;
            max-width: 14.5rem !important;
            padding: 0.2rem !important;
            overflow: hidden !important;
        }}
        [data-testid="stPopoverBody"] [data-testid="stVerticalBlock"],
        [data-testid="stPopoverBody"] [data-testid="stElementContainer"],
        [data-testid="stPopoverBody"] .stButton {{
            width: 100% !important;
            min-width: 0 !important;
            gap: 0.15rem !important;
            margin: 0 !important;
            padding: 0 !important;
        }}
        [data-testid="stPopoverBody"] [data-testid="stMarkdownContainer"] p,
        [data-testid="stPopoverBody"] button,
        [data-testid="stPopoverBody"] button p {{
            color: {"#FFFFFF" if theme_type() == "dark" else "#111111"} !important;
            -webkit-text-fill-color: {"#FFFFFF" if theme_type() == "dark" else "#111111"} !important;
            font-size: 0.82rem !important;
            font-weight: 600 !important;
            opacity: 1 !important;
        }}
        [data-testid="stPopoverBody"] .stButton button,
        [data-testid="stPopoverBody"] button {{
            width: 100% !important;
            min-height: 1.55rem !important;
            height: 1.55rem !important;
            border: none !important;
            border-radius: 0.35rem !important;
            background: transparent !important;
            box-shadow: none !important;
            justify-content: flex-start !important;
            padding: 0.15rem 0.45rem !important;
        }}
        [data-testid="stPopoverButton"],
        [data-testid="stPopoverButton"] *,
        [data-testid="stPopoverBody"] button,
        [data-testid="stPopoverBody"] button * {{
            color: {"#FFFFFF" if theme_type() == "dark" else "#111111"} !important;
            -webkit-text-fill-color: {"#FFFFFF" if theme_type() == "dark" else "#111111"} !important;
        }}
        [data-testid="stPopoverBody"] button[kind="primary"],
        [data-testid="stPopoverBody"] button[kind="secondary"],
        [data-testid="stMain"] [data-testid="stPopoverBody"] button[kind="primary"],
        [data-testid="stMain"] [data-testid="stPopoverBody"] button[kind="secondary"] {{
            background: {"#5A5A5A" if theme_type() == "dark" else "#E4DFD2"} !important;
            background-color: {"#5A5A5A" if theme_type() == "dark" else "#E4DFD2"} !important;
            color: {"#FFFFFF" if theme_type() == "dark" else "#111111"} !important;
            -webkit-text-fill-color: {"#FFFFFF" if theme_type() == "dark" else "#111111"} !important;
        }}
        .st-key-slic_mode_pill [data-testid="stPopoverButton"],
        .st-key-slic_mode_pill [data-testid="stPopoverButton"] p,
        .st-key-slic_mode_pill [data-testid="stPopoverButton"] span,
        .st-key-slic_mode_pill_home [data-testid="stPopoverButton"],
        .st-key-slic_mode_pill_home [data-testid="stPopoverButton"] p,
        .st-key-slic_mode_pill_home [data-testid="stPopoverButton"] span,
        .st-key-slic_chat_answer_mode [data-testid="stPopoverButton"],
        .st-key-slic_chat_answer_mode [data-testid="stPopoverButton"] p,
        .st-key-slic_chat_answer_mode [data-testid="stPopoverButton"] span,
        .st-key-slic_home_answer_mode [data-testid="stPopoverButton"],
        .st-key-slic_home_answer_mode [data-testid="stPopoverButton"] p,
        .st-key-slic_home_answer_mode [data-testid="stPopoverButton"] span {{
            font-size: 0.82rem !important;
            color: {"#FFFFFF" if theme_type() == "dark" else "#111111"} !important;
            -webkit-text-fill-color: {"#FFFFFF" if theme_type() == "dark" else "#111111"} !important;
        }}
        .st-key-slic_mode_pill [data-testid="stPopoverButton"] svg,
        .st-key-slic_mode_pill_home [data-testid="stPopoverButton"] svg,
        .st-key-slic_chat_answer_mode [data-testid="stPopoverButton"] svg,
        .st-key-slic_home_answer_mode [data-testid="stPopoverButton"] svg {{
            color: {"#FFFFFF" if theme_type() == "dark" else "#111111"} !important;
            fill: {"#FFFFFF" if theme_type() == "dark" else "#111111"} !important;
        }}
        .st-key-slic_home_answer_mode {{
            margin: 0.45rem auto 0 auto !important;
        }}
        [data-testid="stChatInput"] > div > .st-key-slic_chat_answer_mode,
        [data-testid="stChatInput"] > div > .st-key-slic_mode_pill {{
            position: absolute !important;
            left: 0.55rem !important;
            bottom: 0.42rem !important;
            margin: 0 !important;
            width: fit-content !important;
        }}
        .slic-ai-foot {{
            position: fixed !important;
            left: {RAIL_OPEN} !important;
            right: 0 !important;
            bottom: 0 !important;
            z-index: 1000006 !important;
            min-height: 2.75rem;
            display: flex !important;
            align-items: center !important;
            justify-content: center !important;
            padding: 0.55rem 1rem !important;
            box-sizing: border-box !important;
            background: #C8102E !important;
            border-top: none !important;
            color: #FFFFFF !important;
            font-size: 0.95rem !important;
            font-weight: 600 !important;
            text-align: center !important;
            pointer-events: none;
            transition: left 0.22s ease !important;
        }}
        html.slic-rail-collapsed .slic-ai-foot {{
            left: {RAIL_CLOSED} !important;
        }}
        /* ChatGPT-style empty home: centered logo → title → pill ask → tips */
        html.slic-home-mode [data-testid="stBottom"] {{
            display: none !important;
        }}
        html.slic-home-mode [data-testid="stMain"] .block-container {{
            min-height: calc(100vh - 3.5rem) !important;
            padding-bottom: 4rem !important;
            display: flex !important;
            flex-direction: column !important;
            justify-content: center !important;
        }}
        /* Full-res PNG, width-only scale (height:auto) so it stays sharp */
        .slic-home-logo {{
            display: block !important;
            margin: 0.25rem auto 1.1rem auto !important;
            width: min(14rem, 48vw) !important;
            max-width: min(14rem, 48vw) !important;
            height: auto !important;
            max-height: none !important;
            min-height: 0 !important;
            aspect-ratio: 1024 / 341 !important;
            object-fit: contain !important;
            object-position: center center !important;
            image-rendering: auto !important;
            background: transparent !important;
            overflow: visible !important;
        }}
        html.slic-home-mode [data-testid="stMain"] [data-testid="stElementContainer"]:has(.slic-home-logo) {{
            width: 100% !important;
            display: flex !important;
            justify-content: center !important;
            overflow: visible !important;
        }}
        html.slic-home-mode [data-testid="stMain"] [data-testid="stElementContainer"]:has(.slic-home-logo) img {{
            width: min(14rem, 48vw) !important;
            max-width: min(14rem, 48vw) !important;
            height: auto !important;
            max-height: none !important;
            object-fit: contain !important;
            image-rendering: auto !important;
        }}
        .slic-home-title {{
            text-align: center;
            font-size: clamp(1.45rem, 2.4vw, 1.85rem);
            font-weight: 600;
            letter-spacing: -0.02em;
            margin: 0 0 1.35rem 0;
            color: {t["text"]} !important;
        }}
        .slic-home-sub {{
            display: none;
        }}
        /* One ChatGPT-style pill: form shell holds field + Ask together.
           Keep the same colors when focused — no white flash / glow. */
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"],
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"]:focus,
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"]:focus-within,
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"]:hover {{
            border: 1px solid var(--slic-chat-border) !important;
            background: var(--slic-chat-bg) !important;
            background-color: var(--slic-chat-bg) !important;
            border-radius: 999px !important;
            padding: 0.35rem 0.35rem 0.35rem 0.85rem !important;
            box-shadow: none !important;
            outline: none !important;
            overflow: hidden !important;
            color-scheme: inherit !important;
        }}
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] > form,
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] [data-testid="stForm"] {{
            background: transparent !important;
            border: none !important;
            padding: 0 !important;
            margin: 0 !important;
        }}
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] [data-testid="stHorizontalBlock"] {{
            align-items: center !important;
            gap: 0.4rem !important;
            margin: 0 !important;
        }}
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] [data-testid="stColumn"] {{
            display: flex !important;
            flex-direction: column !important;
            justify-content: center !important;
            align-items: stretch !important;
            padding: 0 !important;
        }}
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] [data-testid="stElementContainer"],
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] [data-testid="stVerticalBlock"] {{
            background: transparent !important;
            border: none !important;
            box-shadow: none !important;
            gap: 0 !important;
        }}
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stTextInput"],
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stTextInput"]:focus-within,
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stTextInput"] .react-aria-TextField,
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stTextInput"] .react-aria-TextField:focus-within {{
            margin: 0 !important;
            background: transparent !important;
            background-color: transparent !important;
            border: none !important;
            box-shadow: none !important;
            outline: none !important;
            height: 2.65rem !important;
            min-height: 2.65rem !important;
        }}
        html.slic-home-mode [data-testid="stMain"] [data-testid="stTextInputRootElement"],
        html.slic-home-mode [data-testid="stMain"] [data-testid="stTextInputRootElement"]:focus,
        html.slic-home-mode [data-testid="stMain"] [data-testid="stTextInputRootElement"]:focus-within,
        html.slic-home-mode [data-testid="stMain"] [data-testid="stTextInputRootElement"]:hover {{
            background: transparent !important;
            background-color: transparent !important;
            border: none !important;
            border-color: transparent !important;
            border-radius: 0 !important;
            overflow: hidden !important;
            box-shadow: none !important;
            outline: none !important;
            height: 2.65rem !important;
            min-height: 2.65rem !important;
            max-height: 2.65rem !important;
            display: flex !important;
            align-items: center !important;
        }}
        html.slic-home-mode [data-testid="stMain"] [data-testid="stTextInputField"],
        html.slic-home-mode [data-testid="stMain"] [data-testid="stTextInputField"]:focus,
        html.slic-home-mode [data-testid="stMain"] [data-testid="stTextInputField"]:focus-visible,
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stTextInput"] input,
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stTextInput"] input:focus,
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stTextInput"] input:focus-visible {{
            height: 2.65rem !important;
            min-height: 2.65rem !important;
            max-height: 2.65rem !important;
            border-radius: 0 !important;
            background: transparent !important;
            background-color: transparent !important;
            border: none !important;
            color: var(--slic-chat-text) !important;
            caret-color: var(--slic-chat-text) !important;
            -webkit-text-fill-color: var(--slic-chat-text) !important;
            padding: 0 0.35rem 0 0 !important;
            font-size: 1rem !important;
            line-height: 2.65rem !important;
            box-shadow: none !important;
            margin: 0 !important;
            outline: none !important;
            outline-offset: 0 !important;
            color-scheme: inherit !important;
        }}
        html.slic-home-mode [data-testid="stMain"] [data-testid="stTextInputField"]::placeholder,
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stTextInput"] input::placeholder {{
            color: var(--slic-chat-ph) !important;
            -webkit-text-fill-color: var(--slic-chat-ph) !important;
            opacity: 1 !important;
        }}
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] .stFormSubmitButton {{
            margin: 0 !important;
            width: 100% !important;
            min-width: 4.75rem !important;
            height: 2.65rem !important;
            min-height: 2.65rem !important;
            background: transparent !important;
            display: flex !important;
            align-items: center !important;
        }}
        /* Ask: SLIC red base; slightly brighter on hover (no Streamlit white flash) */
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] button[kind="primaryFormSubmit"],
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] button[kind="secondaryFormSubmit"],
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] button[kind="tertiaryFormSubmit"],
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] button[type="submit"],
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] .stFormSubmitButton > button,
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] .stFormSubmitButton > button:focus,
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] .stFormSubmitButton > button:focus-visible,
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] .stFormSubmitButton > button:active,
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] .stFormSubmitButton > button:disabled {{
            min-height: 2.65rem !important;
            height: 2.65rem !important;
            max-height: 2.65rem !important;
            min-width: 4.75rem !important;
            margin: 0 !important;
            padding: 0 1.1rem !important;
            border-radius: 999px !important;
            background: #C8102E !important;
            background-color: #C8102E !important;
            color: #FFFFFF !important;
            border: none !important;
            font-weight: 600 !important;
            width: 100% !important;
            box-shadow: none !important;
            outline: none !important;
            line-height: 1 !important;
            overflow: visible !important;
            display: inline-flex !important;
            align-items: center !important;
            justify-content: center !important;
            transition: background-color 0.15s ease, filter 0.15s ease !important;
            animation: none !important;
            filter: none !important;
            opacity: 1 !important;
            transform: none !important;
        }}
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] .stFormSubmitButton > button:hover,
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] button[kind="primaryFormSubmit"]:hover,
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] button[kind="tertiaryFormSubmit"]:hover,
        html[data-slic-theme="light"].slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] .stFormSubmitButton > button:hover,
        html[data-slic-theme="dark"].slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] .stFormSubmitButton > button:hover {{
            background: #E10600 !important;
            background-color: #E10600 !important;
            color: #FFFFFF !important;
            border: none !important;
            filter: brightness(1.06) !important;
        }}
        html[data-slic-theme="light"].slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] .stFormSubmitButton > button,
        html[data-slic-theme="light"].slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] .stFormSubmitButton > button:focus,
        html[data-slic-theme="light"].slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] .stFormSubmitButton > button:active,
        html[data-slic-theme="dark"].slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] .stFormSubmitButton > button,
        html[data-slic-theme="dark"].slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] .stFormSubmitButton > button:focus,
        html[data-slic-theme="dark"].slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] .stFormSubmitButton > button:active,
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] button[kind="primaryFormSubmit"],
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] button[kind="tertiaryFormSubmit"] {{
            background: #C8102E !important;
            background-color: #C8102E !important;
            color: #FFFFFF !important;
            border: none !important;
        }}
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] .stFormSubmitButton > button p,
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] .stFormSubmitButton > button span,
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] .stFormSubmitButton > button:hover p,
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] .stFormSubmitButton > button:hover span,
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] button[type="submit"] p,
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] button[type="submit"] span {{
            color: var(--slic-ask-fg) !important;
            opacity: 1 !important;
            white-space: nowrap !important;
            overflow: visible !important;
            font-weight: 600 !important;
            transition: none !important;
        }}
        html[data-slic-theme="light"].slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] .stFormSubmitButton > button p,
        html[data-slic-theme="light"].slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] .stFormSubmitButton > button span {{
            color: {light["ask_btn_fg"]} !important;
        }}
        html[data-slic-theme="dark"].slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] .stFormSubmitButton > button p,
        html[data-slic-theme="dark"].slic-home-mode [data-testid="stMain"] div[data-testid="stForm"] .stFormSubmitButton > button span {{
            color: {dark["ask_btn_fg"]} !important;
        }}
        /* Tip questions only (not Knowledge base / other main buttons) */
        html.slic-home-mode [data-testid="stMain"] .st-key-slic_home_pane .stButton > button,
        html.slic-home-mode [data-testid="stMain"] .st-key-slic_home_pane .stButton > button:hover,
        html.slic-home-mode [data-testid="stMain"] .st-key-slic_home_pane .stButton > button:focus,
        html.slic-home-mode [data-testid="stMain"] .st-key-slic_home_pane .stButton > button:focus-visible,
        html.slic-home-mode [data-testid="stMain"] .st-key-slic_home_pane .stButton > button:active {{
            border-radius: 1.1rem !important;
            background: var(--slic-pill-bg) !important;
            background-color: var(--slic-pill-bg) !important;
            border: 1px solid var(--slic-pill-border) !important;
            color: var(--slic-text) !important;
            font-weight: 500 !important;
            min-height: 2.35rem !important;
            height: auto !important;
            max-height: none !important;
            box-shadow: none !important;
            outline: none !important;
            white-space: normal !important;
            overflow: visible !important;
            text-align: left !important;
            align-items: flex-start !important;
            padding: 0.7rem 0.95rem !important;
            line-height: 1.35 !important;
        }}
        html.slic-home-mode [data-testid="stMain"] .st-key-slic_home_pane .stButton > button p,
        html.slic-home-mode [data-testid="stMain"] .st-key-slic_home_pane .stButton > button span,
        html.slic-home-mode [data-testid="stMain"] .st-key-slic_home_pane .stButton > button:hover p,
        html.slic-home-mode [data-testid="stMain"] .st-key-slic_home_pane .stButton > button:hover span {{
            color: var(--slic-text) !important;
            white-space: normal !important;
            overflow: visible !important;
            text-overflow: unset !important;
            word-break: break-word !important;
            line-height: 1.35 !important;
            margin: 0 !important;
        }}
        html.slic-home-mode [data-testid="stMain"] .st-key-slic_home_pane .stButton {{
            height: auto !important;
        }}
        /* Home centering */
        html.slic-home-mode [data-testid="stMain"] .st-key-slic_home_pane {{
            min-height: calc(100vh - 6rem) !important;
            display: flex !important;
            flex-direction: column !important;
            justify-content: center !important;
        }}
        /* Browser autofill can flash yellow/white — lock it to theme */
        html.slic-home-mode [data-testid="stMain"] [data-testid="stTextInputField"]:-webkit-autofill,
        html.slic-home-mode [data-testid="stMain"] [data-testid="stTextInputField"]:-webkit-autofill:hover,
        html.slic-home-mode [data-testid="stMain"] [data-testid="stTextInputField"]:-webkit-autofill:focus,
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stTextInput"] input:-webkit-autofill,
        html.slic-home-mode [data-testid="stMain"] div[data-testid="stTextInput"] input:-webkit-autofill:focus {{
            -webkit-text-fill-color: var(--slic-chat-text) !important;
            caret-color: var(--slic-chat-text) !important;
            box-shadow: 0 0 0 1000px var(--slic-chat-bg) inset !important;
            transition: background-color 99999s ease-out !important;
        }}
        </style>
        {"" if _portal_no_header() else f'''<div class="slic-topbar">
          {status_html}
          {logo_html}
        </div>'''}
        """,
        unsafe_allow_html=True,
    )
    st.html(
        f"""
        <script>
        document.documentElement.setAttribute("data-slic-theme","{kind}");
        (function () {{
          // Streamlit's own widgets theme defaults to the OS/browser setting; pin it to ours.
          try {{
            const key = "stActiveTheme-" + window.location.pathname + "-v2";
            const want = JSON.stringify("{"Dark" if kind == "dark" else "Light"}");
            if (window.localStorage.getItem(key) !== want) {{
              window.localStorage.setItem(key, want);
              const n = Number(window.sessionStorage.getItem("slicThemeSync") || 0);
              if (n < 2) {{
                window.sessionStorage.setItem("slicThemeSync", String(n + 1));
                window.location.reload();
              }}
            }} else {{
              window.sessionStorage.removeItem("slicThemeSync");
            }}
          }} catch (e) {{}}
        }})();
        (function () {{
          // Style-only pin — never reparent Streamlit nodes (that crashes React removeChild).
          // If a transformed ancestor still breaks viewport-fixed, paint a body-level clone.
          const pinTopHeader = () => {{
            const bar = document.querySelector(".slic-topbar");
            const fleet = document.querySelector(".st-key-slic_top_fleet");
            const side = document.querySelector('section[data-testid="stSidebar"], [data-testid="stSidebar"]');
            const left = side ? Math.max(0, side.getBoundingClientRect().right) : 0;
            let mirror = document.getElementById("slic-topbar-mirror");
            if (!mirror) {{
              mirror = document.createElement("div");
              mirror.id = "slic-topbar-mirror";
              mirror.setAttribute("aria-hidden", "true");
              document.body.appendChild(mirror);
            }}
            if (!bar) {{
              mirror.style.setProperty("display", "none", "important");
              mirror.innerHTML = "";
            }}
            if (bar) {{
              const portalHdr = {portal_hdr};
              const topH = "{top_h}";
              bar.style.setProperty("position", "fixed", "important");
              bar.style.setProperty("top", "0px", "important");
              bar.style.setProperty("left", left + "px", "important");
              bar.style.setProperty("right", "0px", "important");
              bar.style.setProperty("width", "auto", "important");
              bar.style.setProperty("height", portalHdr ? "auto" : "4.15rem", "important");
              bar.style.setProperty("min-height", topH, "important");
              bar.style.setProperty("z-index", "1000008", "important");
              bar.style.setProperty("transform", "none", "important");
              bar.style.setProperty("visibility", "visible", "important");
              bar.style.setProperty("opacity", "1", "important");
              bar.style.setProperty("display", "flex", "important");
              // Clear transform/filter on local wrappers only (not stMain — that would break scroll).
              let node = bar.parentElement;
              for (let i = 0; i < 8 && node && node !== document.body; i++) {{
                const tid = node.getAttribute && (node.getAttribute("data-testid") || "");
                if (tid === "stMain" || tid === "stAppViewContainer" || node.classList.contains("stApp")) {{
                  break;
                }}
                node.style.setProperty("transform", "none", "important");
                node.style.setProperty("filter", "none", "important");
                node.style.setProperty("perspective", "none", "important");
                node.style.setProperty("contain", "none", "important");
                if (tid === "stElementContainer" || tid === "stMarkdown" || tid === "stMarkdownContainer"
                    || tid === "stVerticalBlock" || tid === "element-container") {{
                  node.style.setProperty("overflow", "visible", "important");
                }}
                node = node.parentElement;
              }}
              // Always paint a body-level mirror so the header never vanishes behind Streamlit clip.
              const cs = window.getComputedStyle(bar);
              const img = bar.querySelector(".slic-top-right");
              const measured = Math.max(bar.getBoundingClientRect().height || 0, parseFloat(topH) * 16 || 66);
              mirror.style.cssText = [
                "position:fixed", "top:0", "left:" + left + "px", "right:0",
                "height:" + (portalHdr ? measured + "px" : "4.15rem"),
                "z-index:1000008", "display:flex",
                "align-items:center",
                "justify-content:" + (portalHdr ? "stretch" : "flex-end"),
                "gap:0.5rem",
                "padding:" + (portalHdr ? "0.28rem 0.65rem" : "0 0.85rem"),
                "box-sizing:border-box",
                "pointer-events:none",
                "background:" + (cs.backgroundColor || "#0e1117"),
                "border-bottom:1px solid " + (cs.borderBottomColor || "#333"),
              ].join(";") + ";";
              if (portalHdr) {{
                mirror.innerHTML = bar.innerHTML;
              }} else if (img && img.getAttribute("src")) {{
                const logoImg = document.createElement("img");
                logoImg.src = img.getAttribute("src");
                logoImg.alt = "ECS RIG";
                logoImg.style.cssText = "height:2.55rem;border-radius:4px;margin-left:0.95rem;display:block;";
                mirror.replaceChildren(logoImg);
              }}
              // Hide the in-tree copy; mirror is the visible static header.
              bar.style.setProperty("opacity", "0", "important");
              bar.style.setProperty("pointer-events", "none", "important");
            }}
            if (fleet) {{
              const logo = mirror && mirror.querySelector("img");
              const logoW = logo ? Math.ceil(logo.getBoundingClientRect().width + 20) : 132;
              fleet.style.setProperty("position", "fixed", "important");
              fleet.style.setProperty("top", "0.85rem", "important");
              fleet.style.setProperty("right", logoW + "px", "important");
              fleet.style.setProperty("left", "auto", "important");
              fleet.style.setProperty("z-index", "1000011", "important");
              fleet.style.setProperty("transform", "none", "important");
              fleet.style.setProperty("visibility", "visible", "important");
              fleet.style.setProperty("opacity", "1", "important");
              let fnode = fleet.parentElement;
              for (let i = 0; i < 8 && fnode && fnode !== document.body; i++) {{
                const tid = fnode.getAttribute && (fnode.getAttribute("data-testid") || "");
                if (tid === "stMain" || tid === "stAppViewContainer" || fnode.classList.contains("stApp")) {{
                  break;
                }}
                fnode.style.setProperty("transform", "none", "important");
                fnode.style.setProperty("filter", "none", "important");
                if (tid === "stElementContainer" || tid === "stVerticalBlock"
                    || tid === "stVerticalBlockBorderWrapper") {{
                  fnode.style.setProperty("overflow", "visible", "important");
                }}
                fnode = fnode.parentElement;
              }}
            }}
          }};
          window.__slicPinTopHeader = pinTopHeader;
          pinTopHeader();
          setTimeout(pinTopHeader, 50);
          setTimeout(pinTopHeader, 250);
          setTimeout(pinTopHeader, 600);
          if (!window.__slicTopHeaderBound) {{
            window.__slicTopHeaderBound = true;
            window.addEventListener("resize", () => {{
              if (window.__slicPinTopHeader) window.__slicPinTopHeader();
            }});
            document.addEventListener("scroll", () => {{
              if (window.__slicPinTopHeader) window.__slicPinTopHeader();
            }}, {{ passive: true, capture: true }});
            document.addEventListener("click", (ev) => {{
              if (ev.target && ev.target.closest && ev.target.closest("[data-slic-rail-toggle], [data-slic-kb-toggle]")) {{
                setTimeout(() => {{
                  if (window.__slicPinTopHeader) window.__slicPinTopHeader();
                }}, 30);
              }}
            }}, true);
          }}
          const THEMES = {{
            light: {{
              chipBg: "{light["chat_btn"]}",
              chipFg: "{light["text"]}",
              chipBorder: "{light["chat_border"]}",
              fieldBg: "#FFFFFF",
              fieldFg: "{light["chat_text"]}",
            }},
            dark: {{
              chipBg: "{dark["chat_btn"]}",
              chipFg: "{dark["text"]}",
              chipBorder: "{dark["chat_border"]}",
              fieldBg: "{dark["chat_bg"]}",
              fieldFg: "{dark["chat_text"]}",
            }},
          }};
          const paintChips = () => {{
            const kind = document.documentElement.getAttribute("data-slic-theme") === "light" ? "light" : "dark";
            const c = THEMES[kind];
            document.querySelectorAll('[data-testid="stMultiSelectTagsContainer"]').forEach((box) => {{
              box.style.setProperty("background", c.fieldBg, "important");
              box.style.setProperty("background-color", c.fieldBg, "important");
              box.style.setProperty("border-color", c.chipBorder, "important");
              box.querySelectorAll(':scope > span[role="group"] > span, span[tabindex]').forEach((chip) => {{
                const bg = getComputedStyle(chip).backgroundColor;
                // Only recolor chip shells (skip transparent wrappers)
                if (bg === "rgba(0, 0, 0, 0)" && !chip.getAttribute("tabindex")) return;
                chip.style.setProperty("background", c.chipBg, "important");
                chip.style.setProperty("background-color", c.chipBg, "important");
                chip.style.setProperty("border", "1px solid " + c.chipBorder, "important");
                chip.style.setProperty("color", c.chipFg, "important");
                chip.querySelectorAll("span").forEach((s) => {{
                  s.style.setProperty("color", c.chipFg, "important");
                  s.style.setProperty("background", "transparent", "important");
                }});
                chip.querySelectorAll("svg").forEach((svg) => {{
                  svg.style.setProperty("fill", c.chipFg, "important");
                  svg.style.setProperty("color", c.chipFg, "important");
                }});
              }});
            }});
            // Date / time / number field shells + react-aria segments
            document.querySelectorAll(
              '[data-testid="stDateInputField"], [data-testid="stTimeInputTimeDisplay"], [data-testid="stNumberInputContainer"]'
            ).forEach((shell) => {{
              shell.style.setProperty("background", c.fieldBg, "important");
              shell.style.setProperty("background-color", c.fieldBg, "important");
              shell.style.setProperty("border-color", c.chipBorder, "important");
              shell.style.setProperty("color", c.fieldFg, "important");
            }});
            document.querySelectorAll(
              '[data-testid="stDateInput"] span, [data-testid="stTimeInput"] span, .react-aria-DateField span'
            ).forEach((seg) => {{
              const lit = seg.matches('[data-focused], [data-selected], :focus');
              if (lit) {{
                seg.style.setProperty("background", "#2563EB", "important");
                seg.style.setProperty("background-color", "#2563EB", "important");
                seg.style.setProperty("color", "#FFFFFF", "important");
                seg.style.setProperty("-webkit-text-fill-color", "#FFFFFF", "important");
              }} else {{
                seg.style.removeProperty("background");
                seg.style.removeProperty("background-color");
                seg.style.setProperty("color", c.fieldFg, "important");
                seg.style.setProperty("-webkit-text-fill-color", c.fieldFg, "important");
              }}
            }});
            document.querySelectorAll(
              '[data-testid="stDateInput"] input, [data-testid="stTimeInput"] input, [data-testid="stNumberInput"] input'
            ).forEach((inp) => {{
              inp.style.setProperty("color", c.fieldFg, "important");
              inp.style.setProperty("-webkit-text-fill-color", c.fieldFg, "important");
              inp.style.setProperty("caret-color", c.fieldFg, "important");
              inp.style.setProperty("background", c.fieldBg, "important");
            }});
            // Tab labels: black-on-dark is unreadable — force white in dark mode
            if (kind === "dark") {{
              document.querySelectorAll(
                '[data-testid="stTabs"] [role="tab"], [data-testid="stTabs"] button, [data-baseweb="tab"]'
              ).forEach((tab) => {{
                tab.style.setProperty("color", "#FFFFFF", "important");
                tab.style.setProperty("-webkit-text-fill-color", "#FFFFFF", "important");
                tab.style.setProperty("opacity", "1", "important");
                tab.querySelectorAll("p, span, div").forEach((el) => {{
                  el.style.setProperty("color", "#FFFFFF", "important");
                  el.style.setProperty("-webkit-text-fill-color", "#FFFFFF", "important");
                  el.style.setProperty("opacity", "1", "important");
                }});
              }});
            }}
            // Widget labels (Seconds per point, Points, dates, etc.)
            const labelFg = kind === "dark" ? "{dark["text"]}" : "{light["text"]}";
            document.querySelectorAll(
              '[data-testid="stMain"] [data-testid="stWidgetLabel"], [data-testid="stMain"] label[data-testid="stWidgetLabel"]'
            ).forEach((lab) => {{
              lab.style.setProperty("color", labelFg, "important");
              lab.style.setProperty("-webkit-text-fill-color", labelFg, "important");
              lab.style.setProperty("opacity", "1", "important");
              lab.querySelectorAll("p, span, div").forEach((el) => {{
                el.style.setProperty("color", labelFg, "important");
                el.style.setProperty("-webkit-text-fill-color", labelFg, "important");
                el.style.setProperty("opacity", "1", "important");
              }});
            }});
            // Control icons → brand red (color only; fill on SVG makes a solid box)
            const redIcon = (root) => {{
              if (!root) return;
              root.style.setProperty("color", "#C8102E", "important");
              root.style.setProperty("opacity", "1", "important");
              root.querySelectorAll("svg").forEach((svg) => {{
                svg.style.setProperty("color", "#C8102E", "important");
                svg.style.setProperty("opacity", "1", "important");
                svg.style.removeProperty("fill");
                svg.style.removeProperty("stroke");
              }});
            }};
            document.querySelectorAll(
              '[data-testid="stDateInputCalendarButton"], button[aria-label="Choose date"], [data-testid="stNumberInput"] button, [data-testid="stMultiSelect"] button[aria-label="Clear all"], [data-testid="stMultiSelect"] button[aria-label="Open"], [data-testid="stMultiSelect"] button[aria-label="Close"]'
            ).forEach(redIcon);
            const modeFg = kind === "dark" ? "#FFFFFF" : "#111111";
            const paintMode = (el) => {{
              if (!el || el.closest("[data-testid='stPopoverButton'], [data-testid='stPopoverBody']") === null && el.getAttribute("data-testid") !== "stPopoverButton") return;
              el.style.setProperty("color", modeFg, "important");
              el.style.setProperty("-webkit-text-fill-color", modeFg, "important");
            }};
            document.querySelectorAll("[data-testid='stPopoverButton'], [data-testid='stPopoverBody'] button").forEach((btn) => {{
              paintMode(btn);
              btn.querySelectorAll("p, span, div, svg").forEach(paintMode);
              if (btn.getAttribute("kind") === "primary" || btn.getAttribute("kind") === "secondary") {{
                btn.style.setProperty("background", kind === "dark" ? "#5A5A5A" : "#E4DFD2", "important");
                btn.style.setProperty("background-color", kind === "dark" ? "#5A5A5A" : "#E4DFD2", "important");
              }}
            }});
          }};
          window.__slicPaintChips = paintChips;
          paintChips();
          setTimeout(paintChips, 50);
          setTimeout(paintChips, 250);
          if (window.__slicChipPaintObs) window.__slicChipPaintObs.disconnect();
          window.__slicChipPaintObs = new MutationObserver(paintChips);
          window.__slicChipPaintObs.observe(document.body, {{
            childList: true,
            subtree: true,
            attributes: true,
            attributeFilter: ["data-focused", "data-selected", "class", "style"],
          }});
          if (!window.__slicSegFocusBound) {{
            window.__slicSegFocusBound = true;
            document.addEventListener("focusin", (e) => {{
              if (e.target && e.target.closest && e.target.closest('[data-testid="stDateInput"], [data-testid="stTimeInput"]')) {{
                setTimeout(paintChips, 0);
              }}
            }}, true);
            document.addEventListener("focusout", (e) => {{
              if (e.target && e.target.closest && e.target.closest('[data-testid="stDateInput"], [data-testid="stTimeInput"]')) {{
                setTimeout(paintChips, 0);
              }}
            }}, true);
          }}
        }})();
        </script>
        """,
        unsafe_allow_javascript=True,
    )


def apply_queued_theme() -> None:
    """No-op kept for call sites — theme is owned in session + cookie now."""
    st.session_state.pop("theme_pick", None)


def theme_choice(*, key: str = "appearance") -> None:
    """Flip Light/Dark for page + menu."""
    current = theme_type()
    nxt = "light" if current == "dark" else "dark"
    label = "Light" if nxt == "light" else "Dark"
    icon = ":material/light_mode:" if nxt == "light" else ":material/dark_mode:"
    if st.button(label, icon=icon, type="tertiary", key=key, width="stretch"):
        st.session_state.slic_theme = nxt
        uname = st.session_state.get("username") or ""
        if uname:
            try:
                accounts.set_pref(uname, "theme", nxt)
            except Exception:
                pass
        _browser_cookie(
            "document.cookie = "
            f"'{_THEME_COOKIE}={nxt}; Max-Age={_REMEMBER_SECONDS}; Path=/; SameSite=Lax';"
        )
        st.rerun()


def _rail_account_button(signed_in: bool) -> None:
    """Fixed bottom account row; open/close is CSS/JS (no Streamlit rerun delay)."""
    if not signed_in:
        theme_choice(key="appearance")
        if not PORTAL:
            if _nav_btn("Contact us", ":material/call:", "slic_menu_contact"):
                contact_us_dialog()
            contact_notice = st.session_state.pop("contact_notice", None)
            if contact_notice:
                st.toast(contact_notice)
        return

    who = (
        st.session_state.get("user")
        or st.session_state.get("username")
        or "Account"
    )
    role_label = st.session_state.get("role") or ""
    btn_label = f"{who}" + (f" · {role_label}" if role_label else "")

    def _settings_and_theme(*, settings_key: str, theme_key: str, contact_key: str) -> None:
        if st.button(
            "Settings",
            icon=":material/settings:",
            type="tertiary",
            key=settings_key,
            width="stretch",
        ):
            open_screen("settings")
            st.rerun()
        theme_choice(key=theme_key)
        if not PORTAL:
            if st.button(
                "Contact us",
                icon=":material/call:",
                type="tertiary",
                key=contact_key,
                width="stretch",
            ):
                contact_us_dialog()
            contact_notice = st.session_state.pop("contact_notice", None)
            if contact_notice:
                st.toast(contact_notice)

    def _logout_btn(*, key: str) -> None:
        if st.button(
            "Log out",
            icon=":material/logout:",
            type="tertiary",
            key=key,
            width="stretch",
        ):
            st.session_state.clear()
            st.session_state.forget_access = True
            st.rerun()

    with st.container(key="slic_rail_user"):
        # Flyout above the name row (CSS/JS toggle). No help= tooltip — it was
        # anchoring wrong over the open menu and looked "stuck".
        st.button(
            btn_label,
            icon=":material/account_circle:",
            type="tertiary",
            key="slic_rail_account_btn",
            width="stretch",
        )
        with st.container(key="slic_rail_account_menu"):
            _settings_and_theme(
                settings_key="slic_menu_settings",
                theme_key="appearance_menu",
                contact_key="slic_menu_contact",
            )
            if PORTAL:
                _render_admin_menus(key_prefix="slic_acct_admin")
            st.divider()
            _logout_btn(key="slic_menu_logout")


def hidden_sync() -> None:
    st.markdown('<div class="slic-sync"></div>', unsafe_allow_html=True)
    if st.button("Sync appearance", key="sync_theme"):
        pass


def _slic_motion_css() -> str:
    """Global fade/expand motion — applies to expanders, popovers, dialogs,
    refresh/rerender, buttons, and any future `.slic-fade-expand` panels."""
    return """
<style>
:root {
  --slic-fade-ms: 180ms;
  --slic-fade-ease: cubic-bezier(0.22, 1, 0.36, 1);
  --slic-fade-shift: 0.45rem;
}
@media (prefers-reduced-motion: reduce) {
  :root {
    --slic-fade-ms: 1ms;
    --slic-fade-shift: 0px;
  }
}
@keyframes slic-fade-in {
  from { opacity: 0; }
  to { opacity: 1; }
}
/* Shared expand panel (account menu + anything tagged for the future) */
.slic-fade-expand,
[data-slic-fade-expand] {
  opacity: 0 !important;
  visibility: hidden !important;
  pointer-events: none !important;
  transform: translateY(0.55rem) scale(0.98) !important;
  transform-origin: bottom center !important;
  transition:
    opacity var(--slic-fade-ms) var(--slic-fade-ease),
    transform var(--slic-fade-ms) var(--slic-fade-ease),
    visibility var(--slic-fade-ms) ease !important;
}
.slic-fade-expand.slic-fade-expand-open,
[data-slic-fade-expand].slic-fade-expand-open,
html.slic-rail-account-open .slic-fade-expand,
html.slic-fade-open .slic-fade-expand,
html.slic-fade-open [data-slic-fade-expand] {
  opacity: 1 !important;
  visibility: visible !important;
  pointer-events: auto !important;
  transform: translateY(0) scale(1) !important;
}
/* Streamlit expanders */
[data-testid="stExpander"] details {
  interpolate-size: allow-keywords;
}
[data-testid="stExpander"] details::details-content {
  opacity: 0;
  block-size: 0;
  overflow-y: clip;
  transition:
    content-visibility var(--slic-fade-ms) allow-discrete,
    opacity var(--slic-fade-ms) var(--slic-fade-ease),
    block-size var(--slic-fade-ms) var(--slic-fade-ease);
}
[data-testid="stExpander"] details[open]::details-content {
  opacity: 1;
  block-size: auto;
}
/* Popovers + dialogs that mount on open */
[data-testid="stPopoverBody"],
[data-testid="stDialog"],
[data-testid="stModal"],
div[role="dialog"] {
  animation: slic-fade-in var(--slic-fade-ms) var(--slic-fade-ease) both !important;
}
/* In-page blocks do not animate on mount: Streamlit remounts them on many reruns, and a
   replayed slide/fade reads as jitter. Page-level transitions live in portal_ui. */
.slic-topbar,
.st-key-slic_top_fleet {
  transform: none !important;
  animation: none !important;
}
/* Buttons — smooth hover/press everywhere (future buttons included) */
button,
[data-testid="stBaseButton-primary"],
[data-testid="stBaseButton-secondary"],
[data-testid="stBaseButton-tertiary"],
[data-testid="stPopoverButton"] {
  transition:
    background-color var(--slic-fade-ms) ease,
    background var(--slic-fade-ms) ease,
    color var(--slic-fade-ms) ease,
    border-color var(--slic-fade-ms) ease,
    opacity var(--slic-fade-ms) ease,
    box-shadow var(--slic-fade-ms) ease !important;
}
/* Tabs / segmented controls */
[data-testid="stTabs"] button,
[data-baseweb="tab"] {
  transition:
    background-color var(--slic-fade-ms) ease,
    color var(--slic-fade-ms) ease,
    opacity var(--slic-fade-ms) ease !important;
}
</style>
"""


def _menu_css() -> str:
    """ChatGPT-style black rail; page theme can be light or dark."""
    t = _THEME[theme_type()]
    return f"""
<style>
[data-testid="stMainMenu"] {{ display: none !important; }}
[data-testid="stSidebarCollapsedControl"] {{ display: none !important; }}

section[data-testid="stSidebar"],
[data-testid="stSidebar"] {{
    background: {t["rail_bg"]} !important;
    border-right: 1px solid {t["rail_border"]} !important;
    flex: 0 0 {RAIL_OPEN} !important;
    min-width: {RAIL_OPEN} !important;
    width: {RAIL_OPEN} !important;
    max-width: {RAIL_OPEN} !important;
    transform: none !important;
    transition: width 0.22s ease, min-width 0.22s ease, max-width 0.22s ease, flex-basis 0.22s ease, background 0.15s ease !important;
}}
html.slic-rail-collapsed section[data-testid="stSidebar"],
html.slic-rail-collapsed [data-testid="stSidebar"] {{
    flex: 0 0 {RAIL_CLOSED} !important;
    min-width: {RAIL_CLOSED} !important;
    width: {RAIL_CLOSED} !important;
    max-width: {RAIL_CLOSED} !important;
}}
[data-testid="stSidebar"] > div {{
    background: {t["rail_bg"]} !important;
    width: 100% !important;
    min-width: 0 !important;
    transition: none !important;
}}
[data-testid="stSidebar"] [data-testid="stSidebarContent"] {{
    background: {t["rail_bg"]} !important;
    height: 100vh !important;
    max-height: 100vh !important;
    overflow: hidden !important;
}}
[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] {{
    background: {t["rail_bg"]} !important;
    /* Same inset expanded/collapsed so icons never shift horizontally */
    /* Extra bottom padding reserved for the fixed account footer */
    padding: 0.15rem 0.55rem 5.5rem 0.55rem !important;
    overflow-x: hidden !important;
    overflow-y: auto !important;
    height: 100% !important;
    max-height: 100vh !important;
    box-sizing: border-box !important;
}}
[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] > [data-testid="stVerticalBlock"] {{
    display: flex !important;
    flex-direction: column !important;
    gap: 0.12rem !important;
}}
[data-testid="stSidebar"] [data-testid="stSidebarHeader"],
[data-testid="stSidebar"] [data-testid="stLogoSpacer"],
[data-testid="stSidebar"] [data-testid="stSidebarCollapseButton"],
[data-testid="stSidebar"] button[kind="headerNoPadding"] {{
    display: none !important;
    height: 0 !important;
    min-height: 0 !important;
    padding: 0 !important;
    margin: 0 !important;
}}
/* Keep brand+toggle as the first thing in the rail */
[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] > div:first-child {{
    margin-top: 0 !important;
    padding-top: 0 !important;
}}
section.main, [data-testid="stMain"] {{
    flex: 1 1 auto !important;
    min-width: 0 !important;
}}

/* Simple flex nav rows — don’t restyle Streamlit’s icon markup */
[data-testid="stSidebar"] button:not([data-slic-rail-toggle]) {{
    border: none !important;
    background: transparent !important;
    box-shadow: none !important;
    color: {t["rail_text"]} !important;
    display: flex !important;
    justify-content: flex-start !important;
    align-items: center !important;
    text-align: left !important;
    min-height: 2.55rem !important;
    height: 2.55rem !important;
    width: 100% !important;
    border-radius: 0.7rem !important;
    padding: 0.35rem 0.65rem !important;
    margin: 0 !important;
    overflow: hidden !important;
    box-sizing: border-box !important;
}}
[data-testid="stSidebar"] button:not([data-slic-rail-toggle]) > div {{
    display: flex !important;
    justify-content: flex-start !important;
    align-items: center !important;
    gap: 0.7rem !important;
    width: max-content !important;
    min-width: max-content !important;
    margin: 0 !important;
}}
[data-testid="stSidebar"] button:not([data-slic-rail-toggle]):hover {{
    background: {t["rail_hover"]} !important;
}}
/* Current page highlight in the left rail */
[data-testid="stSidebar"] .st-key-{_nav_active_key()} button:not([data-slic-rail-toggle]) {{
    background: {t["rail_active"]} !important;
}}
[data-testid="stSidebar"] .st-key-{_nav_active_key()} button:not([data-slic-rail-toggle]) p {{
    font-weight: 600 !important;
}}
[data-testid="stSidebar"] button:not([data-slic-rail-toggle]) p {{
    color: {t["rail_text"]} !important;
    font-weight: 500 !important;
    font-size: 0.95rem !important;
    text-align: left !important;
    margin: 0 !important;
    white-space: nowrap !important;
}}
[data-testid="stSidebar"] button:not([data-slic-rail-toggle]) [data-testid="stIconMaterial"],
[data-testid="stSidebar"] button:not([data-slic-rail-toggle]) [data-testid="stIcon"] {{
    color: {t["rail_text"]} !important;
    font-size: 1.2rem !important;
    flex: 0 0 1.35rem !important;
    width: 1.35rem !important;
    min-width: 1.35rem !important;
    display: inline-flex !important;
    align-items: center !important;
    justify-content: center !important;
    overflow: visible !important;
    opacity: 1 !important;
    visibility: visible !important;
}}
/* Chat history rows under Chat — indented like ChatGPT, no tree border */
[data-testid="stSidebar"] .st-key-hist_box {{
    margin: 0.05rem 0 0.2rem 0.15rem !important;
    padding: 0 0 0 0.35rem !important;
    border-left: none !important;
}}
[data-testid="stSidebar"] .st-key-hist_box [data-testid="stVerticalBlock"],
[data-testid="stSidebar"] .st-key-hist_box [data-testid="stHorizontalBlock"] {{
    gap: 0.05rem !important;
}}
[data-testid="stSidebar"] .st-key-hist_toggle button:not([data-slic-rail-toggle]) {{
    justify-content: center !important;
    padding: 0 !important;
    opacity: 0.75;
    min-height: 2.55rem !important;
    height: 2.55rem !important;
}}
[data-testid="stSidebar"] [class*="st-key-hist_"] button:not([data-slic-rail-toggle]) {{
    min-height: 2.15rem !important;
    height: 2.15rem !important;
    padding: 0.2rem 0.55rem !important;
    border-radius: 0.55rem !important;
}}
[data-testid="stSidebar"] [class*="st-key-hist_"] button:not([data-slic-rail-toggle]) p {{
    font-size: 0.84rem !important;
    font-weight: 400 !important;
    opacity: 0.92;
}}
[data-testid="stSidebar"] [class*="st-key-hist_active"] button:not([data-slic-rail-toggle]) {{
    background: {t["rail_hover"]} !important;
}}
[data-testid="stSidebar"] [class*="st-key-hist_active"] button:not([data-slic-rail-toggle]) p {{
    font-weight: 600 !important;
    opacity: 1;
}}
[data-testid="stSidebar"] [class*="st-key-hist_del_"] button:not([data-slic-rail-toggle]) {{
    justify-content: center !important;
    padding: 0 !important;
    opacity: 0.45;
}}
[data-testid="stSidebar"] [class*="st-key-hist_del_"] button:not([data-slic-rail-toggle]) > div {{
    justify-content: center !important;
    min-width: 0 !important;
    width: auto !important;
}}
[data-testid="stSidebar"] [class*="st-key-hist_del_"] button:not([data-slic-rail-toggle]):hover {{
    opacity: 1;
    color: #E10600 !important;
}}
[data-testid="stSidebar"] [class*="st-key-hist_del_"] button:hover [data-testid="stIconMaterial"] {{
    color: #E10600 !important;
}}
[data-testid="stSidebar"] .st-key-hist_more button p {{
    color: rgba(255,255,255,0.55) !important;
    font-size: 0.78rem !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] .st-key-hist_box {{
    display: none !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] .st-key-hist_toggle {{
    display: none !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] [data-testid="stHorizontalBlock"]:has(.st-key-hist_toggle) > [data-testid="stColumn"]:first-child {{
    flex: 1 1 100% !important;
    width: 100% !important;
    min-width: 0 !important;
}}
[data-testid="stSidebar"] hr {{
    border-color: {t["rail_border"]} !important;
    margin: 0.35rem 0.35rem !important;
}}
/* Portal Admin group caption — single line; hide when rail is icon-only */
[data-testid="stSidebar"] .st-key-slic_admin_menus [data-testid="stCaptionContainer"] {{
    margin: 0.55rem 0.45rem 0.1rem 0.45rem !important;
    padding: 0 !important;
}}
[data-testid="stSidebar"] .st-key-slic_admin_menus [data-testid="stCaption"],
[data-testid="stSidebar"] .st-key-slic_admin_menus [data-testid="stCaption"] p {{
    color: {t["rail_text"]} !important;
    opacity: 0.5 !important;
    font-size: 0.72rem !important;
    font-weight: 600 !important;
    letter-spacing: 0.04em !important;
    white-space: nowrap !important;
    overflow: hidden !important;
    margin: 0 !important;
    line-height: 1.2 !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] .st-key-slic_admin_menus [data-testid="stCaptionContainer"] {{
    display: none !important;
}}
/* Fixed bottom account bar (Claude-style) — never scrolls with chat history */
.slic-rail-gap {{
    display: none !important;
    height: 0 !important;
}}
[data-testid="stSidebar"] [data-testid="stElementContainer"]:has(.slic-rail-gap) {{
    display: none !important;
    height: 0 !important;
    margin: 0 !important;
    padding: 0 !important;
}}
[data-testid="stSidebar"] [data-testid="stElementContainer"]:has(.st-key-slic_rail_foot) {{
    position: fixed !important;
    left: 0 !important;
    bottom: 0 !important;
    top: auto !important;
    width: {RAIL_OPEN} !important;
    max-width: {RAIL_OPEN} !important;
    z-index: 1000100 !important;
    margin: 0 !important;
    padding: 0.45rem 0.55rem 0.55rem 0.55rem !important;
    box-sizing: border-box !important;
    background: {t["rail_bg"]} !important;
    border-top: 1px solid {t["rail_border"]} !important;
    overflow: visible !important;
    transform: none !important;
    filter: none !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] [data-testid="stElementContainer"]:has(.st-key-slic_rail_foot) {{
    width: {RAIL_CLOSED} !important;
    max-width: {RAIL_CLOSED} !important;
}}
[data-testid="stSidebar"] .st-key-slic_rail_foot {{
    margin: 0 !important;
    background: {t["rail_bg"]} !important;
    overflow: visible !important;
    transform: none !important;
}}
[data-testid="stSidebar"] .st-key-slic_rail_foot > [data-testid="stVerticalBlock"] {{
    gap: 0.25rem !important;
    overflow: visible !important;
}}
[data-testid="stSidebar"] .st-key-slic_rail_foot hr {{
    display: none !important; /* border-top on the fixed bar replaces the divider */
}}
[data-testid="stSidebar"] .st-key-slic_rail_user {{
    margin: 0 !important;
    padding: 0.15rem !important;
    border: 1px solid {t["rail_border"]} !important;
    border-radius: 0.75rem !important;
    background: {t["rail_bg"]} !important;
    position: relative !important;
    display: block !important;
    width: 100% !important;
    box-sizing: border-box !important;
    transform: none !important;
}}
/* Keep only the name row in normal flow so opening the menu never shifts it */
[data-testid="stSidebar"] .st-key-slic_rail_user > [data-testid="stVerticalBlock"] {{
    position: relative !important;
}}
[data-testid="stSidebar"] .st-key-slic_rail_user [data-testid="stElementContainer"]:has(.st-key-slic_rail_account_btn) {{
    margin: 0 !important;
    position: relative !important;
    z-index: 1 !important;
}}
[data-testid="stSidebar"] .st-key-slic_rail_account_menu {{
    position: absolute !important;
    left: 0 !important;
    right: 0 !important;
    bottom: calc(100% + 0.35rem) !important;
    top: auto !important;
    margin: 0 !important;
    padding: 0.25rem !important;
    border: 1px solid {t["rail_border"]} !important;
    border-radius: 0.75rem !important;
    background: {t["rail_bg"]} !important;
    box-shadow: 0 -8px 24px rgba(0, 0, 0, 0.45) !important;
    z-index: 2 !important;
    /* Uses global .slic-fade-expand motion tokens */
    opacity: 0 !important;
    visibility: hidden !important;
    pointer-events: none !important;
    transform: translateY(0.55rem) scale(0.98) !important;
    transform-origin: bottom center !important;
    transition:
        opacity var(--slic-fade-ms, 180ms) var(--slic-fade-ease, cubic-bezier(0.22, 1, 0.36, 1)),
        transform var(--slic-fade-ms, 180ms) var(--slic-fade-ease, cubic-bezier(0.22, 1, 0.36, 1)),
        visibility var(--slic-fade-ms, 180ms) ease !important;
}}
html.slic-rail-account-open [data-testid="stSidebar"] .st-key-slic_rail_account_menu {{
    opacity: 1 !important;
    visibility: visible !important;
    pointer-events: auto !important;
    transform: translateY(0) scale(1) !important;
}}
[data-testid="stSidebar"] [data-testid="stElementContainer"]:has(.st-key-slic_rail_account_menu) {{
    position: static !important;
    margin: 0 !important;
    height: 0 !important;
    min-height: 0 !important;
    overflow: visible !important;
    padding: 0 !important;
    border: none !important;
}}
[data-testid="stSidebar"] .st-key-slic_rail_account_menu [data-testid="stElementContainer"] {{
    margin: 0 !important;
}}
[data-testid="stSidebar"] .st-key-slic_rail_account_menu hr {{
    margin: 0.2rem 0.35rem !important;
}}
[data-testid="stSidebar"] .st-key-slic_rail_account_menu [data-testid="stExpander"] {{
    margin: 0.15rem 0 !important;
    border: none !important;
    background: transparent !important;
}}
[data-testid="stSidebar"] .st-key-slic_rail_account_menu [data-testid="stExpander"] details {{
    border: none !important;
    background: transparent !important;
}}
[data-testid="stSidebar"] .st-key-slic_rail_account_menu [data-testid="stExpander"] summary {{
    color: {t["rail_text"]} !important;
    -webkit-text-fill-color: {t["rail_text"]} !important;
    padding: 0.35rem 0.55rem !important;
}}
/* Account row uses the same icon+label template as Chat / New chat */
[data-testid="stSidebar"] .st-key-slic_rail_user button {{
    width: 100% !important;
    justify-content: flex-start !important;
    align-items: center !important;
    min-height: 2.55rem !important;
    height: 2.55rem !important;
    border-radius: 0.55rem !important;
    padding: 0.35rem 0.65rem !important;
    overflow: hidden !important;
    box-sizing: border-box !important;
}}
[data-testid="stSidebar"] .st-key-slic_rail_user button > div {{
    display: flex !important;
    justify-content: flex-start !important;
    align-items: center !important;
    gap: 0.7rem !important;
    width: 100% !important;
    min-width: 0 !important;
    max-width: 100% !important;
}}
[data-testid="stSidebar"] .st-key-slic_rail_user button p {{
    white-space: nowrap !important;
    overflow: hidden !important;
    text-overflow: ellipsis !important;
    text-align: left !important;
    margin: 0 !important;
    opacity: 1 !important;
    flex: 1 1 auto !important;
    min-width: 0 !important;
}}
[data-testid="stSidebar"] .st-key-slic_rail_account_btn button {{
    min-height: 2.55rem !important;
}}
/* Expanded: show full name · role (same as Chat label when rail is open) */
html:not(.slic-rail-collapsed) [data-testid="stSidebar"] [data-testid="stElementContainer"]:has(.st-key-slic_rail_foot) {{
    width: {RAIL_OPEN} !important;
    max-width: {RAIL_OPEN} !important;
    padding: 0.45rem 0.65rem 0.55rem 0.65rem !important;
}}
html:not(.slic-rail-collapsed) [data-testid="stSidebar"] .st-key-slic_rail_account_btn button p {{
    display: block !important;
    opacity: 1 !important;
    max-width: none !important;
    width: auto !important;
    overflow: hidden !important;
    text-overflow: ellipsis !important;
}}
html.slic-rail-account-open [data-testid="stSidebar"] .st-key-slic_rail_account_btn button {{
    background: {t["rail_hover"]} !important;
}}
/* Opening the account menu must not lift the foot off the bottom */
html.slic-rail-account-open [data-testid="stSidebar"] [data-testid="stElementContainer"]:has(.st-key-slic_rail_foot) {{
    bottom: 0 !important;
    top: auto !important;
    transform: none !important;
}}
/*
 * Fixed logo box — same height expanded + collapsed so nav icons never shift down.
 * Full wordmark scales inside the box; it must not grow the header.
 */
.slic-rail-head {{
    display: flex !important;
    align-items: center !important;
    justify-content: space-between !important;
    gap: 0.35rem;
    height: 4.25rem !important;
    min-height: 4.25rem !important;
    max-height: 4.25rem !important;
    margin: 0 0 0.45rem 0 !important;
    padding: 0.35rem 0.2rem 0.15rem 0.2rem !important;
    position: relative;
    box-sizing: border-box;
    overflow: hidden !important;
}}
.slic-rail-brand {{
    display: flex !important;
    align-items: center !important;
    justify-content: flex-start !important;
    height: 3.5rem !important;
    min-height: 3.5rem !important;
    max-height: 3.5rem !important;
    min-width: 0;
    flex: 1 1 auto !important;
    overflow: hidden !important;
    position: static !important;
    opacity: 1 !important;
    pointer-events: auto !important;
    background: transparent !important;
}}
.slic-rail-logo-full {{
    display: block !important;
    width: auto !important;
    max-width: 100% !important;
    height: 3.35rem !important;
    max-height: 3.35rem !important;
    object-fit: contain !important;
    object-position: left center !important;
}}
.slic-rail-logo-icon {{
    display: none !important;
    width: 2.85rem !important;
    height: 2.85rem !important;
    max-width: 2.85rem !important;
    max-height: 2.85rem !important;
    object-fit: contain !important;
    object-position: center center !important;
    box-sizing: border-box !important;
    padding: 0 !important;
    margin: 0 !important;
}}
.slic-rail-head [data-slic-rail-toggle] {{
    border: none !important;
    background: transparent !important;
    color: {t["rail_toggle"]} !important;
    cursor: pointer;
    min-height: 2.35rem !important;
    min-width: 2.35rem !important;
    width: 2.35rem !important;
    height: 2.35rem !important;
    border-radius: 0.55rem;
    display: flex !important;
    align-items: center !important;
    justify-content: center !important;
    padding: 0 !important;
    flex: 0 0 2.35rem !important;
    margin-left: 0.15rem !important;
    position: static !important;
    opacity: 1 !important;
    pointer-events: auto !important;
    line-height: 1 !important;
    visibility: visible !important;
    transform: none !important;
}}
.slic-rail-head [data-slic-rail-toggle]:hover {{ background: {t["rail_hover"]} !important; }}
/* ChatGPT sidebar glyph: left pane filled, right hollow */
.slic-rail-panel-icon {{
    position: relative;
    display: inline-block !important;
    width: 1.35rem;
    height: 1.15rem;
    border: 1.7px solid {t["rail_toggle"]};
    border-radius: 0.28rem;
    box-sizing: border-box;
    background: linear-gradient(to right, {t["rail_toggle"]} 0 34%, transparent 34%);
}}
.slic-rail-panel-icon::before {{
    content: "";
    position: absolute;
    top: -1.7px;
    bottom: -1.7px;
    left: 34%;
    width: 1.7px;
    background: {t["rail_toggle"]};
}}

/* Collapsed: hide scrollbar + center every icon in the narrow rail */
html.slic-rail-collapsed [data-testid="stSidebar"] [data-testid="stSidebarContent"],
html.slic-rail-collapsed [data-testid="stSidebar"] [data-testid="stSidebarUserContent"] {{
    padding-left: 0 !important;
    padding-right: 0 !important;
    display: flex !important;
    flex-direction: column !important;
    align-items: center !important;
    scrollbar-width: none !important;
    -ms-overflow-style: none !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] [data-testid="stSidebarContent"]::-webkit-scrollbar,
html.slic-rail-collapsed [data-testid="stSidebar"] [data-testid="stSidebarUserContent"]::-webkit-scrollbar,
html.slic-rail-collapsed [data-testid="stSidebar"] [data-testid="stSidebarUserContent"] *::-webkit-scrollbar {{
    width: 0 !important;
    height: 0 !important;
    display: none !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] [data-testid="stSidebarUserContent"] {{
    padding-top: 0.15rem !important;
    padding-bottom: 5.5rem !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] [data-testid="stSidebarUserContent"] > [data-testid="stVerticalBlock"],
html.slic-rail-collapsed [data-testid="stSidebar"] [data-testid="stVerticalBlock"] {{
    width: 100% !important;
    max-width: 100% !important;
    align-items: center !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] [data-testid="stElementContainer"] {{
    width: 100% !important;
    display: flex !important;
    justify-content: center !important;
    align-items: center !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] [data-testid="stElementContainer"] > div {{
    width: 100% !important;
    display: flex !important;
    justify-content: center !important;
    align-items: center !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] button:not([data-slic-rail-toggle]) [data-testid="stIconMaterial"],
html.slic-rail-collapsed [data-testid="stSidebar"] button:not([data-slic-rail-toggle]) [data-testid="stIcon"] {{
    margin-left: auto !important;
    margin-right: auto !important;
}}
html.slic-rail-collapsed .slic-rail-head {{
    justify-content: center !important;
    height: 4.25rem !important;
    min-height: 4.25rem !important;
    max-height: 4.25rem !important;
    padding: 0.25rem 0 !important;
    margin: 0 0 0.35rem 0 !important;
    position: relative !important;
    overflow: visible !important;
}}
html.slic-rail-collapsed .slic-rail-brand {{
    position: relative !important;
    inset: auto !important;
    display: flex !important;
    flex: 0 0 auto !important;
    justify-content: center !important;
    align-items: center !important;
    width: 2.85rem !important;
    min-width: 2.85rem !important;
    height: 2.85rem !important;
    opacity: 1 !important;
    transition: opacity 0.12s ease;
    pointer-events: none !important;
}}
html.slic-rail-collapsed .slic-rail-logo-full {{
    display: none !important;
}}
html.slic-rail-collapsed .slic-rail-logo-icon {{
    display: block !important;
    width: 2.85rem !important;
    height: 2.85rem !important;
    max-width: 2.85rem !important;
    max-height: 2.85rem !important;
    margin: 0 auto !important;
}}
html.slic-rail-collapsed .slic-rail-head [data-slic-rail-toggle] {{
    position: absolute !important;
    top: 50% !important;
    left: 50% !important;
    right: auto !important;
    bottom: auto !important;
    transform: translate(-50%, -50%) !important;
    margin: 0 !important;
    min-height: 2.55rem !important;
    min-width: 2.55rem !important;
    width: 2.55rem !important;
    height: 2.55rem !important;
    border-radius: 0.55rem !important;
    opacity: 0 !important;
    pointer-events: none !important;
    transition: opacity 0.12s ease, background 0.12s ease;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] [data-testid="stElementContainer"]:has(.slic-rail-head) {{
    overflow: visible !important;
}}
html.slic-rail-collapsed .slic-rail-head:hover .slic-rail-brand {{
    opacity: 0 !important;
}}
html.slic-rail-collapsed .slic-rail-head:hover [data-slic-rail-toggle] {{
    opacity: 1 !important;
    pointer-events: auto !important;
    background: {t["rail_hover"]} !important;
}}
/* Center every nav / account icon dead-middle in the collapsed rail */
html.slic-rail-collapsed [data-testid="stSidebar"] button:not([data-slic-rail-toggle]) {{
    position: relative !important;
    justify-content: center !important;
    align-items: center !important;
    padding: 0 !important;
    width: 100% !important;
    text-align: center !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] button:not([data-slic-rail-toggle]) > div {{
    position: absolute !important;
    left: 50% !important;
    top: 50% !important;
    transform: translate(-50%, -50%) !important;
    display: flex !important;
    justify-content: center !important;
    align-items: center !important;
    gap: 0 !important;
    width: auto !important;
    min-width: 0 !important;
    max-width: none !important;
    margin: 0 !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] button:not([data-slic-rail-toggle]) p {{
    display: none !important;
    width: 0 !important;
    max-width: 0 !important;
    margin: 0 !important;
    padding: 0 !important;
    opacity: 0 !important;
    overflow: hidden !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] button:not([data-slic-rail-toggle]) [data-testid="stIconMaterial"],
html.slic-rail-collapsed [data-testid="stSidebar"] button:not([data-slic-rail-toggle]) [data-testid="stIcon"] {{
    margin: 0 !important;
    flex: 0 0 auto !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] .st-key-slic_rail_user {{
    padding: 0 !important;
    display: flex !important;
    justify-content: center !important;
    align-items: center !important;
    width: 100% !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] [data-testid="stElementContainer"]:has(.st-key-slic_rail_foot) {{
    padding-left: 0 !important;
    padding-right: 0 !important;
    display: flex !important;
    justify-content: center !important;
    width: 100% !important;
}}
html.slic-rail-collapsed [data-testid="stSidebar"] .st-key-slic_rail_foot,
html.slic-rail-collapsed [data-testid="stSidebar"] .st-key-slic_rail_foot > [data-testid="stVerticalBlock"] {{
    width: 100% !important;
    align-items: center !important;
    justify-content: center !important;
}}
/* Lock Streamlit wrapper around the logo so it can’t grow and push nav down */
[data-testid="stSidebar"] [data-testid="stElementContainer"]:has(.slic-rail-head) {{
    height: 4.25rem !important;
    min-height: 4.25rem !important;
    max-height: 4.25rem !important;
    margin: 0 !important;
    padding: 0 !important;
    overflow: hidden !important;
}}
[data-testid="stSidebar"] [data-testid="stElementContainer"]:has(.slic-rail-head) img,
[data-testid="stSidebar"] .slic-rail-head img {{
    background: transparent !important;
}}

[data-testid="stAppViewContainer"] > section.main,
[data-testid="stMain"] {{
    margin-left: 0 !important;
}}
[data-testid="stMain"] .block-container {{
    max-width: 100% !important;
    padding-top: 0 !important;
    padding-left: 0.75rem !important;
    padding-right: 0.75rem !important;
}}
[data-testid="stElementContainer"]:has(.slic-sync),
[data-testid="stElementContainer"]:has(.slic-sync) + [data-testid="stElementContainer"] {{
    display: none !important;
}}
[data-testid="stElementContainer"]:has(.slic-rail-toggle) {{
    display: none !important;
}}
[data-testid="stElementContainer"]:has(.slic-boot) {{
    display: none !important;
}}
</style>
"""


def _nav_active_key(screen: str | None = None) -> str:
    """Streamlit button key that should show the selected-rail highlight."""
    pick = (screen or st.session_state.get("screen") or "pumps").strip().lower()
    if pick in ("pumps",):
        return "slic_menu_chat"
    if pick == "settings":
        return "slic_menu_settings"
    if pick == "log":
        return "slic_menu_chart"
    return f"slic_menu_{pick}"


def _nav_btn(label: str, icon: str, key: str) -> bool:
    return st.button(label, icon=icon, type="tertiary", width="stretch", key=key)


# Left-rail feature menus the user can reorder (New chat / Chat / footer stay fixed).
_MENU_SLICBOT = [
    {"id": "diagram", "label": "Diagram", "icon": ":material/schema:", "screen": "diagram"},
    {"id": "chart", "label": "Chart", "icon": ":material/show_chart:", "screen": "chart"},
    {"id": "logic", "label": "Logic view", "icon": ":material/account_tree:", "screen": "logic"},
    {"id": "tags", "label": "Tag Values", "icon": ":material/table:", "screen": "tags"},
    {"id": "questions", "label": "Questions", "icon": ":material/forum:", "screen": "questions"},
]
# Portal primary nav is rendered by portal_ui.render_portal_nav (nested rigs).
# No top-level "Rigs" / "Chat Bot" rail items — search + rig list only.
_MENU_PORTAL = []
_MENU_PORTAL_ADMIN = [
    {
        "id": "add_rig",
        "label": "Add / edit / remove rig",
        "icon": ":material/add_circle:",
        "screen": "add_rig",
    },
    {"id": "database", "label": "Database", "icon": ":material/table_chart:", "screen": "database"},
]


def _menu_pref_key() -> str:
    return "menu_order_portal" if PORTAL else "menu_order_slicbot"


def _menu_catalog() -> list[dict]:
    return list(_MENU_PORTAL if PORTAL else _MENU_SLICBOT)


def _ordered_menu(username: str | None = None) -> list[dict]:
    """Feature menus in this user's saved order (unknown ids ignored; new ids appended)."""
    catalog = _menu_catalog()
    by_id = {item["id"]: item for item in catalog}
    name = username or st.session_state.get("username") or ""
    saved = accounts.get_pref(name, _menu_pref_key(), []) if name else []
    if not isinstance(saved, list):
        saved = []
    out = []
    seen = set()
    for mid in saved:
        item = by_id.get(mid)
        if item and mid not in seen:
            out.append(item)
            seen.add(mid)
    for item in catalog:
        if item["id"] not in seen:
            out.append(item)
    return out


def _save_menu_order(order_ids: list[str], username: str | None = None) -> None:
    name = username or st.session_state.get("username") or ""
    if not name:
        return
    valid = {item["id"] for item in _menu_catalog()}
    cleaned = [mid for mid in order_ids if mid in valid]
    for mid in (item["id"] for item in _menu_catalog()):
        if mid not in cleaned:
            cleaned.append(mid)
    accounts.set_pref(name, _menu_pref_key(), cleaned)
    st.session_state.menu_order = cleaned


def _move_menu_item(item_id: str, direction: int) -> None:
    order = [item["id"] for item in _ordered_menu()]
    if item_id not in order:
        return
    i = order.index(item_id)
    j = i + direction
    if j < 0 or j >= len(order):
        return
    order[i], order[j] = order[j], order[i]
    _save_menu_order(order)


def _render_feature_menus() -> None:
    """Draw reorderable left-rail feature menus for the signed-in user."""
    items = _ordered_menu()
    editing = bool(st.session_state.get("menu_edit"))
    for item in items:
        if editing and len(items) > 1:
            up_col, btn_col, down_col = st.columns([1, 6, 1], gap="small", vertical_alignment="center")
            with up_col:
                if st.button(
                    "",
                    icon=":material/keyboard_arrow_up:",
                    key=f"menu_up_{item['id']}",
                    type="tertiary",
                    help=f"Move {item['label']} up",
                ):
                    _move_menu_item(item["id"], -1)
                    st.rerun()
            with btn_col:
                if _nav_btn(item["label"], item["icon"], f"slic_menu_{item['id']}"):
                    open_screen(item["screen"])
            with down_col:
                if st.button(
                    "",
                    icon=":material/keyboard_arrow_down:",
                    key=f"menu_down_{item['id']}",
                    type="tertiary",
                    help=f"Move {item['label']} down",
                ):
                    _move_menu_item(item["id"], 1)
                    st.rerun()
        else:
            if _nav_btn(item["label"], item["icon"], f"slic_menu_{item['id']}"):
                open_screen(item["screen"])


def _render_admin_menus(*, key_prefix: str = "slic_admin") -> None:
    """Portal setup tools under an Admin tools submenu (not reorderable)."""
    if not PORTAL:
        return
    if st.session_state.get("role") != "Admin":
        return
    items = list(_MENU_PORTAL_ADMIN)
    if not items:
        return
    with st.container(key=f"{key_prefix}_menus"):
        open_default = st.session_state.get("screen") in {
            item["screen"] for item in items
        }
        with st.expander("Admin tools", expanded=open_default):
            for item in items:
                if _nav_btn(item["label"], item["icon"], f"{key_prefix}_{item['id']}"):
                    open_screen(item["screen"])


def _rig_display_name(rig_id: str) -> str:
    """Short label for history rows (Portal uses fleet registry when possible)."""
    rid = (rig_id or "").strip()
    # Older chats were saved without a rig — treat them as the local bench/test rig.
    if not rid:
        rid = (config.RIG_ID or "BENCH").strip() or "BENCH"
    if PORTAL:
        for row in fleet.load():
            if row.get("rig_id") == rid or row.get("id") == rid:
                return (row.get("rig_id") or row.get("name") or rid).strip() or rid
    return rid


def _chat_history_label(chat: dict, limit: int = 34) -> str:
    """Left-rail / history label: 'Rig Name - first question…'."""
    rig = _rig_display_name(chat.get("rig_id") or "")
    title = _chat_title(chat.get("title") or "", limit=max(8, limit - len(rig) - 3))
    return f"{rig} - {title}"


def _chat_title(text: str, limit: int = 27) -> str:
    one = " ".join((text or "").split())
    return one if len(one) <= limit else one[: limit - 1].rstrip() + "…"


def _toggle_hist() -> None:
    st.session_state.hist_collapsed = not st.session_state.get("hist_collapsed", False)


def _toggle_show_all() -> None:
    st.session_state.hist_show_all = not st.session_state.get("hist_show_all", False)


@st.fragment
def show_chat_menu() -> None:
    # Fragment: the chevron, Show more and X rerun only this sidebar section, so the chat
    # in the main area keeps its scroll position and is not re-rendered.
    """Chat menu item with a collapse/expand chevron on the same row; recent chats list beneath it.
    Click the label to open chat, X to remove a chat, Show more for up to 30."""
    user_name = st.session_state.get("user") or ""
    role_name = st.session_state.get("role") or ""
    show_all = bool(st.session_state.get("hist_show_all"))
    collapsed = bool(st.session_state.get("hist_collapsed"))
    shown = 30 if show_all else 10
    try:
        chats = logdb.chat_list(user_name, shown + 1, role=role_name)
    except Exception:
        chats = []
    if not chats:
        if _nav_btn("Chat", ":material/chat_bubble:", "slic_menu_chat"):
            open_screen("pumps")
        return
    more = len(chats) > shown
    chats = chats[:shown]
    current = st.session_state.get("conv_id")
    label_col, toggle_col = st.columns([6, 1], gap="small", vertical_alignment="center")
    with label_col:
        if _nav_btn("Chat", ":material/chat_bubble:", "slic_menu_chat"):
            open_screen("pumps")
    with toggle_col:
        st.button("", icon=":material/chevron_right:" if collapsed else ":material/expand_more:",
                  key="hist_toggle", type="tertiary", on_click=_toggle_hist,
                  help="Show chat history" if collapsed else "Hide chat history")
    if collapsed:
        return
    with st.container(key="hist_box"):
        for i, chat in enumerate(chats):
            open_col, del_col = st.columns([5, 1], gap="small", vertical_alignment="center")
            with open_col:
                key = f"hist_active_{i}" if chat["id"] == current else f"hist_open_{i}"
                try:
                    when = datetime.fromisoformat(chat["last_at"]).astimezone().strftime("%b %d, %I:%M %p")
                except (TypeError, ValueError):
                    when = ""
                tip = (
                    f"{_chat_history_label(chat, limit=80)}\n{when} · "
                    f"{chat['count']} question{'s' if chat['count'] != 1 else ''}"
                )
                if st.button(
                    _chat_history_label(chat),
                    key=key,
                    type="tertiary",
                    width="stretch",
                    help=tip,
                ):
                    st.session_state.conv_id = chat["id"]
                    st.session_state.conv_init = True
                    st.session_state.history = _restore_history(chat["id"])
                    # Restore the chat's rig when opening from history (Portal).
                    if PORTAL and chat.get("rig_id"):
                        for row in fleet.load():
                            if row.get("rig_id") == chat["rig_id"] or row.get("id") == chat["rig_id"]:
                                _fleet_select(row)
                                break
                    open_screen("pumps")
            with del_col:
                if st.button("", icon=":material/close:", key=f"hist_del_{i}", type="tertiary",
                             help="Remove this chat from the list"):
                    logdb.hide_conversation(chat["id"])
                    if chat["id"] == current:
                        st.session_state.pop("history", None)
                        st.session_state.pop("conv_id", None)
                        st.rerun()
        if more or show_all:
            st.button("Show less" if show_all else "Show more", key="hist_more", type="tertiary",
                      width="stretch", on_click=_toggle_show_all)


@st.dialog("Call ECS RIG?")
def contact_us_dialog() -> None:
    """Confirm before contact — placeholder until a real call path is wired."""
    st.write("Are you sure you want to call ECS RIG?")
    st.caption("This check helps avoid accidental presses.")
    cancel, call = st.columns(2)
    with cancel:
        if st.button("Cancel", width="stretch", key="slic_contact_cancel"):
            st.rerun()
    with call:
        if st.button("Call", type="primary", width="stretch", key="slic_contact_call"):
            # Placeholder until dialer / ticket flow is connected.
            st.session_state.contact_notice = "Contact ECS RIG is a placeholder for now."
            st.rerun()


@st.dialog("New chat")
def new_chat_pick_rig_dialog() -> None:
    """Portal: pick which rig this chat is about before starting a blank conversation."""
    st.write("Which rig is this chat for?")
    rows = fleet.load()
    if not rows:
        st.warning("No rigs registered yet. Add one under Admin → Add / edit / remove rig.")
        if st.button("Close", width="stretch", key="slic_new_chat_close"):
            st.rerun()
        return
    labels = {
        f"{r.get('rig_id') or 'UNKNOWN'} · {r.get('name') or r.get('host') or ''}": r
        for r in rows
    }
    current = _fleet_selected()
    default = next(
        (lab for lab, r in labels.items() if current and r.get("id") == current.get("id")),
        list(labels.keys())[0],
    )
    pick = st.selectbox(
        "Rig",
        list(labels.keys()),
        index=list(labels.keys()).index(default) if default in labels else 0,
        key="slic_new_chat_rig",
    )
    cancel, start = st.columns(2)
    with cancel:
        if st.button("Cancel", width="stretch", key="slic_new_chat_cancel"):
            st.rerun()
    with start:
        if st.button("Start chat", type="primary", width="stretch", key="slic_new_chat_start"):
            picked = labels[pick]
            _fleet_select(picked)
            st.session_state.pop("history", None)
            st.session_state.conv_id = str(uuid.uuid4())
            st.session_state.conv_init = True
            try:
                logdb.ensure_conversation(
                    st.session_state.conv_id,
                    user_id=st.session_state.get("user") or "",
                    role=st.session_state.get("role") or "",
                    rig_id=picked.get("rig_id") or "",
                )
            except Exception:
                pass
            open_screen("pumps")


def account_menu(signed_in: bool) -> None:
    """ChatGPT-style sidebar; expand/collapse is CSS-only (no page flash)."""
    tech = bool(st.session_state.get("role") in ("Technician", "Admin"))
    st.markdown(_slic_motion_css(), unsafe_allow_html=True)
    st.markdown(_menu_css(), unsafe_allow_html=True)
    if PORTAL:
        portal_ui.inject_portal_css()
    # Restore + toggle rail without Streamlit rerun (keeps menu/logo smooth).
    st.html(
        """
        <div class="slic-rail-toggle" hidden></div>
        <script>
        (() => {
          // Replay fade-up on newly mounted expand/popover/dialog nodes (future UI included).
          const replayFade = (el) => {
            if (!el || el.nodeType !== 1) return;
            el.style.animation = "none";
            // Force reflow so the animation restarts when Streamlit remounts the node.
            void el.offsetWidth;
            el.style.animation = "";
          };
          const watchFades = () => {
            if (window.__slicFadeObs) return;
            window.__slicFadeObs = new MutationObserver((muts) => {
              for (const m of muts) {
                m.addedNodes.forEach((n) => {
                  if (!n || n.nodeType !== 1) return;
                  const root = n;
                  const hits = [];
                  if (root.matches && root.matches(
                    '[data-testid="stPopoverBody"], [data-testid="stDialog"], [data-testid="stModal"]'
                  )) hits.push(root);
                  if (root.querySelectorAll) {
                    root.querySelectorAll(
                      '[data-testid="stPopoverBody"], [data-testid="stDialog"], [data-testid="stModal"]'
                    ).forEach((el) => hits.push(el));
                  }
                  hits.forEach(replayFade);
                });
              }
            });
            window.__slicFadeObs.observe(document.body, { childList: true, subtree: true });
          };
          watchFades();

          const KEY = "slic_rail_collapsed";
          const clearPinnedIconStyles = () => {
            document.querySelectorAll('[data-testid="stSidebar"] button:not([data-slic-rail-toggle])').forEach((btn) => {
              ["position", "padding-left", "padding"].forEach((p) => btn.style.removeProperty(p));
              btn.querySelectorAll("span, div, p").forEach((el) => {
                ["position", "left", "top", "transform", "width", "height", "margin", "max-width", "opacity", "flex"].forEach((p) => {
                  el.style.removeProperty(p);
                });
              });
            });
          };
          const apply = (collapsed) => {
            document.documentElement.classList.toggle("slic-rail-collapsed", !!collapsed);
            try { localStorage.setItem(KEY, collapsed ? "1" : "0"); } catch (e) {}
            document.querySelectorAll("[data-slic-rail-toggle]").forEach((el) => {
              const label = collapsed ? "Open sidebar" : "Close sidebar";
              el.setAttribute("title", label);
              el.setAttribute("aria-label", label);
            });
            clearPinnedIconStyles();
            if (window.__slicPinAccountFoot) window.__slicPinAccountFoot();
          };
          window.__slicApplyRail = apply;
          // Restore before paint when possible
          let collapsed = false;
          try { collapsed = localStorage.getItem(KEY) === "1"; } catch (e) {}
          apply(collapsed);

          // Collapsed magnifying glass → expand rail and focus search.
          const focusPortalSearch = () => {
            const input = document.querySelector('.st-key-portal_nav_rig_search input');
            if (!input) return;
            input.focus();
            try { input.select(); } catch (e) {}
          };
          const expandRailForSearch = () => {
            if (!document.documentElement.classList.contains("slic-rail-collapsed")) {
              focusPortalSearch();
              return;
            }
            apply(false);
            setTimeout(focusPortalSearch, 30);
            setTimeout(focusPortalSearch, 120);
            setTimeout(() => {
              if (window.__slicPinAccountFoot) window.__slicPinAccountFoot();
            }, 240);
          };
          window.__slicExpandRailForSearch = expandRailForSearch;
          if (!window.__slicPortalSearchBound) {
            window.__slicPortalSearchBound = true;
            document.addEventListener("pointerdown", (ev) => {
              const input = ev.target && ev.target.closest
                ? ev.target.closest('.st-key-portal_nav_rig_search input')
                : null;
              if (!input) return;
              if (!document.documentElement.classList.contains("slic-rail-collapsed")) return;
              expandRailForSearch();
            }, true);
          }

          const pinAccountFoot = () => {
            const rail = document.querySelector('section[data-testid="stSidebar"], [data-testid="stSidebar"]');
            const side = document.querySelector('[data-testid="stSidebar"] [data-testid="stSidebarUserContent"]');
            const foot = document.querySelector(".st-key-slic_rail_foot");
            if (!rail || !side || !foot) return;
            const footHost = foot.closest('[data-testid="stElementContainer"]') || foot;
            const rr = rail.getBoundingClientRect();
            const collapsed = document.documentElement.classList.contains("slic-rail-collapsed");
            // Prefer measured rail width; fall back to known open/closed sizes mid-transition.
            const openPx = Math.round(rr.width) || (collapsed ? 72 : 320);
            // Measure the name row only — ignore the upward account menu so open/close
            // never changes footer height or lifts the bar off the bottom.
            const nameRow = foot.querySelector(".st-key-slic_rail_account_btn")
              || foot.querySelector(".st-key-slic_rail_user");
            const h = Math.max(
              (nameRow && nameRow.getBoundingClientRect().height) || 0,
              56
            ) + 24;
            footHost.style.setProperty("position", "fixed", "important");
            footHost.style.setProperty("left", rr.left + "px", "important");
            footHost.style.setProperty("bottom", "0px", "important");
            footHost.style.setProperty("top", "auto", "important");
            footHost.style.setProperty("width", openPx + "px", "important");
            footHost.style.setProperty("max-width", openPx + "px", "important");
            footHost.style.setProperty("z-index", "1000100", "important");
            footHost.style.setProperty("box-sizing", "border-box", "important");
            footHost.style.setProperty("transform", "none", "important");
            footHost.style.setProperty("margin", "0", "important");
            footHost.style.setProperty("overflow", "visible", "important");
            // Keep scrollable nav clear of the fixed footer.
            side.style.setProperty("padding-bottom", (h + 12) + "px", "important");
          };
          pinAccountFoot();
          setTimeout(pinAccountFoot, 50);
          setTimeout(pinAccountFoot, 250);
          window.__slicPinAccountFoot = pinAccountFoot;
          if (!window.__slicRailResizeBound) {
            window.__slicRailResizeBound = true;
            window.addEventListener("resize", () => {
              if (window.__slicPinAccountFoot) window.__slicPinAccountFoot();
            });
            document.addEventListener("scroll", () => {
              if (window.__slicPinAccountFoot) window.__slicPinAccountFoot();
            }, { passive: true, capture: true });
          }

          const setAccountOpen = (open) => {
            document.documentElement.classList.toggle("slic-rail-account-open", !!open);
            // Re-pin after open/close so the name row never jumps up with the menu.
            requestAnimationFrame(() => {
              if (window.__slicPinAccountFoot) window.__slicPinAccountFoot();
            });
          };
          // Always land closed after a Streamlit rerun; open/close is client-side only.
          setAccountOpen(false);
          window.__slicSetAccountOpen = setAccountOpen;

          if (window.__slicRailBound) return;
          window.__slicRailBound = true;
          document.addEventListener("click", (ev) => {
            const toggle = ev.target.closest
              ? ev.target.closest("[data-slic-rail-toggle]")
              : null;
            if (toggle) {
              ev.preventDefault();
              ev.stopPropagation();
              apply(!document.documentElement.classList.contains("slic-rail-collapsed"));
              setTimeout(() => {
                if (window.__slicPinAccountFoot) window.__slicPinAccountFoot();
              }, 30);
              setTimeout(() => {
                if (window.__slicPinAccountFoot) window.__slicPinAccountFoot();
              }, 240);
              return;
            }

            // Instant account menu — block Streamlit rerun on the name row.
            const acctBtn = ev.target.closest
              ? ev.target.closest(".st-key-slic_rail_account_btn button")
              : null;
            if (acctBtn) {
              ev.preventDefault();
              ev.stopImmediatePropagation();
              const next = !document.documentElement.classList.contains("slic-rail-account-open");
              setAccountOpen(next);
              return;
            }

            // Click outside closes the account menu.
            const inAccount = ev.target.closest
              ? ev.target.closest(".st-key-slic_rail_user")
              : null;
            if (!inAccount && document.documentElement.classList.contains("slic-rail-account-open")) {
              setAccountOpen(false);
            }

            // Collapsed: Contact us expands the rail instead of opening the call confirm.
            const sideBtn = ev.target.closest
              ? ev.target.closest('[data-testid="stSidebar"] button')
              : null;
            if (!sideBtn || sideBtn.hasAttribute("data-slic-rail-toggle")) return;
            const label = (sideBtn.innerText || "").replace(/\\s+/g, " ").trim().toLowerCase();
            if (!label.includes("contact us")) return;
            if (!document.documentElement.classList.contains("slic-rail-collapsed")) return;
            ev.preventDefault();
            ev.stopImmediatePropagation();
            apply(false);
          }, true);
        })();
        </script>
        """,
        unsafe_allow_javascript=True,
    )

    with st.sidebar:
        if PORTAL:
            # Sticky logo + collapse + search (stays put while rigs scroll).
            if signed_in and tech:
                portal_ui.render_portal_rail_header()
            else:
                portal_ui.render_portal_brand()
        else:
            # Rail is black in both themes (light-mode template), so always use the light-on-dark marks.
            rail_full = _img_data_uri(LOGO_DARK if LOGO_DARK.exists() else app_logo())
            rail_icon = _img_data_uri(RAIL_ICON if RAIL_ICON.exists() else ICON)
            st.html(
                f"""
                <div class="slic-rail-head">
                  <div class="slic-rail-brand">
                    <img class="slic-rail-logo-full" src="{rail_full}" alt="SLICBOT" />
                    <img class="slic-rail-logo-icon" src="{rail_icon}" alt="SLICBOT" />
                  </div>
                  <button type="button" data-slic-rail-toggle title="Close sidebar" aria-label="Close sidebar">
                    <span class="slic-rail-panel-icon" aria-hidden="true"></span>
                  </button>
                </div>
                """
            )

        if signed_in:
            if PORTAL:
                if tech:
                    portal_ui.render_portal_nav(
                        nav_btn=_nav_btn,
                        is_admin=st.session_state.get("role") == "Admin",
                    )
            else:
                if _nav_btn("New chat", ":material/edit_square:", "slic_menu_new"):
                    st.session_state.pop("history", None)
                    st.session_state.conv_id = str(uuid.uuid4())
                    st.session_state.conv_init = True
                    try:
                        logdb.ensure_conversation(
                            st.session_state.conv_id,
                            user_id=st.session_state.get("user") or "",
                            role=st.session_state.get("role") or "",
                            rig_id=config.RIG_ID or "",
                        )
                    except Exception:
                        pass
                    open_screen("pumps")
                show_chat_menu()
                if tech:
                    _render_feature_menus()
                    if len(_menu_catalog()) > 1:
                        edit_label = (
                            "Done reordering"
                            if st.session_state.get("menu_edit")
                            else "Reorder menu"
                        )
                        edit_icon = (
                            ":material/check:"
                            if st.session_state.get("menu_edit")
                            else ":material/swap_vert:"
                        )
                        if _nav_btn(edit_label, edit_icon, "slic_menu_reorder"):
                            st.session_state.menu_edit = not st.session_state.get("menu_edit")
                            st.rerun()

        # Fixed bottom account bar (positioned by CSS/JS — independent of chat history scroll).
        with st.container(key="slic_rail_foot"):
            _rail_account_button(signed_in)


def require_access():
    """Stop on the sign in / sign up screen until an account is signed in."""
    apply_queued_theme()
    allowed_roles = PORTAL_ROLES if PORTAL else ROLES

    def start_session(acct: dict, fresh: bool) -> None:
        st.session_state.allowed = True
        st.session_state.username = acct["username"]
        st.session_state.user = acct["display_name"]
        st.session_state.role = acct["role"]
        if PORTAL:
            # Group chat uses the signed-in display name by default.
            display = groupchat.clean_name(acct.get("display_name") or acct.get("username") or "")
            if display:
                st.session_state.portal_display = display
                _browser_cookie(
                    "document.cookie = "
                    f"'{_PORTAL_NAME_COOKIE}={display}; Max-Age={_REMEMBER_SECONDS}; Path=/; SameSite=Lax';"
                )
        if fresh:
            st.session_state.forget_access = False
            st.session_state.screen = "fleet" if PORTAL else "pumps"
        else:
            st.session_state.screen = _saved_screen(acct["role"])

    if st.session_state.get("forget_access"):
        _clear_remembered_access()
    elif st.session_state.get("allowed"):
        if st.session_state.get("role") not in allowed_roles:
            st.session_state.clear()
            st.session_state.forget_access = True
            st.rerun()
        _store_remembered_access(st.session_state.get("username") or "")
        return
    else:
        acct = _remembered_account()
        if acct and acct.get("role") in allowed_roles:
            start_session(acct, fresh=False)
            _store_remembered_access(acct["username"])
            accounts.sync_async()
            return
    st.markdown(
        """
        <style>
        [data-testid="stMain"] .block-container {
            min-height: 100vh;
            display: flex;
            flex-direction: column;
            justify-content: center;
        }
        [data-testid="stMain"] .block-container > [data-testid="stVerticalBlock"] { flex-grow: 0; }
        [data-testid="stImage"] img { display: block; margin-left: auto; margin-right: auto; }
        </style>
        """,
        unsafe_allow_html=True,
    )
    account_menu(False)
    brand_header()
    hidden_sync()
    _, mid, _ = st.columns([1, 1.1, 1])
    with mid:
        if PORTAL:
            st.caption("SLIC Portal — ECS Technician / Admin only (clients use SLICBOT, not Portal)")
        sign_in_tab, sign_up_tab = st.tabs(["Sign in", "Sign up"])
        with sign_in_tab:
            with st.form("sign_in"):
                name = st.text_input("User name", key="si_name")
                pw = st.text_input("Password", type="password", key="si_pw")
                go = st.form_submit_button("Sign in", type="primary", width="stretch")
            if go:
                acct = accounts.sign_in(name, pw)
                if acct and acct["role"] in allowed_roles:
                    start_session(acct, fresh=True)
                    st.rerun()
                if acct and PORTAL and acct["role"] not in allowed_roles:
                    st.error(
                        "SLIC Portal is for ECS Technician and Admin accounts only. "
                        "Client / Driller accounts cannot sign in here."
                    )
                else:
                    st.error("User name or password is not right.")
        with sign_up_tab:
            code_needed = bool(config.APP_PASSWORD)
            signup_roles = allowed_roles
            with st.form("sign_up"):
                new_name = st.text_input("User name", key="su_name")
                new_pw = st.text_input(
                    f"Password (at least {accounts.MIN_PASSWORD} characters)", type="password", key="su_pw",
                )
                new_pw2 = st.text_input("Repeat password", type="password", key="su_pw2")
                new_role = st.selectbox("Role", signup_roles, key="su_role")
                code = st.text_input("Access code", type="password", key="su_code") if code_needed else ""
                create = st.form_submit_button("Create account", type="primary", width="stretch")
            if code_needed:
                st.caption("Ask your administrator for the access code.")
            if create:
                if code_needed and not hmac.compare_digest(code.encode(), config.APP_PASSWORD.encode()):
                    st.error("That access code is not right.")
                else:
                    problem = accounts.check_new_account(new_name, new_pw, new_pw2, new_role, signup_roles)
                    if problem:
                        st.error(problem)
                    else:
                        try:
                            acct = accounts.sign_up(new_name, new_pw, new_role)
                        except Exception as e:
                            st.error(f"Could not create the account: {e}")
                        else:
                            start_session(acct, fresh=True)
                            st.rerun()
    st.stop()


def _use_gear_spinner() -> None:
    """Show the SLICBOT gear while a loading spinner is on screen."""
    gear = _img_data_uri(ICON)
    st.markdown(
        f"""
        <style>
        [data-testid="stSpinnerIcon"] {{
            width: 1.45rem !important;
            height: 1.45rem !important;
            border: none !important;
            border-radius: 0 !important;
            background: url("{gear}") center / contain no-repeat !important;
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )


_use_gear_spinner()
require_access()


def read_live(force_log: bool = False):
    """Read the controller. The screen calls this every second without a spinner."""
    now = time.monotonic()
    if not force_log and now < st.session_state.get("live_pause", 0):
        return st.session_state.get("snap") or {"error": "The controller did not answer."}
    log = force_log or now - st.session_state.get("live_logged", 0) >= 30
    if force_log:
        with st.spinner("Reading the transfer pump..."):
            snap = plc.read_snapshot(PACK, log=True)
    else:
        snap = plc.read_snapshot(PACK, log=log)
    st.session_state.snap = snap
    if "error" in snap:
        st.session_state.live_pause = now + 5
    else:
        st.session_state.live_pause = 0
        if log:
            st.session_state.live_logged = now
    _notify_opc_connection(snap)
    return snap


def show_ai_alert(*, footer: bool = False) -> None:
    """Unavailable banner pinned to the bottom of the main pane (SLIC red)."""
    blocked = explain.ai_block_reason(crew=not technical)
    show_err = bool(blocked or st.session_state.get("ai_alert"))
    if show_err:
        st.markdown(
            f"""
            <style>
            .slic-ai-foot {{
                position: fixed !important;
                left: {RAIL_OPEN} !important;
                right: 0 !important;
                bottom: 0 !important;
                z-index: 1000006 !important;
                min-height: 2.75rem !important;
                display: flex !important;
                align-items: center !important;
                justify-content: center !important;
                padding: 0.55rem 1rem !important;
                box-sizing: border-box !important;
                background: #C8102E !important;
                background-color: #C8102E !important;
                border: none !important;
                color: #FFFFFF !important;
                font-size: 0.95rem !important;
                font-weight: 600 !important;
                text-align: center !important;
                pointer-events: none !important;
            }}
            html.slic-rail-collapsed .slic-ai-foot {{
                left: {RAIL_CLOSED} !important;
            }}
            [data-testid="stBottom"] {{
                bottom: 2.75rem !important;
            }}
            [data-testid="stBottomBlockContainer"] {{
                padding-bottom: 0.35rem !important;
            }}
            /* Keep the banner out of the page flow so it does not sit mid-content */
            [data-testid="stElementContainer"]:has(.slic-ai-foot) {{
                position: fixed !important;
                left: 0 !important;
                right: 0 !important;
                bottom: 0 !important;
                height: 0 !important;
                min-height: 0 !important;
                margin: 0 !important;
                padding: 0 !important;
                overflow: visible !important;
                border: none !important;
                background: transparent !important;
                z-index: 1000006 !important;
            }}
            </style>
            <div class="slic-ai-foot">{explain.AI_UNAVAILABLE}</div>
            """,
            unsafe_allow_html=True,
        )
    if explain.ai_connected() and st.session_state.get("ai_coins") and not footer:
        st.caption(st.session_state["ai_coins"])


def _offline_text(snap: dict) -> str:
    """Shown under the unavailable banner when the AI cannot answer. Never a diagnosis for a driller."""
    if technical:
        return explain.offline_answer(snap, True)
    return "I can't check right now. If a pump needs attention, call the electrician."


def _chat_response_mode() -> str:
    """Responsive = may ask one clarifying question; Non-responsive = one-shot answer."""
    return ai.normalize_response_mode(st.session_state.get("chat_response_mode"))


def _choose_response_mode(mode: str, pop_key: str) -> None:
    """Pick a mode and close the menu. Runs before the popover is drawn again."""
    st.session_state.chat_response_mode = mode
    st.session_state[pop_key] = False


def show_chat_response_mode(*, widget_key: str = "slic_mode_pill") -> None:
    """Small pill menu: Responsive (slower) / Non-responsive (faster)."""
    current = _chat_response_mode()
    # Non-responsive = one-shot (faster); Responsive may ask a clarifying question (slower).
    labels = (
        ("Non-responsive · faster", "non_responsive"),
        ("Responsive", "responsive"),
    )
    label = next(name for name, mode in labels if mode == current)
    with st.popover(
        label,
        type="tertiary",
        width="content",
        key=widget_key,
        on_change="rerun",
    ):
        for name, mode in labels:
            st.button(
                name,
                key=f"{widget_key}_{mode}",
                type="secondary" if current == mode else "tertiary",
                width="stretch",
                on_click=_choose_response_mode,
                args=(mode, widget_key),
            )


def _mount_answer_mode_in_chat_input() -> None:
    """Keep the bottom composer + Answer mode pill locked; mount voice placeholder."""
    st.html(
        """
        <script>
        (function () {
          const MIC_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true">'
            + '<path d="M12 14a3 3 0 0 0 3-3V6a3 3 0 0 0-6 0v5a3 3 0 0 0 3 3zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.92V21h2v-3.08A7 7 0 0 0 19 11h-2z"/>'
            + '</svg>';

          const showVoiceToast = () => {
            let toast = document.getElementById('slic-voice-toast');
            if (!toast) {
              toast = document.createElement('div');
              toast.id = 'slic-voice-toast';
              toast.className = 'slic-voice-toast';
              document.body.appendChild(toast);
            }
            toast.textContent = 'Voice input coming soon';
            toast.classList.add('slic-voice-toast-show');
            clearTimeout(window.__slicVoiceToastTimer);
            window.__slicVoiceToastTimer = setTimeout(() => {
              toast.classList.remove('slic-voice-toast-show');
            }, 1800);
          };

          const mountVoiceBtn = (shell) => {
            if (!shell) return;
            let btn = shell.querySelector('.slic-voice-btn');
            if (!btn) {
              btn = document.createElement('button');
              btn.type = 'button';
              btn.className = 'slic-voice-btn';
              btn.setAttribute('aria-label', 'Voice input (coming soon)');
              btn.setAttribute('title', 'Voice input — placeholder');
              btn.innerHTML = MIC_SVG;
              btn.addEventListener('click', (ev) => {
                ev.preventDefault();
                ev.stopPropagation();
                showVoiceToast();
              });
              shell.appendChild(btn);
            }
            // Keep mic on the bottom row, left of the send arrow.
            btn.style.setProperty('position', 'absolute', 'important');
            btn.style.setProperty('right', '2.85rem', 'important');
            btn.style.setProperty('bottom', '0.4rem', 'important');
            btn.style.setProperty('z-index', '6', 'important');
          };

          // Streamlit popovers ignore our fixed pill coords and open at the
          // original layout spot (top-left). Re-anchor the open menu above the pill.
          const pinModePopover = () => {
            const hosts = [
              document.querySelector('.st-key-slic_chat_answer_mode'),
              document.querySelector('.st-key-slic_home_answer_mode'),
            ].filter(Boolean);
            let trigger = null;
            for (const host of hosts) {
              const btn = host.querySelector('[data-testid="stPopoverButton"]');
              if (btn) { trigger = btn; break; }
            }
            if (!trigger) return;
            const bodies = Array.from(document.querySelectorAll('[data-testid="stPopoverBody"]'));
            if (!bodies.length) return;
            const tr = trigger.getBoundingClientRect();
            // Prefer the body that looks like the mode menu (two short options).
            let body = bodies.find((b) => {
              const t = (b.innerText || '').toLowerCase();
              return t.includes('responsive') && t.includes('non-responsive');
            }) || bodies[bodies.length - 1];
            const gap = 8;
            body.style.setProperty('position', 'fixed', 'important');
            body.style.setProperty('left', Math.max(8, tr.left) + 'px', 'important');
            body.style.setProperty('right', 'auto', 'important');
            body.style.setProperty('top', 'auto', 'important');
            body.style.setProperty('bottom', Math.max(8, window.innerHeight - tr.top + gap) + 'px', 'important');
            body.style.setProperty('transform', 'none', 'important');
            body.style.setProperty('z-index', '1000025', 'important');
            body.style.setProperty('margin', '0', 'important');
          };

          const kbRightInset = () => {
            const root = document.documentElement;
            const doc = !root.classList.contains('slic-doc-closing')
              && document.querySelector('.st-key-slic_doc_panel');
            const drawer = !root.classList.contains('slic-kb-closing')
              && document.querySelector('.st-key-slic_kb_drawer');
            if (doc || drawer) return (doc || drawer).offsetWidth;
            const kb = document.querySelector('.st-key-slic_kb_rail');
            if (!kb) return 0;
            const w = Math.ceil(kb.getBoundingClientRect().width || 0);
            if (w > 0) return w;
            return document.documentElement.classList.contains('slic-kb-collapsed') ? 44 : 320;
          };

          const pinChatBottom = () => {
            const bottom = document.querySelector('[data-testid="stBottom"]');
            const side = document.querySelector('section[data-testid="stSidebar"], [data-testid="stSidebar"]');
            const left = side ? Math.max(0, side.getBoundingClientRect().right) : 0;
            const right = kbRightInset();
            if (bottom) {
              const aiFoot = document.querySelector('.slic-ai-foot');
              const footH = (aiFoot && aiFoot.offsetParent !== null)
                ? Math.ceil(aiFoot.getBoundingClientRect().height || 44)
                : 0;
              bottom.style.setProperty('position', 'fixed', 'important');
              bottom.style.setProperty('left', left + 'px', 'important');
              bottom.style.setProperty('right', right + 'px', 'important');
              bottom.style.setProperty('bottom', footH + 'px', 'important');
              bottom.style.setProperty('top', 'auto', 'important');
              bottom.style.setProperty('z-index', '1000005', 'important');
              bottom.style.setProperty('transform', 'none', 'important');
              bottom.style.setProperty('width', 'auto', 'important');
              if (aiFoot) {
                aiFoot.style.setProperty('right', right + 'px', 'important');
              }
              // Clear transform only on local wrappers — not stMain (keeps scroll).
              let node = bottom.parentElement;
              for (let i = 0; i < 8 && node && node !== document.body; i++) {
                const tid = node.getAttribute && (node.getAttribute('data-testid') || '');
                if (tid === 'stMain' || tid === 'stAppViewContainer' || node.classList.contains('stApp')) break;
                node.style.setProperty('transform', 'none', 'important');
                node.style.setProperty('filter', 'none', 'important');
                node = node.parentElement;
              }
            }
            // Hide any in-flow chat input that Streamlit left inside the message pane.
            document.querySelectorAll('.st-key-slic_chat_pane [data-testid="stChatInput"]').forEach((el) => {
              el.style.setProperty('display', 'none', 'important');
            });
            const shell = document.querySelector('[data-testid="stBottom"] [data-testid="stChatInput"] > div')
              || document.querySelector('[data-testid="stChatInput"] > div');
            mountVoiceBtn(shell);
            const mode = document.querySelector('.st-key-slic_chat_answer_mode');
            if (!mode || !shell) {
              pinModePopover();
              return false;
            }
            const r = shell.getBoundingClientRect();
            if (!r.width) {
              pinModePopover();
              return false;
            }
            mode.style.setProperty('position', 'fixed', 'important');
            mode.style.setProperty('left', (r.left + 12) + 'px', 'important');
            mode.style.setProperty('top', (r.bottom - 38) + 'px', 'important');
            mode.style.setProperty('bottom', 'auto', 'important');
            mode.style.setProperty('width', 'fit-content', 'important');
            mode.style.setProperty('max-width', '13rem', 'important');
            mode.style.setProperty('margin', '0', 'important');
            mode.style.setProperty('z-index', '1000006', 'important');
            mode.style.setProperty('transform', 'none', 'important');
            pinModePopover();
            return true;
          };
          pinChatBottom();
          setTimeout(pinChatBottom, 60);
          setTimeout(pinChatBottom, 250);
          setTimeout(pinChatBottom, 700);
          if (!window.__slicChatBottomBound) {
            window.__slicChatBottomBound = true;
            window.__slicPinChatBottom = pinChatBottom;
            window.addEventListener('resize', pinChatBottom);
            document.addEventListener('scroll', pinChatBottom, { passive: true, capture: true });
            document.addEventListener('click', (ev) => {
              if (ev.target && ev.target.closest && ev.target.closest(
                '[data-slic-rail-toggle], [data-slic-kb-toggle], [data-testid="stPopoverButton"]'
              )) {
                setTimeout(pinChatBottom, 30);
                setTimeout(pinChatBottom, 220);
                setTimeout(pinModePopover, 50);
                setTimeout(pinModePopover, 120);
                setTimeout(() => {
                  if (window.__slicPinAccountFoot) window.__slicPinAccountFoot();
                }, 40);
              }
            }, true);
            if (!window.__slicModePopObs) {
              window.__slicModePopObs = new MutationObserver(() => {
                pinModePopover();
              });
              window.__slicModePopObs.observe(document.body, { childList: true, subtree: true });
            }
          } else {
            window.__slicPinChatBottom = pinChatBottom;
          }
        })();
        </script>
        """,
        unsafe_allow_javascript=True,
    )


def _run_interruptible(fn, *args, **kwargs):
    """Run a blocking call off the script thread so a Stop click can end the run.

    Streamlit only honours a rerun request when the script sends an element, so the
    wait loop keeps touching a placeholder; an abandoned worker's result is dropped.
    """
    box = {}

    def work():
        try:
            box["value"] = fn(*args, **kwargs)
        except Exception as e:
            box["error"] = e

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    tick = st.empty()
    while worker.is_alive():
        worker.join(0.15)
        tick.empty()
    if "error" in box:
        raise box["error"]
    return box.get("value")


def ask(question: str):
    chat_hist = st.session_state.setdefault("history", [])
    snap = _run_interruptible(plc.read_snapshot, PACK)
    st.session_state.snap = snap
    # Same live values for every role. The role only changes the answer style (ai.ask).
    live_text = ai.live_text(snap)
    provider = prefs.active_ai()
    response_mode = _chat_response_mode()
    ask_role = role
    if PORTAL and st.session_state.get("portal_ask_role") in ("Technician", "Driller", "Admin"):
        ask_role = st.session_state.portal_ask_role
    blocked = explain.ai_block_reason()
    if blocked:
        st.session_state.ai_alert = explain.AI_UNAVAILABLE
        st.session_state.pop("ai_coins", None)
        offline = _offline_text(snap)
        answer = f"{explain.AI_UNAVAILABLE}\n\n{offline}"
        res = {
            "answer": answer,
            "model": config.MODELS.get(provider, provider),
            "provider": provider,
            "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0,
            "latency_ms": 0, "cache_hit": False,
        }
        status = "no_ai"
    else:
        try:
            res = _run_interruptible(
                ai.ask, question, pack_text, live_text, list(chat_hist),
                provider=provider, role=ask_role, response_mode=response_mode,
            )
            st.session_state.pop("ai_alert", None)
            st.session_state.ai_coins = explain.ai_coin_status()
            status = "answered"
        except Exception as e:
            st.session_state.ai_alert = explain.AI_UNAVAILABLE
            coins = explain.ai_coin_status(e)
            if coins:
                st.session_state.ai_coins = coins
            else:
                st.session_state.pop("ai_coins", None)
            offline = _offline_text(snap)
            answer = f"{explain.AI_UNAVAILABLE}\n\n{offline}"
            res = {
                "answer": answer,
                "model": config.MODELS.get(provider, provider),
                "provider": provider,
                "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0,
                "latency_ms": 0, "cache_hit": False,
            }
            status = "error"
    active_rig = config.RIG_ID
    ask_scope, ask_plc = "rig", ""
    if PORTAL:
        picked = _fleet_selected()
        if st.session_state.get("portal_rig_id"):
            active_rig = st.session_state.portal_rig_id
        elif picked and picked.get("rig_id"):
            active_rig = picked["rig_id"]
        ask_scope, ask_plc = logdb.normalize_scope(
            st.session_state.get("portal_chat_scope") or "rig",
            st.session_state.get("portal_chat_plc_id") or "",
        )
    qid = logdb.log_question(
        conversation_id=st.session_state.conv_id, rig_id=active_rig,
        user_name=user, role=role, machine=PACK, pack_version=pack_version,
        question_text=question, tag_snapshot=snap, answer_text=res["answer"],
        status=status, provider=res["provider"], model=res["model"],
        prompt_version=ai.prompt_version(ask_role), tokens_in=res["tokens_in"],
        tokens_out=res["tokens_out"], cost_usd=res["cost_usd"],
        latency_ms=res["latency_ms"], cache_hit=int(res["cache_hit"]),
        tech_notes=res.get("tech_notes") or "",
        scope=ask_scope, plc_id=ask_plc,
    )
    accounts.sync_async()  # copy this chat message to TimescaleDB and InfluxDB
    chat_hist.append({
        "q": question, "a": res["answer"], "qid": qid, "live_text": live_text,
        "tech_notes": res.get("tech_notes") or "",
        "values": snap.get("values") or {},
        "live_time": snap.get("time"),
        "model": res["model"], "latency_ms": res["latency_ms"],
    })


def show_model(values, technical: bool):
    st.iframe(
        diagram.system_html(values, technical=technical),
        width="stretch",
        height="content",
    )


def render_pump(view: dict):
    with st.container(border=True):
        st.markdown(f"**{view['name']}**")
        state_color = "green" if view["state"] == "Running" else "orange" if view["state"] == "Commanded to run" else "red"
        st.markdown(f":{state_color}[**{view['state']}**] · {view['mode_label']}")
        run = "On" if view["run_on"] else "Off"
        st.markdown(
            f"Run output **{run}** · Command **{view['speed_ref']:.0f}%** · "
            f"Speed **{view['speed_fbk']:.0f} RPM**"
        )
        st.write(view["summary"])
        if technical:
            st.caption(view["raw"])


# ---------- session ----------
def _cookie_conv() -> str:
    raw = (_cookie_map().get(_CONV_COOKIE) or "").strip().lower()
    return raw if _CONV_RE.fullmatch(raw) else ""


def _restore_history(conv_id: str) -> list:
    """Rebuild the chat on screen from the saved question log (this user's chat only)."""
    rebuilt = []
    try:
        rows = logdb.conversation(
            conv_id,
            st.session_state.get("user") or "",
            role=st.session_state.get("role") or "",
        )
    except Exception:
        return rebuilt
    for r in rows:
        snap = {}
        try:
            snap = json.loads(r.get("tag_snapshot") or "{}")
        except Exception:
            pass
        if not isinstance(snap, dict):
            snap = {}
        try:
            live_text = plc.snapshot_text(snap) if snap else ""
        except Exception:
            live_text = ""
        rating = r.get("rating")
        rebuilt.append({
            "q": r.get("question_text") or "",
            "a": r.get("answer_text") or "",
            "qid": r["question_id"],
            "live_text": live_text,
            "tech_notes": r.get("tech_notes") or "",
            "values": snap.get("values") or {},
            "live_time": snap.get("time"),
            "model": r.get("model") or "",
            "latency_ms": r.get("latency_ms") or 0,
            "rated": {"up": 1, "down": 0}.get(rating),
        })
    return rebuilt


if "conv_id" not in st.session_state:
    # A refresh starts a new session: pick the same chat back up from the browser cookie.
    # After a log out or a fresh sign-in the chat starts empty.
    # "New chat" must not bring the old one back, so only the first load of a session restores.
    first_load = not st.session_state.get("conv_init") and st.session_state.get("forget_access") is None
    saved_conv = _cookie_conv() if first_load else ""
    st.session_state.conv_init = True
    st.session_state.conv_id = saved_conv or str(uuid.uuid4())
    if saved_conv and "history" not in st.session_state:
        st.session_state.history = _restore_history(saved_conv)
history = st.session_state.setdefault("history", [])
if st.session_state.get("conv_cookie_set") != st.session_state.conv_id:
    st.session_state.conv_cookie_set = st.session_state.conv_id
    _browser_cookie(
        "document.cookie = "
        f"'{_CONV_COOKIE}={st.session_state.conv_id}; Max-Age={_REMEMBER_SECONDS}; Path=/; SameSite=Lax';"
    )

pack_path = config.PACKS_DIR / f"{PACK}.md"
pack_text = pack_path.read_text(encoding="utf-8") if pack_path.exists() else ""
_operator_path = config.PACKS_DIR / f"{PACK}_operator.md"  # hand-written panel labels, kept on refresh
if _operator_path.exists():
    pack_text += "\n\n" + _operator_path.read_text(encoding="utf-8")
pack_version = datetime.fromtimestamp(pack_path.stat().st_mtime).strftime("%Y-%m-%d") if pack_path.exists() else "none"

def open_screen(name: str):
    pick = _screen_for_role(name)
    st.session_state.screen = pick
    _store_screen(pick)
    st.rerun()


role = st.session_state.get("role")
allowed_roles = PORTAL_ROLES if PORTAL else ROLES
if role not in allowed_roles:
    st.session_state.allowed = False
    st.rerun()
# Portal keeps the signed-in Technician/Admin role; UI is always the tech shell.
technical = role in ("Technician", "Admin")
user = st.session_state.get("user") or ""
if PORTAL and not st.session_state.get("portal_display"):
    saved_name = groupchat.clean_name(
        _cookie_map().get(_PORTAL_NAME_COOKIE) or user or ""
    )
    if saved_name:
        st.session_state.portal_display = saved_name
if "screen" not in st.session_state:
    st.session_state.screen = _saved_screen(role)
else:
    st.session_state.screen = _screen_for_role(st.session_state.screen, role)
# Persist cookie on boot, but never rewrite ?s= — URL mutation causes a visible jump.
_store_screen(st.session_state.screen, touch_query=False, touch_cookie=True)


def _boot_anti_jitter() -> None:
    """Apply rail width + page bg + top padding before the rest of the page paints."""
    t = _THEME[theme_type()]
    st.html(
        f"""
        <div class="slic-boot" hidden></div>
        <style>
        [data-testid="stElementContainer"]:has(.slic-boot) {{ display: none !important; }}
        /* Paint page surface immediately so main never flashes pure black */
        [data-testid="stAppViewContainer"],
        [data-testid="stMain"],
        .stApp,
        [data-testid="stMain"] .block-container {{
            background: {t["bg"]} !important;
            color: {t["text"]} !important;
        }}
        [data-testid="stMain"] .block-container,
        [data-testid="stMainBlockContainer"],
        div.block-container {{
            max-width: 100% !important;
            padding-top: 0 !important;
            padding-bottom: 1rem !important;
            padding-left: 0.75rem !important;
            padding-right: 0.75rem !important;
        }}
        [data-testid="stMain"] {{
            padding-top: 0 !important;
            margin-top: 0 !important;
        }}
        /* Lock sidebar size + rail color before full menu CSS lands */
        section[data-testid="stSidebar"],
        [data-testid="stSidebar"] {{
            background: {t["rail_bg"]} !important;
            flex: 0 0 {RAIL_OPEN} !important;
            min-width: {RAIL_OPEN} !important;
            width: {RAIL_OPEN} !important;
            max-width: {RAIL_OPEN} !important;
            transform: none !important;
            transition: none !important;
        }}
        [data-testid="stSidebar"] > div,
        [data-testid="stSidebar"] [data-testid="stSidebarContent"],
        [data-testid="stSidebar"] [data-testid="stSidebarUserContent"] {{
            background: {t["rail_bg"]} !important;
        }}
        html.slic-rail-collapsed section[data-testid="stSidebar"],
        html.slic-rail-collapsed [data-testid="stSidebar"] {{
            flex: 0 0 {RAIL_CLOSED} !important;
            min-width: {RAIL_CLOSED} !important;
            width: {RAIL_CLOSED} !important;
            max-width: {RAIL_CLOSED} !important;
        }}
        .slic-topbar {{
            left: {RAIL_OPEN} !important;
            transition: none !important;
        }}
        html.slic-rail-collapsed .slic-topbar {{
            left: {RAIL_CLOSED} !important;
        }}
        html.slic-boot-settle section[data-testid="stSidebar"],
        html.slic-boot-settle [data-testid="stSidebar"],
        html.slic-boot-settle .slic-topbar {{
            transition: width 0.22s ease, min-width 0.22s ease, max-width 0.22s ease,
                flex-basis 0.22s ease, left 0.22s ease !important;
        }}
        </style>
        <script>
        (function () {{
          try {{
            if (localStorage.getItem("slic_rail_collapsed") === "1") {{
              document.documentElement.classList.add("slic-rail-collapsed");
            }}
            if (localStorage.getItem("slic_kb_collapsed") === "1") {{
              document.documentElement.classList.add("slic-kb-collapsed");
            }}
          }} catch (e) {{}}
          // Re-enable transitions after first paint so collapse still animates later.
          requestAnimationFrame(function () {{
            requestAnimationFrame(function () {{
              document.documentElement.classList.add("slic-boot-settle");
            }});
          }});
        }})();
        </script>
        """,
        unsafe_allow_javascript=True,
    )


def show_bar():
    """Header logos and ChatGPT-style left rail. Screens open from the menu."""
    st.markdown(
        """
        <style>
        /* Leave room for the fixed top brand bar; kill Streamlit's default gap */
        [data-testid="stMain"] .block-container,
        [data-testid="stMainBlockContainer"],
        div.block-container {
            max-width: 100% !important;
            padding-top: 0 !important;
            padding-bottom: 1rem !important;
            padding-left: 0.75rem !important;
            padding-right: 0.75rem !important;
        }
        [data-testid="stMain"] {
            padding-top: 0 !important;
            margin-top: 0 !important;
        }
        /* Only shrink overflowing children — do not force every column to 100% width */
        [data-testid="stMain"] [data-testid="stHorizontalBlock"] {
            min-width: 0 !important;
        }
        [data-testid="stMain"] [data-testid="stColumn"] {
            min-width: 0 !important;
        }
        [data-testid="stMain"] [data-testid="stDataFrame"],
        [data-testid="stMain"] iframe {
            max-width: 100% !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
    account_menu(True)
    if st.session_state.pop("hard_reset_notice", False):
        st.toast("Hard reset done — code reloaded, caches cleared, PLC session dropped.")
    brand_header()
    show_portal_topbar_fleet()
    show_plc_connection_banner()
    hidden_sync()

# ---------- live reading ----------
if "snap" not in st.session_state:
    if PORTAL:
        # Portal pages read each rig's own PLCs; a blocking read of the single pack here
        # held the whole first page blank for up to PLC_TIMEOUT when that PLC was down.
        st.session_state.snap = {"error": "Not read yet."}
    else:
        read_live(force_log=True)
snap = st.session_state.snap


def _chat_model_line() -> str:
    provider = prefs.active_ai()
    model = config.MODELS.get(provider, provider)
    if provider == "grok":
        return f"{model} · powered by xAI"
    if provider == "claude":
        return f"{model} · powered by Anthropic"
    return str(model)


def show_chat_home(suggestions: list[str], placeholder: str) -> None:
    """ChatGPT-style empty state: centered logo, title, pill ask box, tip pills."""
    home_logo = _img_data_uri(app_logo())
    t = _THEME[theme_type()]
    st.html(
        f"""
        <div class="slic-chat-home" hidden></div>
        <script>
        document.documentElement.classList.add("slic-home-mode");
        document.documentElement.setAttribute("data-slic-theme", "{theme_type()}");
        (function () {{
          const ASK_H = "2.65rem";
          const css = (name, fallback) =>
            (getComputedStyle(document.documentElement).getPropertyValue(name) || fallback).trim();
          const paint = () => {{
            if (!document.documentElement.classList.contains("slic-home-mode")) return;
            const chatBg = css("--slic-chat-bg", "{t["chat_bg"]}");
            const chatBorder = css("--slic-chat-border", "{t["chat_border"]}");
            const chatText = css("--slic-chat-text", "{t["chat_text"]}");
            const askBg = css("--slic-ask-bg", "{t["ask_btn_bg"]}");
            const askFg = css("--slic-ask-fg", "{t["ask_btn_fg"]}");
            const pillBg = css("--slic-pill-bg", "{t["pill_bg"]}");
            const pillBorder = css("--slic-pill-border", "{t["pill_border"]}");
            const text = css("--slic-text", "{t["text"]}");
            const form = document.querySelector('[data-testid="stMain"] [data-testid="stForm"]');
            if (!form) return;
            form.style.setProperty("border-radius", "999px", "important");
            form.style.setProperty("overflow", "hidden", "important");
            form.style.setProperty("background", chatBg, "important");
            form.style.setProperty("background-color", chatBg, "important");
            form.style.setProperty("border", "1px solid " + chatBorder, "important");
            form.style.setProperty("box-shadow", "none", "important");
            form.style.setProperty("outline", "none", "important");
            form.style.setProperty("padding", "0.35rem 0.35rem 0.35rem 0.85rem", "important");
            const root = form.querySelector('[data-testid="stTextInputRootElement"]');
            if (root) {{
              root.style.setProperty("border", "none", "important");
              root.style.setProperty("background", "transparent", "important");
              root.style.setProperty("background-color", "transparent", "important");
              root.style.setProperty("border-radius", "0", "important");
              root.style.setProperty("height", ASK_H, "important");
              root.style.setProperty("box-shadow", "none", "important");
              root.style.setProperty("outline", "none", "important");
            }}
            const field = form.querySelector('[data-testid="stTextInputField"]');
            if (field) {{
              field.style.setProperty("border", "none", "important");
              field.style.setProperty("background", "transparent", "important");
              field.style.setProperty("background-color", "transparent", "important");
              field.style.setProperty("height", ASK_H, "important");
              field.style.setProperty("color", chatText, "important");
              field.style.setProperty("-webkit-text-fill-color", chatText, "important");
              field.style.setProperty("box-shadow", "none", "important");
              field.style.setProperty("outline", "none", "important");
              if (!field.dataset.slicFocusLock) {{
                field.dataset.slicFocusLock = "1";
                field.addEventListener("focus", paint);
                field.addEventListener("blur", paint);
              }}
            }}
            const btn =
              form.querySelector(".stFormSubmitButton button") ||
              form.querySelector(
                "button[type='submit'], button[kind='primaryFormSubmit'], button[kind='secondaryFormSubmit'], button[kind='tertiaryFormSubmit']"
              );
            if (btn) {{
              const ASK_BG = "#C8102E";
              const ASK_HOVER = "#E10600";
              const ASK_FG = "#FFFFFF";
              const lockAsk = (ev) => {{
                const hovering =
                  (ev && (ev.type === "mouseenter" || ev.type === "mouseover" || ev.type === "mousemove")) ||
                  (!!btn.matches && btn.matches(":hover"));
                const bg = hovering ? ASK_HOVER : ASK_BG;
                btn.style.setProperty("transition", "background-color 0.15s ease, filter 0.15s ease", "important");
                btn.style.setProperty("animation", "none", "important");
                btn.style.setProperty("height", ASK_H, "important");
                btn.style.setProperty("min-height", ASK_H, "important");
                btn.style.setProperty("min-width", "4.75rem", "important");
                btn.style.setProperty("border-radius", "999px", "important");
                btn.style.setProperty("background", bg, "important");
                btn.style.setProperty("background-color", bg, "important");
                btn.style.setProperty("color", ASK_FG, "important");
                btn.style.setProperty("border", "none", "important");
                btn.style.setProperty("box-shadow", "none", "important");
                btn.style.setProperty("outline", "none", "important");
                btn.style.setProperty("filter", hovering ? "brightness(1.06)" : "none", "important");
                btn.style.setProperty("opacity", "1", "important");
                btn.style.setProperty("margin", "0", "important");
                btn.querySelectorAll("p, span, div").forEach((el) => {{
                  el.style.setProperty("color", ASK_FG, "important");
                  el.style.setProperty("-webkit-text-fill-color", ASK_FG, "important");
                  el.style.setProperty("opacity", "1", "important");
                  el.style.setProperty("white-space", "nowrap", "important");
                }});
              }};
              lockAsk();
              if (!btn.dataset.slicAskLock) {{
                btn.dataset.slicAskLock = "1";
                ["mouseenter", "mouseleave", "mouseover", "mousemove", "focus", "blur", "mousedown", "mouseup"].forEach((ev) => {{
                  btn.addEventListener(ev, lockAsk, true);
                }});
              }}
            }}
            const hint = form.querySelector('[data-testid="InputInstructions"]');
            if (hint) hint.style.setProperty("display", "none", "important");
            document.querySelectorAll('[data-testid="stMain"] .st-key-slic_home_pane .stButton > button').forEach((tip) => {{
              if (form.contains(tip)) return;
              tip.style.setProperty("height", "auto", "important");
              tip.style.setProperty("white-space", "normal", "important");
              tip.style.setProperty("overflow", "visible", "important");
              tip.style.setProperty("background", pillBg, "important");
              tip.style.setProperty("background-color", pillBg, "important");
              tip.style.setProperty("border", "1px solid " + pillBorder, "important");
              tip.style.setProperty("box-shadow", "none", "important");
              tip.style.setProperty("outline", "none", "important");
              tip.querySelectorAll("p, span").forEach((el) => {{
                el.style.setProperty("white-space", "normal", "important");
                el.style.setProperty("overflow", "visible", "important");
                el.style.setProperty("text-overflow", "unset", "important");
                el.style.setProperty("color", text, "important");
              }});
            }});
            const row = form.querySelector('[data-testid="stHorizontalBlock"]');
            if (row) row.style.setProperty("align-items", "center", "important");
          }};
          paint();
          setTimeout(paint, 50);
          setTimeout(paint, 250);
          if (!window.__slicAskPaintObs) {{
            window.__slicAskPaintObs = new MutationObserver(paint);
            window.__slicAskPaintObs.observe(document.body, {{ childList: true, subtree: true }});
          }}
          if (!window.__slicAskFocusLock) {{
            window.__slicAskFocusLock = true;
            document.addEventListener("focusin", () => {{
              paint();
              if (window.__slicAskFocusRaf) cancelAnimationFrame(window.__slicAskFocusRaf);
              let n = 0;
              const tick = () => {{
                paint();
                n += 1;
                if (n < 20) window.__slicAskFocusRaf = requestAnimationFrame(tick);
              }};
              window.__slicAskFocusRaf = requestAnimationFrame(tick);
            }}, true);
            document.addEventListener("focusout", paint, true);
          }}
        }})();
        </script>
        """,
        unsafe_allow_javascript=True,
    )
    st.markdown(
        """
        <style>
        [data-testid="stElementToolbar"] { display: none; }
        [data-testid="stElementContainer"]:has(.slic-chat-home) { display: none !important; }
        </style>
        """,
        unsafe_allow_html=True,
    )
    if PORTAL:
        home_wrap = st.container(key="slic_home_pane")
    else:
        _, home_wrap, _ = st.columns([0.85, 2.3, 0.85])
    with home_wrap:
        st.markdown(
            f'<img class="slic-home-logo" src="{home_logo}" alt="SLICBOT" '
            f'width="224" height="75" decoding="async" />',
            unsafe_allow_html=True,
        )
        st.markdown(
            "<h1 class='slic-home-title'>How can I help you?</h1>",
            unsafe_allow_html=True,
        )
        with st.form("slic_home_ask", border=False, clear_on_submit=True):
            ask_col, go_col = st.columns([4.6, 1.55], gap="small", vertical_alignment="center")
            with ask_col:
                typed = st.text_input(
                    "ask",
                    value="",
                    placeholder=placeholder,
                    label_visibility="collapsed",
                    key="slic_home_ask_text",
                )
            with go_col:
                sent = st.form_submit_button("Ask", type="primary", width="stretch")
        with st.container(key="slic_home_answer_mode"):
            show_chat_response_mode(widget_key="slic_mode_pill_home")
        if suggestions:
            st.markdown("<div style='height:0.85rem'></div>", unsafe_allow_html=True)
            cols = st.columns(min(len(suggestions), 2), gap="small")
            for i, text in enumerate(suggestions):
                with cols[i % len(cols)]:
                    if st.button(text, key=f"sug_{role}_{i}", width="stretch"):
                        # Switch to the chat view first so the spinner is not drawn inside the home layout.
                        st.session_state.pending_question = text
                        st.rerun()
        if sent and (typed or "").strip():
            st.session_state.pending_question = typed.strip()
            st.rerun()
    if PORTAL:
        show_knowledge_panel()
    show_ai_alert(footer=True)


def _knowledge_rig_id() -> str:
    if PORTAL:
        picked = _fleet_selected()
        if picked and picked.get("rig_id"):
            return picked["rig_id"]
    return (config.RIG_ID or "BENCH").strip() or "BENCH"


def _knowledge_rail_css() -> str:
    """Fixed right Knowledge base sidebar — open/collapsed like the left rail."""
    t = _THEME[theme_type()]
    return f"""
<style>
/* Pull the KB block out of document flow into a real right sidebar */
.st-key-slic_kb_rail {{
    position: fixed !important;
    top: var(--slic-topbar-h, 4.15rem) !important;
    right: 0 !important;
    bottom: 0 !important;
    width: {KB_OPEN} !important;
    min-width: {KB_OPEN} !important;
    max-width: {KB_OPEN} !important;
    z-index: 1000002 !important;
    margin: 0 !important;
    padding: 0.7rem 0.75rem 0.75rem 0.75rem !important;
    background: {t["panel"]} !important;
    border-left: 1px solid {t["border"]} !important;
    box-sizing: border-box !important;
    overflow: hidden !important;
    display: flex !important;
    flex-direction: column !important;
    transition: width 0.22s ease, min-width 0.22s ease, max-width 0.22s ease, padding 0.22s ease !important;
}}
.st-key-slic_kb_rail > [data-testid="stVerticalBlock"] {{
    position: relative !important;
    height: 100% !important;
    min-height: 0 !important;
    display: flex !important;
    flex-direction: column !important;
}}
.st-key-slic_kb_body {{
    position: relative !important;
    flex: 1 1 auto !important;
    min-height: 0 !important;
    height: auto !important;
    display: flex !important;
    flex-direction: column !important;
    padding-bottom: 4.25rem !important; /* room for fixed bottom dock */
    box-sizing: border-box !important;
}}
.st-key-slic_kb_rail [data-testid="stElementContainer"]:has(.st-key-slic_kb_body) {{
    flex: 1 1 auto !important;
    min-height: 0 !important;
    height: 100% !important;
}}
.st-key-kb_docs {{
    flex: 1 1 auto !important;
    min-height: 2rem !important;
    overflow-x: hidden !important;
    overflow-y: auto !important;
}}
/* Separate fixed dock — always at the bottom-right of the viewport */
.st-key-slic_kb_dock {{
    position: fixed !important;
    right: 0 !important;
    bottom: 0 !important;
    width: {KB_OPEN} !important;
    min-width: {KB_OPEN} !important;
    max-width: {KB_OPEN} !important;
    z-index: 1000004 !important;
    margin: 0 !important;
    padding: 0.65rem 0.75rem 0.85rem 0.75rem !important;
    background: {t["panel"]} !important;
    border-left: 1px solid {t["border"]} !important;
    border-top: 1px solid {t["border"]} !important;
    box-sizing: border-box !important;
    overflow: visible !important;
    transition: width 0.22s ease, min-width 0.22s ease, max-width 0.22s ease !important;
}}
[data-testid="stMain"] [data-testid="stElementContainer"]:has(.st-key-slic_kb_dock),
[data-testid="stMain"] [data-testid="stVerticalBlockBorderWrapper"]:has(.st-key-slic_kb_dock) {{
    height: 0 !important;
    min-height: 0 !important;
    margin: 0 !important;
    padding: 0 !important;
    border: none !important;
    overflow: visible !important;
    background: transparent !important;
}}
html.slic-kb-collapsed .st-key-slic_kb_dock {{
    display: none !important;
}}
/* Full-width Upload control — no clipped double border */
.st-key-slic_kb_dock [data-testid="stVerticalBlock"],
.st-key-slic_kb_dock [data-testid="stElementContainer"],
.st-key-slic_kb_dock [data-testid="stExpander"] {{
    width: 100% !important;
    max-width: 100% !important;
    margin: 0 !important;
    box-sizing: border-box !important;
}}
.st-key-slic_kb_dock [data-testid="stExpander"] {{
    border: none !important;
    background: transparent !important;
    box-shadow: none !important;
    overflow: visible !important;
}}
.st-key-slic_kb_dock details,
.st-key-slic_kb_dock [data-testid="stExpander"] details {{
    display: flex !important;
    flex-direction: column-reverse !important;
    gap: 0.5rem !important;
    width: 100% !important;
    margin: 0 !important;
    padding: 0 !important;
    border: none !important;
    background: transparent !important;
    box-shadow: none !important;
    overflow: visible !important;
}}
.st-key-slic_kb_dock details > summary,
.st-key-slic_kb_dock [data-testid="stExpander"] summary {{
    width: 100% !important;
    min-height: 2.55rem !important;
    margin: 0 !important;
    padding: 0.55rem 0.85rem !important;
    list-style: none !important;
    cursor: pointer !important;
    border: 1px solid {t["border"]} !important;
    border-radius: 0.55rem !important;
    background: {t["chat_bg"]} !important;
    box-sizing: border-box !important;
    display: flex !important;
    align-items: center !important;
    gap: 0.45rem !important;
    overflow: visible !important;
}}
.st-key-slic_kb_dock details > summary::-webkit-details-marker {{
    display: none !important;
}}
.st-key-slic_kb_dock details > summary *,
.st-key-slic_kb_dock [data-testid="stExpander"] summary * {{
    color: {t["text"]} !important;
    fill: {t["text"]} !important;
}}
.st-key-slic_kb_dock details[open] > summary,
.st-key-slic_kb_dock [data-testid="stExpander"] details[open] > summary {{
    border-color: {t["border"]} !important;
}}
.st-key-slic_kb_dock details > div,
.st-key-slic_kb_dock [data-testid="stExpander"] details > div {{
    width: 100% !important;
    box-sizing: border-box !important;
    padding: 0.15rem 0 0 0 !important;
    overflow: visible !important;
}}
/* Collapse in-flow wrappers so chat is not pushed down */
[data-testid="stMain"] [data-testid="stElementContainer"]:has(.st-key-slic_kb_rail),
[data-testid="stMain"] [data-testid="stVerticalBlockBorderWrapper"]:has(.st-key-slic_kb_rail) {{
    position: static !important;
    height: 0 !important;
    min-height: 0 !important;
    max-height: 0 !important;
    margin: 0 !important;
    padding: 0 !important;
    border: none !important;
    overflow: visible !important;
    background: transparent !important;
}}
html.slic-kb-collapsed .st-key-slic_kb_rail,
.st-key-slic_kb_rail.is-collapsed {{
    width: {KB_CLOSED} !important;
    min-width: {KB_CLOSED} !important;
    max-width: {KB_CLOSED} !important;
    padding: 0.45rem 0.2rem 0.55rem 0.2rem !important;
    overflow: hidden !important;
}}
html:has(.st-key-slic_kb_rail) [data-testid="stMain"] .block-container {{
    padding-right: calc({KB_OPEN} + 0.85rem) !important;
    transition: padding-right 0.22s ease !important;
}}
html.slic-kb-collapsed:has(.st-key-slic_kb_rail) [data-testid="stMain"] .block-container {{
    padding-right: calc({KB_CLOSED} + 0.65rem) !important;
}}
/* Keep app header above the KB rail; KB never covers or nudges it */
.st-key-slic_kb_rail {{
    z-index: 1000002 !important;
}}
.slic-topbar {{
    z-index: 1000008 !important;
}}
header[data-testid="stHeader"] {{
    z-index: 1000007 !important;
}}
.slic-kb-head {{
    display: flex !important;
    align-items: center !important;
    justify-content: flex-start !important;
    gap: 0.55rem;
    min-height: 2.6rem;
    margin: 0 0 0.65rem 0 !important;
}}
.slic-kb-head-text {{
    min-width: 0;
    flex: 1 1 auto;
    overflow: hidden;
    text-align: right !important;
}}
.slic-kb-head-text strong {{
    display: block;
    color: {t["text"]};
    font-size: 1.02rem;
    line-height: 1.2;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}}
.slic-kb-head-text span {{
    display: block;
    color: {t["muted"]};
    font-size: 0.78rem;
    margin-top: 0.12rem;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}}
.slic-kb-head [data-slic-kb-toggle] {{
    border: none !important;
    background: transparent !important;
    color: {t["text"]} !important;
    cursor: pointer;
    min-height: 2.35rem !important;
    min-width: 2.35rem !important;
    width: 2.35rem !important;
    height: 2.35rem !important;
    border-radius: 0.55rem;
    display: flex !important;
    align-items: center !important;
    justify-content: center !important;
    padding: 0 !important;
    flex: 0 0 2.35rem !important;
    margin: 0 !important;
    order: 0 !important;
}}
.slic-kb-head [data-slic-kb-toggle]:hover {{
    background: rgba(127,127,127,0.18) !important;
}}
/* CSS books (st.html strips SVG) — closed when collapsed, open when expanded */
.slic-kb-book {{
    display: none !important;
    position: relative !important;
    box-sizing: border-box !important;
    flex-shrink: 0 !important;
    color: {t["text"]} !important;
}}
.slic-kb-book-closed {{
    width: 1.05rem !important;
    height: 1.3rem !important;
    border: 1.7px solid currentColor !important;
    border-radius: 0.12rem 0.28rem 0.28rem 0.12rem !important;
    background: transparent !important;
}}
.slic-kb-book-closed::before {{
    content: "" !important;
    position: absolute !important;
    left: 0.22rem !important;
    top: -1.7px !important;
    bottom: -1.7px !important;
    width: 1.55px !important;
    background: currentColor !important;
}}
.slic-kb-book-closed::after {{
    content: "" !important;
    position: absolute !important;
    left: 0.4rem !important;
    right: 0.18rem !important;
    top: 0.32rem !important;
    height: 1.55px !important;
    background: currentColor !important;
    box-shadow: 0 0.28rem 0 currentColor !important;
    opacity: 0.85 !important;
}}
.slic-kb-book-open {{
    width: 1.45rem !important;
    height: 1.2rem !important;
}}
.slic-kb-book-open::before,
.slic-kb-book-open::after {{
    content: "" !important;
    position: absolute !important;
    top: 0 !important;
    bottom: 0 !important;
    width: 48% !important;
    border: 1.7px solid currentColor !important;
    box-sizing: border-box !important;
    background: transparent !important;
}}
.slic-kb-book-open::before {{
    left: 0 !important;
    border-radius: 0.35rem 0.08rem 0.2rem 0.12rem !important;
    transform: skewY(-6deg) !important;
    transform-origin: right center !important;
}}
.slic-kb-book-open::after {{
    right: 0 !important;
    border-radius: 0.08rem 0.35rem 0.12rem 0.2rem !important;
    transform: skewY(6deg) !important;
    transform-origin: left center !important;
}}
html:not(.slic-kb-collapsed) .slic-kb-book-open {{
    display: inline-block !important;
}}
html.slic-kb-collapsed .slic-kb-book-closed {{
    display: inline-block !important;
}}
html.slic-kb-collapsed .slic-kb-head,
.st-key-slic_kb_rail.is-collapsed .slic-kb-head {{
    justify-content: center !important;
    margin: 0 !important;
    min-height: 2.35rem !important;
}}
html.slic-kb-collapsed .slic-kb-head-text,
.st-key-slic_kb_rail.is-collapsed .slic-kb-head-text {{
    display: none !important;
}}
/* Collapsed = book toggle only; hide every other rail child hard */
html.slic-kb-collapsed .st-key-slic_kb_rail > [data-testid="stVerticalBlock"] > [data-testid="stElementContainer"]:not(:has(.slic-kb-head)),
html.slic-kb-collapsed .st-key-slic_kb_rail .st-key-slic_kb_body,
html.slic-kb-collapsed .st-key-slic_kb_rail [class*="st-key-slic_kb_body"],
html.slic-kb-collapsed .st-key-slic_kb_rail .st-key-kb_docs,
html.slic-kb-collapsed .st-key-slic_kb_rail .st-key-kb_upload,
html.slic-kb-collapsed .st-key-slic_kb_rail [data-testid="stCheckbox"],
html.slic-kb-collapsed .st-key-slic_kb_rail [data-testid="stCaptionContainer"],
html.slic-kb-collapsed .st-key-slic_kb_rail [data-testid="stMarkdownContainer"]:not(.slic-kb-head *),
html.slic-kb-collapsed .st-key-slic_kb_rail [data-testid="stTextInput"],
html.slic-kb-collapsed .st-key-slic_kb_rail [data-testid="stFileUploader"],
html.slic-kb-collapsed .st-key-slic_kb_rail [data-testid="stExpander"],
html.slic-kb-collapsed .st-key-slic_kb_rail [data-testid="stHorizontalBlock"],
html.slic-kb-collapsed .st-key-slic_kb_rail .stButton,
.st-key-slic_kb_rail.is-collapsed > [data-testid="stVerticalBlock"] > [data-testid="stElementContainer"]:not(:has(.slic-kb-head)),
.st-key-slic_kb_rail.is-collapsed .st-key-slic_kb_body,
.st-key-slic_kb_rail.is-collapsed [class*="st-key-slic_kb_body"],
.st-key-slic_kb_rail.is-collapsed .st-key-kb_docs,
.st-key-slic_kb_rail.is-collapsed .st-key-kb_upload,
.st-key-slic_kb_rail.is-collapsed [data-testid="stCheckbox"],
.st-key-slic_kb_rail.is-collapsed [data-testid="stCaptionContainer"],
.st-key-slic_kb_rail.is-collapsed [data-testid="stTextInput"],
.st-key-slic_kb_rail.is-collapsed [data-testid="stFileUploader"],
.st-key-slic_kb_rail.is-collapsed [data-testid="stExpander"],
.st-key-slic_kb_rail.is-collapsed [data-testid="stHorizontalBlock"],
.st-key-slic_kb_rail.is-collapsed .stButton {{
    display: none !important;
    height: 0 !important;
    min-height: 0 !important;
    max-height: 0 !important;
    margin: 0 !important;
    padding: 0 !important;
    overflow: hidden !important;
    visibility: hidden !important;
    opacity: 0 !important;
    pointer-events: none !important;
}}
html.slic-kb-collapsed .slic-kb-head [data-slic-kb-toggle],
.st-key-slic_kb_rail.is-collapsed .slic-kb-head [data-slic-kb-toggle] {{
    margin: 0 auto !important;
}}
.st-key-slic_kb_rail [data-testid="stCaptionContainer"],
.st-key-slic_kb_rail [data-testid="stMarkdownContainer"] {{
    color: {t["text"]} !important;
}}
.st-key-slic_kb_rail [class*="st-key-kb_del_"] button {{
    justify-content: center !important;
    padding: 0 !important;
    opacity: 0.55;
}}
.st-key-slic_kb_rail [class*="st-key-kb_del_"] button:hover {{
    opacity: 1;
    color: #E10600 !important;
}}
</style>
"""


def show_knowledge_panel() -> None:
    """Own retractable right sidebar for manuals/PDFs (Portal chat only)."""
    if not PORTAL:
        return
    rig = _knowledge_rig_id()
    rig_label = _fleet_html_escape(_rig_display_name(rig))
    st.markdown(_knowledge_rail_css(), unsafe_allow_html=True)
    with st.container(key="slic_kb_rail"):
        st.html(
            f"""
            <div class="slic-kb-head">
              <button type="button" data-slic-kb-toggle title="Close knowledge base" aria-label="Close knowledge base">
                <span class="slic-kb-book slic-kb-book-closed" aria-hidden="true"></span>
                <span class="slic-kb-book slic-kb-book-open" aria-hidden="true"></span>
              </button>
              <div class="slic-kb-head-text">
                <strong>Knowledge base</strong>
                <span>Manuals and PDFs for <b>{rig_label}</b></span>
              </div>
            </div>
            <script>
            (() => {{
              const KEY = "slic_kb_collapsed";
              const pinDock = () => {{
                const dock = document.querySelector(".st-key-slic_kb_dock");
                if (!dock) return;
                // Style only — do not appendChild/reparent (breaks React removeChild).
                const collapsed = document.documentElement.classList.contains("slic-kb-collapsed");
                const w = collapsed ? "{KB_CLOSED}" : "{KB_OPEN}";
                dock.style.setProperty("position", "fixed", "important");
                dock.style.setProperty("right", "0px", "important");
                dock.style.setProperty("bottom", "0px", "important");
                dock.style.setProperty("left", "auto", "important");
                dock.style.setProperty("top", "auto", "important");
                dock.style.setProperty("width", w, "important");
                dock.style.setProperty("min-width", w, "important");
                dock.style.setProperty("max-width", w, "important");
                dock.style.setProperty("z-index", "1000004", "important");
                dock.style.setProperty("display", collapsed ? "none" : "block", "important");
                dock.style.setProperty("overflow", "visible", "important");
                const rail = document.querySelector(".st-key-slic_kb_rail");
                const body = rail && rail.querySelector(".st-key-slic_kb_body");
                if (body && !collapsed) {{
                  const h = Math.max(dock.getBoundingClientRect().height || 0, 56) + 12;
                  body.style.setProperty("padding-bottom", h + "px", "important");
                }}
              }};
              const pinRail = () => {{
                const rail = document.querySelector('.st-key-slic_kb_rail');
                if (!rail) return;
                // Style only — never move the node in the DOM tree.
                const collapsed = document.documentElement.classList.contains("slic-kb-collapsed");
                rail.classList.toggle("is-collapsed", collapsed);
                const w = collapsed ? "{KB_CLOSED}" : "{KB_OPEN}";
                const topH = getComputedStyle(document.documentElement)
                  .getPropertyValue("--slic-topbar-h").trim() || "4.15rem";
                rail.style.setProperty("position", "fixed", "important");
                rail.style.setProperty("top", topH, "important");
                rail.style.setProperty("right", "0px", "important");
                rail.style.setProperty("bottom", "0px", "important");
                rail.style.setProperty("width", w, "important");
                rail.style.setProperty("min-width", w, "important");
                rail.style.setProperty("max-width", w, "important");
                rail.style.setProperty("overflow", "hidden", "important");
                rail.style.setProperty("z-index", "1000002", "important");
                pinDock();
              }};
              const apply = (collapsed) => {{
                document.documentElement.classList.toggle("slic-kb-collapsed", !!collapsed);
                try {{ localStorage.setItem(KEY, collapsed ? "1" : "0"); }} catch (e) {{}}
                document.querySelectorAll("[data-slic-kb-toggle]").forEach((el) => {{
                  const label = collapsed ? "Open knowledge base" : "Close knowledge base";
                  el.setAttribute("title", label);
                  el.setAttribute("aria-label", label);
                }});
                pinRail();
                if (window.__slicPinTopHeader) window.__slicPinTopHeader();
              }};
              let collapsed = false;
              try {{ collapsed = localStorage.getItem(KEY) === "1"; }} catch (e) {{}}
              apply(collapsed);
              requestAnimationFrame(pinRail);
              setTimeout(pinRail, 50);
              if (window.__slicKbBound) return;
              window.__slicKbBound = true;
              document.addEventListener("click", (ev) => {{
                const toggle = ev.target.closest ? ev.target.closest("[data-slic-kb-toggle]") : null;
                if (!toggle) return;
                ev.preventDefault();
                ev.stopPropagation();
                apply(!document.documentElement.classList.contains("slic-kb-collapsed"));
              }}, true);
              document.addEventListener("toggle", (ev) => {{
                if (ev.target && ev.target.closest && ev.target.closest(".st-key-slic_kb_dock")) {{
                  requestAnimationFrame(pinDock);
                }}
              }}, true);
            }})();
            </script>
            """,
            unsafe_allow_javascript=True,
        )
        with st.container(key="slic_kb_body"):
            search = st.text_input(
                "Search manuals",
                value="",
                placeholder="Search manuals…",
                label_visibility="collapsed",
                key="kb_search",
            )
            # Shared library by default — tagging a rig must not hide manuals after
            # switching Online/Offline or RIG_ID (e.g. BENCH → OFFICE).
            only_rig = st.checkbox(
                f"Only tagged for {rig or 'this rig'}",
                value=False,
                key="kb_only_rig",
                help="Off = show every manual. On = this rig’s tag plus untagged manuals.",
            )
            needle = (search or "").strip().lower()
            docs = knowledge.list_docs(rig_id=rig if only_rig else None, limit=80)
            if needle:
                docs = [
                    d for d in docs
                    if needle in (d.get("title") or "").lower()
                    or needle in (d.get("file_name") or "").lower()
                    or needle in (d.get("notes") or "").lower()
                    or needle in (d.get("uploaded_by") or "").lower()
                    or needle in (d.get("rig_id") or "").lower()
                ]

            st.caption(
                f"Stored on this server under `{knowledge.FILES_DIR.name}/` "
                f"(index: `{knowledge.PATH.name}`)."
            )
            with st.container(key="kb_docs"):
                if docs:
                    for i, doc in enumerate(docs):
                        open_c, del_c = st.columns([5, 1], gap="small", vertical_alignment="center")
                        with open_c:
                            path = knowledge.file_path(doc)
                            title = doc.get("title") or doc.get("file_name") or "PDF"
                            tagged = (doc.get("rig_id") or "").strip()
                            tip = (
                                f"{title}\n"
                                f"{knowledge.format_size(doc.get('size_bytes'))} · "
                                f"{doc.get('file_name') or 'file.pdf'}"
                                + (f"\nTagged: {tagged}" if tagged else "\nTagged: all rigs")
                            )
                            label = title if len(title) <= 28 else title[:27].rstrip() + "…"
                            if tagged and tagged != rig:
                                label = f"{label} · {tagged}"
                            if path.is_file():
                                st.download_button(
                                    label,
                                    data=path.read_bytes(),
                                    file_name=doc.get("file_name") or "manual.pdf",
                                    mime="application/pdf",
                                    key=f"kb_dl_{doc.get('id')}_{i}",
                                    type="tertiary",
                                    width="stretch",
                                    help=tip + "\nBrowser download (choose folder in the browser Save dialog).",
                                )
                            else:
                                st.caption(f"{title} (missing)")
                        with del_c:
                            if st.button(
                                "",
                                icon=":material/close:",
                                key=f"kb_del_{doc.get('id')}_{i}",
                                type="tertiary",
                                help="Remove this PDF",
                            ):
                                err = knowledge.delete_doc(doc.get("id") or "")
                                if err:
                                    st.error(err)
                                else:
                                    st.rerun()
                elif needle:
                    st.caption("No manuals match that search.")
                elif only_rig:
                    st.caption(
                        f"No manuals tagged for {rig or 'this rig'}. "
                        "Turn off “Only tagged…” to see the full library."
                    )
                else:
                    st.caption("No manuals uploaded yet.")

    # Separate fixed dock — always at the bottom of the right panel.
    with st.container(key="slic_kb_dock"):
        with st.expander("Save copy to folder", expanded=False):
            st.caption(
                "Copies a PDF onto **this Portal server** (your office PC / AWS host). "
                "Browser downloads still use the browser’s Save dialog for your own PC."
            )
            kb_all = knowledge.list_docs(rig_id=None, limit=80)
            if not kb_all:
                st.caption("Upload a PDF first.")
            else:
                labels = {
                    f"{d.get('title') or d.get('file_name') or 'PDF'} "
                    f"({knowledge.format_size(d.get('size_bytes'))})": d.get("id")
                    for d in kb_all
                }
                pick = st.selectbox(
                    "Manual",
                    list(labels.keys()),
                    key="kb_export_pick",
                )
                dest = st.text_input(
                    "Folder on this server",
                    value=st.session_state.get("kb_export_dir") or str(Path.home() / "Documents" / "SLIC_Manuals"),
                    key="kb_export_dir",
                    placeholder=r"C:\Users\…\Documents\SLIC_Manuals",
                    help="Full path. Created if it does not exist.",
                )
                if st.button("Save copy here", type="primary", key="kb_export_btn", width="stretch"):
                    out, err = knowledge.export_copy(labels[pick], dest)
                    if err:
                        st.error(err)
                    else:
                        st.success(f"Saved to `{out}`")
        with st.expander("Upload PDF", expanded=False):
            up = st.file_uploader(
                "PDF manual",
                type=["pdf"],
                key="kb_upload_file",
                accept_multiple_files=False,
            )
            title = st.text_input(
                "Title (optional)",
                placeholder="Transfer pump manual",
                key="kb_upload_title",
            )
            notes = st.text_input(
                "Notes (optional)",
                placeholder="Revision, vendor, …",
                key="kb_upload_notes",
            )
            if st.button("Add PDF", type="primary", key="kb_upload_btn", width="stretch"):
                if not up:
                    st.warning("Choose a PDF first.")
                else:
                    _, err = knowledge.add_pdf(
                        data=up.getvalue(),
                        file_name=up.name or "manual.pdf",
                        title=title,
                        rig_id=rig,
                        notes=notes,
                        uploaded_by=_portal_display_name()
                        or st.session_state.get("user")
                        or st.session_state.get("username")
                        or "",
                    )
                    if err:
                        st.error(err)
                    else:
                        st.success("Uploaded.")
                        st.rerun()


def show_chat(suggestions: list[str], placeholder: str):
    pending = st.session_state.pop("pending_question", None)
    if not history and not pending:
        show_chat_home(suggestions, placeholder)
        return
    st.html(
        """
        <script>document.documentElement.classList.remove("slic-home-mode");</script>
        """,
        unsafe_allow_javascript=True,
    )
    with st.container(key="slic_chat_pane"):
        for h in history:
            with st.chat_message("user"):
                st.write(h["q"])
            with st.chat_message("assistant"):
                st.markdown(h["a"])
                if ai.can_see_tech_notes(role) and h.get("tech_notes"):
                    # The technical side of a plain answer. Drillers never see this.
                    with st.expander("Technical details", expanded=False):
                        st.code(h["tech_notes"], language="text", wrap_lines=True)
                if technical:
                    when = f" · live values {h['live_time']} UTC" if h.get("live_time") else ""
                    st.caption(f"From the transfer pump program{when}")
                    with st.expander("Values used", expanded=False):
                        st.code(h["live_text"])
                rating = st.feedback("thumbs", key=f"fb_{h['qid']}")
                if rating is not None and h.get("rated") != rating:
                    logdb.log_feedback(h["qid"], "up" if rating == 1 else "down")
                    h["rated"] = rating
        if pending:
            # A question picked on the home screen: show it right away, answer under it.
            with st.chat_message("user"):
                st.write(pending)
            with st.chat_message("assistant"):
                with st.spinner("Checking the pumps..."):
                    ask(pending)
            st.rerun()

    # Composer stays in the bottom dock — does not scroll with messages.
    with st.bottom:
        question = st.chat_input(placeholder)
        with st.container(key="slic_chat_answer_mode"):
            show_chat_response_mode(widget_key="slic_mode_pill")
    _mount_answer_mode_in_chat_input()
    show_ai_alert(footer=True)
    if question:
        with st.spinner("Checking the pumps..."):
            ask(question)
        st.rerun()
    if PORTAL:
        show_knowledge_panel()



def show_ai_choice():
    """Answer service. Calls stay off while the service is on hold."""
    saved = prefs.load()
    ai_labels = {"Grok": "grok", "Claude": "claude"}
    names = list(ai_labels)
    current = names.index(next(name for name, key in ai_labels.items() if key == saved["ai"]))
    picked = st.selectbox("Answer service", names, index=current)
    if ai_labels[picked] != saved["ai"]:
        prefs.save({"ai": ai_labels[picked]})
        st.session_state.pop("ai_alert", None)
    if explain.ai_block_reason(crew=False) or st.session_state.get("ai_alert"):
        show_ai_alert(footer=True)
    elif explain.ai_connected():
        if st.session_state.get("ai_coins"):
            st.caption(st.session_state["ai_coins"])
        elif picked == "Claude" and config.ANTHROPIC_API_KEY:
            st.caption("Claude key is linked.")
        elif picked == "Grok" and config.XAI_API_KEY:
            st.caption("Grok key is linked.")


def show_database_choice():
    saved = prefs.load()
    db_labels = {"TimescaleDB": "timescale", "InfluxDB 2.0": "influx"}
    names = list(db_labels)
    current = names.index(next(name for name, key in db_labels.items() if key == saved["database"]))
    picked_db = st.selectbox("Sample log", names, index=current)
    if db_labels[picked_db] != saved["database"]:
        saved = prefs.save({"database": db_labels[picked_db]})
    st.caption(
        "Each sample is written to TimescaleDB and InfluxDB 2.0. "
        f"Charts read from {samples.label()}. " + samples.status()
    )
    return saved


def _settings_general() -> None:
    # Portal nav is fixed (Rigs / nested) — no reorder UI.
    if not PORTAL:
        st.subheader("Left menu order")
        st.caption("Saved for your account. Use the arrows, or Reorder menu in the left rail.")
        items = _ordered_menu()
        for i, item in enumerate(items):
            c1, c2, c3, c4 = st.columns([5, 1, 1, 1], vertical_alignment="center")
            with c1:
                st.write(f"{i + 1}. {item['label']}")
            with c2:
                if st.button(
                    "",
                    icon=":material/keyboard_arrow_up:",
                    key=f"settings_menu_up_{item['id']}",
                    disabled=i == 0,
                    help="Move up",
                ):
                    _move_menu_item(item["id"], -1)
                    st.rerun()
            with c3:
                if st.button(
                    "",
                    icon=":material/keyboard_arrow_down:",
                    key=f"settings_menu_down_{item['id']}",
                    disabled=i == len(items) - 1,
                    help="Move down",
                ):
                    _move_menu_item(item["id"], 1)
                    st.rerun()
            with c4:
                pass
        if st.button("Reset menu order", key="settings_menu_reset"):
            _save_menu_order([item["id"] for item in _menu_catalog()])
            st.success("Menu order reset.")
            st.rerun()
    st.subheader("Sample log")
    show_database_choice()


def _settings_apis() -> None:
    """Answer service + masked API keys. Keys persist in the project .env."""
    st.subheader("Answer service")
    show_ai_choice()
    st.subheader("API keys")
    st.caption(
        "Keys are stored in the server `.env` file (not in chat logs). "
        "Only a masked preview is shown here."
    )
    st.caption(f"File: `{envfile.env_path()}`")
    can_edit = role in ("Technician", "Admin") if PORTAL else technical
    if not can_edit:
        st.info("Sign in as Technician or Admin to update API keys.")
        return

    for env_name, label, help_text in envfile.API_ENV_KEYS:
        current = envfile.current_api_value(env_name)
        masked = envfile.mask_secret(current)
        with st.container(border=True):
            st.markdown(f"**{label}**")
            st.caption(help_text)
            st.code(masked, language=None)
            if current:
                st.caption("Status: configured")
            else:
                st.caption("Status: not set — add a key below")
            field = f"settings_api_new_{env_name}"
            new_val = st.text_input(
                "New key" if not current else "Update key",
                type="password",
                key=field,
                placeholder="Paste full API key",
                help="Leave blank and use Clear to remove a key.",
            )
            save_col, clear_col = st.columns(2)
            with save_col:
                if st.button(
                    "Save key" if not current else "Update key",
                    type="primary",
                    key=f"settings_api_save_{env_name}",
                    width="stretch",
                ):
                    try:
                        envfile.upsert_env_key(env_name, new_val)
                        st.session_state.pop("ai_alert", None)
                        st.session_state.pop("ai_coins", None)
                        st.success(f"{label} saved.")
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))
                    except OSError as exc:
                        st.error(f"Could not write .env: {exc}")
            with clear_col:
                if st.button(
                    "Clear key",
                    key=f"settings_api_clear_{env_name}",
                    width="stretch",
                    disabled=not current,
                ):
                    try:
                        envfile.clear_env_key(env_name)
                        st.session_state.pop("ai_alert", None)
                        st.warning(f"{label} cleared.")
                        st.rerun()
                    except (ValueError, OSError) as exc:
                        st.error(str(exc))


def show_settings_page():
    st.header("Settings")
    st.write(f"Signed in as **{st.session_state.get('user') or 'unknown'}** · {role}")
    if not technical:
        st.write("SLICBOT only looks at the pumps and the tank.")
        return

    if PORTAL:
        tab_general, tab_docs, tab_apis = st.tabs(["General", "Documents", "APIs"])
        with tab_docs:
            _settings_documents()
    else:
        tab_general, tab_apis = st.tabs(["General", "APIs"])
    with tab_general:
        _settings_general()
    with tab_apis:
        _settings_apis()


def _settings_documents() -> None:
    """Upload PDFs into the knowledge base SlicBot answers from, and manage them."""
    st.subheader("Upload documents")
    st.caption("PDF manuals, drawings and procedures (40 MB max each). Uploading never changes a PLC.")
    rigs = sorted({(r.get("rig_id") or "").strip() for r in fleet.load()} - {""})
    scope_opts = ["All rigs"] + rigs
    n = int(st.session_state.get("settings_kb_nonce") or 0)
    with st.form(f"settings_kb_form_{n}", clear_on_submit=True, border=True):
        files = st.file_uploader(
            "PDF files", type=["pdf"], accept_multiple_files=True, key=f"settings_kb_files_{n}",
        )
        c1, c2 = st.columns(2)
        with c1:
            rig_pick = st.selectbox("Rig", scope_opts, key=f"settings_kb_rig_{n}")
        with c2:
            title = st.text_input(
                "Title (optional)", key=f"settings_kb_title_{n}",
                help="Used when uploading a single file. Defaults to the file name.",
            )
        notes = st.text_area("Notes (optional)", key=f"settings_kb_notes_{n}", height=80)
        submitted = st.form_submit_button("Upload", type="primary")
    if submitted:
        if not files:
            st.warning("Choose at least one PDF.")
        else:
            rig_id = "" if rig_pick == "All rigs" else rig_pick
            ok, errors = 0, []
            for f in files:
                _, err = knowledge.add_pdf(
                    data=f.getvalue(), file_name=f.name or "document.pdf",
                    title=title if len(files) == 1 else "", rig_id=rig_id,
                    notes=notes, uploaded_by=st.session_state.get("user") or "",
                )
                if err:
                    errors.append(f"{f.name}: {err}")
                else:
                    ok += 1
            if ok:
                st.toast(f"Uploaded {ok} document{'s' if ok != 1 else ''}.")
            for e in errors:
                st.error(e)
            if not errors:
                st.session_state.settings_kb_nonce = n + 1
                st.rerun()

    st.subheader("Documents")
    docs = knowledge.list_docs(limit=500)
    if not docs:
        st.caption("No documents uploaded yet.")
        return
    filt = st.selectbox("Show", ["All"] + scope_opts, key="settings_kb_filter")
    for d in docs:
        rig = d.get("rig_id") or ""
        if filt == "All rigs" and rig:
            continue
        if filt not in ("All", "All rigs") and rig != filt:
            continue
        with st.container(border=True):
            c1, c2, c3 = st.columns([6, 1, 1], vertical_alignment="center")
            with c1:
                st.markdown(f"**{d.get('title') or d.get('file_name') or 'Document'}**")
                st.caption(
                    f"{rig or 'All rigs'} · {knowledge.format_size(d.get('size_bytes'))} · "
                    f"{d.get('uploaded_by') or '—'} · {d.get('uploaded_at') or '—'}"
                )
            path = knowledge.file_path(d)
            with c2:
                if path.is_file():
                    st.download_button(
                        "", data=path.read_bytes(), file_name=d.get("file_name") or "document.pdf",
                        mime="application/pdf", icon=":material/download:",
                        key=f"settings_kb_dl_{d['id']}", help="Download",
                    )
            with c3:
                if st.button("", icon=":material/delete:", key=f"settings_kb_del_{d['id']}", help="Delete"):
                    err = knowledge.delete_doc(d["id"])
                    if err:
                        st.error(err)
                    else:
                        st.toast("Deleted.")
                        st.rerun()


def show_chart():
    """Stored samples and the on/off chart (tag table lives under Tag Values)."""
    st.header("Chart")
    saved = prefs.load()
    st.caption(
        "Each sample is written to TimescaleDB and InfluxDB 2.0. "
        f"Charts read from {samples.label()}. " + samples.status()
    )

    st.subheader("Input and output chart")
    st.caption("1 is on and 0 is off. Each point is the last sample in that interval.")
    start_default, end_default = prefs.chart_range()
    day_col, time_col, end_day_col, end_time_col, step_col = st.columns(5)
    with day_col:
        start_day = st.date_input("Start date", value=start_default.date())
    with time_col:
        start_clock = st.time_input("Start time", value=start_default.time().replace(microsecond=0))
    with end_day_col:
        end_day = st.date_input("End date", value=end_default.date())
    with end_time_col:
        end_clock = st.time_input("End time", value=end_default.time().replace(microsecond=0))
    with step_col:
        seconds = st.number_input(
            "Seconds per point", min_value=1, max_value=14400,
            value=int(saved["chart_seconds"]), step=1,
        )
    start = datetime.combine(start_day, start_clock).astimezone()
    end = datetime.combine(end_day, end_clock).astimezone()
    changes = {}
    if int(seconds) != int(saved["chart_seconds"]):
        changes["chart_seconds"] = int(seconds)
    if saved.get("chart_start") != start.isoformat(timespec="seconds"):
        changes["chart_start"] = start.isoformat(timespec="seconds")
    if saved.get("chart_end") != end.isoformat(timespec="seconds"):
        changes["chart_end"] = end.isoformat(timespec="seconds")
    tags = [point[0] for point in iodb.POINTS]
    tag_set = set(tags)
    if saved.get("chart_points") is None:
        default_points = tags
    else:
        default_points = [p for p in saved["chart_points"] if p in tag_set]
    # Seed once per session from prefs — Streamlit ignores `default=` after first paint
    # and was overwriting the saved pick with the full list on refresh.
    points_key = "chart_points_pick"
    if points_key not in st.session_state:
        st.session_state[points_key] = list(default_points)
    chosen = st.multiselect("Points", tags, key=points_key)
    chosen = [p for p in chosen if p in tag_set]
    stored = saved.get("chart_points")
    stored_cmp = tags if stored is None else [p for p in stored if p in tag_set]
    if list(chosen) != list(stored_cmp):
        changes["chart_points"] = list(chosen)
    if changes:
        prefs.save(changes)
    query = {
        "start": start.isoformat(timespec="seconds"),
        "end": end.isoformat(timespec="seconds"),
        "seconds": int(seconds),
        "points": list(chosen),
    }
    refresh = st.button("Show chart", type="primary")
    if refresh or st.session_state.get("io_chart_query") != query:
        rows, message = samples.history(start, end, int(seconds), chosen)
        st.session_state.io_chart = {"rows": rows, "message": message, "seconds": int(seconds)}
        st.session_state.io_chart_query = query
    chart = st.session_state.get("io_chart")
    if not chart:
        return
    if chart["message"]:
        st.info(chart["message"])
        return
    import altair as alt
    import pandas as pd
    frame = pd.DataFrame(chart["rows"], columns=["time", "tag", "value"])
    # On/off points stay at 0 or 1 until the next sample (square wave).
    dark = theme_type() == "dark"
    t = _THEME["dark" if dark else "light"]
    wave = (
        alt.Chart(frame)
        .mark_line(interpolate="step-after")
        .encode(
            x=alt.X("time:T", title=None),
            y=alt.Y("value:Q", title=None, scale=alt.Scale(domain=[0, 1])),
            color=alt.Color("tag:N", title=None),
        )
        .properties(height=360, background=t["bg"])
        .configure_view(strokeWidth=0, fill=t["panel"])
        .configure_axis(
            labelColor=t["muted"],
            tickColor=t["border"],
            domainColor=t["border"],
            gridColor=t["border"],
            gridOpacity=0.45 if dark else 0.35,
        )
        .configure_legend(
            labelColor=t["text"],
            titleColor=t["text"],
            symbolStrokeWidth=0,
        )
    )
    st.altair_chart(wave, width="stretch")
    step = chart.get("seconds", chart.get("minutes", 1) * 60)
    st.caption(f"Last sample in each {step} second block. On/off tags are a square wave. Times are local.")


def live_when(raw: str) -> str:
    """Turn the stored UTC timestamp into a local clock time."""
    if not raw:
        return "Live values"
    try:
        when = datetime.fromisoformat(raw).astimezone()
    except ValueError:
        return f"Live values from {raw}"
    clock = when.strftime("%I:%M:%S %p").lstrip("0")
    return f"Live values from {when.strftime('%b')} {when.day}, {clock}"


def _show_logic_body():
    """Ladder rungs body (no timed refresh — callers choose fragment or one-shot)."""
    live_col, pull_col, reset_col = st.columns([1, 1, 1])
    with live_col:
        force_live = st.button("Update live values", type="primary")
    with pull_col:
        pull = st.button(
            "Refresh program",
            type="primary",
            help="Openness: pull/export from TIA, rebuild ladder, check tags on the PLC",
        )
    with reset_col:
        if st.button(
            "Hard reset",
            help="Reload SLICBOT's code, drop the PLC session, and redraw. "
                 "Use this if Logic view still looks old after an update.",
        ):
            st.session_state.hard_reset = True
            st.rerun(scope="app")
    if st.session_state.pop("hard_reset_notice", False):
        st.success("Hard reset done. Code reloaded and the PLC session was dropped.")
    if pull:
        bar = st.progress(10, text="Pulling program from TIA…")
        export = refresh.run_openness_export()
        bar.progress(70, text="Rebuilding logic…")
        logic = refresh.rebuild_logic()
        bar.progress(90, text="Checking tags on the PLC…")
        tags = refresh.check_tags()
        bar.progress(100, text="Done")
        bar.empty()
        st.session_state.logic_refresh = {
            "export": export,
            "logic": logic,
            "tags": tags,
            "ok": bool(logic.get("ok")) and bool(tags.get("ok") or not tags.get("missing")),
        }
        force_live = True
    report = st.session_state.get("logic_refresh")
    if report:
        exp = report.get("export") or {}
        logic = report.get("logic") or {}
        tags = report.get("tags") or {}
        if exp.get("stale"):
            st.error(exp.get("message") or "Export used the last saved TIA file, not your open window.")
        elif exp.get("ok"):
            st.success(exp.get("message") or "Openness export finished.")
        elif exp.get("skipped"):
            st.warning(exp.get("message") or "Openness export skipped — rebuilt from last XML export.")
        else:
            st.warning(exp.get("message") or "Openness export failed — rebuilt from last XML export.")
        if exp.get("log"):
            with st.expander("Openness export log", expanded=bool(exp.get("stale"))):
                st.code(exp["log"], language="text", wrap_lines=True)
        if logic.get("ok"):
            sheets = logic.get("sheets") or {}
            st.info(
                "Logic rebuilt: "
                + " · ".join(f"{k} {v.get('rungs', 0)} networks" for k, v in sheets.items())
            )
        elif logic.get("errors"):
            st.error("Logic rebuild: " + "; ".join(logic["errors"][:4]))
        if logic.get("warnings"):
            st.warning("Logic rebuild: " + "; ".join(logic["warnings"][:4]))
        if tags.get("error"):
            st.error(f"Tag check failed — PLC read error: {tags['error']}")
        elif tags.get("missing"):
            st.warning(
                f"Tag check: {len(tags.get('ok_tags') or [])} ok, "
                f"{len(tags['missing'])} missing on OPC — "
                + ", ".join(tags["missing"][:8])
                + ("…" if len(tags["missing"]) > 8 else "")
            )
        else:
            st.success(
                f"PLC check: all {len(tags.get('ok_tags') or [])} tags SLICBOT watches can be read "
                f"({tags.get('table_count', 0)} PLC tags in the export)."
            )
    live = read_live(force_log=force_live)
    if "error" in live:
        st.error(f"The PLC could not be read. {live['error']}")
        return
    st.caption(live_when(live.get("time", "")))
    # Block picker (not st.tabs): tabs rebuild every sheet on each tick.
    if "logic_block_radio" not in st.session_state:
        saved = _saved_logic()
        st.session_state.logic_block_radio = _LOGIC_NAMES[_LOGIC_KEYS.index(saved)]
    dark = theme_type() == "dark"
    if dark:
        st.html(
            """
            <style>
            [data-testid="stRadio"] label,
            [data-testid="stRadio"] label p,
            [data-testid="stRadio"] label span {
              color: #FFFFFF !important;
              -webkit-text-fill-color: #FFFFFF !important;
              opacity: 1 !important;
            }
            [data-testid="stRadio"] [role="radiogroup"] {
              gap: 0.35rem 1rem !important;
              border-bottom: 1px solid #5C5C5C !important;
              padding-bottom: 0.35rem !important;
            }
            </style>
            <script>
            (function () {
              const paint = () => {
                document.querySelectorAll('[data-testid="stRadio"] label, [data-testid="stRadio"] label p, [data-testid="stRadio"] label span').forEach((el) => {
                  el.style.setProperty("color", "#FFFFFF", "important");
                  el.style.setProperty("-webkit-text-fill-color", "#FFFFFF", "important");
                });
              };
              paint();
              setTimeout(paint, 40);
            })();
            </script>
            """,
            unsafe_allow_javascript=True,
        )
    picked = st.radio(
        "Block",
        list(_LOGIC_NAMES),
        horizontal=True,
        label_visibility="collapsed",
        key="logic_block_radio",
    )
    which = _LOGIC_KEYS[_LOGIC_NAMES.index(picked)] if picked in _LOGIC_NAMES else _saved_logic()
    if which != st.session_state.get("logic_which"):
        st.session_state.logic_which = which
        _store_logic(which)
    values = live["values"]
    # Only the active block is rebuilt each tick.
    page, height = ladder.sheet_html(values, which, crew=not technical, dark=theme_type() == "dark")
    st.iframe(page, width="stretch", height=height)


@st.fragment(run_every=timedelta(seconds=5))
def show_logic():
    """Ladder rungs: refresh the active block on a slow timer (standalone menu)."""
    _show_logic_body()


def show_logic_once():
    """Ladder rungs without auto-refresh — used by SLIC Portal Fleet."""
    _show_logic_body()


def _tag_table(rows, height: int, numbered: bool = False) -> None:
    """Plain table in the app palette. st.dataframe follows Streamlit's native theme (white
    here), so tag tables are drawn with the same dark/light colours as the Chart.
    numbered=True adds a "#" column (1..N), so the last number is the tag count."""
    from html import escape

    t = _THEME[theme_type()]
    rows = [dict(r) for r in (rows or [])]
    if numbered:
        rows = [{"#": i, **r} for i, r in enumerate(rows, 1)]
    cols = list(rows[0].keys()) if rows else ["Tag", "Value"]
    head = "".join(f"<th>{escape(str(c))}</th>" for c in cols)
    if rows:
        body = "".join(
            "<tr>" + "".join(
                f"<td>{escape('' if r.get(c) is None else str(r.get(c)))}</td>" for c in cols
            ) + "</tr>"
            for r in rows
        )
    else:
        body = f'<tr><td colspan="{len(cols)}" class="slic-empty">No rows</td></tr>'
    st.html(
        f"""
        <style>
        .slic-tbl {{
            max-height: {height}px; overflow: auto; width: 100%; box-sizing: border-box;
            border: 1px solid {t["border"]}; border-radius: 6px; background: {t["panel"]};
        }}
        .slic-tbl table {{ width: 100%; border-collapse: collapse; font-size: 0.9rem; color: {t["text"]}; }}
        .slic-tbl th {{
            position: sticky; top: 0; z-index: 1; text-align: left; font-weight: 600;
            background: {t["chat_btn"]}; color: {t["text"]};
            padding: 0.45rem 0.7rem; border-bottom: 1px solid {t["border"]};
        }}
        .slic-tbl td {{
            padding: 0.4rem 0.7rem; border-bottom: 1px solid {t["border"]};
            white-space: nowrap; color: {t["text"]};
        }}
        .slic-tbl tr:last-child td {{ border-bottom: none; }}
        .slic-tbl .slic-empty {{ color: {t["muted"]}; }}
        </style>
        <div class="slic-tbl"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>
        """
    )


def _show_tags_body():
    """Tag Values body (no timed refresh)."""
    live = read_live(force_log=st.button("Update live values", type="primary"))
    if "error" in live:
        st.error(f"The PLC could not be read. {live['error']}")
        return
    st.caption(live_when(live.get("time", "")))
    values = live["values"]
    _tag_table([{"Tag": k, "Value": str(v)} for k, v in values.items()], 320, numbered=True)
    st.subheader("Inputs and outputs")
    st.caption("SQLite keeps a row when a point changes.")
    _tag_table(iodb.latest(), 460, numbered=True)
    recent_changes = iodb.changes()
    if recent_changes:
        with st.expander("Recent input and output changes"):
            _tag_table(recent_changes, 280)


@st.fragment(run_every=timedelta(seconds=5))
def show_tags():
    """Every watched tag. Menu path — slow auto refresh."""
    _show_tags_body()


def show_tags_once():
    """Tag Values without auto-refresh — used by SLIC Portal Fleet."""
    _show_tags_body()


def _show_diagram_body():
    """Diagram body (no timed refresh)."""
    live = read_live(force_log=st.button("Update live values", type="primary"))
    show_model(None if "error" in live else live.get("values"), True)
    if "error" in live:
        st.error(f"The PLC could not be read. {live['error']}")
        return
    st.caption(live_when(live.get("time", "")))
    values = live["values"]
    left, right = st.columns(2)
    with left:
        render_pump(explain.pump_view(values, "TP1"))
    with right:
        render_pump(explain.pump_view(values, "TP2"))
    tank = explain.tank_view(values)
    st.caption(
        f"Tank {tank['level']}% · setpoint {tank['setpoint']}% · "
        f"level control starts above {tank['start']}% and stops at {tank['stop']}%"
    )


@st.fragment(run_every=timedelta(seconds=5))
def show_diagram():
    """Transfer pump drawing and live pump cards. Menu: Diagram."""
    _show_diagram_body()


def show_questions():
    """SLICBOT menu: recent questions from every user (kept for non-Portal)."""
    st.header("Questions")
    st.caption("Newest first. Technical details are the notes kept beside a plain answer.")
    try:
        rows = logdb.recent_questions(40)
    except Exception:
        rows = []
    if not rows:
        st.write("No questions yet.")
        return
    for r in rows:
        with st.container(border=True):
            try:
                when = datetime.fromisoformat(r["asked_at"]).astimezone().strftime("%b %d, %I:%M %p")
            except (TypeError, ValueError):
                when = r.get("asked_at") or ""
            st.caption(f"{when} · {r.get('user_name') or 'unknown'} · {r.get('role') or 'no role'} · "
                       f"{r.get('prompt_version') or 'no prompt version'}")
            st.write(r.get("question_text") or "")
            st.markdown(r.get("answer_text") or "")
            if ai.can_see_tech_notes(role) and r.get("tech_notes"):
                with st.expander("Technical details", expanded=False):
                    st.code(r["tech_notes"], language="text", wrap_lines=True)


def show_chat_history(rig_filter: str | None = None) -> None:
    """Chat history list — Portal Rigs tab and shared with the left rail format."""
    st.header("Chat history")
    if rig_filter:
        st.caption(f"Chats for **{_rig_display_name(rig_filter)}**. Newest first.")
    else:
        st.caption("Newest first. Labels show Rig Name - first question.")
    user_name = st.session_state.get("user") or ""
    role_name = st.session_state.get("role") or ""
    try:
        chats = logdb.chat_list(user_name, 40, role=role_name)
    except Exception:
        chats = []
    if rig_filter:
        rid = (rig_filter or "").strip()
        chats = [
            c for c in chats
            if (c.get("rig_id") or "").strip() == rid
            or (c.get("rig_id") or "").strip() == ""
        ]
    if not chats:
        st.write("No chats yet.")
        return
    for i, chat in enumerate(chats):
        with st.container(border=True):
            try:
                when = datetime.fromisoformat(chat["last_at"]).astimezone().strftime(
                    "%b %d, %Y · %I:%M %p"
                )
            except (TypeError, ValueError):
                when = chat.get("last_at") or ""
            st.markdown(f"**{_chat_history_label(chat, limit=80)}**")
            st.caption(
                f"{when} · {chat.get('count') or 0} "
                f"question{'s' if (chat.get('count') or 0) != 1 else ''}"
            )
            if st.button("Open chat", key=f"portal_hist_open_{i}", type="primary"):
                st.session_state.conv_id = chat["id"]
                st.session_state.conv_init = True
                st.session_state.history = _restore_history(chat["id"])
                if PORTAL and chat.get("rig_id"):
                    for row in fleet.load():
                        if row.get("rig_id") == chat["rig_id"] or row.get("id") == chat["rig_id"]:
                            _fleet_select(row)
                            break
                open_screen("pumps")


def show_pumps():
    """Main chat tab — chat box only."""
    show_chat(TECH_SUGGESTIONS, "Ask anything...")


def _portal_display_name() -> str:
    return groupchat.clean_name(st.session_state.get("portal_display") or "") or ""


def _set_portal_display_name(name: str) -> str | None:
    cleaned = groupchat.clean_name(name)
    if not cleaned:
        return "Use 1–32 characters: letters, numbers, spaces, . _ -"
    st.session_state.portal_display = cleaned
    st.session_state.user = cleaned
    st.session_state.username = cleaned.lower().replace(" ", "_")
    _browser_cookie(
        "document.cookie = "
        f"'{_PORTAL_NAME_COOKIE}={cleaned}; Max-Age={_REMEMBER_SECONDS}; Path=/; SameSite=Lax';"
    )
    return None


@st.fragment(run_every=timedelta(seconds=3))
def _group_chat_feed() -> None:
    """Live room feed — refreshes so other users' messages show up."""
    rows = groupchat.recent(limit=200)
    if not rows:
        st.caption("No messages yet. Say hello.")
        return
    me = _portal_display_name()
    for row in rows:
        who = row.get("user_name") or "unknown"
        role_label = (row.get("role") or "").strip()
        mine = bool(me) and who.lower() == me.lower()
        base = f"{who} (you)" if mine else who
        label = f"{base} · {role_label}" if role_label else base
        with st.chat_message(label):
            try:
                when = datetime.fromisoformat(row["sent_at"]).astimezone().strftime("%I:%M %p")
            except (TypeError, ValueError):
                when = row.get("sent_at") or ""
            st.caption(when)
            st.write(row.get("body") or "")


def show_group_chat() -> None:
    """Shared room for technicians — every Portal browser sees the same thread."""
    st.header("Group chat")
    st.caption(
        "ECS technicians only — shared room for SLIC Portal. Messages are stored on this "
        f"server (`{groupchat.PATH.name}`) so other ECS users can join from another PC or browser."
    )

    current = _portal_display_name()
    with st.form("portal_display_name"):
        name = st.text_input(
            "Your display name",
            value=current,
            placeholder="e.g. Irvin",
            help="Other people see this name on your messages.",
        )
        if st.form_submit_button("Save name", type="primary"):
            err = _set_portal_display_name(name)
            if err:
                st.error(err)
            else:
                st.success(f"Signed into group chat as {st.session_state.portal_display}.")
                st.rerun()

    if not _portal_display_name():
        st.info("Choose a display name above before posting.")
        _group_chat_feed()
        return

    st.caption(f"Posting as **{_portal_display_name()}**")
    _group_chat_feed()
    typed = st.chat_input("Message the group...")
    if typed:
        _, err = groupchat.post(
            _portal_display_name(),
            typed,
            role=st.session_state.get("role") or "",
        )
        if err:
            st.error(err)
        else:
            st.rerun()


def _cookie_rig() -> str:
    raw = (_cookie_map().get(_RIG_COOKIE) or "").strip()
    return raw if _RIG_ID_RE.fullmatch(raw) else ""


def _store_rig(plc_id: str) -> None:
    """Remember the selected Portal rig in a browser cookie."""
    pick = (plc_id or "").strip()
    if not _RIG_ID_RE.fullmatch(pick):
        return
    if _cookie_rig() == pick:
        return
    _browser_cookie(
        "document.cookie = "
        f"'{_RIG_COOKIE}={pick}; Max-Age={_REMEMBER_SECONDS}; Path=/; SameSite=Lax';"
    )


def _clear_stored_rig() -> None:
    if not _cookie_rig():
        return
    _browser_cookie(
        "document.cookie = "
        f"'{_RIG_COOKIE}=; Max-Age=0; Path=/; SameSite=Lax';"
    )


def _restore_saved_rig() -> None:
    """Load last-picked rig from cookie into session (once per browser session)."""
    if not PORTAL or st.session_state.get("fleet_plc_id"):
        return
    if st.session_state.get("_fleet_rig_restored"):
        return
    st.session_state._fleet_rig_restored = True
    saved = _cookie_rig()
    if not saved:
        return
    for row in fleet.load():
        if row.get("id") == saved:
            st.session_state.fleet_plc_id = saved
            st.session_state.fleet_tab = st.session_state.get("fleet_tab") or "Logic view"
            return
    _clear_stored_rig()


def _fleet_selected() -> dict | None:
    """Active rig/PLC chosen on the Rigs page, or None."""
    if not PORTAL:
        return None
    plc_id = st.session_state.get("fleet_plc_id")
    if not plc_id:
        return None
    for row in fleet.load():
        if row.get("id") == plc_id:
            return row
    st.session_state.pop("fleet_plc_id", None)
    _clear_stored_rig()
    return None


def _fleet_select(row: dict) -> None:
    st.session_state.fleet_plc_id = row["id"]
    st.session_state.fleet_tab = st.session_state.get("fleet_tab") or "Status"
    # Open Status when a rig is chosen so the overview is first.
    st.session_state.portal_fleet_tool = "Status"
    plc.set_url(row.get("opc_url") or "")
    st.session_state.pop("snap", None)
    _store_rig(row["id"])


def _fleet_pick_and_check(
    row: dict,
    *,
    clear_online: bool = False,
    clear_offline: bool = False,
) -> None:
    """Select a rig from the top-bar dropdown and immediately re-ping fleet status."""
    _ensure_portal_status(force=True)
    fresh = next(
        (
            r
            for r in (st.session_state.get("portal_status") or [])
            if r.get("id") == row.get("id")
        ),
        row,
    )
    _fleet_select(fresh)
    if clear_offline:
        st.session_state._fleet_clear_offline = True
    if clear_online:
        st.session_state._fleet_clear_online = True
    if st.session_state.get("screen") != "fleet":
        st.session_state.screen = "fleet"
        _store_screen("fleet")
    st.rerun()


def _fleet_clear() -> None:
    st.session_state.pop("fleet_plc_id", None)
    plc.set_url(None)
    st.session_state.pop("snap", None)
    _clear_stored_rig()


def _consume_fleet_rig_query() -> None:
    """Apply top-bar Online/Offline dropdown picks from ?fleet_rig= / ?fleet_clear=1."""
    if not PORTAL or not st.session_state.get("username"):
        return
    params = st.query_params
    clear = (params.get("fleet_clear") or "").strip() in {"1", "true", "yes"}
    rig_id = (params.get("fleet_rig") or "").strip()
    if not clear and not rig_id:
        return
    # Drop query flags so refresh does not keep re-applying.
    try:
        if "fleet_rig" in params:
            del st.query_params["fleet_rig"]
        if "fleet_clear" in params:
            del st.query_params["fleet_clear"]
    except Exception:
        pass
    if clear:
        if st.session_state.get("fleet_plc_id"):
            _fleet_clear()
        if st.session_state.get("screen") != "fleet":
            st.session_state.screen = "fleet"
            _store_screen("fleet")
        return
    for row in fleet.load():
        if row.get("id") == rig_id:
            _fleet_select(row)
            if st.session_state.get("screen") != "fleet":
                st.session_state.screen = "fleet"
                _store_screen("fleet")
            return


def _apply_fleet_plc() -> dict | None:
    """Keep the OPC reader pointed at the Fleet selection while Portal is open."""
    row = _fleet_selected()
    if row:
        plc.set_url(row.get("opc_url") or "")
    elif PORTAL:
        plc.set_url(None)
    return row


def _fleet_fmt_when(raw: str) -> str:
    try:
        return datetime.fromisoformat(raw).astimezone().strftime("%b %d, %Y · %I:%M %p")
    except (TypeError, ValueError):
        return raw or ""


def _fleet_status_row(selected: dict | None, status_rows: list) -> dict | None:
    """Merge registry selection with latest ping row."""
    if not selected:
        return None
    for row in status_rows:
        if row.get("id") == selected.get("id"):
            return {**selected, **row}
    return dict(selected)


def _fleet_status_card_html(live: dict, info: dict, uptime_text: str) -> str:
    """Status card markup; uptime_text is the live 'Live for …' / 'Offline for …' line."""
    online = bool(live.get("online"))
    status_word = "Online" if online else "Offline"
    led = "#22c55e" if online else "#ef4444"
    glow = "rgba(34,197,94,0.75)" if online else "rgba(239,68,68,0.75)"
    desc = (info.get("description") or "").strip() or (live.get("notes") or "").strip() or "—"
    ver = (info.get("program_version") or "").strip() or "Not set (placeholder)"
    lat = (
        f"{live.get('latency_ms')} ms"
        if online and live.get("latency_ms") is not None
        else "—"
    )
    title = _fleet_html_escape(
        f"{live.get('rig_id') or 'Rig'} · {live.get('name') or live.get('host') or ''}"
    )
    t = _THEME[theme_type()]
    return f"""
        <div style="
            border: 1px solid {t["chat_border"]};
            background: {t["chat_bg"]};
            border-radius: 10px;
            padding: 1rem 1.1rem;
            margin-bottom: 0.35rem;
        ">
          <div style="display:flex;align-items:center;gap:0.55rem;margin-bottom:0.85rem;">
            <span style="
              width:0.7rem;height:0.7rem;border-radius:50%;
              background:{led};box-shadow:0 0 8px {glow};display:inline-block;
            "></span>
            <strong style="color:{t["text"]};font-size:1.05rem;">{title}</strong>
          </div>
          <div style="color:{t["text"]};line-height:1.55;font-size:0.95rem;">
            <div><strong>Status:</strong> {status_word} · ping {_fleet_html_escape(str(lat))}</div>
            <div><strong>Uptime:</strong> {_fleet_html_escape(uptime_text)}</div>
            <div><strong>IP address:</strong> {_fleet_html_escape(live.get("host") or "—")}</div>
            <div><strong>Description:</strong> {_fleet_html_escape(desc)}</div>
            <div><strong>PLC program:</strong> {_fleet_html_escape(ver)}</div>
            <div style="opacity:0.75;font-size:0.85rem;margin-top:0.35rem;">
              OPC {_fleet_html_escape(live.get("opc_url") or "—")}
            </div>
          </div>
        </div>
        """


def _show_fleet_status_box(live: dict) -> None:
    info = fleetdb.get_info(live.get("id") or "")
    up = fleetdb.get_uptime(live.get("id") or "")
    online = bool(live.get("online"))
    # Prefer DB since stamps so the timer survives a page refresh.
    if online and up.get("online_since"):
        live = {**live, "online_since": up.get("online_since"), "last_uptime_secs": up.get("last_uptime_secs")}
    elif not online and up.get("offline_since"):
        live = {
            **live,
            "offline_since": up.get("offline_since"),
            "last_uptime_secs": up.get("last_uptime_secs"),
        }
    plc_id = live.get("id") or ""
    cur = fleetdb.get_uptime(plc_id)
    since = cur.get("online_since") if online else cur.get("offline_since")
    if not since:
        since = live.get("online_since") if online else live.get("offline_since")
    uptime_line = fleetdb.uptime_label(online=online, since=since)
    last_up = cur.get("last_uptime_secs")
    if last_up is None:
        last_up = live.get("last_uptime_secs")
    if not online and last_up:
        uptime_line = f"{uptime_line} · last live {fleetdb.format_duration(last_up)}"

    # Static card (no 1s fragment) — uptime refreshes on dropdown pick / page rerun only.
    st.markdown(
        _fleet_status_card_html(live, info, uptime_line),
        unsafe_allow_html=True,
    )

    with st.expander("Uptime history (troubleshooting)", expanded=True):
        sessions = fleetdb.list_uptime_sessions(live.get("id") or "", limit=15)
        if not sessions:
            st.caption("No uptime sessions recorded yet. They appear after status checks.")
        else:
            for s in sessions:
                started = _fleet_fmt_when(s.get("started_at") or "")
                ended = _fleet_fmt_when(s.get("ended_at") or "") if s.get("ended_at") else "still open"
                reason = s.get("end_reason") or ("open" if not s.get("ended_at") else "—")
                st.caption(
                    f"**{s.get('duration_label') or '—'}** · started {started} · "
                    f"ended {ended} · {reason}"
                )
        events = fleetdb.list_uptime_events(live.get("id") or "", limit=12)
        if events:
            st.markdown("**Recent online/offline events**")
            for ev in events:
                when = _fleet_fmt_when(ev.get("at") or "")
                kind = ev.get("event_type") or "check"
                detail = ev.get("detail") or ""
                st.caption(f"{when} · {kind} · {detail}")
    with st.expander("Edit description / upload PLC program", expanded=True):
        with st.form("portal_fleet_info_edit"):
            new_desc = st.text_area(
                "Description",
                value=info.get("description") or live.get("notes") or "",
                height=90,
            )
            st.caption(
                "Upload the PLC program for this rig — TIA, STEP 7, Click, GE, or any other "
                "export. The file name becomes the program version on the status card."
            )
            up = st.file_uploader(
                "PLC program file",
                type=None,
                accept_multiple_files=False,
                key=f"portal_program_up_{live.get('id') or ''}",
            )
            if info.get("program_name"):
                when = _fleet_fmt_when(info.get("program_uploaded_at") or "")
                st.caption(
                    f"Current program: {info.get('program_name')}"
                    + (f" · uploaded {when}" if when else "")
                )
            if st.form_submit_button("Upload", type="primary"):
                who = (
                    _portal_display_name()
                    or st.session_state.get("user")
                    or st.session_state.get("username")
                    or ""
                )
                if up is None:
                    # Description-only save when no file is picked.
                    _, err = fleetdb.set_info(
                        live.get("id") or "",
                        description=new_desc,
                        updated_by=who,
                    )
                    if err:
                        st.error(err)
                    else:
                        st.success("Description saved.")
                        st.rerun()
                else:
                    _, err = fleetdb.store_program(
                        live.get("id") or "",
                        data=up.getvalue(),
                        file_name=up.name or "program",
                        description=new_desc,
                        uploaded_by=who,
                    )
                    if err:
                        st.error(err)
                    else:
                        st.success(f"Uploaded {up.name or 'program'}.")
                        st.rerun()


def _readme_body_html(body: str) -> str:
    """Keep Enter as line breaks (st.write collapses them to spaces)."""
    text = (body or "").replace("\r\n", "\n").replace("\r", "\n")
    safe = (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    return safe.replace("\n", "<br>")


def _readme_format_note_body(
    *,
    date_s: str,
    technician: str,
    file_version: str,
    changes: str,
    reason: str,
    status: str,
    extra: str,
) -> str:
    """Structured README note body matching the Add note form."""
    return (
        f"Date: {date_s.strip()}\n"
        f"Technician: {technician.strip()}\n"
        f"File / Version: {file_version.strip()}\n"
        f"Changes made: {changes.strip()}\n"
        f"Reason / Condition: {reason.strip()}\n"
        f"Status (Downloaded / Tested — Where & How): {status.strip()}\n"
        f"Additional Notes:\n{(extra or '').strip()}"
    ).strip()


def _readme_save(plc_id: str, body: str, author: str, event_at: str | None = None) -> str | None:
    _, err = fleetdb.add_readme(
        plc_id,
        body,
        author=author,
        event_at=event_at,
    )
    return err


def _readme_parse_date(text: str) -> tuple[str | None, str | None]:
    """Return (iso_event_at, error). Accepts YYYY-MM-DD."""
    raw = (text or "").strip()
    if not raw:
        return None, None
    try:
        d = datetime.strptime(raw[:10], "%Y-%m-%d").date()
    except ValueError:
        return None, "Date must be YYYY-MM-DD."
    local_tz = datetime.now().astimezone().tzinfo
    now_t = datetime.now().astimezone().time().replace(microsecond=0)
    event = datetime.combine(d, now_t).replace(tzinfo=local_tz)
    return event.isoformat(timespec="seconds"), None


@st.dialog("Add README note", width="large")
def add_readme_dialog(plc_id: str) -> None:
    """Popup: structured Note form + freeform Manual tab."""
    who = (
        _portal_display_name()
        or st.session_state.get("user")
        or st.session_state.get("username")
        or "technician"
    )
    today_s = datetime.now().astimezone().strftime("%Y-%m-%d")
    note_tab, manual_tab = st.tabs(["Note", "Manual"])

    with note_tab:
        with st.form(f"readme_note_form_{plc_id}", clear_on_submit=False):
            c1, c2 = st.columns(2)
            with c1:
                note_date = st.text_input("Date", value=today_s, placeholder="YYYY-MM-DD")
            with c2:
                technician = st.text_input("Technician", value=who)
            file_version = st.text_input(
                "File / Version",
                value="",
                placeholder="e.g. pump_logic_v12.acd",
            )
            changes = st.text_area("Changes made", height=90, placeholder="What was changed?")
            reason = st.text_area(
                "Reason / Condition",
                height=80,
                placeholder="Why / under what condition?",
            )
            status = st.text_area(
                "Status (Downloaded / Tested - Where & How)",
                height=80,
                placeholder="Downloaded / tested - where and how?",
            )
            extra = st.text_area(
                "Additional Notes",
                height=90,
                placeholder="Anything else the next tech should know?",
            )
            saved = st.form_submit_button("Save note", type="primary", width="stretch")
        if saved:
            if not any(
                (x or "").strip()
                for x in (file_version, changes, reason, status, extra)
            ):
                st.error("Fill in at least one note field before saving.")
            else:
                event_iso, derr = _readme_parse_date(note_date)
                if derr:
                    st.error(derr)
                else:
                    body = _readme_format_note_body(
                        date_s=(note_date or "").strip() or today_s,
                        technician=technician,
                        file_version=file_version,
                        changes=changes,
                        reason=reason,
                        status=status,
                        extra=extra,
                    )
                    err = _readme_save(
                        plc_id,
                        body,
                        author=(technician or who).strip(),
                        event_at=event_iso,
                    )
                    if err:
                        st.error(err)
                    else:
                        st.session_state.pop("portal_readme_dialog_plc", None)
                        st.rerun()

    with manual_tab:
        with st.form(f"readme_manual_form_{plc_id}", clear_on_submit=False):
            st.caption("Freeform note — saved as written. Uses current date/time.")
            manual_body = st.text_area(
                "Manual note",
                height=220,
                placeholder="What should the next tech know?",
            )
            saved_m = st.form_submit_button("Save manual note", type="primary", width="stretch")
        if saved_m:
            err = _readme_save(plc_id, manual_body, author=who, event_at=None)
            if err:
                st.error(err)
            else:
                st.session_state.pop("portal_readme_dialog_plc", None)
                st.rerun()


def _render_readme_note(note: dict, *, plc_id: str, t: dict, compact: bool = False) -> None:
    """One README note card (full or one-line preview)."""
    when = _fleet_fmt_when(note.get("event_at") or note.get("updated_at") or "")
    author = note.get("author") or "technician"
    body = (note.get("body") or "").strip()
    preview = body.replace("\n", " · ")
    if len(preview) > 90:
        preview = preview[:87] + "…"
    with st.container(border=True):
        st.caption(f"{when} · {author}")
        if compact:
            st.markdown(
                f'<div style="color:{t["muted"]};font-size:0.88rem;white-space:nowrap;'
                f'overflow:hidden;text-overflow:ellipsis;">{_fleet_html_escape(preview)}</div>',
                unsafe_allow_html=True,
            )
        else:
            st.markdown(
                f'<div style="color:{t["text"]};white-space:pre-wrap;'
                f'word-break:break-word;line-height:1.4;">'
                f'{_readme_body_html(body)}</div>',
                unsafe_allow_html=True,
            )
        if st.button(
            "Delete",
            key=f"portal_readme_del_{note.get('id')}",
            type="secondary",
        ):
            err = fleetdb.delete_readme(int(note.get("id") or 0), plc_id)
            if err:
                st.error(err)
            else:
                st.rerun()


def _show_fleet_readme_box(live: dict) -> None:
    plc_id = live.get("id") or ""
    t = _THEME[theme_type()]
    st.markdown(
        f"""
        <div style="
            border: 1px solid {t["chat_border"]};
            background: {t["chat_bg"]};
            border-radius: 10px;
            padding: 1rem 1.1rem 0.35rem;
            margin-bottom: 0.35rem;
        ">
          <strong style="color:{t["text"]};font-size:1.05rem;">README</strong>
          <div style="color:{t["muted"]};font-size:0.85rem;margin-top:0.2rem;">
            Newest note first. Open an older note to read it in the scroll list.
          </div>
        </div>
        <style>
        .st-key-slic_readme_older {{
            max-height: min(42rem, 58vh) !important;
            overflow-y: auto !important;
            overflow-x: hidden !important;
            padding-right: 0.25rem !important;
            margin: 0.35rem 0 0.55rem 0 !important;
        }}
        .st-key-slic_readme_older [data-testid="stExpander"] {{
            margin-bottom: 0.45rem !important;
        }}
        /* Only stretch when a note is open — collapsed rows stay compact */
        .st-key-slic_readme_older [data-testid="stExpander"] details[open] {{
            min-height: 12rem !important;
        }}
        .st-key-slic_readme_older [data-testid="stExpander"] details:not([open]) {{
            min-height: 0 !important;
            height: auto !important;
        }}
        .st-key-slic_readme_older [data-testid="stExpander"] [data-testid="stMarkdownContainer"] {{
            max-height: none !important;
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )
    notes = fleetdb.list_readme(plc_id)
    if notes:
        latest, older = notes[0], notes[1:]
        st.caption("Latest")
        _render_readme_note(latest, plc_id=plc_id, t=t, compact=False)
        if older:
            st.caption(f"Older notes ({len(older)})")
            with st.container(key="slic_readme_older"):
                for i, note in enumerate(older):
                    when = _fleet_fmt_when(note.get("event_at") or note.get("updated_at") or "")
                    author = note.get("author") or "technician"
                    label = f"{when} · {author}"
                    # Open the first older note so the taller list is useful immediately.
                    with st.expander(label, expanded=(i == 0)):
                        body = (note.get("body") or "").strip()
                        st.markdown(
                            f'<div style="color:{t["text"]};white-space:pre-wrap;'
                            f'word-break:break-word;line-height:1.45;min-height:8rem;">'
                            f'{_readme_body_html(body)}</div>',
                            unsafe_allow_html=True,
                        )
                        if st.button(
                            "Delete",
                            key=f"portal_readme_del_{note.get('id')}",
                            type="secondary",
                        ):
                            err = fleetdb.delete_readme(int(note.get("id") or 0), plc_id)
                            if err:
                                st.error(err)
                            else:
                                st.rerun()
    else:
        st.caption("No README notes yet for this rig.")

    if st.button("Add note", type="primary", key=f"portal_readme_add_{plc_id}"):
        st.session_state.portal_readme_dialog_plc = plc_id
    # Keep dialog open across widget interactions inside it.
    if st.session_state.get("portal_readme_dialog_plc") == plc_id:
        add_readme_dialog(plc_id)


# Chat tables live in the log DB; group messages live in their own file.
# Portal Database review: client/driller chats (from SLICBOT) vs ECS technician chats.
_CHAT_LOG_TABLES = ("conversations", "questions", "chat_hidden", "feedback_review")


def _portal_db_catalog() -> list[dict]:
    """SQLite databases / review buckets the portal can browse."""
    log_path = Path(config.LOG_DB)
    group_path = groupchat.PATH if PORTAL else None
    items = [
        {
            "key": "fleet",
            "label": "Fleet / PLC info",
            "path": fleetdb.PATH if PORTAL else None,
        },
        {
            "key": "knowledge",
            "label": "Knowledge base",
            "path": knowledge.PATH if PORTAL else None,
        },
        {
            "key": "driller_chat",
            "label": "Client / Driller chat",
            "path": None,
            "virtual": True,
            "review": True,
            "roles": list(logdb.DRILLER_ROLES),
            "include_group": False,
            "sources": [
                {
                    "label": "Rig chat (Q&A)",
                    "path": log_path,
                    "tables": list(_CHAT_LOG_TABLES),
                },
            ],
        },
        {
            "key": "technician_chat",
            "label": "ECS Technician chat",
            "path": None,
            "virtual": True,
            "review": True,
            "roles": list(logdb.TECH_REVIEW_ROLES),
            "include_group": bool(PORTAL),
            "sources": [
                {
                    "label": "Rig chat (Q&A)",
                    "path": log_path,
                    "tables": list(_CHAT_LOG_TABLES),
                },
                *(
                    [{
                        "label": "Group chat",
                        "path": group_path,
                        "tables": None,
                    }] if PORTAL else []
                ),
            ],
        },
        {
            "key": "log",
            "label": "SLICBOT log / accounts",
            "path": log_path,
            "exclude_tables": list(_CHAT_LOG_TABLES),
        },
    ]
    out = []
    for item in items:
        if item.get("virtual"):
            sources = []
            total_size = 0
            any_exists = False
            for src in item.get("sources") or []:
                path = src.get("path")
                if path is None:
                    continue
                path = Path(path)
                exists = path.is_file()
                size = path.stat().st_size if exists else 0
                if exists:
                    any_exists = True
                    total_size += size
                sources.append({**src, "path": path, "exists": exists, "size": size})
            if not sources:
                continue
            out.append({
                **item,
                "sources": sources,
                "path": sources[0]["path"],
                "exists": any_exists,
                "size": total_size,
            })
            continue
        path = item.get("path")
        if path is None:
            continue
        path = Path(path)
        out.append({
            **item,
            "path": path,
            "exists": path.is_file(),
            "size": path.stat().st_size if path.is_file() else 0,
        })
    return out


def _sqlite_tables(db_path: Path, exclude: list[str] | None = None) -> list[str]:
    if not db_path.is_file():
        return []
    skip = set(exclude or ())
    with sqlite3.connect(str(db_path), timeout=10) as c:
        rows = c.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name NOT LIKE 'sqlite_%' "
            "ORDER BY name"
        ).fetchall()
    return [r[0] for r in rows if r and r[0] and r[0] not in skip]


def _virtual_chat_tables(db: dict) -> list[dict]:
    """Flatten chat review sources into selectable table entries."""
    out = []
    for src in db.get("sources") or []:
        path = src.get("path")
        if path is None or not Path(path).is_file():
            continue
        path = Path(path)
        present = set(_sqlite_tables(path))
        wanted = src.get("tables")
        names = [n for n in wanted if n in present] if wanted is not None else sorted(present)
        for name in names:
            out.append({
                "key": f"{src.get('label') or path.stem}::{name}",
                "label": f"{name} · {src.get('label') or path.name}",
                "table": name,
                "path": path,
                "source_label": src.get("label") or path.name,
            })
    return out


def _sqlite_table_rows(
    db_path: Path,
    table: str,
    limit: int = 500,
    where_sql: str = "",
    where_params: tuple = (),
) -> tuple[list[str], list[tuple]]:
    """Return (column names, row tuples) for a table. Read-only."""
    name = (table or "").strip()
    if not name or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        return [], []
    lim = max(1, min(int(limit or 500), 5000))
    clause = f" WHERE {where_sql}" if where_sql else ""
    with sqlite3.connect(str(db_path), timeout=10) as c:
        c.row_factory = sqlite3.Row
        cols = [r[1] for r in c.execute(f"PRAGMA table_info({name})").fetchall()]
        rows = c.execute(
            f'SELECT * FROM "{name}"{clause} LIMIT ?',
            (*where_params, lim),
        ).fetchall()
    return cols, [tuple(r) for r in rows]


def _sqlite_table_count(
    db_path: Path,
    table: str,
    where_sql: str = "",
    where_params: tuple = (),
) -> int:
    name = (table or "").strip()
    if not name or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        return 0
    clause = f" WHERE {where_sql}" if where_sql else ""
    with sqlite3.connect(str(db_path), timeout=10) as c:
        row = c.execute(
            f'SELECT COUNT(*) FROM "{name}"{clause}',
            where_params,
        ).fetchone()
    return int(row[0] or 0) if row else 0


def _role_table_filter(table: str, roles: list[str]) -> tuple[str, tuple]:
    """Optional WHERE for role-scoped chat tables."""
    role_list = [r for r in roles if r]
    if not role_list:
        return "", ()
    placeholders = ",".join("?" * len(role_list))
    if table == "conversations":
        return f"role IN ({placeholders})", tuple(role_list)
    if table == "questions":
        return f"role IN ({placeholders})", tuple(role_list)
    if table == "feedback_review":
        return (
            f"question_id IN (SELECT question_id FROM questions WHERE role IN ({placeholders}))",
            tuple(role_list),
        )
    if table == "chat_hidden":
        return (
            f"conversation_id IN (SELECT conversation_id FROM conversations "
            f"WHERE role IN ({placeholders}))",
            tuple(role_list),
        )
    return "", ()


def _show_chat_review(db: dict) -> None:
    """Readable conversation threads for training / labeling."""
    roles = list(db.get("roles") or [])
    try:
        convs = logdb.list_conversations_for_roles(roles, limit=300)
    except Exception:
        convs = []
    if not convs:
        st.info("No conversations for these roles yet.")
    else:
        options = {}
        for c in convs:
            uid = c.get("user_id") or "unknown"
            role = c.get("role") or "?"
            title = (c.get("title") or "(empty)").replace("\n", " ")
            if len(title) > 60:
                title = title[:59].rstrip() + "…"
            rig = c.get("rig_id") or ""
            turns = c.get("turn_count") or 0
            label = f"{uid} ({role}) · {title}"
            if rig:
                label += f" · {rig}"
            label += f" · {turns} turn{'s' if turns != 1 else ''}"
            options[label] = c["conversation_id"]
        pick = st.selectbox(
            "Conversation",
            list(options.keys()),
            key=f"portal_db_review_conv_{db['key']}",
        )
        payload = logdb.conversation_review(options[pick])
        if not payload:
            st.warning("Could not load that conversation.")
        else:
            header = payload["conversation"]
            st.caption(
                f"user_id **{header.get('user_id') or 'unknown'}** · "
                f"role **{header.get('role') or '?'}** · "
                f"rig `{header.get('rig_id') or '—'}` · "
                f"updated {header.get('updated_at') or '—'}"
            )
            turns = payload.get("turns") or []
            if not turns:
                st.caption("No turns logged yet.")
            for t in turns:
                who = t.get("user_name") or header.get("user_id") or "unknown"
                role = t.get("role") or header.get("role") or "?"
                try:
                    when = datetime.fromisoformat(t["asked_at"]).astimezone().strftime(
                        "%b %d, %Y · %I:%M %p"
                    )
                except (TypeError, ValueError, KeyError):
                    when = t.get("asked_at") or ""
                with st.container(border=True):
                    st.markdown(f"**{who} ({role})** · {when}")
                    st.write(t.get("question_text") or "")
                    st.markdown("**assistant**")
                    st.write(t.get("answer_text") or "")
                    notes = (t.get("tech_notes") or "").strip()
                    if notes:
                        with st.expander("Technical notes"):
                            st.write(notes)

    if db.get("include_group"):
        st.subheader("Group chat")
        try:
            rows = groupchat.recent(limit=200)
        except Exception:
            rows = []
        if not rows:
            st.caption("No group messages yet.")
        else:
            for row in rows:
                who = row.get("user_name") or "unknown"
                role = (row.get("role") or "").strip() or "?"
                try:
                    when = datetime.fromisoformat(row["sent_at"]).astimezone().strftime(
                        "%b %d, %Y · %I:%M %p"
                    )
                except (TypeError, ValueError, KeyError):
                    when = row.get("sent_at") or ""
                with st.container(border=True):
                    st.markdown(f"**{who} ({role})** · {when}")
                    st.write(row.get("body") or "")


def _show_chat_tables(db: dict) -> None:
    """Raw table browser scoped to this review bucket's roles."""
    bits = []
    for src in db.get("sources") or []:
        if src.get("exists"):
            bits.append(f"`{src['path']}` · {src['size']:,} bytes")
        else:
            bits.append(f"`{src['path']}` · missing")
    st.caption(" · ".join(bits) if bits else "No chat database files yet.")
    table_entries = _virtual_chat_tables(db)
    if not table_entries:
        st.warning("No chat tables found yet.")
        return
    table_labels = {e["label"]: e["key"] for e in table_entries}
    pick_table_label = st.selectbox(
        "Table", list(table_labels.keys()), key=f"portal_db_table_{db['key']}"
    )
    entry = next(e for e in table_entries if e["key"] == table_labels[pick_table_label])
    table_path = entry["path"]
    table = entry["table"]
    roles = list(db.get("roles") or [])
    where_sql, where_params = ("", ())
    if entry.get("source_label") != "Group chat":
        where_sql, where_params = _role_table_filter(table, roles)
    limit = st.select_slider(
        "Rows to show",
        options=[50, 100, 250, 500, 1000, 2000],
        value=500,
        key=f"portal_db_limit_{db['key']}",
    )
    total = _sqlite_table_count(table_path, table, where_sql, where_params)
    cols, rows = _sqlite_table_rows(table_path, table, limit=limit, where_sql=where_sql, where_params=where_params)
    st.caption(
        f"{total:,} row{'s' if total != 1 else ''} total"
        + (f" · showing first {len(rows):,}" if total > len(rows) else "")
    )
    if not cols:
        st.info("Could not read that table.")
        return
    st.dataframe(
        [dict(zip(cols, row)) for row in rows],
        width="stretch",
        hide_index=True,
    )


def show_database() -> None:
    """Browse portal SQLite databases and review chat threads (read-only)."""
    st.header("Database")
    st.caption(
        "Read-only view for ECS review and training. "
        "Client / Driller chat comes from SLICBOT (clients never use Portal). "
        "ECS Technician chat is Portal Q&A plus group chat — user_id and role on every turn."
    )

    catalog = _portal_db_catalog()
    if not catalog:
        st.info("No databases are registered for browsing.")
        return

    labels = {}
    for item in catalog:
        if item.get("virtual"):
            role_bit = ", ".join(item.get("roles") or [])
            title = f"{item['label']}" + (f" — {role_bit}" if role_bit else "")
            if not item.get("exists"):
                title += " — missing"
        else:
            title = f"{item['label']} ({item['path'].name})"
            if not item.get("exists"):
                title += " — missing"
        labels[title] = item["key"]
    pick_label = st.selectbox("Database", list(labels.keys()), key="portal_db_pick")
    pick_key = labels[pick_label]
    db = next(item for item in catalog if item["key"] == pick_key)

    if db.get("review"):
        mode = st.radio(
            "View",
            ["Review", "Tables"],
            horizontal=True,
            key=f"portal_db_mode_{pick_key}",
        )
        if mode == "Review":
            _show_chat_review(db)
        else:
            _show_chat_tables(db)
        return

    st.caption(
        f"`{db['path']}`"
        + (
            f" · {db['size']:,} bytes"
            if db["exists"]
            else " · file not created yet"
        )
    )
    if not db["exists"]:
        st.warning("This database file does not exist yet.")
        return

    tables = _sqlite_tables(db["path"], exclude=db.get("exclude_tables"))
    if not tables:
        st.info("No tables in this database.")
        return

    table = st.selectbox("Table", tables, key=f"portal_db_table_{pick_key}")
    limit = st.select_slider(
        "Rows to show",
        options=[50, 100, 250, 500, 1000, 2000],
        value=500,
        key=f"portal_db_limit_{pick_key}",
    )
    total = _sqlite_table_count(db["path"], table)
    cols, rows = _sqlite_table_rows(db["path"], table, limit=limit)
    st.caption(
        f"{total:,} row{'s' if total != 1 else ''} total"
        + (f" · showing first {len(rows):,}" if total > len(rows) else "")
    )
    if not cols:
        st.info("Could not read that table.")
        return
    st.dataframe(
        [dict(zip(cols, row)) for row in rows],
        width="stretch",
        hide_index=True,
    )


def show_add_rig() -> None:
    """Register a new rig, or edit / remove an existing one."""
    st.header("Add / edit / remove rig")
    st.caption(
        "Register a new rig, or edit / remove one already in the registry. "
        "Use the VPN-reachable PLC host or IP, optional OPC UA URL, description, "
        "and a program file (TIA, STEP 7, Click, GE, or other)."
    )

    st.subheader("Add")
    with st.form("portal_add_rig_form", clear_on_submit=False):
        c1, c2 = st.columns(2)
        with c1:
            new_name = st.text_input("Rig name", placeholder="Transfer pumps — Pad 12")
            new_host = st.text_input(
                "PLC host / IP (through VPN)",
                placeholder="10.20.30.40",
                help="Address reachable from this portal over VPN.",
            )
            new_opc = st.text_input(
                "OPC UA URL",
                placeholder="opc.tcp://10.20.30.40:4840",
                help="Leave blank to use opc.tcp://<host>:4840",
            )
        with c2:
            new_desc = st.text_area(
                "Description",
                height=110,
                placeholder="What this rig runs and anything the next tech should know.",
            )
        up = st.file_uploader(
            "PLC program file (optional)",
            type=None,
            accept_multiple_files=False,
            key="portal_add_rig_program",
            help="Upload the program export for this rig. Any PLC brand is fine.",
        )
        test_vpn = st.checkbox("Test VPN link (ping) before saving", value=True)
        submitted = st.form_submit_button("Add rig", type="primary")

    if submitted:
        host = (new_host or "").strip() or fleet.host_from_opc(new_opc or "")
        if test_vpn and host:
            ping = fleet.ping_host(host)
            if ping.get("online"):
                st.success(
                    f"VPN link OK — {host} answered"
                    + (
                        f" in {ping.get('latency_ms')} ms"
                        if ping.get("latency_ms") is not None
                        else ""
                    )
                )
            else:
                st.warning(
                    f"No ping reply from {host} yet ({ping.get('error') or 'offline'}). "
                    "The rig will still be added — check VPN routing when you can."
                )

        derived_rig = (new_name or "").strip()
        _rows, err, created = fleet.add_plc(
            rig_id=derived_rig,
            name=new_name,
            host=new_host,
            opc_url=new_opc,
            notes=(new_desc or "").strip(),
        )
        if err or not created:
            st.error(err or "Rig was not created.")
        else:
            who = (
                _portal_display_name()
                or st.session_state.get("user")
                or st.session_state.get("username")
                or ""
            )
            if (new_desc or "").strip():
                fleetdb.set_info(
                    created["id"],
                    description=new_desc,
                    updated_by=who,
                )
            if up is not None:
                _, up_err = fleetdb.store_program(
                    created["id"],
                    data=up.getvalue(),
                    file_name=up.name or "program",
                    description=new_desc,
                    uploaded_by=who,
                )
                if up_err:
                    st.warning(f"Rig added, but program upload failed: {up_err}")

            st.session_state.portal_status = fleetdb.record_checks(fleet.check_all())
            st.session_state.portal_checked_local = (
                datetime.now().astimezone().strftime("%I:%M:%S %p")
            )
            _fleet_select(created)
            st.session_state.portal_fleet_tool = "Status"
            open_screen("fleet")
            return

    st.divider()
    st.subheader("Edit / remove")
    registry = fleet.load()
    if not registry:
        st.caption("No PLCs registered yet. Use Add above.")
        return

    labels = {f"{r['rig_id']} · {r['name']} · {r['host']}": r["id"] for r in registry}
    pick_label = st.selectbox("PLC", list(labels.keys()), key="portal_add_rig_edit_pick")
    pick_id = labels[pick_label]
    current = next(r for r in registry if r["id"] == pick_id)
    with st.form("portal_add_rig_edit"):
        e1, e2 = st.columns(2)
        with e1:
            edit_rig = st.text_input("Rig ID", value=current["rig_id"])
            edit_host = st.text_input("Host / IP (VPN)", value=current["host"])
        with e2:
            edit_name = st.text_input("Name", value=current["name"])
            edit_opc = st.text_input("OPC UA URL", value=current.get("opc_url") or "")
        edit_notes = st.text_input("Notes", value=current.get("notes") or "")
        save_btn, del_btn = st.columns(2)
        with save_btn:
            do_save = st.form_submit_button("Save changes", type="primary", width="stretch")
        with del_btn:
            do_del = st.form_submit_button("Remove", width="stretch")
    if do_save:
        _, err = fleet.update_plc(
            pick_id,
            rig_id=edit_rig,
            name=edit_name,
            host=edit_host,
            opc_url=edit_opc,
            notes=edit_notes,
        )
        if err:
            st.error(err)
        else:
            if st.session_state.get("fleet_plc_id") == pick_id:
                updated = next((r for r in fleet.load() if r["id"] == pick_id), None)
                if updated:
                    _fleet_select(updated)
            st.session_state.portal_status = fleetdb.record_checks(fleet.check_all())
            st.session_state.portal_checked_local = (
                datetime.now().astimezone().strftime("%I:%M:%S %p")
            )
            st.success("Saved.")
            st.rerun()
    if do_del:
        if st.session_state.get("fleet_plc_id") == pick_id:
            _fleet_clear()
        fleet.remove_plc(pick_id)
        st.session_state.portal_status = fleetdb.record_checks(fleet.check_all())
        st.session_state.portal_checked_local = datetime.now().astimezone().strftime(
            "%I:%M:%S %p"
        )
        st.success("Removed.")
        st.rerun()


def show_fleet():
    """Rig title + tool tabs at top; Status / Logic / Chart / Tags / Chat history below."""
    status_rows = _ensure_portal_status()
    online_n = sum(1 for r in status_rows if r.get("online"))
    checked = st.session_state.get("portal_checked_local") or ""
    selected = _apply_fleet_plc()
    live = _fleet_status_row(selected, status_rows)

    if live:
        st.subheader(
            f"{live.get('rig_id') or 'Rig'} · {live.get('name') or live.get('host')}"
        )
        if checked:
            st.caption(
                f"Last check {checked} (local) · {online_n} of {len(status_rows)} connected"
            )
        # Button tabs: only the active tool runs.
        tool_names = ["Status", "Logic view", "Chart", "Tag Values", "Chat history"]
        # Migrate old "Questions" selection to Chat history.
        if st.session_state.get("portal_fleet_tool") == "Questions":
            st.session_state.portal_fleet_tool = "Chat history"
        if st.session_state.get("portal_fleet_tool") not in tool_names:
            st.session_state.portal_fleet_tool = "Status"
        tool = st.session_state.portal_fleet_tool
        tab_cols = st.columns(len(tool_names))
        for i, name in enumerate(tool_names):
            with tab_cols[i]:
                if st.button(
                    name,
                    key=f"portal_fleet_tool_btn_{i}",
                    type="primary" if tool == name else "secondary",
                    width="stretch",
                ):
                    st.session_state.portal_fleet_tool = name
                    st.rerun()
        # Pull tool content closer under the tab row.
        st.markdown(
            """
            <style>
            .st-key-slic_fleet_tool_body {
                margin-top: -0.45rem !important;
            }
            </style>
            """,
            unsafe_allow_html=True,
        )
        with st.container(key="slic_fleet_tool_body"):
            if tool == "Status":
                left, right = st.columns(2)
                with left:
                    _show_fleet_status_box(live)
                with right:
                    _show_fleet_readme_box(live)
            elif tool == "Logic view":
                show_logic_once()
            elif tool == "Chart":
                show_chart()
            elif tool == "Tag Values":
                show_tags_once()
            else:
                show_chat_history(rig_filter=live.get("rig_id") or "")
    else:
        st.header("Rigs")
        st.caption(
            "Choose a rig from the Online / Offline dropdowns in the top bar "
            "(status is checked automatically when you pick one)."
            + (
                f" Last check {checked} (local) · {online_n} of {len(status_rows)} connected"
                if checked
                else ""
            )
        )
        if not status_rows:
            st.info(
                "No PLCs registered yet. Use **Admin → Add / edit / remove rig** "
                "in the left menu."
            )
            if st.button(
                "Open Add / edit / remove rig",
                type="primary",
                key="portal_fleet_goto_add",
            ):
                open_screen("add_rig")
                st.rerun()
        else:
            st.info("Pick a rig from the Online or Offline dropdown in the top bar.")


_boot_anti_jitter()
if PORTAL:
    portal_ui.sync_portal_query_params()
    _restore_saved_rig()
    _consume_fleet_rig_query()
    _apply_fleet_plc()
    if not st.session_state.get("portal_rig_id"):
        picked = _fleet_selected()
        if picked and picked.get("rig_id"):
            st.session_state.portal_rig_id = picked["rig_id"]
            st.session_state.portal_plc_id = picked.get("id") or ""
screen = st.session_state.screen
show_bar()
# screen may change when a top-bar fleet dropdown is used
screen = st.session_state.screen
_is_admin = role == "Admin"
if screen == "settings":
    show_settings_page()
elif PORTAL and technical and screen == "fleet":
    portal_ui.show_fleet_overview(
        is_admin=_is_admin,
        status_rows=_ensure_portal_status(),
    )
elif PORTAL and technical and screen == "rig":
    portal_ui.show_rig_page(
        ask_fn=ask,
        user=user,
        role=role,
        is_admin=_is_admin,
        restore_history=_restore_history,
    )
elif PORTAL and technical and screen == "plc":
    portal_ui.show_plc_detail()
elif PORTAL and technical and screen == "add_rig":
    show_add_rig()
elif PORTAL and technical and screen == "log":
    show_questions()
elif PORTAL and technical and screen == "database":
    show_database()
elif PORTAL and technical and screen == "group":
    st.session_state.screen = "fleet"
    _store_screen("fleet")
    portal_ui.show_fleet_overview(
        is_admin=_is_admin,
        status_rows=_ensure_portal_status(),
    )
elif not PORTAL and technical and screen in ("chart", "log"):
    # "log" is the old menu name; open Chart if a session still has it.
    show_chart()
elif not PORTAL and technical and screen == "diagram":
    show_diagram()
elif not PORTAL and technical and screen == "logic":
    show_logic()
elif not PORTAL and technical and screen == "tags":
    show_tags()
elif not PORTAL and technical and screen == "questions":
    show_questions()
elif technical:
    show_pumps()
elif history or st.session_state.get("pending_question"):
    show_chat([], "Ask anything...")
else:
    show_chat_home([], "Ask anything...")
