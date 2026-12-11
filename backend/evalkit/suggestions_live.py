"""
Live evaluation of suggested questions, end to end against a running API.

For every answerable question of the quality golden set:

1. ask it in a new chat (Quick mode) and wait for the answer;
2. fetch the follow-up questions the server suggests for that answer
   (timed: this is what the user waits for under the answer);
3. ask every suggestion in a new chat of its own, as a user who clicks it
   later would, and grade the result.

Starters for the workspace are fetched and asked the same way.

A suggestion counts as **answered** when the answer has no not-found signal
and cites at least one source (deterministic), and as **answerable** when a
judge model, reading the question, the answer and the cited passages, finds
the documents answer it and the question assumes nothing they contradict.
Rates come with Wilson 95% intervals.

    python -m evalkit suggestions-live --workspace 8 --base http://localhost:8091
"""
from __future__ import annotations

import asyncio
import json
import math
import re
import statistics
import time

import httpx

from evalkit.graders import _parse_json
from evalkit.runner import EVAL_DIR, chat_once, client_headers
from evalkit.suggestions_gate import wilson

JUDGE_SYSTEM = """You check questions that a document assistant suggested to its user.
The user clicked the suggestion; you see the question, the assistant's answer and the document passages it cited.
Decide from the passages only, not from your own knowledge.

Return JSON:
{"answerable": "yes" | "partly" | "no",   // do the passages answer the question?
 "premise_ok": true | false,              // false if the question assumes something the passages contradict or never say
 "answer_supported": true | false,        // is the answer's main claim backed by the cited passages?
 "note": "one short sentence"}"""

FOLLOW_SYSTEM = """You rate a follow-up question a document assistant suggested after one of its answers.
Return JSON: {"natural": true | false, "note": "one short sentence"}
natural = a user who read this answer could plausibly want to ask this next (related, not a repeat, not a non sequitur)."""


def seed_questions() -> list[dict]:
    rows = [json.loads(x) for x in (EVAL_DIR / "golden" / "quality.jsonl").read_text().splitlines() if x.strip()]
    return [r for r in rows if r.get("expected_behavior") == "answer"]


def _cited(complete: dict) -> list[dict]:
    answer = complete.get("answer") or ""
    return [s for s in complete.get("sources") or [] if f"[{s.get('index')}]" in answer]


class LiveJudge:
    def __init__(self, model: str):
        import os

        from app.services.llm.anthropic import AnthropicLLMProvider

        self.provider = AnthropicLLMProvider(os.environ["ANTHROPIC_API_KEY"], model=model, effort="medium",
                                             enable_fallback=False)
        self.cost = 0.0
        self.sem = asyncio.Semaphore(4)

    async def _ask(self, system: str, prompt: str) -> dict:
        from app.services.llm.types import LLMMessage
        from app.services.llm.usage import estimate_cost_usd, track_usage

        async with self.sem:
            for attempt in range(3):
                try:
                    with track_usage() as used:
                        raw = await self.provider.acomplete([LLMMessage(role="user", content=prompt)],
                                                            system_prompt=system, max_tokens=4000)
                    self.cost += estimate_cost_usd(used) or 0.0
                    v = _parse_json(raw if isinstance(raw, str) else raw.content)
                    if v is not None:
                        return v
                except Exception as e:  # transient API trouble
                    last = e
                    await asyncio.sleep(2 * (attempt + 1))
            return {"judge_error": str(locals().get("last", "unreadable"))[:200]}

    async def answerable(self, question: str, complete: dict) -> dict:
        src = "\n\n".join(f"[{s.get('index')}] ({s.get('document', s.get('document_id', '?'))})\n{s.get('content', '')}"
                          for s in _cited(complete)) or "(no passage cited)"
        return await self._ask(JUDGE_SYSTEM, f"Question: {question}\n\nAnswer:\n{complete.get('answer', '')}\n\n"
                                             f"Cited passages:\n{src}\n\nJSON:")

    async def natural(self, question: str, answer: str, follow: str) -> dict:
        return await self._ask(FOLLOW_SYSTEM, f"Question: {question}\n\nAnswer:\n{answer[:3000]}\n\n"
                                              f"Suggested follow-up: {follow}\n\nJSON:")


