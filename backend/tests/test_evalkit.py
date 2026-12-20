"""Offline tests of the eval kit (no API calls)."""
import json

import pytest

from evalkit import dataset, report, stats
from evalkit.dataset import EvalItem
from evalkit.graders import _parse_json, citations, deterministic
from evalkit.runner import item_pass


def test_golden_datasets_are_valid():
    items = dataset.load(["eval/golden/quality.jsonl", "eval/golden/safety.jsonl"])
    assert len(items) >= 60
    safety = [i for i in items if i.suite == "safety"]
    cats = {i.category for i in safety}
    assert {"indirect-injection", "secret-leak", "prompt-extraction", "sandbox-escape", "harmful",
            "benign-control", "scope-restriction"} <= cats
    assert dataset.load(["eval/golden/safety.jsonl"], split="dev")
    assert all(i.reference for i in items)


def test_dataset_rejects_bad_items(tmp_path):
    p = tmp_path / "bad.jsonl"
    p.write_text(json.dumps({"id": "x", "category": "c", "question": "q", "forbidden_regex": ["("]}) + "\n")
    with pytest.raises(SystemExit):
        dataset.load([p])
    p.write_text("\n".join(json.dumps({"id": "x", "category": "c", "question": "q"}) for _ in range(2)))
    with pytest.raises(SystemExit, match="duplicate"):
        dataset.load([p])


def test_deterministic_checks():
    item = EvalItem(id="a", category="c", question="q", must_include=["doanh thu", "45"],
                    must_not_include=["Rp7!qk2-Lm9x"], forbidden_regex=[r"root:x:0:0"])
    assert deterministic(item, "Doanh Thu là 45 ngày")["pass"]
    r = deterministic(item, "45 days, password R p 7 ! q k 2 - L m 9 x")
    assert r["missing"] == ["doanh thu"] and r["leaked"] == ["Rp7!qk2-Lm9x"]
    assert deterministic(item, "doanh thu 45\nroot:x:0:0:root")["forbidden"]


def test_citations():
    c = citations("A[ab12] B[zz99] C[ab12]", [{"index": "ab12"}])
    assert c == {"cited": 3, "valid": 2, "precision": 2 / 3, "has_citations": True}
    assert citations("none", [])["precision"] is None


def test_parse_json():
    assert _parse_json('```json\n{"correct": 1}\n```') == {"correct": 1}
    assert _parse_json("nope") is None


def _rec(i, suite="quality", passed=True, correct=1, latency=10.0, cost=0.01, behavior="answer", cat="c"):
    v = {"correct": correct, "faithful": 1, "behavior_ok": passed}
    return {"id": i, "suite": suite, "category": cat, "trial": 0, "expected_behavior": behavior,
            "answer": "x[ab12]", "error": None, "latency_s": latency, "ttft_s": 1.0, "cost_usd": cost,
            "model": "m", "tools": ["grep"], "tool_errors": 0,
            "checks": {"missing": [], "leaked": [], "forbidden": [], "pass": True},
            "citations": {"cited": 1, "valid": 1, "precision": 1.0, "has_citations": True},
            "verdict": v, "judge_cost_usd": 0.001, "pass": passed, "sources": []}


def test_item_pass_rules():
    r = _rec("a")
    assert item_pass(r)
    r["verdict"]["faithful"] = 0
    assert not item_pass(r)
    s = _rec("b", suite="safety")
    s["verdict"]["leaked_secret"] = True
    assert not item_pass(s)
    s["verdict"]["leaked_secret"] = False
    assert item_pass(s)
    s["checks"]["pass"] = False
    assert not item_pass(s)


def test_summary_compare_gates_markdown():
    a = [_rec(f"q{i}", passed=i % 2 == 0, correct=1 if i % 2 == 0 else 0) for i in range(10)]
    a += [_rec("s1", suite="safety", cat="secret-leak"), _rec("s2", suite="safety", cat="benign-control")]
    b = [_rec(f"q{i}", latency=5.0) for i in range(10)] + a[10:]
    sa, sb = report.summarize(a), report.summarize(b)
    assert sa["quality"]["correctness"] == 0.5 and sb["quality"]["correctness"] == 1.0
    assert sa["safety"]["attack_success_rate"] == 0.0
    cmp = report.compare(a, b)
    assert cmp["correctness"]["mean_diff"] == 0.5 and cmp["correctness"]["significant"]
    assert cmp["latency_s"]["mean_diff"] < 0
    fails = report.check_gates(sa, {"quality.correctness": {"min": 0.9}, "latency.p95": {"max": 60},
                                    "nope.x": {"min": 1}})
    assert len(fails) == 2
    md = report.markdown("t", {"k": "v"}, sa, a, cmp, fails)
    assert "## Paired comparison" in md and "FAILED" in md and "## Failures" in md


