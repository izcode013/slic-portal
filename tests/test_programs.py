"""Offline check of per-PLC programs: upload, activate, download, template, bad uploads.
Runs in a temp folder; the real docs/samples and packs are not touched."""
import io
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from slicbot import config, programs  # noqa: E402


def zip_of(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


def test_program_versions_upload_activate_download():
    tmp = Path(tempfile.mkdtemp())
    xml_dir, packs_dir = tmp / "samples", tmp / "packs"
    xml_dir.mkdir()
    packs_dir.mkdir()
    (xml_dir / "Main.xml").write_text("<Document>template</Document>", encoding="utf-8")
    (packs_dir / "TPC.md").write_text("template pack", encoding="utf-8")

    old_root = programs.ROOT
    old_template = programs._template_xml_dir
    old_check = programs._check_ladder
    old_packs = config.PACKS_DIR
    programs.ROOT = tmp / "versions"
    programs._template_xml_dir = lambda: xml_dir
    programs._check_ladder = lambda plc_id: {"ok": True, "errors": [], "warnings": []}
    config.PACKS_DIR = packs_dir
    A, B = "plc-a", "plc-b"
    try:
        assert programs.listing(A) == {"plc_id": A, "active_id": None, "has_program": False, "versions": []}
        assert programs.xml_dir(A) is None and programs.pack_text(A, "TPC") is None
        assert programs.summary(A)["has_program"] is False

        res = programs.upload(A, "TPC", "new.zip", zip_of({"export/TANK.xml": "<Document>tank</Document>",
                                                            "export/Main.xml": "<Document>a1</Document>",
                                                            "TPC.md": "pack a1",
                                                            "readme.txt": "skip me"}), uploaded_by="admin", notes="N8 fix")
        v1 = res["version"]
        assert v1["number"] == 1 and sorted(v1["changed"]) == ["Main.xml", "TANK.xml", "TPC.md"] and res["skipped"] == ["readme.txt"]
        listing = programs.listing(A)
        assert [v["number"] for v in listing["versions"]] == [1] and listing["versions"][0]["source"] == "upload"
        assert listing["active_id"] == v1["id"] and listing["has_program"]
        folder = programs.xml_dir(A)
        assert (folder / "Main.xml").read_text() == "<Document>a1</Document>" and (folder / "TANK.xml").exists()
        assert programs.pack_text(A, "TPC") == ("pack a1", "v1")

        assert (xml_dir / "Main.xml").read_text() == "<Document>template</Document>" and not (xml_dir / "TANK.xml").exists()
        assert programs.xml_dir(B) is None and programs.summary(B)["has_program"] is False

        programs.upload(A, "TPC", "Main.xml", b"<Document>a2</Document>", uploaded_by="admin")
        assert programs.pack_text(A, "TPC") == ("pack a1", "v2")
        assert (programs.xml_dir(A) / "Main.xml").read_text() == "<Document>a2</Document>"
        assert (programs.xml_dir(A) / "TANK.xml").exists()
        v2_id = programs.listing(A)["active_id"]

        programs.upload(A, "TPC", "TPC.md", b"pack a3", uploaded_by="admin")
        assert programs.pack_text(A, "TPC") == ("pack a3", "v3")
        assert (programs.xml_dir(A) / "TANK.xml").exists()

        programs.switch(A, v2_id, by="admin")
        assert programs.pack_text(A, "TPC") == ("pack a1", "v2")
        assert len(programs.listing(A)["versions"]) == 3

        res = programs.upload(A, "TPC", "Main.xml", b"<Document>a4</Document>", uploaded_by="admin", activate=False)
        assert res["activated"] is None and programs.listing(A)["active_id"] == v2_id

        name, data = programs.download(A, v1["id"])
        assert name.startswith("TPC_program_v1_")
        assert sorted(zipfile.ZipFile(io.BytesIO(data)).namelist()) == ["Main.xml", "TANK.xml", "TPC.md"]
        name, data = programs.download_template("TPC")
        assert name.startswith("TPC_program_template_")
        assert sorted(zipfile.ZipFile(io.BytesIO(data)).namelist()) == ["Main.xml", "TPC.md"]
        assert programs.xml_dir(A) is not None

        rar_tool = Path(r"C:\Program Files\WinRAR\Rar.exe")
        if rar_tool.is_file():
            rar_dir = tmp / "rar_src"
            rar_dir.mkdir()
            (rar_dir / "Main.xml").write_text("<Document>from-rar</Document>", encoding="utf-8")
            (rar_dir / "TPC.md").write_text("pack from rar", encoding="utf-8")
            rar_path = tmp / "program.rar"
            import subprocess
            subprocess.run([str(rar_tool), "a", "-ep1", "-y", str(rar_path), "Main.xml", "TPC.md"],
                           cwd=rar_dir, check=True, capture_output=True)
            res = programs.upload(B, "TPC", "program.rar", rar_path.read_bytes(), uploaded_by="admin")
            assert res["version"]["number"] == 1 and programs.pack_text(B, "TPC") == ("pack from rar", "v1")
            assert (programs.xml_dir(B) / "Main.xml").read_text() == "<Document>from-rar</Document>"

        for file_name, body in [("x.zip", zip_of({"a.txt": "x"})), ("notes.pdf", b"%PDF"), ("Main.xml", b"not xml"),
                                ("bomb.xml", b'<?xml version="1.0"?><!DOCTYPE a [<!ENTITY a "x">]><a/>')]:
            try:
                programs.upload("plc-bad", "TPC", file_name, body, uploaded_by="admin")
            except programs.ProgramError:
                pass
            else:
                raise AssertionError(f"{file_name} should be refused")
        assert programs.listing("plc-bad")["versions"] == []
        for call in (lambda: programs.listing("../x"), lambda: programs.listing(".."),
                     lambda: programs.switch(A, "../../etc", by="admin"), lambda: programs.download(A, "20261211-000000-zzzzzz")):
            try:
                call()
            except programs.ProgramError:
                pass
            else:
                raise AssertionError("bad name accepted")

        xml_zip = zip_of({"Main.xml": "<Document><SW.Blocks.OB ID=\"0\"><AttributeList><Name>Main</Name></AttributeList></SW.Blocks.OB></Document>"})
        res = programs.upload(A, "TPC", "mini.zip", xml_zip, uploaded_by="admin", activate=False)
        assert res["detection"]["vendor"] == "tia"
        assert res["version"].get("has_logic_ir") is not None

        try:
            programs.upload(B, "TPC", "click.zip", zip_of({"unit.clk": "x"}), uploaded_by="admin")
        except programs.ProgramError as exc:
            assert "CLICK" in str(exc) or "not implemented" in str(exc).lower()
        else:
            try:
                programs.upload("plc-click", "TPC", "click.zip", zip_of({"unit.clk": "x"}), uploaded_by="admin")
            except programs.ProgramError as exc:
                assert "not implemented" in str(exc).lower() or "CLICK" in str(exc)
            else:
                raise AssertionError("CLICK upload should be refused")
    finally:
        programs.ROOT = old_root
        programs._template_xml_dir = old_template
        programs._check_ladder = old_check
        config.PACKS_DIR = old_packs
