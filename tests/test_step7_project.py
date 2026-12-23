"""STEP 7 Classic project folder (dBase) reader: declarations, DB layouts, symbols."""
from __future__ import annotations

from slicbot.importers import step7_project as P

UDT4 = "STRUCT\n HHI : REAL := 1.0e-020;\n HI : REAL ;\n LO : REAL ;\n LLO : REAL ;\n Value : REAL ;\nEND_STRUCT ;"


def test_symbol_address_normalised():
    assert P.norm_symbol_address("M     333.2") == "M333.2"
    assert P.norm_symbol_address("PIW   256") == "PIW256"
    assert P.norm_symbol_address("E     0.1") == "I0.1"


def test_declaration_with_line_break_in_array_type():
    items = P.parse_declarations("STRUCT\n os : ARRAY  [1 .. 99 ] OF //Temporary placeholder\n   UDT 4;\nEND_STRUCT ;")
    assert items[0]["name"] == "os" and items[0]["type"] == "ARRAY [1 .. 99] OF UDT 4"


def test_udt_array_db_addresses_match_live_field_names():
    layout = P._Layout({"UDT4": P.parse_declarations(UDT4)})
    laid, size = layout.layout(P.parse_declarations("STRUCT\n os : ARRAY [1 .. 99] OF UDT 4;\nEND_STRUCT ;"))
    assert size == 1980  # the real DB375 data length
    rows = {r["address"]: r["name"] for r in P.db_addresses("375", laid, layout)}
    assert rows["DB375.DBD16"] == "DB375.os[1].Value"
    assert rows["DB375.DBD36"] == "DB375.os[2].Value"


def test_bits_packed_and_words_aligned():
    layout = P._Layout({})
    laid, size = layout.layout(P.parse_declarations("VAR\n a : BOOL;\n b : BOOL;\n c : INT;\n d : BYTE;\nEND_VAR"))
    assert [(i["name"], i["offset"], i["bit"]) for i in laid] == [("a", 0, 0), ("b", 0, 1), ("c", 2, None), ("d", 4, None)]
    assert size == 6


def test_byte_array_offsets():
    layout = P._Layout({})
    laid, size = layout.layout(P.parse_declarations("STRUCT\n oss : ARRAY [1 .. 99] OF BYTE ;\nEND_STRUCT ;"))
    rows = {r["address"]: r["name"] for r in P.db_addresses("441", laid, layout)}
    assert rows["DB441.DBB23"] == "DB441.oss[24]"


def test_sections_start_on_a_word_and_elementary_in_out_is_stored_by_value():
    """FB48 of Akita 29: ReserveMet is 44.6, Gen1SelIn is 50.4, the timer instance starts at 52."""
    layout = P._Layout({"SFB4": [{"section": "VAR", "name": n, "type": t, "comment": ""} for n, t in
                                 (("IN", "BOOL"), ("PT", "TIME"), ("Q", "BOOL"), ("ET", "TIME"), ("STATE", "BYTE"),
                                  ("STIME", "TIME"), ("ATIME", "TIME"))]})
    decl = ("VAR_OUTPUT\n a : BOOL;\nEND_VAR\nVAR_IN_OUT\n " + "\n ".join(f"g{i} : BOOL;" for i in range(7)) +
            "\n r : REAL;\n " + "\n ".join(f"h{i} : BOOL;" for i in range(8)) + "\nEND_VAR\nVAR\n t : SFB 4;\nEND_VAR")
    laid, _ = layout.layout(P.parse_declarations(decl))
    pos = {i["name"]: (i["offset"], i["bit"]) for i in laid}
    assert pos["g6"] == (2, 6) and pos["r"] == (4, None) and pos["h4"] == (8, 4) and pos["t"] == (10, None)
    _p, _t, statics = P.block_context(P.parse_declarations(decl), layout, True)
    assert statics[("inst", 10)] == ("t", 22) and statics[(10, 0)] == ("t.IN", 0)
