"""Detect PLC vendors and build logic IR from Openness XML."""
import io
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from slicbot import logic_ir  # noqa: E402
from slicbot.importers import import_archive  # noqa: E402
from slicbot.importers.detect import detect_members as detect  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "docs" / "samples"


def zip_of(files: dict[str, str | bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            data = text.encode("utf-8") if isinstance(text, str) else text
            z.writestr(name, data)
    return buf.getvalue()


def classify(name, data, pack):
    base = Path(name.replace("\\", "/")).name
    lower = base.lower()
    if lower.endswith(".xml"):
        head = data.lstrip(b"\xef\xbb\xbf \t\r\n")[:200]
        if head.startswith(b"<"):
            return "xml", base
        return None
    if lower in {f"{pack}.md".lower(), f"{pack}_operator.md".lower()}:
        return "pack", base
    return None


def test_vendor_detection():
    tia_project = detect([
        ("TPC - Click to TIA/TPC - Click to TIA.ap21", b"xx"),
        ("TPC - Click to TIA/System/PEData.plf", b"yy"),
    ], "TPC - Click to TIA.rar")
    assert tia_project.vendor == "tia" and tia_project.format == "tia_project" and tia_project.supported

    openness = detect([
        ("Main.xml", b'<?xml version="1.0"?><Document><SW.Blocks.OB/></Document>'),
    ], "export.zip")
    assert openness.format == "tia_openness_xml" and openness.supported

    click = detect([("Pump.clk", b"CLICK")], "pump.zip")
    assert click.vendor == "click" and not click.supported and "not implemented" in click.message.lower()

    proficy = detect([("Line1/proficy/project.gef", b"x")], "pme.zip")
    assert proficy.vendor == "proficy" and proficy.supported

    swxcf = detect(
        [
            ("Akita28_Hydraulics_v108.SwxCF", b"PME-binary"),
            ("Akita28_Hydraulics_v108.xml", b'<?xml version="1.0"?><Project/>'),
        ],
        "Akita28_Hydraulics_v108.zip",
    )
    assert swxcf.vendor == "proficy" and swxcf.format == "proficy_project" and swxcf.supported
    assert swxcf.project_file and swxcf.project_file.lower().endswith(".swxcf")

    omron = detect([("cell.smc", b"x")], "sysmac.zip")
    assert omron.vendor == "omron" and not omron.supported

    step7 = detect([("Plant.s7p", b"x")], "s7.zip")
    assert step7.vendor == "step7" and not step7.supported

    unknown = detect([("readme.txt", b"hi")], "notes.zip")
    assert unknown.vendor == "unknown" and not unknown.supported


def test_unsupported_vendor_import_error():
    bad = import_archive(
        [("Pump.clk", b"CLICK")],
        file_name="pump.zip",
        pack="TPC",
        classify_fn=classify,
    )
    assert not bad.ok and bad.detection.vendor == "click"


def test_proficy_zip_is_stored():
    pme = import_archive(
        [
            ("Akita28_Hydraulics_v108.SwxCF", b"PME-binary-content"),
            ("Akita28_Hydraulics_v108.xml", b'<?xml version="1.0"?><Project/>'),
        ],
        file_name="Akita28_Hydraulics_v108.zip",
        pack="TPC",
        classify_fn=classify,
    )
    assert pme.ok and pme.detection.vendor == "proficy", pme.message
    assert "Akita28_Hydraulics_v108.SwxCF" in pme.files["project"]
    assert "Akita28_Hydraulics_v108.xml" in pme.files["project"]
    assert not pme.files["xml"]


def _uploaded_swx():
    return next(
        Path("program_versions/plcs").glob("*/**/Akita28_Hydraulics_v108.SwxCF"),
        None,
    )


def test_uploaded_swxcf_builds_proficy_ir():
    _swx = _uploaded_swx()
    if not (_swx and _swx.is_file()):
        return
    from slicbot.importers import proficy as proficy_imp

    ir = proficy_imp.ir_from_swxcf(_swx.read_bytes(), file_name=_swx.name)
    assert ir["vendor"] == "proficy"
    assert ir["blocks"], "expected LD blocks from SwxCF"
    assert any(b.get("key") == "_MAIN" for b in ir["blocks"])
    assert logic_ir.has_networks(ir)


def test_openness_samples_build_ir():
    assert SAMPLES.is_dir(), "docs/samples missing"
    ir = logic_ir.from_openness_folder(SAMPLES)
    problems = logic_ir.validate(ir)
    assert not problems, problems
    assert ir["vendor"] == "tia" and ir["format"] == "tia_openness_xml"
    assert logic_ir.has_networks(ir)
    assert logic_ir.block_for_sheet(ir, "OB1") or logic_ir.block_for_sheet(ir, "TP1")
    rungs = logic_ir.sheet_rungs(ir, "TP1", {})
    assert rungs is None or isinstance(rungs, list)

    tmp = Path(tempfile.mkdtemp()) / "logic.json"
    logic_ir.write(tmp, ir)
    assert logic_ir.read(tmp)["vendor"] == "tia"


def test_openness_zip_import():
    main = (SAMPLES / "Main.xml").read_bytes()
    members = [("Main.xml", main), ("TPC.md", b"# pack\n")]
    for stem in ("TP1_CNTRL.xml", "TANK.xml", "Main.xml"):
        path = SAMPLES / stem
        if path.is_file():
            members.append((stem, path.read_bytes()))
            break
    result = import_archive(members, file_name="openness.zip", pack="TPC", classify_fn=classify)
    assert result.ok and result.ir and result.files["xml"], result.message
    assert result.detection.format == "tia_openness_xml"


def test_uploaded_swxcf_resolves_calls():
    _swx = _uploaded_swx()
    if not (_swx and _swx.is_file()):
        return
    from slicbot.importers import proficy as proficy_imp

    ir = proficy_imp.ir_from_swxcf(_swx.read_bytes(), file_name=_swx.name)
    main = next(b for b in ir["blocks"] if b.get("key") == "_MAIN")
    calls = [o.get("block") for n in main["networks"] for o in n.get("output") or []]
    assert "AAMain_Hydraulic" in calls, calls
    hyd = next(b for b in ir["blocks"] if b.get("key") == "AAMain_Hydraulic")
    names = [
        op.get("name")
        for n in hyd["networks"]
        for br in n.get("branches") or []
        for op in br
    ]
    assert "ESDInput" in names or "TugLocal" in names, names


def test_plcopen_xml_ladder():
    plcopen_xml = """<?xml version="1.0"?>
<project xmlns="http://www.plcopen.org/xml/tc6_0200">
  <types><pous>
    <pou name="Pump" pouType="program">
      <body><LD>
        <leftPowerRail/>
        <contact negated="false"><variable>Start</variable></contact>
        <coil storage="none"><variable>Motor</variable></coil>
        <rightPowerRail/>
      </LD></body>
    </pou>
  </pous></types>
</project>
"""
    plc = detect([("pump.xml", plcopen_xml.encode())], "pump.xml")
    assert plc.vendor == "plcopen" and plc.format == "plcopen_xml" and plc.supported
    from slicbot.importers import import_archive as _imp
    plc_res = _imp([("pump.xml", plcopen_xml.encode())], file_name="pump.xml", pack="TPC", classify_fn=classify)
    assert plc_res.ok and plc_res.ir and plc_res.ir["blocks"][0]["key"] == "Pump"
    assert plc_res.ir["blocks"][0]["networks"][0]["output"][0]["tag"] == "Motor"


def test_rockwell_l5x_ladder():
    l5x = """<?xml version="1.0"?>
<RSLogix5000Content>
  <Controller>
    <Tags><Tag Name="Start" DataType="BOOL"/></Tags>
    <Programs><Program Name="MainProgram"><Routines>
      <Routine Name="MainRoutine" Type="RLL">
        <RLLContent>
          <Rung Number="0"><Text>XIC(Start)OTE(Motor);</Text></Rung>
        </RLLContent>
      </Routine>
    </Routines></Program></Programs>
  </Controller>
</RSLogix5000Content>
"""
    ab = detect([("plant.L5X", l5x.encode())], "plant.L5X")
    assert ab.vendor == "rockwell" and ab.format == "l5x" and ab.supported
    from slicbot.importers import import_archive as _imp
    ab_res = _imp([("plant.L5X", l5x.encode())], file_name="plant.L5X", pack="TPC", classify_fn=classify)
    assert ab_res.ok and ab_res.ir["blocks"][0]["key"] == "MainRoutine"
    assert ab_res.ir["blocks"][0]["networks"][0]["branches"][0][0]["name"] == "Start"
