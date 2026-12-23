from slicbot import ladder_tree as lt


def st(op, operand="", name="", label=""):
    return {"op": op, "operand": operand, "name": name or operand, "address": operand, "comment": "", "label": label}


def test_and_or_precedence_and_brackets():
    # (a AND b) OR c, then AND (d OR e)
    o = lt.convert([st("A", "M1.0"), st("A", "M1.1"), st("O", "M1.2"), st("A("), st("O", "M1.3"), st("O", "M1.4"),
                    st(")"), st("=", "M2.0")])
    e = o[0]["expr"]
    assert e["t"] == "or" and len(e["items"]) == 2
    assert e["items"][0]["t"] == "and" and [i["operand"] for i in e["items"][0]["items"]] == ["M1.0", "M1.1"]
    assert e["items"][1]["t"] == "and" and e["items"][1]["items"][1]["t"] == "or"


def test_two_coils_share_expression_and_set_reset():
    o = lt.convert([st("A", "M1.0"), st("="), ] [:1] + [st("=", "M2.0"), st("=", "M2.1"), st("A", "M1.1"), st("S", "M3.0"),
                                                         st("AN", "M1.1"), st("R", "M3.0")])
    # S then R on the same bit is one SR flip-flop box in STEP 7
    assert [x["t"] for x in o] == ["coil", "coil", "flipflop"]
    assert o[0]["expr"] == o[1]["expr"]
    ff = o[2]
    assert ff["kind"] == "SR" and ff["operand"] == "M3.0"
    assert ff["s"]["operand"] == "M1.1" and ff["r"]["neg"] is True


def test_reset_then_set_is_rs_box_and_separate_bits_stay_coils():
    o = lt.convert([st("A", "M1.0"), st("R", "M3.0"), st("A", "M1.1"), st("S", "M3.0")])
    assert [x["t"] for x in o] == ["flipflop"] and o[0]["kind"] == "RS"
    assert o[0]["r"]["operand"] == "M1.0" and o[0]["s"]["operand"] == "M1.1"
    o = lt.convert([st("A", "M1.0"), st("S", "M3.0"), st("A", "M1.1"), st("R", "M3.1")])
    assert [x["t"] for x in o] == ["set", "reset"]


def test_mid_rung_coil_carries_on_and_or_after_it_is_not_ladder():
    o = lt.convert([st("A", "M1.0"), st("=", "M5.0"), st("A", "M5.0"), st("A", "M1.1"), st("=", "M6.0")])
    e = o[0]["expr"]
    assert e["t"] == "and" and e["items"][0]["t"] == "midcoil" and e["items"][0]["operand"] == "M5.0"
    assert [i.get("operand") for i in e["items"]] == ["M5.0", "M1.1"]
    # an OR branch after a mid-rung coil: STEP 7 shows such a network as STL
    assert lt.convert([st("A", "M1.0"), st("=", "M5.0"), st("A", "M5.0"), st("O", "M1.2"), st("=", "M6.0")]) is None


def test_flipflop_inside_brackets_feeds_the_rung():
    o = lt.convert([st("A("), st("A", "M1.0"), st("S", "M3.0"), st("A", "M1.1"), st("R", "M3.0"), st("A", "M3.0"),
                    st(")"), st("="), ][:-1] + [st("=", "M9.0")])
    e = o[0]["expr"]
    assert e["t"] == "flipflop" and e["kind"] == "SR" and e["operand"] == "M3.0"


def test_compare_timer_and_edge():
    o = lt.convert([st("A", "M1.0"), st("L", "S5T#2S"), st("SD", "T 5"), st("NOP", "0"), st("A", "T 5"),
                    st("A("), st("L", "MD10"), st("L", "1.0"), st(">R"), st(")"), st("FP", "M20.0"), st("=", "Q0.0")])
    e = o[0]["expr"]
    assert e["t"] == "edge" and e["kind"] == "P"
    inner = e["item"]
    assert inner["t"] == "and" and inner["items"][0]["t"] == "timer" and inner["items"][1]["t"] == "cmp"
    assert inner["items"][0]["en"]["operand"] == "M1.0"
    assert inner["items"][1]["a"]["operand"] == "MD10"


def test_eno_chain_of_boxes():
    stl = [st("A", "M1.0"), st("JNB", "_001"),
           st("L", "MW2"), st("ITD"), st("T", "#t", ), st("SET"), st("SAVE"), st("CLR"), st("A", "BR", label="_001"),
           st("JNB", "_002"), st("L", "#t"), st("L", "2"), st("*D"), st("T", "MD6"), st("NOP", "0", label="_002")]
    o = lt.convert(stl)
    assert len(o) == 1 and o[0]["t"] == "calc" and o[0]["dest_operand"] == "MD6"
    assert o[0]["expr"]["op"] == "*D"
    first = o[0]["en"]
    assert first["t"] == "calc" and first["expr"]["op"] == "ITD" and first["en"]["operand"] == "M1.0"


def test_call_args_and_temp_bit_inlining():
    stl = [st("A", "M1.0"), st("=", "L 28.1"), st("BLD", "103"),
           st("CALL", 'FB302, DB302 (I_run := L 28.1, Q_out := "Pump") "Cooling", DB302')]
    o = lt.convert(stl)
    assert len(o) == 1 and o[0]["t"] == "call"
    assert [a["param"] for a in o[0]["args"]] == ["I_run", "Q_out"]
    assert o[0]["args"][0]["expr"]["operand"] == "M1.0" and "expr" not in o[0]["args"][1]


def test_jump_empty_and_unmodelled():
    o = lt.convert([st("A", "M1.0"), st("JC", "_011")])
    assert o[0]["t"] == "jump" and o[0]["label"] == "_011"
    assert lt.convert([st("SET"), st("SAVE")]) == []
    assert lt.convert([st("A", "M1.0"), st("L", "MW1"), st("TAK")]) is None  # never guess


def test_evaluate_three_valued():
    o = lt.convert([st("A", "M1.0"), st("AN", "M1.1"), st("O", "M1.2"), st("=", "Q0.0")])
    e = o[0]["expr"]
    vals = {"M1.0": True, "M1.1": False, "M1.2": None}
    assert lt.evaluate(e, vals.get) is True
    vals["M1.0"] = None
    assert lt.evaluate(e, vals.get) is None
    vals["M1.2"] = True
    assert lt.evaluate(e, vals.get) is True


def test_counter_box_and_temp_bit_inlining_into_en():
    o = lt.convert([st("A", "M1.0"), st("CU", "C 30"), st("A", "M1.1"), st("R", "C 30"), st("L", "C 30"), st("T", "MW4")])
    assert len(o) == 1 and o[0]["t"] == "counter"
    assert o[0]["cu"]["operand"] == "M1.0" and o[0]["r"]["operand"] == "M1.1" and o[0]["cv"]["operand"] == "MW4"
    # temp bit read by two boxes: the driving logic is wired into both ENs, no coil left behind
    o = lt.convert([st("A", "M5.0"), st("=", "L 14.0"), st("BLD", "103"), st("A", "L 14.0"), st("JNB", "_001"),
                    st("L", "MW1"), st("T", "MW2"), st("NOP", "0", label="_001"),
                    st("A", "L 14.0"), st("JNB", "_002"), st("L", "MW3"), st("T", "MW4"), st("NOP", "0", label="_002")])
    assert [x["t"] for x in o] == ["calc", "calc"]
    assert o[0]["en"]["operand"] == "M5.0" and o[1]["en"]["operand"] == "M5.0"
