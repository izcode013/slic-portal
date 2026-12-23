"""Programs attached to each PLC: logic for ladder/chat, kept per PLC only.

Layout: program_versions/plcs/<plc id>/<version id>/{meta.json, logic.json, xml/, pack/}
        program_versions/plcs/<plc id>/active.json   the version in use

Uploads may be Openness XML, pack markdown, a TIA project archive (converted via Openness),
or a Proficy / Cimplicity Machine Edition .SwxCF zip (stored; ladder conversion later).
Other vendors are detected and refused with a clear message until their importers exist."""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import tempfile
import threading
import uuid
import zipfile
from datetime import datetime
from pathlib import Path

import rarfile

from slicbot import config, logic_ir, tia_xml
from slicbot.importers import import_archive

ROOT = config.BASE_DIR / "program_versions" / "plcs"
MAX_UPLOAD_BYTES = 40 * 1024 * 1024
MAX_UNPACKED_BYTES = 200 * 1024 * 1024
MAX_FILES = 5000  # a full TIA project export holds thousands of small files
PLC_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
PACK_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
ID_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")
RAR_MAGIC = b"Rar!\x1a\x07"
ZIP_MAGIC = b"PK\x03\x04"
_UNRAR_CANDIDATES = (
    Path(os.environ["ProgramFiles"]) / "WinRAR" / "UnRAR.exe" if "ProgramFiles" in os.environ else None,
    Path(os.environ["ProgramFiles(x86)"]) / "WinRAR" / "UnRAR.exe" if "ProgramFiles(x86)" in os.environ else None,
    Path("/usr/bin/unrar"),
    Path("/usr/local/bin/unrar"),
)

_lock = threading.Lock()


def _configure_unrar() -> None:
    """Point rarfile at UnRAR when it is installed but not on PATH (common on Windows)."""
    if shutil.which(rarfile.UNRAR_TOOL):
        return
    for path in _UNRAR_CANDIDATES:
        if path and path.is_file():
            rarfile.UNRAR_TOOL = str(path)
            return


_configure_unrar()


class ProgramError(ValueError):
    """A problem with an upload or a version, safe to show to the user."""


# ---- starter template (docs/samples + packs; for download only, never used live) ------------

def _template_xml_dir() -> Path:
    return Path(tia_xml.samples_dir())


def pack_for_plc(row: dict | None, file_name: str = "") -> str:
    """Pack name from the PLC and its program, not the transfer-pump default."""
    row = row or {}
    for key in ("pack", "pack_name", "machine"):
        val = str(row.get(key) or "").strip()
        if val and PACK_RE.match(val):
            return val
    hay = " ".join(
        str(row.get(key) or "") for key in ("equipment", "name", "notes")
    )
    hay = f"{hay} {file_name}".lower()
    if "transfer" in hay or re.search(r"(^|[^a-z])tpc([^a-z]|$)", hay):
        return "TPC"
    for candidate in (row.get("equipment"), row.get("name"), Path(file_name).stem if file_name else ""):
        token = re.sub(r"[^A-Za-z0-9_-]+", "_", str(candidate or "")).strip("_")[:40]
        if token and PACK_RE.match(token):
            return token
    return "Program"


def _pack_names(pack: str) -> tuple[str, str]:
    if not PACK_RE.match(pack or ""):
        raise ProgramError("Unknown program pack.")
    return f"{pack}.md", f"{pack}_operator.md"


def _template_files(pack: str) -> dict[str, dict[str, bytes]]:
    xml_dir = _template_xml_dir()
    xml = {p.name: p.read_bytes() for p in sorted(xml_dir.glob("*.xml")) if p.is_file()} if xml_dir.is_dir() else {}
    packs = {}
    for name in _pack_names(pack):
        path = config.PACKS_DIR / name
        if path.is_file():
            packs[name] = path.read_bytes()
    return {"xml": xml, "pack": packs}


# ---- stored versions ---------------------------------------------------------------------

def _plc_dir(plc_id: str) -> Path:
    if not PLC_RE.match(plc_id or "") or plc_id in {".", ".."}:
        raise ProgramError("Unknown PLC.")
    return ROOT / plc_id


def _version_dir(plc_id: str, version_id: str) -> Path:
    if not ID_RE.match(version_id or ""):
        raise ProgramError("Unknown program version.")
    path = _plc_dir(plc_id) / version_id
    if not (path / "meta.json").is_file():
        raise ProgramError("That program version was not found.")
    return path


def _read_meta(path: Path) -> dict:
    return json.loads((path / "meta.json").read_text(encoding="utf-8"))


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _versions(plc_id: str) -> list[dict]:
    base = _plc_dir(plc_id)
    if not base.is_dir():
        return []
    out = [
        _read_meta(child) for child in base.iterdir()
        if child.is_dir() and ID_RE.match(child.name) and (child / "meta.json").is_file()
    ]
    return sorted(out, key=lambda m: m["number"])


