"""READ-ONLY live PLC reader over OPC UA (SLICBOT server interface).
There is deliberately no write function in this module.

The slow part is opening the session, not the tag read. One session stays
open in a background thread so later updates reuse it.
"""
import asyncio
import threading
import time
from datetime import datetime, timezone

from asyncua import Client
from asyncua.client.ua_client import UaClientState

from . import config

# Lets a running app pick this module up once, without opening a new session on every rerun.
_session_kept = 5

# I/O is published in the SLICBOT interface with a SLIC_ prefix.
IO_ALIASES = {n: "SLIC_" + n for n in [
    "TP1_VFD_Ready", "TP1_VFD_Running", "TP1_Local_PLC", "TP1_DH_PLC", "TP1_VFD_Run",
    "TP2_VFD_Ready", "TP2_VFD_Running", "TP2_Local_PLC", "TP2_DH_PLC", "TP2_VFD_Run",
    "BP1_Lamp", "BP2_Lamp",
]}

WATCH = {
    "TPC": list(IO_ALIASES) + [
        "TPC_Data.TP1_Mode", "TPC_Data.TP1_On", "TPC_Data.TP1_Auto", "TPC_Data.TP1_Level_Run",
        "TPC_Data.TP1_Set_Speed_RPM", "TPC_Data.TP1_Speed_Ref", "TPC_Data.TP1_Speed_Fbk", "TPC_Data.TP1_Current_Fbk",
        "TPC_Data.TP2_Mode", "TPC_Data.TP2_On", "TPC_Data.TP2_Auto", "TPC_Data.TP2_Level_Run",
        "TPC_Data.TP2_Set_Speed_RPM", "TPC_Data.TP2_Speed_Ref", "TPC_Data.TP2_Speed_Fbk", "TPC_Data.TP2_Current_Fbk",
        "TPC_Data.Tank_Level", "TPC_Data.Tank_Level_SP", "TPC_Data.Tank_Start_Level", "TPC_Data.Tank_Stop_Level",
        "TPC_Data.Tank_Level_Error", "TPC_Data.Level_Probe",
        "TPC_Data.TP1_Speed_RPM", "TPC_Data.TP1_Amps", "TPC_Data.TP2_Speed_RPM", "TPC_Data.TP2_Amps",
        "AI_TP1_Speed", "AI_TP2_Speed", "AI_Level_Probe", "AI_TP1_Current", "AI_TP2_Current",
        "HMI.TP1_On", "HMI.TP2_On", "HMI.TP1_Level_Control", "HMI.TP2_Level_Control", "HMI.Tank_Set_Level",
    ],
}


def _candidates(name: str):
    clean = name.strip().replace('"', "")
    parts = clean.split(".")
    if len(parts) == 1:
        base = IO_ALIASES.get(parts[0], parts[0])
        return [f'"{base}"', base], clean
    quoted = ".".join(f'"{p}"' for p in parts)
    return [quoted, clean, f'"{clean}"'], clean


_MISS = object()


async def _bulk(client, ns: int, idents: list[str]) -> list:
    """One OPC UA read for every node. A bad node comes back as a miss, not an exception."""
    nodes = [client.get_node(f"ns={ns};s={ident}") for ident in idents]
    data = await client.read_attributes(nodes)
    values = []
    for item in data:
        if item.StatusCode.is_good() and item.Value is not None:
            values.append(item.Value.Value)
        else:
            values.append(_MISS)
    return values


async def _collect(client, ns: int, names) -> dict:
    parsed = [_candidates(n) for n in names]
    found = {}
    pending = parsed
    for attempt in range(3):
        batch = [(ids, label) for ids, label in pending if attempt < len(ids)]
        if not batch:
            break
        values = await _bulk(client, ns, [ids[attempt] for ids, _ in batch])
        pending = []
        for (ids, label), value in zip(batch, values):
            if value is _MISS and attempt + 1 < len(ids):
                pending.append((ids, label))
            elif value is not _MISS:
                found[label] = value
    return {label: found.get(label, "NOT FOUND") for _, label in parsed}


_loop = None
_gate = None
_client = None
_ns = None
_lock = threading.Lock()
_url_override = None  # SLIC Portal: active fleet OPC URL, else config.PLC_URL


def active_url() -> str:
    return (_url_override or config.PLC_URL or "").strip()


def set_url(url: str | None) -> str:
    """Point the reader at another OPC UA endpoint (Portal fleet selection).

    Changing the URL drops the open session so the next read opens a new one.
    Pass None/blank to return to config.PLC_URL.
    """
    global _url_override
    raw = (url or "").strip() or None
    if raw == config.PLC_URL:
        raw = None
    if raw == _url_override:
        return active_url()
    _url_override = raw
    if _loop is not None and _loop.is_running():
        try:
            _call(_drop())
        except Exception:
            pass
    return active_url()


