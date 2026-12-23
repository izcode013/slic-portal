from slicbot import progress


def test_steps_are_recorded_in_order_and_deduplicated():
    progress.start("req-12345678")
    progress.step("req-12345678", "Reading your question")
    progress.step("req-12345678", "Reading your question")
    progress.step("req-12345678", "Looking up in the program: M439.5")
    got = progress.get("req-12345678")
    assert got["known"] and not got["done"] and [s["text"] for s in got["steps"]] == [
        "Reading your question", "Looking up in the program: M439.5"]
    progress.done("req-12345678")
    progress.step("req-12345678", "late")  # nothing after done
    got = progress.get("req-12345678")
    assert got["done"] and len(got["steps"]) == 2


def test_bad_ids_and_unknown_ids_are_harmless():
    assert not progress.valid("x") and not progress.valid("a b c d e f g h") and not progress.valid(None)
    progress.step("bad id", "x")  # no error
    assert progress.get("nothere-123456") == {"known": False, "done": False, "elapsed_s": 0, "steps": []}


def test_limits():
    progress.start("limit-0001")
    for i in range(40):
        progress.step("limit-0001", f"step {i}")
    assert len(progress.get("limit-0001")["steps"]) == progress.MAX_STEPS
    progress.step("limit-0001", "x" * 500)
    assert len(progress.get("limit-0001")["steps"][-1]["text"]) <= 140