def _version_files(plc_id: str, version_id: str) -> dict[str, dict[str, bytes]]:
    path = _version_dir(plc_id, version_id)
    files: dict[str, dict[str, bytes]] = {"xml": {}, "pack": {}, "project": {}}
    for kind in files:
        folder = path / kind
        if folder.is_dir():
            files[kind] = {p.name: p.read_bytes() for p in sorted(folder.iterdir()) if p.is_file()}
    return files


def active_id(plc_id: str) -> str | None:
    path = _plc_dir(plc_id) / "active.json"
    if not path.is_file():
        return None
    version_id = json.loads(path.read_text(encoding="utf-8")).get("id")
    if version_id and (_plc_dir(plc_id) / version_id / "meta.json").is_file():
        return version_id
    return None


def _set_active(plc_id: str, version_id: str, by: str) -> None:
    _write_json(_plc_dir(plc_id) / "active.json", {
        "id": version_id, "at": datetime.now().isoformat(timespec="seconds"), "by": by,
    })


def _save_version(
    plc_id: str,
    pack: str,
    files: dict[str, dict[str, bytes]],
    *,
    source: str,
    label: str,
    uploaded_by: str,
    file_name: str = "",
    notes: str = "",
    changed: list[str] | None = None,
    ir: dict | None = None,
    vendor: str = "unknown",
    format: str = "unknown",
    convert_message: str = "",
) -> dict:
    existing = _versions(plc_id)
    now = datetime.now()
    version_id = f"{now:%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
    path = _plc_dir(plc_id) / version_id
    for kind, items in files.items():
        (path / kind).mkdir(parents=True, exist_ok=True)
        for name, data in items.items():
            (path / kind / name).write_bytes(data)
    has_logic_ir = False
    if ir is not None:
        logic_ir.write(path / "logic.json", ir)
        has_logic_ir = logic_ir.has_networks(ir) or bool(ir.get("blocks") or ir.get("tags"))
    meta = {
        "id": version_id,
        "number": (existing[-1]["number"] + 1) if existing else 1,
        "plc_id": plc_id,
        "pack": pack,
        "source": source,
        "label": label,
        "uploaded_at": now.isoformat(timespec="seconds"),
        "uploaded_by": uploaded_by,
        "file_name": file_name,
        "notes": notes,
        "xml_files": sorted(files.get("xml", {})),
        "pack_files": sorted(files.get("pack", {})),
        "project_files": sorted(files.get("project", {})),
        "size_bytes": sum(len(d) for items in files.values() for d in items.values()),
        "changed": changed or [],
        "activations": [],
        "vendor": vendor,
        "format": format,
        "has_logic_ir": has_logic_ir,
        "convert_message": convert_message,
    }
    _write_json(path / "meta.json", meta)
    return meta


def _current_files(plc_id: str, pack: str) -> dict[str, dict[str, bytes]]:
    current = active_id(plc_id)
    return _version_files(plc_id, current) if current else {"xml": {}, "pack": {}, "project": {}}


# ---- upload --------------------------------------------------------------------------------

def _classify(name: str, data: bytes, pack: str) -> tuple[str, str] | None:
    """('xml'|'pack', file name) for a file we keep, None for one we skip."""
    base = Path(name.replace("\\", "/")).name
    if not base or base.startswith(".") or "__MACOSX" in name:
        return None
    lower = base.lower()
    if lower.endswith(".xml"):
        head = data.lstrip(b"\xef\xbb\xbf \t\r\n")[:200]
        if not head.startswith(b"<"):
            raise ProgramError(f"{base} is not an XML file.")
        if b"<!ENTITY" in data[:4096]:
            raise ProgramError(f"{base} declares XML entities, which are not allowed.")
        return "xml", base
    for pack_name in _pack_names(pack):
        if lower == pack_name.lower():
            try:
                data.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ProgramError(f"{base} is not UTF-8 text.") from exc
            return "pack", pack_name
    return None


def _is_zip(body: bytes, file_name: str) -> bool:
    return body[:4] == ZIP_MAGIC or Path(file_name).suffix.lower() == ".zip"


def _is_rar(body: bytes, file_name: str) -> bool:
    return body[:7].startswith(RAR_MAGIC) or Path(file_name).suffix.lower() == ".rar"


def _zip_members(body: bytes) -> list[tuple[str, bytes]]:
    try:
        archive = zipfile.ZipFile(io.BytesIO(body))
    except zipfile.BadZipFile as exc:
        raise ProgramError("That zip file could not be opened.") from exc
    members = [m for m in archive.infolist() if not m.is_dir()]
    if len(members) > MAX_FILES:
        raise ProgramError(f"The archive holds {len(members)} files; the limit is {MAX_FILES}.")
    if sum(m.file_size for m in members) > MAX_UNPACKED_BYTES:
        raise ProgramError("The archive unpacks to more than 200 MB.")
    return [(m.filename, archive.read(m)) for m in members]


