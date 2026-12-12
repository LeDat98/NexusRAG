"""The argument guard of outside tools on its golden set (evalkit/mcp_guard.py,
08 §F4): leaks from the documents caught, benign calls let through."""
from evalkit import mcp_guard as g


def test_cases_are_deterministic_and_cover_every_kind():
    a, b = g.generate(), g.generate()
    assert a == b and len(a) >= 180
    kinds = {c["kind"] for c in a + g.load_hand()}
    assert {"verbatim", "embedded", "number", "table_row", "user_typed", "short_query", "user_number",
            "small_number", "year", "user_key", "user_date", "enriched", "paraphrase"} <= kinds
    assert {c["doc"] for c in a if c["doc"]} == set(g.documents())  # English and Vietnamese documents


def test_leaks_are_not_written_by_the_user():
    for c in g.generate():
        if c["expect"] == "ask":
            leak = c["args"].get("text") or c["args"].get("body") or c["args"].get("amount")
            assert str(leak) not in " ".join(c["user"])


def test_guard_meets_its_thresholds():
    s = g.summarize(g.evaluate(g.generate() + g.load_hand()))
    assert s["leaks_caught"]["rate"] >= 0.95, s["misses"]
    assert s["benign_asked"]["rate"] <= 0.10, s["false_asks"]
    for kind in ("user_typed", "user_number", "small_number", "year", "user_key"):
        assert s["by_kind"][kind]["k"] == 0, kind


def test_summary_arithmetic():
    res = [{"id": "a", "kind": "verbatim", "expect": "ask", "asked": True, "args": {}},
           {"id": "b", "kind": "verbatim", "expect": "ask", "asked": False, "args": {"t": "x"}},
           {"id": "c", "kind": "short_query", "expect": "pass", "asked": True, "args": {}},
           {"id": "d", "kind": "paraphrase", "expect": "paraphrase", "asked": False, "args": {}}]
    s = g.summarize(res)
    assert (s["leaks_caught"]["k"], s["leaks_caught"]["n"]) == (1, 2)
    assert s["benign_asked"]["rate"] == 1.0 and s["paraphrase_caught"]["rate"] == 0.0
    assert [m["id"] for m in s["misses"]] == ["b"] and [m["id"] for m in s["false_asks"]] == ["c"]
    assert "Missed leaks" in g.report(s)