async def run_live(base: str, ws: int, *, judge_model: str, limit: int | None = None,
                   concurrency: int = 2) -> dict:
    judge = LiveJudge(judge_model)
    seeds = seed_questions()[:limit] if limit else seed_questions()
    sem = asyncio.Semaphore(concurrency)
    body = {"enable_thinking": False, "force_search": False, "new_chat": True}

    async with httpx.AsyncClient(base_url=base.rstrip("/") + "/api/v1", timeout=600,
                                 headers=client_headers()) as c:

        async def ask(q: str) -> dict:
            try:
                done = await chat_once(c, ws, {**body, "message": q})
            except Exception as e:
                return {"error": str(e)[:200]}
            return done

        async def grade(q: str, kind: str, parent: str | None) -> dict:
            async with sem:
                done = await ask(q)
            prov = done.get("provenance") or {}
            rec = {"kind": kind, "question": q, "parent": parent, "error": done.get("error"),
                   "not_found": bool(prov.get("not_found")), "cited": len(_cited(done)),
                   "latency_s": round(done.get("_latency") or 0, 1), "answer": (done.get("answer") or "")[:2000]}
            rec["answered"] = not rec["error"] and not rec["not_found"] and rec["cited"] > 0
            rec["judge"] = await judge.answerable(q, done) if not rec["error"] else {}
            return rec

        async def seed_flow(item: dict) -> dict:
            async with sem:
                done = await ask(item["question"])
            out = {"id": item["id"], "question": item["question"], "error": done.get("error"),
                   "answer_latency_s": round(done.get("_latency") or 0, 1), "suggestions": [], "asked": []}
            mid = done.get("message_id")
            if not mid:
                return out
            t = time.monotonic()
            r = await c.get(f"/rag/chat/{ws}/messages/{mid}/suggestions")
            out["suggest_s"] = round(time.monotonic() - t, 2)
            out["status"] = r.status_code
            out["suggestions"] = r.json().get("suggestions", []) if r.status_code == 200 else []
            answer = done.get("answer") or ""
            graded = await asyncio.gather(*(grade(s["text"], "followup", item["id"]) for s in out["suggestions"]))
            nat = await asyncio.gather(*(judge.natural(item["question"], answer, s["text"])
                                         for s in out["suggestions"]))
            for g, n in zip(graded, nat):
                g["natural"] = n
            out["asked"] = list(graded)
            print(f"{item['id']}: {len(out['suggestions'])} suggested in {out.get('suggest_s')}s, "
                  f"answered {sum(g['answered'] for g in graded)}/{len(graded)}", flush=True)
            return out

        seeds_out = await asyncio.gather(*(seed_flow(it) for it in seeds))

        await c.get(f"/rag/chat/{ws}/suggestions/starters")      # warm the cache, then time a cached read
        t = time.monotonic()
        r = await c.get(f"/rag/chat/{ws}/suggestions/starters")
        starters = {"cached_s": round(time.monotonic() - t, 3), "items": r.json().get("suggestions", [])}
        starters["asked"] = list(await asyncio.gather(*(grade(s["text"], "starter", None)
                                                         for s in starters["items"])))

    return {"seeds": seeds_out, "starters": starters, "judge_cost_usd": round(judge.cost, 3)}


def _rate(k: int, n: int) -> dict:
    lo, hi = wilson(k, n)
    return {"k": k, "n": n, "rate": round(k / n, 4) if n else None, "ci95": [round(lo, 4), round(hi, 4)]}