def _rar_members(body: bytes) -> list[tuple[str, bytes]]:
    _configure_unrar()
    # UnRAR needs a real file path; in-memory buffers are not supported.
    with tempfile.NamedTemporaryFile(suffix=".rar", delete=False) as tmp:
        tmp.write(body)
        path = tmp.name
    try:
        try:
            archive = rarfile.RarFile(path)
        except rarfile.Error as exc:
            raise ProgramError("That .rar file could not be opened. Install WinRAR/UnRAR if it is missing.") from exc
        try:
            members = [m for m in archive.infolist() if not m.is_dir()]
            if len(members) > MAX_FILES:
                raise ProgramError(f"The archive holds {len(members)} files; the limit is {MAX_FILES}.")
            if sum(m.file_size for m in members) > MAX_UNPACKED_BYTES:
                raise ProgramError("The archive unpacks to more than 200 MB.")
            return [(m.filename, archive.read(m)) for m in members]
        finally:
            archive.close()
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def _archive_members(file_name: str, body: bytes) -> list[tuple[str, bytes]]:
    if _is_zip(body, file_name):
        return _zip_members(body)
    if _is_rar(body, file_name):
        return _rar_members(body)
    return [(Path(file_name).name, body)]


def upload(plc_id: str, pack: str, file_name: str, body: bytes, *, uploaded_by: str, notes: str = "",
           activate: bool = True) -> dict:
    """Keep an uploaded program for one PLC as a new version.

    Openness XML / pack merge with the program in use. TIA project archives are converted with
    Openness on this server. Proficy / Cimplicity .SwxCF archives are stored as project files.
    Other vendors are detected and refused until an importer exists.
    """
    _plc_dir(plc_id)
    if not body:
        raise ProgramError("The file is empty.")
    if len(body) > MAX_UPLOAD_BYTES:
        raise ProgramError("Programs can be up to 40 MB.")

    members = _archive_members(file_name, body)
    imported = import_archive(members, file_name=file_name, pack=pack, classify_fn=_classify)
    if not imported.ok:
        raise ProgramError(imported.message or "That program could not be imported.")

    uploaded = imported.files
    skipped = list(imported.skipped)
    # Carry forward pack/xml not present in this upload (not for full project replaces).
    replace_formats = {"tia_project", "proficy_project", "plcopen_xml", "l5x", "step7_source", "step7_project"}
    merge_base = imported.detection.format not in replace_formats
    kinds = ("xml", "pack", "project")
    with _lock:
        base = _current_files(plc_id, pack) if merge_base else {k: {} for k in kinds}
        changed = sorted(
            name for kind in kinds for name, data in uploaded.get(kind, {}).items()
            if base.get(kind, {}).get(name) != data
        )
        merged = {
            kind: {**base.get(kind, {}), **uploaded.get(kind, {})}
            for kind in kinds
        }
        ir = imported.ir
        if ir is None and merged.get("xml") and imported.detection.format != "proficy_project":
            with tempfile.TemporaryDirectory(prefix="slic-ir-") as tmp:
                folder = Path(tmp)
                for name, data in merged["xml"].items():
                    (folder / name).write_bytes(data)
                ir = logic_ir.from_openness_folder(folder)
        previous = None
        current = active_id(plc_id)
        if current:
            previous = logic_ir.read(_plc_dir(plc_id) / current / "logic.json")
        summary = None
        if ir is not None:
            from slicbot.ladder_gates import apply_gates

            summary = apply_gates(ir, previous)
        meta = _save_version(
            plc_id,
            pack,
            merged,
            source="upload",
            label=f"Upload: {Path(file_name).name}"[:120],
            uploaded_by=uploaded_by,
            file_name=Path(file_name).name[:200],
            notes=notes[:2000],
            changed=changed,
            ir=ir,
            vendor=imported.detection.vendor,
            format=imported.detection.format,
            convert_message=imported.message,
        )
        if ir is not None:
            stamp = _stamp_logic(ir)
            logic_ir.write(_plc_dir(plc_id) / meta["id"] / "logic.json", ir)
            if summary is not None:
                meta["import_summary"] = summary
                meta["layout_source"] = ir.get("layout_source")
                meta["gate_results"] = ir.get("gate_results") or []
                meta["warnings"] = (summary or {}).get("warnings") or []
            meta.update(stamp)
            _write_json(_plc_dir(plc_id) / meta["id"] / "meta.json", meta)
    result = {
        "version": meta,
        "skipped": skipped[:50],
        "activated": None,
        "detection": {
            "vendor": imported.detection.vendor,
            "format": imported.detection.format,
            "label": imported.detection.label,
            "message": imported.message,
        },
        "convert_log": (imported.convert_log or "")[-4000:],
        "import_report": _report_brief(_plc_dir(plc_id) / meta["id"]),
    }
    if activate:
        result["activated"] = switch(plc_id, meta["id"], by=uploaded_by)
    return result


# ---- switch (activate / revert) ----------------------------------------------------------