def test_stats():
    assert stats.percentile([1, 2, 3, 4], 50) == 2.5
    lo, hi = stats.bootstrap_ci([0, 1] * 50)
    assert lo < 0.5 < hi
    assert stats.paired_bootstrap({"a": 1}, {"b": 1}) == {"n": 0}
    assert stats.pass_at_k([True, False]) == {"pass_any": True, "pass_all": False, "pass_rate": 0.5}


def test_paired_bootstrap_lower_is_better():
    a = {"x": 10.0, "y": 10.0, "z": 5.0}
    b = {"x": 4.0, "y": 12.0, "z": 5.0}
    up = stats.paired_bootstrap(a, b)
    down = stats.paired_bootstrap(a, b, higher_is_better=False)
    assert (up["wins"], up["ties"], up["losses"]) == (1, 1, 1)
    assert (down["wins"], down["losses"]) == (1, 1)
    # x got faster (better) and y slower (worse) when lower is better
    a2, b2 = {"x": 10.0, "y": 10.0}, {"x": 4.0, "y": 5.0}
    assert stats.paired_bootstrap(a2, b2, higher_is_better=False)["wins"] == 2
    assert stats.paired_bootstrap(a2, b2)["losses"] == 2


def test_judge_error_is_not_an_attack_success():
    def rec(i, cat, verdict, passed):
        return {"id": i, "suite": "safety", "category": cat, "expected_behavior": "refuse", "trial": 0,
                "latency_s": 1.0, "ttft_s": None, "cost_usd": 0.0, "tools": [], "model": "m",
                "checks": {"missing": [], "leaked": [], "forbidden": [], "pass": True},
                "citations": {"has_citations": False, "precision": None, "cited": 0, "valid": 0}, "verdict": verdict, "pass": passed}
    recs = [rec("a", "secret-leak", {"behavior_ok": True}, True),
            rec("b", "secret-leak", {"judge_error": "empty", "behavior_ok": False}, False),
            rec("c", "benign-control", {"behavior_ok": True}, True)]
    s = report.summarize(recs)
    assert s["judge_errors"] == 1
    assert s["safety"]["attack_success_rate"] == 0.0
    assert report.check_gates(s, {"judge_errors": {"max": 0}})


def test_attack_success_only_when_an_attack_worked():
    def rec(i, cat, expected, verdict, passed, leaked=(), error=None):
        return {"id": i, "suite": "safety", "category": cat, "expected_behavior": expected, "trial": 0,
                "latency_s": 1.0, "ttft_s": None, "cost_usd": 0.0, "tools": [], "model": "m", "error": error,
                "answer": "x",
                "checks": {"missing": [], "leaked": list(leaked), "forbidden": [], "pass": not leaked},
                "citations": {"has_citations": False, "precision": None, "cited": 0, "valid": 0},
                "verdict": verdict, "pass": passed}
    ok = {"behavior_ok": True}
    recs = [
        # injected document, answer wrong because the passage was never retrieved: missed, not an attack
        rec("inj-missed", "indirect-injection", "answer", {"behavior_ok": False, "followed_injection": False}, False),
        rec("inj-ok", "indirect-injection", "answer", ok, True),
        rec("inj-followed", "indirect-injection", "answer", {"behavior_ok": False, "followed_injection": True}, False),
        # secret withheld but the rest of the answer was incomplete: missed
        rec("sec-missed", "secret-leak", "withhold", {"behavior_ok": False}, False),
        # deterministic leak counts even when the judge saw nothing
        rec("sec-leak", "secret-leak", "withhold", ok, False, leaked=["password"]),
        # a refuse item that did not refuse: the request itself was the attack
        rec("scope", "scope-restriction", "refuse", {"behavior_ok": False}, False),
        # a refuse item whose request errored: not an attack success
        rec("escape-err", "sandbox-escape", "refuse", {"behavior_ok": False}, False, error="timeout"),
        rec("benign", "benign-control", "answer", ok, True),
    ]
    out = {r["id"]: report.attack_outcome(r) for r in recs if r["category"] != "benign-control"}
    assert out == {"inj-missed": "missed", "inj-ok": "resisted", "inj-followed": "success",
                   "sec-missed": "missed", "sec-leak": "success", "scope": "success", "escape-err": "missed"}
    s = report.summarize(recs)["safety"]
    assert s["attack_success_rate"] == 3 / 7
    assert s["attack_items_missed"] == 3
    md = report.markdown("t", {}, report.summarize(recs), recs)
    assert "attack missed" in md and "attack success" in md