def summarize(res: dict) -> dict:
    asked = [a for s in res["seeds"] for a in s["asked"]] + res["starters"]["asked"]
    follow = [a for s in res["seeds"] for a in s["asked"]]
    judged = [a for a in asked if a.get("judge") and "judge_error" not in a["judge"]]
    vi = re.compile(r"[ăâđêôơưạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ]", re.I)
    times = [s["suggest_s"] for s in res["seeds"] if "suggest_s" in s]
    counts = [len(s["suggestions"]) for s in res["seeds"] if "suggest_s" in s]
    nat = [a for a in follow if a.get("natural") and "natural" in a["natural"]]

    def by(pred):
        sub = [a for a in judged if pred(a)]
        return _rate(sum(a["judge"].get("answerable") == "yes" and a["judge"].get("premise_ok") is True
                         for a in sub), len(sub))

    return {
        "seeds": len(res["seeds"]),
        "seeds_with_suggestions": sum(1 for c in counts if c),
        "suggestions_per_answer": {"mean": round(statistics.mean(counts), 2) if counts else 0,
                                   "dist": {str(k): counts.count(k) for k in sorted(set(counts))}},
        "suggest_latency_s": {"p50": round(statistics.median(times), 2) if times else None,
                              "p90": round(sorted(times)[math.ceil(0.9 * len(times)) - 1], 2) if times else None,
                              "max": max(times) if times else None},
        "asked": len(asked),
        "answered": _rate(sum(a["answered"] for a in asked), len(asked)),
        "answerable_judged": by(lambda a: True),
        "answerable_partly_or_better": _rate(sum(a["judge"].get("answerable") in ("yes", "partly") for a in judged),
                                             len(judged)),
        "premise_ok": _rate(sum(a["judge"].get("premise_ok") is True for a in judged), len(judged)),
        "answer_supported": _rate(sum(a["judge"].get("answer_supported") is True for a in judged), len(judged)),
        "followups_answerable": by(lambda a: a["kind"] == "followup"),
        "starters_answerable": by(lambda a: a["kind"] == "starter"),
        "vietnamese_answerable": by(lambda a: bool(vi.search(a["question"]))),
        "english_answerable": by(lambda a: not vi.search(a["question"])),
        "followups_natural": _rate(sum(a["natural"]["natural"] is True for a in nat), len(nat)),
        "starters_cached_read_s": res["starters"]["cached_s"],
        "judge_cost_usd": res["judge_cost_usd"],
        "failures": [{"question": a["question"], "kind": a["kind"], "answered": a["answered"],
                      "judge": a.get("judge")} for a in asked
                     if not (a["answered"] and a.get("judge", {}).get("answerable") == "yes"
                             and a.get("judge", {}).get("premise_ok") is True)],
    }


def markdown(s: dict, meta: dict) -> str:
    def f(r):
        return f"{r['k']}/{r['n']} = {r['rate']:.0%} (95% CI {r['ci95'][0]:.0%}–{r['ci95'][1]:.0%})" if r["n"] else "n/a"

    lines = [
        f"# Suggested questions: live evaluation (workspace {meta['workspace']}, {meta['date']})", "",
        f"Seed questions: {s['seeds']} answerable items of the quality golden set (EN + VI), asked in Quick mode. "
        f"Every suggestion was asked in a new chat and graded. Judge: {meta['judge']}.", "",
        f"- Answers with at least one suggestion: {s['seeds_with_suggestions']}/{s['seeds']}; "
        f"suggestions per answer: mean {s['suggestions_per_answer']['mean']}, "
        f"distribution {s['suggestions_per_answer']['dist']}",
        f"- Time to suggestions after the answer: p50 {s['suggest_latency_s']['p50']} s, "
        f"p90 {s['suggest_latency_s']['p90']} s, max {s['suggest_latency_s']['max']} s",
        f"- Starters, cached read: {s['starters_cached_read_s']} s", "",
        "| Measure | Result |", "|---|---|",
        f"| Answered (no not-found, cites a source) | {f(s['answered'])} |",
        f"| **Answerable and premise holds (judge)** | **{f(s['answerable_judged'])}** |",
        f"| Answerable at least partly | {f(s['answerable_partly_or_better'])} |",
        f"| Premise holds | {f(s['premise_ok'])} |",
        f"| Answer backed by its citations | {f(s['answer_supported'])} |",
        f"| Follow-ups answerable | {f(s['followups_answerable'])} |",
        f"| Starters answerable | {f(s['starters_answerable'])} |",
        f"| English answerable | {f(s['english_answerable'])} |",
        f"| Vietnamese answerable | {f(s['vietnamese_answerable'])} |",
        f"| Follow-up a natural next question (judge) | {f(s['followups_natural'])} |",
        "", f"Judge cost: ${s['judge_cost_usd']}", "", "## Not fully answerable", "",
    ]
    for x in s["failures"]:
        j = x.get("judge") or {}
        lines.append(f"- ({x['kind']}) {x['question']} → answered={x['answered']}, "
                     f"judge={j.get('answerable')}, premise_ok={j.get('premise_ok')}: {j.get('note', '')}")
    if not s["failures"]:
        lines.append("None.")
    return "\n".join(lines) + "\n"
