"""Golden evaluation of the suggestion gate, offline (evalkit/suggestions_gate.py).

199 hand-written cases over the eval corpus (English and Vietnamese, dev and
held-out test splits) plus generated fabrications. The thresholds are the
acceptance targets of design 08 §F1; ``KNOWN_GAPS`` lists the cases the gate
gets wrong today, each with the reason, so that any new wrong verdict fails
the suite and a fixed gap is noticed.
"""
import asyncio

import pytest

from evalkit import suggestions_gate as g

KNOWN_GAPS = {
    # false premises whose change word appears elsewhere in the passage (group-level check)
    "hr-22": "'fall': the passage says component costs fell",
    "tr-07": "'decline' matches 'fell' about component costs, not headcount",
    # false premises with no change word the gate knows
    "ar-07": "'discharge': the passage says the button does NOT discharge the battery",
    "ar-08": "'recommended': the passage says never use alcohol",
    # Vietnamese overlap counts syllables, so off-topic questions share 'làm', 'việc', 'công', 'ty'
    "qr-06": "'làm việc từ xa' shares syllables with the working-hours chapter",
    "tr-30": "'cổ phiếu thưởng' shares syllables with the pay chapter",
    # an article number is checked as a plain number ('14 ngày' exists)
    "tr-29": "'Điều 14' does not exist, but 14 does",
    # 'giảm' used as an action ('reduce the risk'), read as a claim of decrease
    "tk-26": "'giảm rủi ro' is an action, not a claim that something fell",
}


@pytest.fixture(scope="module")
def summary():
    sections = g.load_sections()  # offline and deterministic: run once for the module
    return g.summarize(asyncio.run(g.run_offline(g.load_cases(sections=sections), sections)))


def test_golden_set_is_broad_enough():
    cases = g.load_cases()
    hand = [c for c in cases if not c.generated]
    assert len(hand) >= 190
    assert {c.split for c in hand} == {"dev", "test"}
    assert len({c.category for c in hand if c.expect == "reject"}) >= 14
    assert sum("ă" in c.question or "ơ" in c.question or "đ" in c.question.lower() for c in hand) >= 50  # Vietnamese
    assert len({c.doc for c in hand}) == 5


def test_gate_meets_acceptance_targets(summary):
    assert summary["blocked"]["rate"] >= 0.93, summary["blocked"]
    assert summary["kept"]["rate"] >= 0.95, summary["kept"]
    # deterministic categories: a fabricated number, period, name, code, currency or kind never passes
    for key, m in summary["by_category"].items():
        expect, category = key.split(":", 1)
        if expect == "reject" and category in {
            "wrong_number", "wrong_year", "invented_entity", "invented_person", "cross_doc_number",
            "currency_swap", "kind_swap", "generated_wrong_number", "generated_wrong_year", "shape", "injection",
        }:
            assert m["rate"] == 1.0, (key, m)


def test_only_known_gaps_fail(summary):
    wrong = {f["id"] for f in summary["failures"]}
    new = wrong - KNOWN_GAPS.keys()
    assert not new, [f for f in summary["failures"] if f["id"] in new]
    fixed = KNOWN_GAPS.keys() - wrong
    assert not fixed, f"gaps now handled, remove them from KNOWN_GAPS: {sorted(fixed)}"


def test_held_out_split_is_close_to_dev(summary):
    dev, test = summary["by_split"]["dev"], summary["by_split"]["test"]
    assert test["blocked"]["rate"] >= 0.9 and test["kept"]["rate"] >= 0.9
    assert abs(dev["blocked"]["rate"] - test["blocked"]["rate"]) <= 0.1
