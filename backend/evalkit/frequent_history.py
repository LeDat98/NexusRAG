"""
Top-10 frequent questions on a simulated history (app.services.prompt_library).

A user's history is built from the golden question groups: ten groups are
asked often (6, 5, 5, 4, 4, 3, 3, 3, 2, 2 times) in their different
wordings, sometimes repeating one exactly; 25 other questions are asked
once, siblings of the frequent ones first (same company and year, another
metric; same code, another kind of question). A wrong merge would put one
of those into a frequent group and change its count.

The history is written as chat messages of a fresh workspace in the real
database, then read the way the API does (``log_questions`` + ``frequent``)
with bge-m3 and the grouping model:

* **cold**: the whole history before the first read (a first visit);
* **incremental**: a read after every five questions (normal use).

Each read is one GET /prompts with the production time budget for model
calls; the reads go on until no question waits.

Reported: frequent groups found in the top 10, with the right count, wrong
groups in the top 10, read latency, model calls and cost.

    python -m evalkit frequent-history [--seeds 1 2 3] [--model claude-sonnet-5-5]
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import statistics
import time
from datetime import datetime, timedelta
from pathlib import Path

from evalkit.question_groups import load

COUNTS = [6, 5, 5, 4, 4, 3, 3, 3, 2, 2]
NOISE = 25


def build_history(seed: int) -> tuple[list[tuple[str, str]], dict[str, int]]:
    """[(golden group, question)] in asking order, and the expected counts."""
    rng = random.Random(seed)
    groups = load()
    by_id = {g["group"]: g for g in groups}
    many = [g for g in groups if len(g["questions"]) >= 2]
    targets = rng.sample(many, len(COUNTS))
    expected = {}
    asked: list[tuple[str, str]] = []
    for g, n in zip(targets, COUNTS):
        expected[g["group"]] = n
        qs = list(g["questions"])
        rng.shuffle(qs)
        used: list[str] = []
        for k in range(n):
            q = rng.choice(used) if used and rng.random() < 0.3 else qs[k % len(qs)]
            used.append(q)
            asked.append((g["group"], q))
    # one-off questions: siblings of the frequent groups first
    sib = [s for g in targets for s in g["siblings"] if s not in expected]
    others = [g["group"] for g in groups if g["group"] not in expected and g["group"] not in sib]
    rng.shuffle(sib)
    rng.shuffle(others)
    seen = set()
    for gid in sib + others:
        if len(seen) >= NOISE:
            break
        if gid in seen:
            continue
        seen.add(gid)
        asked.append((gid, rng.choice(by_id[gid]["questions"])))
    rng.shuffle(asked)
    return asked, expected


async def _workspace(sf, name: str) -> int:
    from app.models.knowledge_base import KnowledgeBase

    async with sf() as db:
        kb = KnowledgeBase(name=name)
        db.add(kb)
        await db.commit()
        return kb.id


async def _write(sf, ws: int, chat_id: int | None, items: list[tuple[str, str]], start: datetime, offset: int) -> int:
    from app.models.chat import Chat
    from app.models.chat_message import ChatMessage

    async with sf() as db:
        if chat_id is None:
            chat = Chat(workspace_id=ws, user_id=None, title="history")
            db.add(chat)
            await db.flush()
            chat_id = chat.id
        for i, (_, q) in enumerate(items):
            db.add(ChatMessage(workspace_id=ws, chat_id=chat_id, message_id=f"h{ws}-{offset + i}", role="user",
                               content=q, user_id=None, created_at=start + timedelta(minutes=offset + i)))
        await db.commit()
    return chat_id


async def _read(sf, ws: int, verify) -> tuple[float, object, list]:
    """One GET /prompts: log and group (production time budget), then rank."""
    from app.services import prompt_library as pl

    t = time.perf_counter()
    async with sf() as db:
        res = await pl.log_questions(db, None, ws, verify, time_budget=pl.GROUP_TIME_BUDGET_S)
        top = await pl.frequent(db, None, ws)
    return (time.perf_counter() - t) * 1000, res, top


def _score(top, asked: list[tuple[str, str]], expected: dict[str, int], cluster_of: dict[str, int]) -> dict:
    """Map each returned group to the golden groups of its questions."""
    golds_of = {}
    for f in top:
        golds = {g for g, q in asked if cluster_of.get(q) == f.cluster_id}
        golds_of[f.cluster_id] = golds
    impure = [sorted(g) for g in golds_of.values() if len(g) > 1]
    found: dict[str, list[int]] = {}
    wrong = []
    for f in top:
        golds = golds_of[f.cluster_id]
        hit = [g for g in golds if g in expected]
        if not hit:
            wrong.append(f.text)
        for g in hit:
            found.setdefault(g, []).append(f.count)
    exact = sum(1 for g, counts in found.items() if max(counts) == expected[g])
    split = sorted(g for g, counts in found.items() if len(counts) > 1)
    missing = sorted(g for g in expected if g not in found)
    return {"found": len(found), "exact_count": exact, "wrong_in_top": wrong, "impure": impure,
            "split": split, "missing": missing}


async def _clusters(sf, ws: int) -> dict:
    from sqlalchemy import select

    from app.models.prompt_library import QuestionLog

    async with sf() as db:
        rows = (await db.execute(select(QuestionLog.text, QuestionLog.cluster_id).where(
            QuestionLog.workspace_id == ws))).all()
    return {r.text: r.cluster_id for r in rows}


async def run_one(sf, verify_factory, seed: int, mode: str) -> dict:
    from sqlalchemy import delete

    from app.models.knowledge_base import KnowledgeBase

    asked, expected = build_history(seed)
    ws = await _workspace(sf, f"f2-history-{mode}-{seed}")
    calls: list[float] = []
    verify = verify_factory(calls)
    start = datetime(2026, 11, 1)
    reads = []
    try:
        if mode == "cold":
            await _write(sf, ws, None, asked, start, 0)
        else:
            chat = None
            for k in range(0, len(asked) - 5, 5):
                chat = await _write(sf, ws, chat, asked[k:k + 5], start, k)
                ms, res, top = await _read(sf, ws, verify)
                reads.append({"ms": ms, "logged": res.logged, "pending": res.pending})
            await _write(sf, ws, chat, asked[k + 5:], start, k + 5)
        first = len(reads)
        while True:              # the last read(s): until nothing waits
            ms, res, top = await _read(sf, ws, verify)
            reads.append({"ms": ms, "logged": res.logged, "pending": res.pending})
            if not res.pending or len(reads) - first >= 30:
                break
        steady = []
        for _ in range(5):
            ms, _, top = await _read(sf, ws, verify)
            steady.append(ms)
        score = _score(top, asked, expected, await _clusters(sf, ws))
    finally:
        async with sf() as db:
            await db.execute(delete(KnowledgeBase).where(KnowledgeBase.id == ws))
            await db.commit()
    return {
        "seed": seed, "mode": mode, "questions": len(asked), "frequent_groups": len(expected), **score,
        "read_ms": [round(r["ms"]) for r in reads], "pending_after": reads[-1]["pending"],
        "reads_to_settle": len(reads) - first, "pending_first": reads[first]["pending"],
        "steady_ms_p50": round(statistics.median(steady), 1),
        "model_calls": len(calls), "model_cost_usd": round(sum(calls), 4),
        "top": [{"text": f.text, "count": f.count} for f in top],
    }


async def run(seeds: list[int], model: str) -> list[dict]:
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.core.config import settings
    from app.services import prompt_library as pl
    from app.services.llm.anthropic import AnthropicLLMProvider
    from app.services.llm.usage import estimate_cost_usd, track_usage

    engine = create_async_engine(settings.DATABASE_URL)
    sf = async_sessionmaker(engine, expire_on_commit=False)
    provider = AnthropicLLMProvider(os.environ["ANTHROPIC_API_KEY"], model=model, effort="low", enable_fallback=False)
    base = pl.model_verifier(provider)

    def factory(calls: list[float]):
        async def verify(q, c):
            with track_usage() as usage:
                k = await base(q, c)
            calls.append(estimate_cost_usd(usage) or 0.0)
            return k
        return verify

    from app.services.embedder import embed_texts
    await asyncio.to_thread(embed_texts, ["warm up"])      # load bge-m3 before timing
    out = []
    for seed in seeds:
        for mode in ("cold", "incremental"):
            r = await run_one(sf, factory, seed, mode)
            print(json.dumps({k: v for k, v in r.items() if k != "top"}, ensure_ascii=False))
            out.append(r)
    await engine.dispose()
    return out


def markdown(results: list[dict], model: str) -> str:
    lines = [f"# Top-10 frequent questions on a simulated history ({model})", "",
             f"Each history: 10 frequent questions asked {', '.join(map(str, COUNTS))} times in different wordings, "
             f"plus {NOISE} one-off questions (siblings of the frequent ones first). Real Postgres, bge-m3 and model.", "",
             "*cold*: the whole history is there before the first read (a first visit after deploying); "
             "*incremental*: a read after every five questions. Each read is one GET /prompts with the production "
             f"time budget for model calls; what is left waits for the next read.", "",
             "| Seed | Reads | Questions | True top 10 found | Exact count | Split | Wrong groups in top 10 | Mixed groups | "
             "Read latency (ms) | Reads until settled | Steady read p50 (ms) | Model calls | Cost |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        lat = f"p50 {statistics.median(r['read_ms']):.0f}, max {max(r['read_ms'])}"
        lines.append(f"| {r['seed']} | {r['mode']} | {r['questions']} | {r['found']}/10 | {r['exact_count']}/10 | "
                     f"{len(r['split'])} | {len(r['wrong_in_top'])} | {len(r['impure'])} | {lat} | "
                     f"{r['reads_to_settle']} | {r['steady_ms_p50']} | "
                     f"{r['model_calls']} | ${r['model_cost_usd']} |")
    found = sum(r["found"] for r in results)
    exact = sum(r["exact_count"] for r in results)
    lines += ["", f"Overall: {found}/{10 * len(results)} frequent questions found, {exact}/{10 * len(results)} "
              f"with the exact count; {sum(len(r['impure']) for r in results)} mixed groups."]
    for r in results:
        if r["impure"] or r["wrong_in_top"] or r["exact_count"] < 10 or r["found"] < 10:
            lines += ["", f"Seed {r['seed']} {r['mode']}: top 10 = "
                      + "; ".join(f"{t['text']} ({t['count']})" for t in r["top"])]
            for k in ("impure", "split", "missing"):
                if r[k]:
                    lines.append(f"  {k}: {r[k]}")
    return "\n".join(lines) + "\n"


def main(seeds: list[int], model: str, label: str) -> None:
    from evalkit.runner import EVAL_DIR

    res = asyncio.run(run(seeds, model))
    out = Path(EVAL_DIR) / "runs"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{label}.json").write_text(json.dumps(res, indent=1, ensure_ascii=False))
    md = markdown(res, model)
    (out / f"{label}.md").write_text(md)
    print(md)