def _serve_loop(loop):
    global _gate
    asyncio.set_event_loop(loop)
    _gate = asyncio.Lock()
    loop.create_task(_keepalive())
    loop.run_forever()


def _release_older_readers():
    """A reload used to leave the previous reader thread holding the only PLC session."""
    for thread in threading.enumerate():
        if thread.name != "slicbot-plc" or not thread.is_alive():
            continue
        args = getattr(thread, "_args", ())
        if not args or args[0] is _loop:
            continue
        old_loop = args[0]
        drop = getattr(thread, "_target", None)
        drop = getattr(drop, "__globals__", {}).get("_drop")
        if drop is not None and old_loop.is_running():
            try:
                asyncio.run_coroutine_threadsafe(drop(), old_loop).result(timeout=8)
            except Exception:
                pass
        try:
            old_loop.call_soon_threadsafe(old_loop.stop)
        except Exception:
            pass
        thread.join(timeout=2)


def _ensure_loop():
    global _loop
    if _loop is not None and _loop.is_running():
        return
    _release_older_readers()
    _loop = asyncio.new_event_loop()
    threading.Thread(target=_serve_loop, args=(_loop,), name="slicbot-plc", daemon=True).start()
    while not _loop.is_running():
        time.sleep(0.01)


async def _open():
    global _client, _ns
    if _client is not None and _client.uaclient.state is UaClientState.CONNECTED:
        return _client, _ns
    await _drop()
    # The library's once-a-second health check sends its own read. This controller
    # answers one request at a time, and the extra read was closing the session.
    client = Client(url=active_url(), timeout=config.PLC_TIMEOUT, watchdog_intervall=3600)
    if config.PLC_USER:
        client.set_user(config.PLC_USER)
        client.set_password(config.PLC_PASS)
    try:
        await client.connect()
        ns = await client.get_namespace_index(config.PLC_NS_URI)
    except Exception:
        try:
            await client.disconnect()
        except Exception:
            pass
        raise
    _client = client
    _ns = ns
    return client, ns


async def _drop():
    global _client, _ns
    client, _client, _ns = _client, None, None
    if client is None:
        return
    try:
        await client.disconnect()
    except Exception:
        pass


async def _read(names):
    async with _gate:
        client, ns = await _open()
        return await _collect(client, ns, names)


async def _keepalive():
    """The controller drops a quiet session after a minute. A small read keeps it."""
    while True:
        await asyncio.sleep(20)
        try:
            async with _gate:
                if _client is None or _client.uaclient.state is not UaClientState.CONNECTED:
                    continue
                await _client.get_node("ns=0;i=2259").read_value()
        except Exception:
            try:
                async with _gate:
                    await _drop()
            except Exception:
                pass


def _call(coro):
    _ensure_loop()
    return asyncio.run_coroutine_threadsafe(coro, _loop).result(config.PLC_TIMEOUT + 5)


def extra_names_from_export() -> list[str]:
    """Symbols from the last Openness export (tag tables + block operands).

    Refresh program writes that export. New tags such as TEST_MEMON then get
    included on the next live read without editing WATCH by hand.
    """
    try:
        from . import tia_xml
        names, seen = [], set()
        for name in list(tia_xml.load_tag_tables()) + list(tia_xml.collect_program_symbols()):
            if not name or name.startswith("#") or name in seen:
                continue
            seen.add(name)
            names.append(name)
        return names
    except Exception:
        return []


def watch_names(pack: str = "TPC") -> list[str]:
    """Fixed watch list plus any extra tags from the last program export."""
    names = list(WATCH.get(pack, []))
    seen = set(names)
    for name in extra_names_from_export():
        if name not in seen:
            names.append(name)
            seen.add(name)
    return names


def read_snapshot(pack: str = "TPC", log: bool = True) -> dict:
    """Return {'time': iso, 'values': {tag: value}} or {'error': text}.

    log=False still notices input changes, and skips the every-sample database.
    """
    names = watch_names(pack)
    try:
        with _lock:
            try:
                values = _call(_read(names))
            except Exception:
                _call(_drop())
                values = _call(_read(names))
        snap = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "values": values}
    except Exception as e:  # PLC offline, wrong password, etc.
        return {"error": f"{type(e).__name__}: {e}"}
    from . import iodb, samples
    try:
        iodb.record(snap)
    except Exception:
        pass
    if log:
        samples.record(snap)
    return snap


def snapshot_text(snap: dict) -> str:
    if "error" in snap:
        return (f"LIVE PLC VALUES: NONE. This PLC could not be read ({snap['error']}). "
                "Its current state is UNKNOWN: do not say whether anything is running, stopped, on, off, full or empty.")
    lines = [f"LIVE PLC VALUES read at {snap['time']} UTC (read-only):"]
    lines += [f"{k} = {v}" for k, v in snap["values"].items()]
    return "\n".join(lines)
