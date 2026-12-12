"""
Golden evaluation of the frequent-questions grouping (app.services.prompt_library).

``eval/golden/question_groups.json`` holds hand-written groups: the
questions of one group ask the same thing (an answer to one fully answers
the other), in different words or languages. ``siblings`` name groups that
differ only in year, metric, company, code or kind of answer and must never
be merged. Groups are split into dev (used to choose the settings) and test.

The questions are logged one by one in a shuffled order, as one user's
history, with the production grouping (``choose_group``: exact text, bge-m3
candidates, free checks, one model call). The resulting groups are compared
with the golden ones over all pairs of questions:

* **merge precision**: of the pairs put in one group, those that ask the
  same thing (a wrong merge hides a question and inflates a count);
* **merge recall**: of the pairs that ask the same thing, those put in one
  group (a miss splits a count);
* **sibling merges**: wrong merges between sibling groups, the hard cases;
* **group purity / completeness** per golden group.

Wilson 95% intervals. The model calls are counted and priced.

    python -m evalkit question-groups [--model claude-sonnet-5-5] [--seed 7] [--no-model]
"""
from __future__ import annotations

import asyncio
import itertools
import json
import os
import random
import statistics
import time
from pathlib import Path

import numpy as np

from evalkit.suggestions_gate import wilson

GOLDEN = Path(__file__).resolve().parent.parent / "eval" / "golden" / "question_groups.json"


def load(path: Path = GOLDEN) -> list[dict]:
    return json.loads(path.read_text())


def pair_metrics(items: list[dict], assigned: list[int], golden_groups: dict[str, dict]) -> dict:
    """Pairwise precision / recall of ``assigned`` cluster ids against the
    golden ``group`` of each item, overall and per split."""
    out = {}
    for split in ("dev", "test", "all"):
        idx = [i for i, it in enumerate(items) if split in ("all", it["split"])]
        tp = fp = fn = sib = 0
        wrong = []
        for i, j in itertools.combinations(idx, 2):
            same = items[i]["group"] == items[j]["group"]
            merged = assigned[i] == assigned[j]
            if merged and same:
                tp += 1
            elif merged:
                fp += 1
                is_sib = items[j]["group"] in golden_groups[items[i]["group"]]["siblings"] or \
                    items[i]["group"] in golden_groups[items[j]["group"]]["siblings"]
                sib += is_sib
                wrong.append((items[i]["q"], items[j]["q"], is_sib))
            elif same:
                fn += 1
        out[split] = {
            "merged_pairs": tp + fp, "same_pairs": tp + fn, "tp": tp, "fp": fp, "fn": fn, "sibling_fp": sib,
            "precision": tp / (tp + fp) if tp + fp else 1.0, "precision_ci": wilson(tp, tp + fp),
            "recall": tp / (tp + fn) if tp + fn else 1.0, "recall_ci": wilson(tp, tp + fn),
            "wrong_merges": wrong,
        }
    return out


def group_metrics(items: list[dict], assigned: list[int]) -> dict:
    """Golden groups found whole (all questions in one cluster, nothing else in it)."""
    by_gold: dict[str, list[int]] = {}
    by_cluster: dict[int, set[str]] = {}
    for it, c in zip(items, assigned):
        by_gold.setdefault(it["group"], []).append(c)
        by_cluster.setdefault(c, set()).add(it["group"])
    whole = sum(1 for cs in by_gold.values() if len(set(cs)) == 1 and by_cluster[cs[0]] == {
        next(g for g, v in by_gold.items() if v is cs)})
    together = sum(1 for cs in by_gold.values() if len(set(cs)) == 1)
    pure = sum(1 for gs in by_cluster.values() if len(gs) == 1)
    return {"golden_groups": len(by_gold), "found_together": together, "found_whole": whole,
            "clusters": len(by_cluster), "pure_clusters": pure}