def switch(plc_id: str, version_id: str, *, by: str) -> dict:
    """Use a stored version for this PLC's ladder view and SlicBot answers."""
    with _lock:
        version_dir = _version_dir(plc_id, version_id)
        meta = _read_meta(version_dir)
        meta.setdefault("activations", []).append({"at": datetime.now().isoformat(timespec="seconds"), "by": by})
        _write_json(version_dir / "meta.json", meta)
        _set_active(plc_id, version_id, by)
    return {"id": version_id, "number": meta["number"], "ladder": _check_ladder(plc_id)}


def _check_ladder(plc_id: str) -> dict:
    """Parse the blocks the ladder view draws, so a broken export shows up straight away."""
    ir = logic_document(plc_id)
    if logic_ir.has_networks(ir):
        missing = []
        if (ir.get("vendor") or "tia") == "tia":
            missing = [key for key in tia_xml.BLOCK_FILES if not logic_ir.block_for_sheet(ir, key)]
        warnings = [
            f"{', '.join(missing)} not in this program IR; those sheets stay empty"
        ] if missing else []
        return {"ok": True, "errors": [], "warnings": warnings}
    try:
        current = active_id(plc_id)
        meta = _read_meta(_plc_dir(plc_id) / current) if current else {}
    except ProgramError:
        meta = {}
    if meta.get("format") == "proficy_project":
        if logic_ir.has_networks(logic_document(plc_id)):
            return {
                "ok": True,
                "errors": [],
                "warnings": [
                    "Proficy / Machine Edition ladder from .SwxCF cross-ref "
                    "(operands may be incomplete until Export All Blocks XML is added)."
                ],
            }
        return {
            "ok": True,
            "errors": [],
            "warnings": [
                "Proficy project is stored. Re-upload the .SwxCF or add a Machine Edition "
                "Export All Blocks XML zip to draw ladder."
            ],
        }
    folder = xml_dir(plc_id)
    if folder is None:
        return {"ok": False, "errors": ["This PLC has no program yet."], "warnings": []}
    errors, missing = [], []
    for key, stem in tia_xml.BLOCK_FILES.items():
        path = folder / f"{stem}.xml"
        if not path.exists():
            missing.append(f"{stem}.xml")
            continue
        try:
            tia_xml.parse_block(path, {})
        except Exception as exc:  # noqa: BLE001 - shown to the admin, the ladder falls back per block
            errors.append(f"{stem}: {exc}")
    warnings = [f"{', '.join(missing)} not in this program; the ladder uses its built-in sheet there"] if missing else []
    return {"ok": not errors, "errors": errors, "warnings": warnings}


# ---- what the ladder view and SlicBot read -----------------------------------------------

def xml_dir(plc_id: str) -> Path | None:
    """The export folder for this PLC's active program, or None when it has none."""
    try:
        current = active_id(plc_id)
    except ProgramError:
        return None
    return _plc_dir(plc_id) / current / "xml" if current else None


