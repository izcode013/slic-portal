"""Refresh Logic: Openness export → rebuild ladder from XML → check tags on PLC."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from slicbot import config, iodb, plc, tia_xml

ROOT = config.BASE_DIR
EXPORT_DIR = tia_xml.samples_dir()
TIA_EXPORT_EXE = ROOT / "tools" / "TiaExport" / "bin" / "Release" / "net48" / "TiaExport.exe"
TIA_EXPORT_CS = ROOT / "tools" / "TiaExport" / "TiaExport.csproj"


def _project_path() -> Path:
    raw = getattr(config, "TIA_PROJECT", "") or ""
    if raw:
        return Path(raw)
    return Path(r"C:\_EXPORT\Project\PLC\TPC - Click to TIA\TPC - Click to TIA.ap21")


def run_openness_export() -> dict:
    """Export blocks + tag tables from the TIA project into docs/samples."""
    project = _project_path()
    if not project.exists():
        return {
            "ok": False,
            "skipped": True,
            "message": f"TIA project not found: {project}",
        }
    exe = TIA_EXPORT_EXE
    if not exe.exists():
        # Try build once
        build = _build_exporter()
        if not build.get("ok"):
            return {
                "ok": False,
                "skipped": True,
                "message": build.get("message")
                or "Openness exporter missing. Build tools/TiaExport first.",
            }
    out_dir = Path(EXPORT_DIR).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run(
            [
                str(exe),
                f"--project={project.resolve()}",
                f"--out={out_dir}",
                "--no-upload" if not getattr(config, "TIA_UPLOAD_FROM_PLC", True) else "--upload",
            ],
            capture_output=True,
            text=True,
            timeout=300,
            cwd=str(ROOT),
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "message": "Openness export timed out (5 min)."}
    except OSError as exc:
        return {"ok": False, "message": f"Could not start exporter: {exc}"}
    text = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0:
        return {
            "ok": False,
            "message": text.strip() or f"Exporter exited {proc.returncode}",
            "log": text,
        }
    # Partial success (e.g. inconsistent AI_Scaling) still counts if anything exported.
    exported = "Exported" in text and "Exported 0 blocks and 0 tag tables." not in text
    stale = "last SAVED project file" in text or "Started TIA Portal" in text
    lines = [ln for ln in text.splitlines() if ln.strip()]
    summary = lines[-1] if lines else "Openness export finished."
    if stale:
        summary = (
            "Exported the last saved TIA file, not your open window. "
            "Save in TIA (Ctrl+S), leave TIA open, then click Refresh program again."
        )
    elif "includes unsaved edits" in text or "Using the project already open" in text:
        summary = "Program pulled from the open TIA window. " + summary
    # "Exported 9 blocks and 1 tag tables." -> "9 blocks and 1 tag table exported."
    import re as _re
    m = _re.search(r"Exported (\d+) blocks and (\d+) tag tables\.", summary)
    if m:
        b, tt = int(m.group(1)), int(m.group(2))
        nice = f"{b} block{'s' if b != 1 else ''} and {tt} tag table{'s' if tt != 1 else ''} exported."
        summary = summary.replace(m.group(0), nice)
    return {
        "ok": exported,
        "stale": stale,
        "message": summary,
        "log": text,
    }


def _build_exporter() -> dict:
    script = ROOT / "tools" / "TiaExport" / "build.ps1"
    if not script.exists():
        return {"ok": False, "message": "tools/TiaExport/build.ps1 is missing."}
    try:
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy", "Bypass",
                "-File", str(script),
            ],
            capture_output=True,
            text=True,
            timeout=180,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "message": f"TiaExport build failed: {exc}"}
    if proc.returncode != 0:
        return {
            "ok": False,
            "message": ((proc.stdout or "") + (proc.stderr or "")).strip()
            or "TiaExport build failed",
        }
    if not TIA_EXPORT_EXE.exists():
        found = list((ROOT / "tools" / "TiaExport" / "bin").rglob("TiaExport.exe"))
        if found:
            return {"ok": True, "message": f"Built {found[0]}"}
        return {"ok": False, "message": "Build ok but TiaExport.exe not found."}
    return {"ok": True, "message": "Built TiaExport."}


def check_tags(live: dict | None = None) -> dict:
    """Compare program/tag-table symbols to the live OPC read."""
    tables = tia_xml.load_tag_tables()
    program = tia_xml.collect_program_symbols()
    io_names = {row[0] for row in iodb.POINTS}
    watch = set(plc.watch_names("TPC"))
    # Tags we care about for Logic / chart I/O
    expected = sorted(io_names | {t for t in program if t in watch or t in io_names} | (watch & program))
    # Always check the live-read list + I/O points (includes tags from the last export)
    to_check = sorted(watch | io_names)

    snap = live if live and "values" in live else plc.read_snapshot("TPC", log=False)
    if "error" in snap:
        return {
            "ok": False,
            "error": snap["error"],
            "missing": to_check,
            "ok_tags": [],
            "extra_in_program": sorted(program - watch - io_names)[:40],
            "table_count": len(tables),
        }
    values = snap["values"]
    ok_tags = []
    missing = []
    for name in to_check:
        if name in values and values[name] is not None:
            ok_tags.append(name)
        else:
            missing.append(name)
    return {
        "ok": not missing,
        "ok_tags": ok_tags,
        "missing": missing,
        "table_count": len(tables),
        "program_symbols": len(program),
        "extra_in_program": sorted(program - watch - io_names)[:40],
        "addresses": {n: tables[n]["address"] for n in io_names if n in tables},
    }


def rebuild_logic(values: dict | None = None) -> dict:
    """Parse exported XML into ladder sheets; bump ladder cache."""
    folder = EXPORT_DIR
    sheets = {}
    errors = []
    warnings = []
    for key, stem in tia_xml.BLOCK_FILES.items():
        path = folder / f"{stem}.xml"
        if not path.exists():
            # Not fatal: the ladder keeps its built-in sheet for this block.
            warnings.append(f"{stem}.xml was not exported (block not compiled in TIA); built-in sheet kept")
            continue
        try:
            name, rungs = tia_xml.parse_block(path, values or {})
            sheets[key] = {"name": name, "rungs": len(rungs), "file": str(path)}
            raw = path.read_text(encoding="utf-8", errors="ignore")
            if key == "OB1" and "TEST_MEMON" not in raw:
                warnings.append(
                    "OB1 still has no TEST_MEMON. Save the TIA project (Ctrl+S), "
                    "leave TIA open, then Refresh program again."
                )
        except Exception as exc:  # noqa: BLE001 — surface parse errors to UI
            errors.append(f"{stem}: {exc}")
    # Force ladder module to prefer XML on next draw
    try:
        from slicbot import ladder
        ladder._rungs = getattr(ladder, "_rungs", 0) + 1
        ladder.USE_XML = True
    except Exception:
        pass
    # Update addresses from tag tables when present
    addrs = tia_xml.addresses_from_tables(folder)
    if addrs:
        try:
            from slicbot import ladder
            ladder._ADDR.update({k: v for k, v in addrs.items() if v})
        except Exception:
            pass
    return {
        "ok": bool(sheets) and not errors,
        "sheets": sheets,
        "errors": errors,
        "warnings": warnings,
        "folder": str(folder),
    }


def pull_and_rebuild(live: dict | None = None) -> dict:
    """Full Refresh: Openness pull/export → rebuild → tag check."""
    export = run_openness_export()
    values = (live or {}).get("values") if live else None
    if values is None:
        snap = plc.read_snapshot("TPC", log=False)
        values = snap.get("values") if "error" not in snap else {}
        live = snap
    logic = rebuild_logic(values)
    tags = check_tags(live if isinstance(live, dict) else None)
    return {
        "export": export,
        "logic": logic,
        "tags": tags,
        "ok": bool(logic.get("ok")) and bool(tags.get("ok") or not tags.get("missing")),
    }