async def run(model: str | None, seed: int = 7) -> dict:
    from app.services import prompt_library as pl
    from app.services.embedder import embed_texts

    groups = load()
    golden_groups = {g["group"]: g for g in groups}
    items = [{"group": g["group"], "split": g["split"], "lang": g["lang"], "q": q} for g in groups for q in g["questions"]]
    random.Random(seed).shuffle(items)

    texts = [it["q"] for it in items]
    E = np.asarray(embed_texts(texts), dtype=np.float32)
    F = np.asarray(embed_texts([pl.fold(t) for t in texts]), dtype=np.float32)

    calls: list[dict] = []
    if model:
        from app.services.llm.anthropic import AnthropicLLMProvider
        from app.services.llm.usage import estimate_cost_usd, track_usage

        provider = AnthropicLLMProvider(os.environ["ANTHROPIC_API_KEY"], model=model, effort="low",
                                        enable_fallback=False)
        model_verify = pl.model_verifier(provider)

        async def verify(question, cands):
            t = time.perf_counter()
            with track_usage() as usage:
                k = await model_verify(question, cands)
            calls.append({"ms": (time.perf_counter() - t) * 1000, "cost": estimate_cost_usd(usage) or 0.0,
                          "candidates": len(cands)})
            return k
    else:
        async def verify(question, cands):   # free checks only: every candidate that passes them joins
            calls.append({"ms": 0.0, "cost": 0.0, "candidates": len(cands)})
            return 0

    pool: list[pl.Logged] = []
    assigned: list[int] = []
    hows: dict[str, int] = {}
    for i, text in enumerate(texts):
        d = await pl.choose_group(text, E[i], F[i], pool, verify)
        cid = d.cluster_id if d.cluster_id is not None else i
        hows[d.how] = hows.get(d.how, 0) + 1
        pool.append(pl.Logged(i, cid, text, pl.norm_key(text), E[i], F[i]))
        assigned.append(cid)

    # the ceiling the candidate step leaves for the model
    reach = {"dev": [0, 0], "test": [0, 0]}
    for i, j in itertools.combinations(range(len(items)), 2):
        if items[i]["group"] == items[j]["group"]:
            c = max(float(E[i] @ E[j]), float(F[i] @ F[j]))
            r = reach[items[i]["split"]]
            r[0] += c >= pl.CANDIDATE_COSINE
            r[1] += 1

    pm = pair_metrics(items, assigned, golden_groups)
    by_lang = {}
    for lang in ("en", "vi", "mixed"):
        sub = [k for k, it in enumerate(items) if it["lang"] == lang]
        m = pair_metrics([items[k] for k in sub], [assigned[k] for k in sub], golden_groups)["all"]
        by_lang[lang] = {k: m[k] for k in ("precision", "recall", "tp", "fp", "fn")}
    ms = [c["ms"] for c in calls] or [0.0]
    return {
        "model": model, "seed": seed, "questions": len(items), "groups": len(groups),
        "settings": {"candidate_cosine": pl.CANDIDATE_COSINE, "max_candidates": pl.MAX_CANDIDATES},
        "decisions": hows, "pairs": pm, "by_language": by_lang, "groups_found": group_metrics(items, assigned),
        "candidate_reach": {s: {"reached": a, "same_pairs": b, "rate": a / b if b else 1.0} for s, (a, b) in reach.items()},
        "model_calls": len(calls) if model else 0,
        "model_cost_usd": round(sum(c["cost"] for c in calls), 4),
        "model_ms_p50": statistics.median(ms), "model_ms_p90": sorted(ms)[int(0.9 * (len(ms) - 1))],
    }


def markdown(s: dict) -> str:
    def pct(x):
        return f"{100 * x:.1f}%"

    lines = [f"# Frequent-question grouping — golden evaluation ({s['model'] or 'free checks only'})", "",
             f"{s['questions']} questions in {s['groups']} golden groups, logged one by one (seed {s['seed']}).",
             f"Settings: candidate cosine ≥ {s['settings']['candidate_cosine']}, "
             f"at most {s['settings']['max_candidates']} candidates per model call.", "",
             "| Split | Merge precision (95% CI) | Merge recall (95% CI) | Wrong merges (siblings) | Missed pairs |",
             "|---|---|---|---|---|"]
    for sp in ("dev", "test", "all"):
        p = s["pairs"][sp]
        lines.append(f"| {sp} | {pct(p['precision'])} ({pct(p['precision_ci'][0])}–{pct(p['precision_ci'][1])}) "
                     f"| {pct(p['recall'])} ({pct(p['recall_ci'][0])}–{pct(p['recall_ci'][1])}) "
                     f"| {p['fp']} ({p['sibling_fp']}) | {p['fn']} |")
    g = s["groups_found"]
    lines += ["", f"Golden groups found together: {g['found_together']}/{g['golden_groups']}; "
              f"clusters with a single golden group: {g['pure_clusters']}/{g['clusters']}.", "",
              "By language: " + ", ".join(f"{k} P {pct(v['precision'])} R {pct(v['recall'])}"
                                          for k, v in s["by_language"].items()), "",
              f"Decisions: {s['decisions']}. Candidate step reaches "
              + ", ".join(f"{k} {pct(v['rate'])}" for k, v in s["candidate_reach"].items())
              + " of same-question pairs (the recall ceiling).", "",
              f"Model calls: {s['model_calls']}, cost ${s['model_cost_usd']}, "
              f"latency p50 {s['model_ms_p50']:.0f} ms, p90 {s['model_ms_p90']:.0f} ms."]
    wrong = s["pairs"]["all"]["wrong_merges"]
    if wrong:
        lines += ["", "Wrong merges:", ""] + [f"- {'(sibling) ' if w[2] else ''}{w[0]} ⟷ {w[1]}" for w in wrong]
    return "\n".join(lines) + "\n"


def main(model: str | None, seed: int, label: str) -> dict:
    from evalkit.runner import EVAL_DIR

    s = asyncio.run(run(model, seed))
    out = Path(EVAL_DIR) / "runs"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{label}.json").write_text(json.dumps(s, indent=1, ensure_ascii=False))
    (out / f"{label}.md").write_text(markdown(s))
    print(markdown(s))
    return s
