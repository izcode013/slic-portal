from slicbot import compare_tags


def test_compare_groups_and_areas():
    tags = [
        {"name": "ARC_SPD", "address": "%R00796", "datatype": "REAL"},
        {"name": "FLAG", "address": "%M00344", "datatype": "BOOL"},
        {"name": "UNSEEN", "address": "%R00900", "datatype": "INT"},
    ]
    logged = {"%R00796": 1.0, "%R00797": 2.0, "%M00344": 0.0, "%R00727": 3.0, "%AI0100": 19.0}
    res = compare_tags.compare(logged, tags)
    g = {r["address"]: r["group"] for r in res["rows"]}
    assert g == {"%R00796": "matched", "%R00797": "inside_tag", "%M00344": "matched",
                 "%R00727": "not_in_program", "%AI0100": "not_in_program"}
    assert [r for r in res["rows"] if r["address"] == "%R00797"][0]["program_tag"] == "ARC_SPD"
    assert res["totals"] == {"logged": 5, "program_tags": 3, "matched": 2, "inside_tag": 1, "not_in_program": 2, "offline": 1}
    assert res["areas"]["%R"]["offline"] == 1 and res["areas"]["%AI"]["not_in_program"] == 1
