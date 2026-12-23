"""PLC program archive importers (TIA first; Proficy store; stubs for other vendors)."""
from __future__ import annotations

from pathlib import Path

from slicbot.importers.base import Detection, ImportResult

IMPORTER_VERSION = "13"
from slicbot.importers.detect import detect_members
from slicbot.importers import l5x as l5x_imp
from slicbot.importers import plcopen as plcopen_imp
from slicbot.importers import proficy as proficy_imp
from slicbot.importers import step7 as step7_imp
from slicbot.importers import step7_project as step7_project_imp
from slicbot.importers import tia as tia_imp

__all__ = ["Detection", "ImportResult", "detect_members", "import_archive", "classify_files"]


def classify_files(
    members: list[tuple[str, bytes]],
    pack: str,
    *,
    classify_fn,
) -> tuple[dict[str, dict[str, bytes]], list[str]]:
    """Split members into xml/pack using programs._classify-compatible callable."""
    files: dict[str, dict[str, bytes]] = {"xml": {}, "pack": {}}
    skipped: list[str] = []
    for name, data in members:
        hit = classify_fn(name, data, pack)
        if hit is None:
            skipped.append(Path(name).name)
            continue
        files[hit[0]][hit[1]] = data
    return files, skipped


def import_archive(
    members: list[tuple[str, bytes]],
    *,
    file_name: str,
    pack: str,
    classify_fn,
) -> ImportResult:
    """Detect vendor and import or return a clear not-supported error."""
    detection = detect_members(members, file_name)
    if detection.format == "tia_project":
        return tia_imp.import_tia_project(members, detection)
    if detection.format == "proficy_project":
        return proficy_imp.import_project(members, detection)
    if detection.format == "plcopen_xml":
        return plcopen_imp.import_files(members, detection)
    if detection.format == "l5x":
        return l5x_imp.import_files(members, detection)
    if detection.format == "step7_project" and detection.supported:
        return step7_project_imp.import_files(members, detection)
    if detection.format == "step7_source":
        return step7_imp.import_files(members, detection)

    files, skipped = classify_files(members, pack, classify_fn=classify_fn)

    if detection.format in {"tia_openness_xml", "pack_only"}:
        if not files["xml"] and not files["pack"]:
            return ImportResult(
                ok=False,
                detection=detection,
                skipped=skipped,
                message=(
                    f"No program files found. Need export .xml files, {pack}.md or {pack}_operator.md."
                ),
            )
        result = tia_imp.import_openness_files(files, detection)
        result.skipped = skipped
        return result

    if not detection.supported:
        return ImportResult(
            ok=False,
            detection=detection,
            skipped=skipped,
            message=detection.message or f"{detection.label} is not supported yet.",
        )

    return ImportResult(
        ok=False,
        detection=detection,
        skipped=skipped,
        message=detection.message or "Could not import that program archive.",
    )