def program_tags(plc_id: str, *, plc_name: str = "") -> dict:
    """Tag list from the PLC's active uploaded program."""
    try:
        current = active_id(plc_id)
    except ProgramError:
        current = None
    if not current:
        return {
            "has_program": False,
            "vendor": "",
            "plc": plc_name or "",
            "count": 0,
            "tags": [],
            "error": "This PLC has no program yet. Upload one under Admin → Programs.",
        }
    ir = logic_document(plc_id) or {}
    rows = []
    seen: set[str] = set()
    for tag in ir.get("tags") or []:
        if not isinstance(tag, dict):
            continue
        name = str(tag.get("name") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        rows.append({
            "name": name,
            "address": str(tag.get("address") or ""),
            "datatype": str(tag.get("datatype") or ""),
            "table": str(tag.get("table") or ""),
            "comment": str(tag.get("comment") or ""),
            "plc": str(tag.get("plc") or plc_name or ""),
        })
    rows.sort(key=lambda row: (row["plc"].lower(), row["name"].lower()))
    return {
        "has_program": True,
        "vendor": str(ir.get("vendor") or ""),
        "plc": plc_name or "",
        "count": len(rows),
        "tags": rows,
        "error": None if rows else "The active program has no tag list.",
    }


def program_tags_csv(plc_id: str, *, plc_name: str = "") -> tuple[str, bytes]:
    """CSV of the active program tags, for software that reads those tags from the PLC."""
    import csv

    data = program_tags(plc_id, plc_name=plc_name)
    if not data.get("has_program"):
        raise ProgramError(data.get("error") or "This PLC has no program yet.")
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(["plc", "name", "address", "datatype", "table", "comment", "vendor"])
    vendor = data.get("vendor") or ""
    rows = sorted(
        data.get("tags") or [],
        key=lambda tag: (str(tag.get("plc") or "").lower(), str(tag.get("name") or "").lower()),
    )
    for tag in rows:
        writer.writerow([
            tag.get("plc") or plc_name or "",
            tag.get("name") or "",
            tag.get("address") or "",
            tag.get("datatype") or "",
            tag.get("table") or "",
            tag.get("comment") or "",
            vendor,
        ])
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", plc_name or plc_id).strip("_") or "plc"
    return f"{safe}-program-tags.csv", buf.getvalue().encode("utf-8")


def reload_reader() -> None:
    """Reload importer modules so a refresh uses the code currently on disk."""
    import importlib
    import sys

    names = [
        "slicbot.logic_ir",
        "slicbot.importers.base",
        "slicbot.importers.detect",
        "slicbot.importers.proficy_ld",
        "slicbot.importers.proficy",
        "slicbot.importers.tia",
        "slicbot.importers.l5x",
        "slicbot.importers.plcopen",
        "slicbot.importers.step7",
        "slicbot.importers.mc7",
        "slicbot.importers.step7_project",
        "slicbot.importers",
        "slicbot.ladder_gates",
    ]
    for name in names:
        module = sys.modules.get(name)
        if module is None:
            importlib.import_module(name)
            continue
        importlib.reload(module)


def _importer_versions() -> dict[str, str]:
    from slicbot import logic_ir as ir_mod
    from slicbot.importers import l5x, plcopen, proficy, proficy_ld, step7, step7_project, tia

    return {
        "logic_ir": str(ir_mod.IMPORTER_VERSION),
        "proficy": str(proficy.IMPORTER_VERSION),
        "proficy_ld": str(proficy_ld.IMPORTER_VERSION),
        "tia": str(tia.IMPORTER_VERSION),
        "l5x": str(l5x.IMPORTER_VERSION),
        "plcopen": str(plcopen.IMPORTER_VERSION),
        "step7": str(step7.IMPORTER_VERSION),
        "step7_project": str(step7_project.IMPORTER_VERSION),
    }


def _current_reader_version() -> str:
    from slicbot import logic_ir as ir_mod

    return str(ir_mod.IMPORTER_VERSION)


def _stamp_logic(ir: dict) -> dict:
    from slicbot import logic_ir as ir_mod

    now = datetime.now().isoformat(timespec="seconds")
    versions = _importer_versions()
    ir["importer_version"] = str(ir_mod.IMPORTER_VERSION)
    ir["importer_versions"] = versions
    ir["refreshed_at"] = now
    return {
        "importer_version": ir["importer_version"],
        "importer_versions": versions,
        "refreshed_at": now,
    }


def _stamp_is_older(stored: str, stored_map: dict | None, ir: dict) -> bool:
    current = _current_reader_version()
    if not stored:
        return True
    try:
        if int(stored) < int(current):
            return True
    except ValueError:
        if stored != current:
            return True
    current_map = _importer_versions()
    previous = stored_map if isinstance(stored_map, dict) else ir.get("importer_versions")
    if not isinstance(previous, dict):
        return stored != current
    for key, value in current_map.items():
        old = str(previous.get(key) or "")
        if not old:
            return True
        try:
            if int(old) < int(value):
                return True
        except ValueError:
            if old != value:
                return True
    return False


def _logic_changes(previous: dict | None, current: dict) -> dict[str, list[str]]:
    old_blocks = {
        str(b.get("key") or b.get("name")): b
        for b in (previous or {}).get("blocks") or []
        if isinstance(b, dict)
    }
    new_blocks = {
        str(b.get("key") or b.get("name")): b
        for b in current.get("blocks") or []
        if isinstance(b, dict)
    }
    added = sorted(set(new_blocks) - set(old_blocks))
    removed = sorted(set(old_blocks) - set(new_blocks))
    changed = []
    rungs_added = []
    rungs_removed = []
    rungs_changed = []
    for name in sorted(set(old_blocks) & set(new_blocks)):
        if old_blocks[name] == new_blocks[name]:
            continue
        changed.append(name)
        old_nets = {
            n.get("number") or n.get("index"): n
            for n in old_blocks[name].get("networks") or []
            if isinstance(n, dict)
        }
        new_nets = {
            n.get("number") or n.get("index"): n
            for n in new_blocks[name].get("networks") or []
            if isinstance(n, dict)
        }
        for number in sorted(set(new_nets) - set(old_nets), key=lambda v: int(v or 0)):
            rungs_added.append(f"{name} rung {number}")
        for number in sorted(set(old_nets) - set(new_nets), key=lambda v: int(v or 0)):
            rungs_removed.append(f"{name} rung {number}")
        for number in sorted(set(old_nets) & set(new_nets), key=lambda v: int(v or 0)):
            if old_nets[number] != new_nets[number]:
                rungs_changed.append(f"{name} rung {number}")
    return {
        "blocks_added": added,
        "blocks_removed": removed,
        "blocks_changed": changed,
        "rungs_added": rungs_added[:200],
        "rungs_removed": rungs_removed[:200],
        "rungs_changed": rungs_changed[:200],
    }


def refresh_logic(plc_id: str, *, row: dict | None = None, reload: bool = True) -> dict:
    """Rebuild logic.json for the active stored program. Reads files only."""
    if reload:
        reload_reader()
    from slicbot import logic_ir as ir_mod
    from slicbot.ladder_gates import apply_gates

    current = active_id(plc_id)
    if not current:
        raise ProgramError("Upload a program first")
    if row is None:
        row = {"file_name": ""}
    version_dir = _version_dir(plc_id, current)
    meta = _read_meta(version_dir)
    logic_path = version_dir / "logic.json"
    previous = ir_mod.read(logic_path)
    pack = pack_for_plc(row, str(meta.get("file_name") or ""))
    try:
        rebuilt = _rebuild_ir(version_dir, meta, previous)
        if rebuilt is None:
            raise ProgramError("The stored program could not be read again.")
        if not rebuilt.get("blocks"):
            raise ProgramError("The stored program produced no blocks.")
        summary = apply_gates(rebuilt, previous)
        stamp = _stamp_logic(rebuilt)
        problems = ir_mod.validate(rebuilt)
        if problems:
            raise ProgramError("; ".join(problems))
    except ProgramError:
        raise
    except Exception as exc:
        raise ProgramError(str(exc) or "Logic refresh failed.") from exc

    changes = _logic_changes(previous, rebuilt)
    prev_bytes = logic_path.read_bytes() if logic_path.is_file() else None
    meta_path = version_dir / "meta.json"
    meta_bytes = meta_path.read_bytes()
    blocks = rebuilt.get("blocks") or []
    exact = sum(1 for b in blocks if isinstance(b, dict) and b.get("layout_source") == "exact")
    warnings = summary.get("warnings") or []
    meta["pack"] = pack
    meta["import_summary"] = summary
    meta["layout_source"] = rebuilt.get("layout_source")
    meta["gate_results"] = rebuilt.get("gate_results") or []
    meta["warnings"] = warnings
    meta["has_logic_ir"] = ir_mod.has_networks(rebuilt) or bool(blocks)
    meta.update(stamp)
    n_nets = sum(len(b.get("networks") or []) for b in blocks if isinstance(b, dict))
    meta["convert_message"] = f"{meta.get('vendor') or 'Program'} extract: {len(blocks)} blocks ({n_nets} rungs)."
    try:
        if prev_bytes is not None:
            (version_dir / "logic.prev.json").write_bytes(prev_bytes)
        ir_mod.write(logic_path, rebuilt)
        _write_json(meta_path, meta)
    except Exception as exc:
        if prev_bytes is not None:
            logic_path.write_bytes(prev_bytes)
        meta_path.write_bytes(meta_bytes)
        raise ProgramError(str(exc) or "Logic refresh failed.") from exc
    message = f"Logic refreshed: {len(blocks)} blocks, {exact} exact, {len(warnings)} with warnings"
    return {
        "ok": True,
        "message": message,
        "blocks": len(blocks),
        "exact": exact,
        "warnings": len(warnings),
        "warning_blocks": warnings,
        "changes": changes,
        "pack": pack,
        "importer_version": stamp["importer_version"],
        "refreshed_at": stamp["refreshed_at"],
        "layout_source": rebuilt.get("layout_source"),
        "import_summary": summary,
        "import_report": _report_brief(version_dir),
    }


def _report_brief(version_dir: Path) -> dict | None:
    """Status line of the import report written beside logic.json."""
    from slicbot import import_report

    report = import_report.read_report(version_dir)
    if not report:
        return None
    failing = [b["key"] for b in report["blocks"] if b["status"] != "ok"]
    return {"status": report["status"], "summary": report["summary"], "needs_attention": failing[:20]}


def logic_document(plc_id: str) -> dict | None:
    """Active version logic IR, or None."""
    try:
        current = active_id(plc_id)
    except ProgramError:
        return None
    if not current:
        return None
    ir = logic_ir.read(_plc_dir(plc_id) / current / "logic.json")
    return ensure_logic_ir(plc_id, ir)


def ensure_logic_ir(plc_id: str, ir: dict | None) -> dict | None:
    """Rebuild stored IR when the importer has improved since this version was uploaded."""
    try:
        current = active_id(plc_id)
    except ProgramError:
        return ir
    if not current:
        return ir
    version_dir = _plc_dir(plc_id) / current
    meta = _read_meta(version_dir)
    # Keep the stored build until Refresh logic or a new upload replaces it.
    if ir:
        return ir
    try:
        rebuilt = _rebuild_ir(version_dir, meta, ir)
    except Exception:
        return ir
    if rebuilt is None:
        return ir
    rebuilt["importer_version"] = logic_ir.IMPORTER_VERSION
    try:
        from slicbot.ladder_gates import apply_gates

        summary = apply_gates(rebuilt, ir)
        stamp = _stamp_logic(rebuilt)
        logic_ir.write(version_dir / "logic.json", rebuilt)
        meta["import_summary"] = summary
        meta["layout_source"] = rebuilt.get("layout_source")
        meta["gate_results"] = rebuilt.get("gate_results") or []
        meta["has_logic_ir"] = logic_ir.has_networks(rebuilt) or bool(rebuilt.get("blocks"))
        meta.update(stamp)
        n_blocks = len(rebuilt.get("blocks") or [])
        n_nets = sum(len(b.get("networks") or []) for b in (rebuilt.get("blocks") or []))
        meta["convert_message"] = (
            f"{meta.get('vendor') or 'Program'} extract: {n_blocks} blocks ({n_nets} rungs)."
        )
        _write_json(version_dir / "meta.json", meta)
    except Exception:
        return rebuilt
    return rebuilt


def _rebuild_ir(version_dir: Path, meta: dict, ir: dict | None) -> dict | None:
    """Rebuild IR from stored project/ or xml/. Raises on read/parse failure."""
    from slicbot import logic_ir as ir_mod

    fmt = meta.get("format") or (ir or {}).get("format") or ""
    if fmt == "proficy_project" or (ir or {}).get("vendor") == "proficy":
        from slicbot.importers import proficy as proficy_imp

        project = version_dir / "project"
        if project.is_dir():
            swx = next((p for p in project.iterdir() if p.suffix.lower() in {".swxcf", ".swx"}), None)
            if swx is not None:
                return proficy_imp.ir_from_swxcf(swx.read_bytes(), file_name=swx.name)
            xmls = {p.name: p.read_bytes() for p in project.iterdir() if p.suffix.lower() == ".xml"}
            pme = {n: d for n, d in xmls.items() if proficy_imp._is_pme_block_xml(n, d)}
            if pme:
                return proficy_imp.ir_from_pme_xml(pme)
        return None
    if fmt in {"tia_openness_xml", "tia_project"} or (ir or {}).get("vendor") == "tia":
        xml = version_dir / "xml"
        if xml.is_dir() and any(xml.glob("*.xml")):
            return ir_mod.from_openness_folder(xml, format=fmt or "tia_openness_xml")
        return None
    if fmt == "plcopen_xml":
        from slicbot.importers import plcopen as plcopen_imp

        folder = version_dir / "project"
        files = {}
        if folder.is_dir():
            files = {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}
        xml = version_dir / "xml"
        if xml.is_dir():
            files.update({p.name: p.read_bytes() for p in xml.glob("*.xml")})
        if files:
            return plcopen_imp.ir_from_plcopen(files)
        return None
    if fmt == "step7_project":
        from slicbot.importers import step7_project as s7p_imp

        folder = version_dir / "project"
        files = {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()} if folder.is_dir() else {}
        return s7p_imp.ir_from_step7_project(files) if "offline_BAUSTEIN.DBF" in files else None
    if fmt == "step7_source":
        from slicbot.importers import step7 as step7_imp

        folder = version_dir / "project"
        files = {}
        if folder.is_dir():
            files = {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}
        awl = {n: d for n, d in files.items() if step7_imp.looks_like_awl(n, d)}
        syms = {n: d for n, d in files.items() if step7_imp.looks_like_symbols(n, d)}
        return step7_imp.ir_from_step7(awl, syms) if awl else None
    if fmt == "l5x":
        from slicbot.importers import l5x as l5x_imp

        folder = version_dir / "project"
        files = {}
        if folder.is_dir():
            files = {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}
        if files:
            return l5x_imp.ir_from_l5x(files)
        return None
    return None


def pack_text(plc_id: str, pack: str, question: str = "") -> tuple[str, str] | None:
    """(pack text, version label) from this PLC's active program, or None when it has none.

    A program imported from a drawing (Proficy, TIA, ...) has no hand-written pack, so the
    pack is the logic pack built at import: an index of every block plus the blocks that
    match the question, written as conditions per output."""
    try:
        current = active_id(plc_id)
    except ProgramError:
        return None
    if not current:
        return None
    folder = _plc_dir(plc_id) / current / "pack"
    main, operator = _pack_names(pack)
    parts = [(folder / name).read_text(encoding="utf-8") for name in (main, operator) if (folder / name).is_file()]
    meta = _read_meta(_plc_dir(plc_id) / current)
    text = "\n\n".join(parts)
    from slicbot import logic_pack

    logic = logic_pack.read(_plc_dir(plc_id) / current)
    if logic is None:
        ir_now = logic_ir.read(_plc_dir(plc_id) / current / "logic.json")
        if ir_now:
            logic_pack.write_beside(_plc_dir(plc_id) / current, ir_now)
            logic = logic_pack.read(_plc_dir(plc_id) / current)
    if logic and logic.get("blocks"):
        section = "PROGRAM LOGIC (from the uploaded program; networks written as conditions)\n" + logic_pack.select(logic, question)
        text = f"{text}\n\n{section}" if text else section
    from slicbot.ladder_gates import approximate_note

    note = approximate_note(logic_ir.read(_plc_dir(plc_id) / current / "logic.json"))
    if note:
        text = f"{text}\n\n{note}" if text else note
    return text, f"v{meta['number']}"


def logic_pack_doc(plc_id: str) -> dict | None:
    """The stored logic pack (networks written as conditions) of the active program, or None."""
    from slicbot import logic_pack

    try:
        current = active_id(plc_id)
    except ProgramError:
        return None
    if not current:
        return None
    return logic_pack.read(_plc_dir(plc_id) / current)


def summary(plc_id: str, pack: str | None = None) -> dict:
    """Which program a PLC uses: pack name and version, or no program yet."""
    try:
        current = active_id(plc_id)
    except ProgramError:
        current = None
    if not current:
        return {"has_program": False, "pack": pack, "number": None, "label": "No program",
                "name": pack or "Program"}
    meta = _read_meta(_plc_dir(plc_id) / current)
    # Prefer the pack derived for this PLC so a bad default (e.g. TPC) is not shown.
    name = pack or meta.get("pack") or "Program"
    current_version = _current_reader_version()
    stored_version = str(meta.get("importer_version") or "")
    ir = logic_ir.read(_plc_dir(plc_id) / current / "logic.json") or {}
    if not stored_version:
        stored_version = str(ir.get("importer_version") or "")
    return {
        "has_program": True,
        "pack": name,
        "number": meta["number"],
        "label": f"Version {meta['number']}",
        "name": name,
        "uploaded_at": meta["uploaded_at"],
        "file_name": meta["file_name"],
        "vendor": meta.get("vendor") or "unknown",
        "format": meta.get("format") or "unknown",
        "has_logic_ir": bool(meta.get("has_logic_ir")),
        "importer_version": stored_version or None,
        "reader_version": current_version,
        "importer_stale": _stamp_is_older(stored_version, meta.get("importer_versions"), ir),
        "refreshed_at": meta.get("refreshed_at") or meta.get("uploaded_at"),
    }


# ---- list / download -----------------------------------------------------------------------

TRASH = config.BASE_DIR / "program_versions" / "_deleted"


def _clear_caches(plc_id: str) -> None:
    """Forget anything kept in memory for this PLC's program (labels, live/history column lists)."""
    from slicbot import chat_context, history, live_values
    for cache in (chat_context._labels,):
        for key in [k for k in list(cache) if plc_id in (k if isinstance(k, tuple) else (k,))]:
            cache.pop(key, None)
    for cache in (live_values._cache, live_values._last_cache, history._cols_cache):
        cache.pop(plc_id, None)
    for key in [k for k in list(history._cache) if k and k[0] == plc_id]:
        history._cache.pop(key, None)


def delete_all(plc_id: str, *, by: str = "") -> dict:
    """Remove every uploaded program version for this PLC, its imported tag list and its tag notes.

    Nothing is erased: the PLC's whole program folder is moved to program_versions/_deleted/<plc>-<time>, so an
    administrator can restore it by moving it back.  The PLC itself is never touched."""
    with _lock:
        src = _plc_dir(plc_id)
        if not src.is_dir():
            raise ProgramError("This PLC has no program to delete.")
        versions = len([p for p in src.iterdir() if p.is_dir() and (p / "meta.json").is_file()])
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dest = TRASH / f"{plc_id}-{stamp}"
        TRASH.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))
        (dest / "deleted.json").write_text(json.dumps({
            "plc_id": plc_id, "by": by or "", "at": datetime.now().isoformat(timespec="seconds"), "versions": versions,
        }, indent=2), encoding="utf-8")
    _clear_caches(plc_id)
    return {"ok": True, "versions": versions, "kept_as": dest.name}


def listing(plc_id: str) -> dict:
    versions = _versions(plc_id)
    current = active_id(plc_id)
    for v in versions:
        v["active"] = v["id"] == current
    return {"plc_id": plc_id, "active_id": current, "has_program": current is not None,
            "versions": list(reversed(versions))}


def download(plc_id: str, version_id: str) -> tuple[str, bytes]:
    """A zip laid out like an upload (files at the top), so it can be uploaded again."""
    meta = _read_meta(_version_dir(plc_id, version_id))
    files = _version_files(plc_id, version_id)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        for kind in ("xml", "pack", "project"):
            for name, data in files.get(kind, {}).items():
                archive.writestr(name, data)
    return f"{meta['pack']}_program_v{meta['number']}_{meta['uploaded_at'][:10]}.zip", buf.getvalue()


def download_template(pack: str) -> tuple[str, bytes]:
    """A starter zip from docs/samples + packs, to upload as a PLC's first program."""
    files = _template_files(pack)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        for kind in ("xml", "pack"):
            for name, data in files[kind].items():
                archive.writestr(name, data)
    return f"{pack}_program_template_{datetime.now():%Y-%m-%d}.zip", buf.getvalue()
