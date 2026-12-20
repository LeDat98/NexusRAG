"""
Golden evaluation of proactive skill suggestions (app.services.skill_suggestions).

``eval/golden/skill_wishes.json`` holds user messages labelled before any
rule was written: a way-of-working wish or not, meant to last or not, and for
wishes the group of the same wish in other words or languages. Non-wishes
include near misses on purpose ("Which table shows revenue?", "Lần sau bảo
trì khi nào?"). Split dev / test by wish group.

1. **filter**: the free cue-word filter (wishes kept, questions let through);
2. **reading**: filter + the reading call, without skills: wish precision and
   recall, "lasting" accuracy;
3. **coverage**: the true wishes read again with three skills on: a wish
   that one of them does must be marked covered, its near siblings not;
4. **grouping**: the wishes read in (2), in a shuffled order, put in groups
   with the production code (bge-m3 candidates + the match call): pair
   precision / recall against the golden groups, merges of near siblings.

Wilson 95% intervals; model calls priced.

    python -m evalkit skill-wishes [--model claude-sonnet-5-5] [--seed 7]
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

GOLDEN = Path(__file__).resolve().parent.parent / "eval" / "golden" / "skill_wishes.json"


def load(path: Path = GOLDEN) -> dict:
    return json.loads(path.read_text())


def rate(k: int, n: int) -> dict:
    lo, hi = wilson(k, n) if n else (0.0, 0.0)
    return {"k": k, "n": n, "rate": round(k / n, 3) if n else None, "ci95": [round(lo, 3), round(hi, 3)]}


def filter_metrics(msgs: list[dict], keep) -> dict:
    out = {}
    for split in ("dev", "test", "all"):
        S = [m for m in msgs if split in ("all", m["split"])]
        w = [m for m in S if m["wish"]]
        out[split] = {"wishes_kept": rate(sum(keep(m["text"]) for m in w), len(w))}
        for kind in sorted({m["kind"] for m in S if not m["wish"]}):
            rows = [m for m in S if not m["wish"] and m["kind"] == kind]
            out[split][f"passed_{kind}"] = rate(sum(keep(m["text"]) for m in rows), len(rows))
    return out


def reading_metrics(msgs: list[dict], read: dict[int, dict]) -> dict:
    """``read``: message id -> {"wish", "lasting"} (a message the filter dropped reads as no wish)."""
    out = {}
    for split in ("dev", "test", "all"):
        S = [m for m in msgs if split in ("all", m["split"])]
        got = [m for m in S if read[m["id"]]["wish"]]
        tp = [m for m in got if m["wish"]]
        truth = [m for m in S if m["wish"]]
        out[split] = {
            "precision": rate(len(tp), len(got)), "recall": rate(len(tp), len(truth)),
            "lasting_correct": rate(sum(read[m["id"]]["lasting"] == m["standing"] for m in tp), len(tp)),
            "lasting_found": rate(sum(read[m["id"]]["lasting"] for m in tp if m["standing"]),
                                  sum(1 for m in tp if m["standing"])),
            "lasting_false": rate(sum(read[m["id"]]["lasting"] for m in tp if not m["standing"]),
                                  sum(1 for m in tp if not m["standing"])),
            "false_wishes": [m["text"] for m in got if not m["wish"]],
            "missed": [m["text"] for m in truth if not read[m["id"]]["wish"]],
            "lasting_wrong": [m["text"] for m in tp if read[m["id"]]["lasting"] != m["standing"]],
        }
        for lang in ("en", "vi"):
            L = [m for m in S if m["lang"] == lang]
            gl = [m for m in L if read[m["id"]]["wish"]]
            out[split][f"recall_{lang}"] = rate(sum(m["wish"] for m in gl), sum(m["wish"] for m in L))
            out[split][f"precision_{lang}"] = rate(sum(m["wish"] for m in gl), len(gl))
    return out


def coverage_metrics(msgs: list[dict], covered: dict[str, str], cov: dict[int, str]) -> dict:
    """``cov``: wish message id -> skill named as covering it ("" none)."""
    should = [m for m in msgs if m["wish"] and m["group"] in covered and m["id"] in cov]
    should_not = [m for m in msgs if m["wish"] and m["group"] not in covered and m["id"] in cov]
    return {
        "covered_found": rate(sum(cov[m["id"]] == covered[m["group"]] for m in should), len(should)),
        "covered_false": rate(sum(bool(cov[m["id"]]) for m in should_not), len(should_not)),
        "missed": [m["text"] for m in should if cov[m["id"]] != covered[m["group"]]],
        "false": [(m["text"], cov[m["id"]]) for m in should_not if cov[m["id"]]],
    }


def pair_metrics(items: list[dict], assigned: list[int], siblings: set[frozenset]) -> dict:
    out = {}
    for split in ("dev", "test", "all"):
        idx = [i for i, it in enumerate(items) if split in ("all", it["split"])]
        tp = fp = fn = sib = 0
        wrong, missed = [], []
        for i, j in itertools.combinations(idx, 2):
            same = items[i]["group"] == items[j]["group"]
            merged = assigned[i] == assigned[j]
            if merged and same:
                tp += 1
            elif merged:
                fp += 1
                s = frozenset((items[i]["group"], items[j]["group"])) in siblings
                sib += s
                wrong.append((items[i]["wish"], items[j]["wish"], s))
            elif same:
                fn += 1
                missed.append((items[i]["wish"], items[j]["wish"]))
        out[split] = {"precision": rate(tp, tp + fp), "recall": rate(tp, tp + fn), "sibling_merges": sib,
                      "wrong": wrong, "missed": missed}
    return out


def cosine_table(items: list[dict], E: np.ndarray, siblings: set[frozenset], split: str = "dev") -> list[dict]:
    """Candidate-step recall ceiling and sibling pairs let through, by threshold (dev)."""
    idx = [i for i, it in enumerate(items) if it["split"] == split]
    same, sib = [], []
    for i, j in itertools.combinations(idx, 2):
        c = float(E[i] @ E[j])
        if items[i]["group"] == items[j]["group"]:
            same.append(c)
        elif frozenset((items[i]["group"], items[j]["group"])) in siblings:
            sib.append(c)
    return [{"threshold": t, "same_pairs_kept": rate(sum(c >= t for c in same), len(same)),
             "sibling_pairs_kept": rate(sum(c >= t for c in sib), len(sib))}
            for t in (0.4, 0.5, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8)]


async def run(model: str, seed: int) -> dict:
    from app.services import skill_suggestions as ss
    from app.services.embedder import embed_texts
    from app.services.llm.anthropic import AnthropicLLMProvider
    from app.services.llm.usage import estimate_cost_usd, track_usage

    g = load()
    msgs = g["messages"]
    provider = AnthropicLLMProvider(os.environ["ANTHROPIC_API_KEY"], model=model, effort="low", enable_fallback=False)
    reader, matcher = ss.model_reader(provider), ss.model_matcher(provider)
    calls: dict[str, list[dict]] = {"read": [], "cover": [], "match": []}

    async def timed(kind: str, coro):
        t = time.perf_counter()
        with track_usage() as usage:
            out = await coro
        calls[kind].append({"ms": (time.perf_counter() - t) * 1000, "cost": estimate_cost_usd(usage) or 0.0})
        return out

    sem = asyncio.Semaphore(6)

    async def read_one(m, skills):
        async with sem:
            for attempt in range(3):
                try:
                    return await timed("cover" if skills else "read", reader(m["text"], skills))
                except Exception:
                    if attempt == 2:
                        raise
                    await asyncio.sleep(2 * (attempt + 1))

    # 1-2: filter and reading
    passed = [m for m in msgs if ss.may_hold_wish(m["text"])]
    readings = await asyncio.gather(*(read_one(m, []) for m in passed))
    read = {m["id"]: {"wish": "", "lasting": False} for m in msgs}
    for m, r in zip(passed, readings):
        read[m["id"]] = {"wish": r.wish, "lasting": r.lasting}

    # 3: coverage, on true wishes the reading found
    skills = [tuple(s) for s in g["skills"]]
    found = [m for m in msgs if m["wish"] and read[m["id"]]["wish"]]
    covs = await asyncio.gather(*(read_one(m, skills) for m in found))
    cov = {m["id"]: r.covered_by for m, r in zip(found, covs)}

    # 4: grouping, in a shuffled order, as one user's history
    items = [{"wish": read[m["id"]]["wish"], "group": m["group"], "split": m["split"], "text": m["text"]}
             for m in found]
    random.Random(seed).shuffle(items)
    E = np.asarray(await asyncio.to_thread(embed_texts, [it["wish"] for it in items]), dtype=np.float32)
    siblings = {frozenset(p) for p in g["siblings"]}
    pool: list[ss.Earlier] = []
    assigned: list[int] = []

    async def match(w, earlier):
        return await timed("match", matcher(w, earlier))

    for i, it in enumerate(items):
        gid = await ss.choose_group(it["wish"], E[i], pool, match)
        gid = i if gid is None else gid
        assigned.append(gid)
        pool.append(ss.Earlier(i, gid, it["wish"], E[i]))

    def stats(kind):
        c = calls[kind]
        return {"calls": len(c), "cost_usd": round(sum(x["cost"] for x in c), 4),
                "p50_ms": round(statistics.median([x["ms"] for x in c])) if c else None}

    return {
        "model": model, "seed": seed, "messages": len(msgs),
        "filter": filter_metrics(msgs, ss.may_hold_wish),
        "reading": reading_metrics(msgs, read),
        "coverage": coverage_metrics(msgs, g["covered"], cov),
        "grouping": pair_metrics(items, assigned, siblings),
        "cosine": cosine_table(items, E, siblings),
        "candidate_cosine": ss.CANDIDATE_COSINE,
        "calls": {k: stats(k) for k in calls},
        "readings": [{"text": m["text"], "label": m["wish"], "standing": m["standing"], **read[m["id"]]}
                     for m in msgs],
        "groups": [{"wish": it["wish"], "group": it["group"], "assigned": a} for it, a in zip(items, assigned)],
    }


def markdown(r: dict) -> str:
    def pct(m):
        if not m["n"]:
            return "n/a"
        return f"{m['k']}/{m['n']} = {m['rate'] * 100:.0f}% ({m['ci95'][0] * 100:.0f}–{m['ci95'][1] * 100:.0f}%)"

    f, rd, cv, gr = r["filter"], r["reading"], r["coverage"], r["grouping"]
    lines = [f"# Skill wishes, golden evaluation ({r['model']}, seed {r['seed']})", "",
             f"{r['messages']} messages. Wilson 95% intervals.", "", "## Free filter", "",
             "| | dev | test |", "|---|---|---|"]
    for key in f["dev"]:
        lines.append(f"| {key.replace('_', ' ')} | {pct(f['dev'][key])} | {pct(f['test'].get(key, {'n': 0}))} |")
    lines += ["", "## Reading (filter + model)", "", "| | dev | test | all |", "|---|---|---|---|"]
    for key in ("precision", "recall", "precision_en", "recall_en", "precision_vi", "recall_vi",
                "lasting_correct", "lasting_found", "lasting_false"):
        lines.append(f"| {key.replace('_', ' ')} | {pct(rd['dev'][key])} | {pct(rd['test'][key])} | {pct(rd['all'][key])} |")
    for label, key in (("False wishes", "false_wishes"), ("Missed wishes", "missed"), ("Lasting wrong", "lasting_wrong")):
        if rd["all"][key]:
            lines += ["", f"{label}:"] + [f"- {t}" for t in rd["all"][key]]
    lines += ["", "## Coverage (three skills on)", "",
              f"Covered wishes recognised: {pct(cv['covered_found'])}; other wishes marked covered: {pct(cv['covered_false'])}."]
    for t in cv["missed"]:
        lines.append(f"- missed: {t}")
    for t, s in cv["false"]:
        lines.append(f"- false: {t} -> {s}")
    lines += ["", f"## Grouping (candidate cosine {r['candidate_cosine']})", "", "| | dev | test | all |", "|---|---|---|---|"]
    for key in ("precision", "recall"):
        lines.append(f"| {key} | {pct(gr['dev'][key])} | {pct(gr['test'][key])} | {pct(gr['all'][key])} |")
    lines.append(f"| near-sibling merges | {gr['dev']['sibling_merges']} | {gr['test']['sibling_merges']} | "
                 f"{gr['all']['sibling_merges']} |")
    for a, b, s in gr["all"]["wrong"]:
        lines.append(f"- wrong merge{' (sibling)' if s else ''}: {a} / {b}")
    for a, b in gr["all"]["missed"]:
        lines.append(f"- not merged: {a} / {b}")
    lines += ["", "Candidate step on dev (bge-m3 cosine of the wish lines):", "",
              "| Threshold | Same-wish pairs kept | Near-sibling pairs kept |", "|---|---|---|"]
    for row in r["cosine"]:
        lines.append(f"| {row['threshold']} | {pct(row['same_pairs_kept'])} | {pct(row['sibling_pairs_kept'])} |")
    c = r["calls"]
    lines += ["", "Model calls: " + "; ".join(f"{k} {v['calls']} (${v['cost_usd']}, p50 {v['p50_ms']} ms)"
                                              for k, v in c.items())]
    return "\n".join(lines) + "\n"


def main(model: str, seed: int, label: str) -> None:
    from evalkit.runner import EVAL_DIR

    r = asyncio.run(run(model, seed))
    out = Path(EVAL_DIR) / "runs"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{label}.json").write_text(json.dumps(r, indent=1, ensure_ascii=False))
    md = markdown(r)
    (out / f"{label}.md").write_text(md)
    print(md)
