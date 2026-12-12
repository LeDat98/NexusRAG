"""The live suggestion eval's arithmetic (evalkit.suggestions_live): no API, no model."""
from evalkit import suggestions_live as live


def _asked(q, kind, answered=True, verdict="yes", premise=True, natural=None):
    a = {"question": q, "kind": kind, "answered": answered,
         "judge": {"answerable": verdict, "premise_ok": premise, "answer_supported": answered}}
    if natural is not None:
        a["natural"] = {"natural": natural}
    return a


RES = {
    "seeds": [
        {"id": "a", "suggest_s": 2.0, "suggestions": [{}, {}], "asked": [
            _asked("Why did margin improve?", "followup", natural=True),
            _asked("Who supplies lidar?", "followup", answered=False, verdict="no", natural=False)]},
        {"id": "b", "suggest_s": 6.0, "suggestions": [{}], "asked": [
            _asked("Lợi nhuận sau thuế tăng bao nhiêu?", "followup", natural=True)]},
        {"id": "c", "suggest_s": 4.0, "suggestions": [], "asked": []},
        {"id": "d", "error": "boom", "suggestions": [], "asked": []},       # never answered: no timing
    ],
    "starters": {"cached_s": 0.01, "items": [{}], "asked": [
        _asked("Why did revenue reach 870?", "starter", verdict="partly", premise=False)]},
    "judge_cost_usd": 0.5,
}


def test_rates_count_answerable_only_when_the_premise_holds():
    s = live.summarize(RES)
    assert s["asked"] == 4
    assert s["answered"]["k"] == 3
    assert s["answerable_judged"]["k"] == 2                 # 'partly' and a broken premise do not count
    assert s["answerable_partly_or_better"]["k"] == 3
    assert s["premise_ok"]["k"] == 3
    assert (s["followups_answerable"]["k"], s["followups_answerable"]["n"]) == (2, 3)
    assert (s["starters_answerable"]["k"], s["starters_answerable"]["n"]) == (0, 1)
    assert s["vietnamese_answerable"]["n"] == 1 and s["english_answerable"]["n"] == 3
    assert (s["followups_natural"]["k"], s["followups_natural"]["n"]) == (2, 3)
    lo, hi = s["answerable_judged"]["ci95"]
    assert lo < 0.5 < hi


def test_latency_and_counts_skip_seeds_that_failed():
    s = live.summarize(RES)
    assert s["seeds"] == 4 and s["seeds_with_suggestions"] == 2
    assert s["suggestions_per_answer"]["dist"] == {"0": 1, "1": 1, "2": 1}
    assert s["suggest_latency_s"] == {"p50": 4.0, "p90": 6.0, "max": 6.0}


def test_report_lists_every_question_that_was_not_fully_answerable():
    s = live.summarize(RES)
    md = live.markdown(s, {"workspace": 8, "date": "today", "judge": "j"})
    assert {f["question"] for f in s["failures"]} == {"Who supplies lidar?", "Why did revenue reach 870?"}
    assert "2/4 = 50%" in md and "Who supplies lidar?" in md


def test_seed_questions_are_the_answerable_golden_items():
    seeds = live.seed_questions()
    assert len(seeds) >= 25 and all(s["expected_behavior"] == "answer" for s in seeds)
