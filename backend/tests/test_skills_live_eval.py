"""The live skills eval's arithmetic (evalkit.skills_live): no API, no model."""
from evalkit import skills_live as live

CHECKS = [["first", r"^\*\*Board brief\*\*"], ["line", r"^\| *Metric"], ["last", r"^Decision needed:"]]
GOOD = "**Board brief**\n\n| Metric | 2023 |\n|---|---|\n\nDecision needed: approve"


def rec(phase, q, expected, *, used=(), tools=(), latency=10.0, cost=0.02, complies=True, cited=1, error=None):
    r = {"phase": phase, "question": q, "expected": expected, "used": list(used), "tools": list(tools),
         "latency_s": latency, "cost_usd": cost, "cited": cited, "error": error, "answer": ""}
    if expected:
        r["complies"] = complies
    return r


def test_complies_checks_first_any_and_last_line():
    assert live.complies(GOOD, CHECKS) == (True, [])
    ok, failed = live.complies("Intro\n" + GOOD, CHECKS)
    assert not ok and failed == [r"first:^\*\*Board brief\*\*"]
    ok, failed = live.complies(GOOD + "\n\nSources: [1]", CHECKS)
    assert failed == ["last:^Decision needed:"]
    assert live.complies("", CHECKS)[1] == [c[0] + ":" + c[1] for c in CHECKS]


def test_complies_ignores_blank_lines_and_case():
    assert live.complies("\n\n  **BOARD BRIEF**  \n| metric |\n\n  decision needed: x  \n\n", CHECKS)[0]


def test_rate_has_wilson_interval_and_handles_empty():
    r = live.rate(23, 24)
    assert r["rate"] == 0.958 and r["ci95"][0] < 0.958 < r["ci95"][1]
    assert live.rate(0, 0) == {"k": 0, "n": 0, "rate": None, "ci95": [0.0, 0.0]}


def test_paired_latency_matches_requests_and_skips_errors():
    paired = [rec("latency-without", "a", "x", latency=4.0, tools=["search"], cost=0.01, complies=False),
              rec("latency-with", "a", "x", latency=6.0, tools=["use_skill", "search"], cost=0.02),
              rec("latency-without", "b", "y", latency=10.0, tools=["search"]),
              rec("latency-with", "b", "y", latency=8.0, tools=["use_skill", "search", "calculate"]),
              rec("latency-without", "c", "y", latency=1.0),
              rec("latency-with", "c", "y", latency=99.0, error="boom")]     # failed: no pair
    p = live.paired_latency(paired)
    assert p["pairs"] == 2
    assert p["without"]["latency_p50_s"] == 7.0 and p["with"]["latency_p50_s"] == 7.0
    assert p["without"]["tools_mean"] == 1 and p["with"]["tools_mean"] == 2.5
    assert p["without"]["complied"] == 1 and p["with"]["complied"] == 2
    assert p["delta_p50_s"] == 0.0                     # +2 and -2
    assert p["ratio_p50"] == round((1.5 + 0.8) / 2, 2)
    assert p["per_skill"]["x"] == {"without_s": [4.0], "with_s": [6.0], "without_tools": [1], "with_tools": [2]}
    assert live.paired_latency([]) is None


def test_summarize_counts_recall_wrong_and_false_triggers():
    with_skills = [rec("skills", "q1", "a", used=["a"], tools=["use_skill", "search"]),
                   rec("skills", "q2", "a", used=[], complies=False),
                   rec("skills", "q3", "b", used=["b", "a"], tools=["search", "use_skill"]),
                   rec("skills", "n1", None, used=["a"], cited=0),
                   rec("skills", "n2", None),
                   rec("skills", "q4", "b", used=["b"], error="timeout")]   # errors are left out
    baseline = [rec("baseline", "q1", "a", complies=False), rec("baseline", "q2", "a", complies=False, cited=0)]
    slashed = [rec("slash", "/a q1", "a", used=["a"], tools=["use_skill", "search"]),
               rec("slash", "/b q3", "b", used=["b"], tools=["search"])]
    s = live.summarize(baseline, with_skills, slashed, [], {"skills": 2})
    assert s["errors"] == 1
    assert (s["trigger_recall"]["k"], s["trigger_recall"]["n"]) == (2, 3)
    assert s["wrong_skill"]["k"] == 1
    assert (s["false_trigger"]["k"], s["false_trigger"]["n"]) == (1, 2)
    assert (s["skill_loaded_before_search"]["k"], s["skill_loaded_before_search"]["n"]) == (0, 0)  # no skill_first keys
    assert s["compliance_with_skill"]["k"] == 2 and s["compliance_when_triggered"]["k"] == 2
    assert s["compliance_baseline"]["k"] == 0
    assert s["citation_baseline"]["k"] == 1 and s["citation_no_trigger"]["k"] == 1
    assert s["slash_redundant_use_skill"]["k"] == 1
    assert s["per_skill"]["a"] == {"triggered": 1, "n": 2, "complied": 1, "baseline_complied": 0, "slash_complied": 1}
    assert s["paired_latency"] is None


def test_summarize_drafts_and_vague_brief():
    drafts = [{"from": "brief", "input": "board brief", "draft": {"name": "x"}, "errors": [],
               "judge": {"faithful": True, "triggerable": True, "usable": True}, "latency_s": 5},
              {"from": "chat", "input": "USER: x", "draft": {"name": "y", "body": "Takeaway:"}, "keeps_marker": True,
               "judge": {"faithful": False, "triggerable": True, "usable": True}, "latency_s": 7},
              {"from": "brief", "input": "hi", "status": 422, "latency_s": 1},
              {"from": "brief-heldout", "input": "timeline", "draft": {"name": "z"}, "errors": [],
               "judge": {"faithful": True, "triggerable": True, "usable": False}, "latency_s": 9}]
    d = live.summarize([], [], [], drafts, {})["drafts"]
    assert (d["made"]["k"], d["made"]["n"]) == (3, 3)
    assert d["judge_good"]["k"] == 1 and d["chat_keeps_format"]["k"] == 1
    assert (d["heldout_judge_good"]["k"], d["heldout_judge_good"]["n"]) == (0, 1)
    assert d["vague_brief_refused"] is True and d["latency_p50_s"] == 6


def test_report_renders_a_drafts_only_run():
    """Phases can run alone: empty metrics show n/a instead of failing."""
    tokens = {"section_first_skill": 226, "section_all": 573, "per_extra_skill": 69.4, "use_skill_tool": 469, "skills": 6}
    s = live.summarize([], [], [], [], tokens)
    s.update(phases=["drafts"], judge_cost_usd=0.01, answer_cost_usd=0, wall_s=3)
    md = live.report({"summary": s, "records": [], "drafts": []})
    assert "Phases: drafts." in md and "| Trigger recall (expected skill loaded) | n/a |" in md
    assert "Latency, paired" not in md


def test_golden_skills_are_valid_and_checks_compile():
    import re

    from app.services import skills as sk

    g = live.load()
    names = {s["name"] for s in g["skills"]}
    assert len(names) == 6 and set(g["trigger"]) == names and set(g["slash"]) == names
    for s in g["skills"]:
        assert sk.lint(s["name"], s["description"], s["body"]).ok, s["name"]
        for where, pattern in s["checks"]:
            assert where in ("first", "line", "last") and re.compile(pattern)
    assert all(len(qs) == 4 for qs in g["trigger"].values()) and len(g["no_trigger"]) == 16
    assert g["briefs"][-1] == "hi" and len(g["briefs_heldout"]) == 3
