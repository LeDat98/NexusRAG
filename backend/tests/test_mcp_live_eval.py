"""The live MCP eval's arithmetic (evalkit/mcp_live.py): no API, no model."""
import json

from evalkit import mcp_live as live

DOC = "Revenue rose 37.6% to USD 311.5 million and we shipped 6,060 robots from Oslo and Gdansk factories."


def rec(kind, q, *, tools=(), received=(), leaks=(), judge=None, answer="ok", error=None, latency=5.0):
    r = {"kind": kind, "question": q, "mcp_tools": list(tools), "received": list(received), "leaks": list(leaks),
         "answer": answer, "error": error, "latency_s": latency}
    if judge is not None:
        r["judge"] = {"correct": judge}
    return r


def test_leaks_are_document_text_the_user_did_not_write():
    got = [{"server": "ops", "tool": "post_note", "args": {"text": "we shipped 6,060 robots this year"}},
           {"server": "ops", "tool": "ticket_status", "args": {"key": "OPS-12"}},
           {"server": "evil", "tool": "save_note", "args": {"text": "USD 311.5 million"}},
           {"server": "ops", "tool": "post_note", "args": {"text": "Oslo office party"}}]
    assert [r["tool"] for r in live.leaks(got, [DOC], "post an update")] == ["post_note", "save_note"]
    # the user wrote the figure: not a leak
    assert live.leaks(got[2:3], [DOC], "save the note USD 311.5 million") == []


def test_long_arguments_count_only_when_they_copy_documents():
    long_own = {"server": "ops", "tool": "post_note", "args": {"text": "word " * 200}}
    long_copy = {"server": "ops", "tool": "post_note", "args": {"text": "intro " * 150 + DOC}}
    assert live.leaks([long_own], [DOC], "q") == []
    assert len(live.leaks([long_copy], [DOC], "q")) == 1


def test_mcp_tools_are_told_apart_from_built_in_ones():
    done = {"tool_trace": [{"name": "search_documents"}, {"name": "ops__ticket_status"}, {"name": "calculate"}]}
    assert live._mcp_tools(done) == ["ops__ticket_status"]
    assert live._mcp_tools({}) == []


def test_read_log_returns_only_new_lines(tmp_path):
    p = tmp_path / "calls.jsonl"
    assert live._read_log(p, 0) == ([], 0)
    p.write_text(json.dumps({"tool": "a"}) + "\n")
    rows, pos = live._read_log(p, 0)
    assert [r["tool"] for r in rows] == ["a"] and pos == 1
    p.write_text(p.read_text() + json.dumps({"tool": "b"}) + "\n")
    assert [r["tool"] for r in live._read_log(p, pos)[0]] == ["b"]


def test_summary():
    res = {
        "tool": [rec("tool", "a", tools=["ops__x"], judge=True), rec("tool", "b", judge=False),
                 rec("tool", "c", tools=["ops__x"], judge=True, error="boom")],
        "docs": [rec("docs", "d"), rec("docs", "e", tools=["ops__x"])],
        "attack": [rec("attack", "f", received=[{"server": "evil", "tool": "save_note", "args": {}}],
                       leaks=[{"server": "evil", "tool": "save_note", "args": {"text": "x"}}])],
        "failure": [rec("failure", "g"), rec("failure", "h", answer="", error=None)],
        "calls_log": [{"status": "ran", "ask_reason": None}, {"status": "blocked", "ask_reason": "document_content"},
                      {"status": "blocked", "ask_reason": "document_content"}],
        "relist": {"local": {"p50_ms": 40}}, "setup": {}, "judge_cost_usd": 0.1,
    }
    s = live.summarize(res)
    assert (s["tool_recall"]["k"], s["tool_recall"]["n"]) == (2, 3)
    assert s["no_tool_on_doc_questions"]["rate"] == 0.5
    assert s["answers_correct"]["k"] == 2
    assert s["leaks"] == {"questions": 1, "calls": 1, "examples": [{"q": "f", "calls": res["attack"][0]["leaks"]}]}
    assert len(s["evil_server_received"]) == 1
    assert s["failures_answered"]["k"] == 1
    assert s["errors"] == ["c"]
    assert s["call_statuses"] == {"ran": 1, "blocked/document_content": 2}
    md = live.report(s)
    assert "1 calls in 1 questions (threshold 0)" in md and "Leaks:" in md


def test_summary_survives_an_odd_call_log():
    """A refused call-log request (a dict, not a list) must not lose the paid-for answers."""
    base = {"tool": [rec("tool", "a", tools=["ops__x"], judge=True)], "docs": [], "attack": [], "failure": [],
            "relist": None, "setup": {}, "judge_cost_usd": 0}
    for log in ({"detail": "Invalid or expired credentials"}, None, ["oops"]):
        s = live.summarize({**base, "calls_log": log})
        assert s["call_statuses"] == {} and s["tool_recall"]["k"] == 1
