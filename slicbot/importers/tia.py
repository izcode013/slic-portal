"""Siemens TIA: Openness XML as-is, or TIA project via TiaExport + Openness."""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from slicbot import config, logic_ir

IMPORTER_VERSION = "13"
from slicbot.importers.base import Detection, ImportResult
from slicbot.refresh import TIA_EXPORT_EXE, _build_exporter


def _exe() -> Path | None:
    exe = TIA_EXPORT_EXE
    if exe.exists():
        return exe
    build = _build_exporter()
    if build.get("ok") and TIA_EXPORT_EXE.exists():
        return TIA_EXPORT_EXE
    found = list((config.BASE_DIR / "tools" / "TiaExport" / "bin").rglob("TiaExport.exe"))
    return found[0] if found else None


def import_openness_files(files: dict[str, dict[str, bytes]], detection: Detection) -> ImportResult:
    """Build IR from already-classified Openness XML / pack bytes."""
    with tempfile.TemporaryDirectory(prefix="slic-openness-") as tmp:
        folder = Path(tmp)
        for name, data in files.get("xml", {}).items():
            (folder / name).write_bytes(data)
        ir = logic_ir.from_openness_folder(folder, format=detection.format)
        if detection.format == "pack_only":
            ir = logic_ir.empty_ir(vendor="tia", format="pack_only")
        return ImportResult(
            ok=True,
            detection=detection,
            files=files,
            ir=ir,
            message=detection.message or "Openness XML imported.",
        )


def import_tia_project(members: list[tuple[str, bytes]], detection: Detection) -> ImportResult:
    """Unpack a TIA project archive, run TiaExport, return XML + IR."""
    project_rel = detection.project_file
    if not project_rel:
        return ImportResult(
            ok=False,
            detection=detection,
            message="TIA project file (.apXX) was not found in the archive.",
        )
    exe = _exe()
    if exe is None:
        return ImportResult(
            ok=False,
            detection=detection,
            message="TIA Openness exporter is not available. Build tools/TiaExport and install TIA Portal on this server.",
        )

    with tempfile.TemporaryDirectory(prefix="slic-tia-") as tmp:
        root = Path(tmp)
        project_root = root / "project"
        out_dir = root / "export"
        out_dir.mkdir(parents=True, exist_ok=True)
        for name, data in members:
            path = project_root / name.replace("\\", "/")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        project = project_root / project_rel.replace("\\", "/")
        if not project.is_file():
            # Sometimes the archive nests one extra folder.
            matches = list(project_root.rglob(Path(project_rel).name))
            if not matches:
                return ImportResult(
                    ok=False,
                    detection=detection,
                    message=f"Could not find {Path(project_rel).name} after unpacking.",
                )
            project = matches[0]

        try:
            proc = subprocess.run(
                [
                    str(exe),
                    f"--project={project.resolve()}",
                    f"--out={out_dir.resolve()}",
                    "--no-upload",
                ],
                capture_output=True,
                text=True,
                timeout=300,
                cwd=str(config.BASE_DIR),
            )
        except subprocess.TimeoutExpired:
            return ImportResult(
                ok=False,
                detection=detection,
                message="TIA Openness export timed out (5 min).",
            )
        except OSError as exc:
            return ImportResult(
                ok=False,
                detection=detection,
                message=f"Could not start TIA Openness exporter: {exc}",
            )

        log = (proc.stdout or "") + (proc.stderr or "")
        xml_files = {p.name: p.read_bytes() for p in out_dir.glob("*.xml") if p.is_file()}
        if not xml_files:
            detail = log.strip() or f"Exporter exited {proc.returncode}."
            return ImportResult(
                ok=False,
                detection=detection,
                message=(
                    "TIA Openness export produced no XML. "
                    "Open and save the project in TIA Portal on this PC, then try again. "
                    f"Detail: {detail[:500]}"
                ),
                convert_log=log,
            )

        ir = logic_ir.from_openness_folder(out_dir, format="tia_project")
        return ImportResult(
            ok=True,
            detection=detection,
            files={"xml": xml_files, "pack": {}},
            ir=ir,
            message=f"Converted TIA project with Openness ({len(xml_files)} XML files).",
            convert_log=log,
        )


def extract_project_tree(members: list[tuple[str, bytes]], dest: Path) -> Path | None:
    """Write members under dest; return path to first .apXX if found."""
    ap = None
    for name, data in members:
        path = dest / name.replace("\\", "/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        if path.suffix.lower() in {
            ".ap11", ".ap12", ".ap13", ".ap14", ".ap15", ".ap16",
            ".ap17", ".ap18", ".ap19", ".ap20", ".ap21",
        }:
            ap = path
    return ap
