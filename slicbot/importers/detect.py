"""Detect PLC vendor/format from archive member names and a few file signatures."""
from __future__ import annotations

from pathlib import Path

from slicbot.importers.base import Detection
from slicbot.importers.l5x import looks_like_l5x
from slicbot.importers.plcopen import looks_like_plcopen
from slicbot.importers.step7 import looks_like_awl, looks_like_symbols
from slicbot.importers.step7_project import looks_like_project as looks_like_s7_project
from slicbot.importers.proficy import _is_pme_block_xml

_AP_RE = (".ap11", ".ap12", ".ap13", ".ap14", ".ap15", ".ap16", ".ap17", ".ap18", ".ap19", ".ap20", ".ap21")


def _names(members: list[tuple[str, bytes]]) -> list[str]:
    return [m[0].replace("\\", "/") for m in members]


def detect_members(members: list[tuple[str, bytes]], file_name: str = "") -> Detection:
    """Classify an unpacked archive (or single-file upload represented as one member)."""
    paths = _names(members)
    lowers = [p.lower() for p in paths]
    basenames = [Path(p).name.lower() for p in paths]
    suffix = Path(file_name or "").suffix.lower()

    # TIA Portal project (.apXX + typical project layout)
    ap_files = [p for p in paths if Path(p).suffix.lower() in _AP_RE]
    if ap_files or any(b.endswith(".ap21") or b.endswith(".ap20") for b in basenames):
        project = next((p for p in paths if Path(p).suffix.lower() in _AP_RE), ap_files[0] if ap_files else None)
        return Detection(
            vendor="tia",
            format="tia_project",
            label="Siemens TIA Portal project",
            project_file=project,
            supported=True,
            message="Will convert with TIA Openness on this server.",
        )

    # Direct Proficy .SwxCF / OLE project file
    if suffix in {".swxcf", ".swx"} or any(
        Path(p).suffix.lower() in {".swxcf", ".swx"} for p in paths
    ):
        project = next((p for p in paths if Path(p).suffix.lower() in {".swxcf", ".swx"}), paths[0] if paths else None)
        return Detection(
            vendor="proficy",
            format="proficy_project",
            label="Proficy / Cimplicity Machine Edition project",
            project_file=project,
            supported=True,
            message="Proficy / Machine Edition project — LD blocks extracted for ladder.",
        )

    # Rockwell L5X
    if any(looks_like_l5x(name, data) for name, data in members):
        return Detection(
            vendor="rockwell",
            format="l5x",
            label="Allen-Bradley / Rockwell L5X export",
            supported=True,
            message="Rockwell L5X ladder routines.",
        )

    # Siemens STEP 7 Classic exported sources (.awl + symbol table)
    in_project = looks_like_s7_project(members)
    # AWL files inside a project's s7asrcom folder are library samples, not the program.
    if any(
        looks_like_awl(name, data) and not (in_project and "/s7asrcom/" in "/" + name.replace("\\", "/").lower())
        for name, data in members
        if not (in_project and not name.lower().endswith(".awl"))
    ):
        return Detection(
            vendor="step7",
            format="step7_source",
            label="Siemens STEP 7 Classic source (.awl)",
            supported=True,
            message="STEP 7 Classic AWL source with optional symbol table.",
        )

    # PLCopen XML ladder
    if any(looks_like_plcopen(name, data) for name, data in members):
        return Detection(
            vendor="plcopen",
            format="plcopen_xml",
            label="PLCopen XML ladder",
            supported=True,
            message="IEC 61131-3 PLCopen XML ladder.",
        )

    # Machine Edition Export All Blocks XML (no .SwxCF in the zip)
    if any(_is_pme_block_xml(Path(name).name, data) for name, data in members):
        return Detection(
            vendor="proficy",
            format="proficy_project",
            label="Proficy Machine Edition block export",
            supported=True,
            message="Proficy / Machine Edition block XML.",
        )

    # Openness / SimaticML XML export
    openness = any(
        (b"SW.Blocks." in data[:8000] or b"siemens.com/automation/Openness" in data[:8000])
        for name, data in members
        if name.lower().endswith(".xml")
    )
    xml_count = sum(1 for b in basenames if b.endswith(".xml"))
    if openness or (xml_count and any(b in basenames for b in (
        "main.xml", "tank.xml", "tp1_cntrl.xml", "tp2_cntrl.xml", "ai_scaling.xml",
    ))):
        return Detection(
            vendor="tia",
            format="tia_openness_xml",
            label="Siemens TIA Openness XML export",
            supported=True,
            message="Openness XML / pack files.",
        )

    # Pack-only markdown
    if any(b.endswith(".md") for b in basenames) and xml_count == 0 and not ap_files:
        if suffix in {".md", ".zip", ".rar", ""}:
            return Detection(
                vendor="tia",
                format="pack_only",
                label="Equipment pack markdown",
                supported=True,
                message="Pack text only (no ladder XML).",
            )

    # CLICK (AutomationDirect)
    if any(b.endswith((".clk", ".ckp", ".cproject")) for b in basenames) or "click" in " ".join(lowers):
        return Detection(
            vendor="click",
            format="click_project",
            label="AutomationDirect CLICK project",
            supported=False,
            message="CLICK importer is not implemented yet.",
        )

    # Proficy / GE / Emerson Machine Edition (Cimplicity) — .SwxCF project + optional sidecar XML
    swx = [p for p in paths if Path(p).suffix.lower() in {".swxcf", ".swx"}]
    if (
        swx
        or any(b.endswith((".gefanuc", ".gef", ".pfx", ".swxcf", ".swx")) for b in basenames)
        or any(
            "proficy" in p or "machine edition" in p or "cimplicity" in p or "/pme/" in p
            for p in lowers
        )
    ):
        project = next(
            (p for p in paths if Path(p).suffix.lower() in {".swxcf", ".swx", ".gef", ".gefanuc", ".pfx"}),
            swx[0] if swx else None,
        )
        return Detection(
            vendor="proficy",
            format="proficy_project",
            label="Proficy / Cimplicity Machine Edition project",
            project_file=project,
            supported=True,
            message="Proficy / Machine Edition project — LD blocks extracted for ladder.",
        )

    # Omron CX / Sysmac
    if any(b.endswith((".cxp", ".opt", ".smc", ".smcv2")) for b in basenames) or any(
        "sysmac" in p or "cx-programmer" in p for p in lowers
    ):
        return Detection(
            vendor="omron",
            format="omron_project",
            label="Omron CX-Programmer / Sysmac project",
            supported=False,
            message="Omron importer is not implemented yet.",
        )

    # Step7 classic project folder (SIMATIC Manager archive: dBase files)
    if looks_like_s7_project(members):
        return Detection(
            vendor="step7",
            format="step7_project",
            label="Siemens STEP 7 Classic project",
            supported=True,
            message="STEP 7 Classic project: symbols, block list, interfaces and data block layouts.",
        )
    if any(b.endswith((".s7p", ".s7wot", ".zip.bak")) for b in basenames) or any(
        "/s7/" in p or "step7" in p or p.endswith(".s7p") for p in lowers
    ):
        return Detection(
            vendor="step7",
            format="step7_project",
            label="Siemens Step7 classic project",
            supported=False,
            message=(
                "This STEP 7 project has no readable block database (ombstx/offline/.../BAUSTEIN.DBF). "
                "Upload the whole project folder, or the exported .awl sources and symbol table."
            ),
        )

    # Loose .xml that looks like SimaticML
    if xml_count and any(b"SW.Blocks." in data or b"<Document" in data[:200] for name, data in members if name.lower().endswith(".xml")):
        return Detection(
            vendor="tia",
            format="tia_openness_xml",
            label="XML program files",
            supported=True,
            message="Treating as TIA export XML.",
        )

    return Detection(
        vendor="unknown",
        format="unknown",
        label="Unknown program archive",
        supported=False,
        message=(
            "Unrecognized PLC project. Upload a Proficy .SwxCF, "
            "Machine Edition Export All Blocks XML, TIA Openness XML, "
            "PLCopen XML, Rockwell L5X, or a pack .md."
        ),
    )
