from slicbot import ladder_readable as R


def _net():
    el = [
        {"id": "c", "kind": "contact", "type": "contact", "tag": "RUN", "address": "%M1", "row": 0, "col": 0},
    ]
    return el


def test_operand_label_live_slot():
    s = R._operand_label("SPEED", "%R00115", 100, 50, "start")
    assert 'data-operand="%R00115"' in s and 'class="lv-num"' in s and "lt-num" in s


def test_operand_label_without_address_is_plain():
    s = R._operand_label("0", "", 100, 50, "end")
    assert "data-operand" not in s and ">0<" in s
