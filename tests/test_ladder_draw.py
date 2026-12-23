from slicbot import ladder, ladder_draw, ladder_tree


def st(op, operand="", name="", label=""):
    return {"op": op, "operand": operand, "name": name or operand, "address": operand, "comment": "", "label": label}


def test_draw_contacts_coil_timer_compare_and_calc():
    stl = [st("A", "M1.0"), st("L", "S5T#2S"), st("SD", "T 5"), st("NOP", "0"), st("A", "T 5"),
           st("A("), st("L", "MD10"), st("L", "1.0"), st(">R"), st(")"), st("FP", "M20.0"), st("=", "Q0.0"),
           st("A", "M1.1"), st("JNB", "_001"), st("L", "MW2"), st("ITD"), st("T", "MD6"), st("NOP", "0", label="_001")]
    tree = ladder_tree.convert(stl)
    svg, height = ladder_draw.draw_network(tree)
    assert svg.startswith("<svg") and height > 40
    for needle in ('data-operand="M1.0"', 'data-operand="Q0.0"', "S_ODT", "CMP &gt;R", "I_DI", 'data-operand="MD6"'):
        assert needle in svg


def test_step7_block_renders_ladder_and_falls_back_to_stl():
    ok = {"index": 2, "number": 1, "title": "Start", "comment": "motor", "kind": "logic",
          "stl": [st("A", "M1.0"), st("=", "Q0.0")]}
    bad = {"index": 3, "number": 2, "title": "", "comment": "", "kind": "logic",
           "stl": [st("A", "M1.0"), st("L", "MW1"), st("TAK")]}
    block = {"key": "FB1", "name": "Demo", "kind": "STL", "layout_source": "decoded_mc7", "networks": [ok, bad]}
    body, height = ladder._render_step7_block(block)
    assert "Network 1: Start" in body and "<svg" in body and "motor" in body
    assert "Network 2" in body and "statement list" in body and "TAK" in body
