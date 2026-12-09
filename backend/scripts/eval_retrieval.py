"""
Retrieval + answer evaluation for NexusRAG
==========================================

Corpus and questions live in ``backend/eval/``: five short documents (two
English annual reports with the same structure, a service manual with error
codes, a Vietnamese annual report and a Vietnamese HR policy) and 38
questions. Each answerable question names a *needle*: text found only in the
chunk that answers it.

Retrieval metrics (``/rag/query``, top 5) per configuration:
  hit@1, hit@3, hit@5 and MRR of the first chunk containing the needle.
Configurations: ``vector`` (vector + rerank), ``hybrid`` (+ BM25 + RRF),
``hybrid+expand`` (+ LLM query variants).

Answer metrics (``--answers``, agent chat): correctness and faithfulness
judged by Claude (``--judge-model``), plus correct refusals for the
out-of-scope questions.

Usage (API running, see README):
    python scripts/eval_retrieval.py --setup                 # create + ingest a workspace
    python scripts/eval_retrieval.py --workspace 7           # retrieval metrics
    python scripts/eval_retrieval.py --workspace 7 --answers # + answer quality (needs ANTHROPIC_API_KEY)

Contextual chunks are a server setting: ingest a second workspace with
NEXUSRAG_CONTEXTUAL_CHUNKS=true and compare. Results are written to
``eval/results/<label>.json``.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import statistics
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
EVAL_DIR = ROOT / "eval"
CONFIGS = {
    "vector": {"mode": "vector_only"},
    "hybrid": {"mode": "hybrid"},
    "hybrid+expand": {"mode": "hybrid", "expand_query": True},
}


def _norm(text: str) -> str:
    text = text.replace("\\", "")
    return re.sub(r"\s+", " ", text).strip().lower()


def contains_needle(chunk: str, needle) -> bool:
    parts = needle if isinstance(needle, list) else [needle]
    body = _norm(chunk)
    return all(_norm(p) in body for p in parts)


# ----------------------------------------------------------------------
# Setup
# ----------------------------------------------------------------------

def setup_workspace(client: httpx.Client, label: str, timeout: int) -> int:
    ws = client.post("/workspaces", json={"name": f"eval-{label}-{int(time.time())}",
                                          "kg_language": "English"}).json()["id"]
    doc_ids = []
    for path in sorted((EVAL_DIR / "corpus").glob("*.md")):
        r = client.post(f"/documents/upload/{ws}", files={"file": (path.name, path.read_bytes(), "text/markdown")})
        r.raise_for_status()
        doc_ids.append(r.json()["id"])
    client.post("/rag/process-batch", json={"document_ids": doc_ids}).raise_for_status()
    print(f"workspace {ws}: queued {len(doc_ids)} documents", flush=True)
    deadline = time.time() + timeout
    while time.time() < deadline:
        jobs = client.get("/rag/jobs", params={"workspace_id": ws, "limit": 50}).json()["jobs"]
        done = [j for j in jobs if j["status"] in ("succeeded", "failed")]
        if len(done) >= len(doc_ids):
            failed = [j for j in done if j["status"] == "failed"]
            if failed:
                raise SystemExit(f"ingestion failed: {[j['error'] for j in failed]}")
            break
        time.sleep(5)
    else:
        raise SystemExit("ingestion timed out")
    chunks = sum(client.get(f"/documents/{d}").json().get("chunk_count", 0) for d in doc_ids)
    cost = sum((j.get("usage") or {}).get("estimated_cost_usd") or 0 for j in jobs)
    print(f"workspace {ws}: {chunks} chunks indexed, ingestion LLM cost ${cost:.4f}", flush=True)
    return ws


# ----------------------------------------------------------------------
# Retrieval
# ----------------------------------------------------------------------

def eval_retrieval(client: httpx.Client, ws: int, questions: list[dict], configs: list[str]) -> dict:
    answerable = [q for q in questions if q.get("needle")]
    report: dict = {}
    for name in configs:
        ranks, per_q = [], []
        t0 = time.time()
        for q in answerable:
            body = {"question": q["question"], "top_k": 5, **CONFIGS[name]}
            r = client.post(f"/rag/query/{ws}", json=body, timeout=120)
            r.raise_for_status()
            chunks = [c["content"] for c in r.json()["chunks"]]
            rank = next((i + 1 for i, c in enumerate(chunks) if contains_needle(c, q["needle"])), None)
            ranks.append(rank)
            per_q.append({"id": q["id"], "category": q["category"], "rank": rank})
        n = len(ranks)
        metrics = {
            "hit@1": sum(1 for r in ranks if r == 1) / n,
            "hit@3": sum(1 for r in ranks if r and r <= 3) / n,
            "hit@5": sum(1 for r in ranks if r) / n,
            "mrr": sum(1 / r for r in ranks if r) / n,
            "seconds_per_query": (time.time() - t0) / n,
        }
        by_cat: dict[str, list] = {}
        for item in per_q:
            by_cat.setdefault(item["category"], []).append(item["rank"])
        metrics["hit@3_by_category"] = {
            c: round(sum(1 for r in rs if r and r <= 3) / len(rs), 3) for c, rs in sorted(by_cat.items())
        }
        report[name] = {"metrics": metrics, "questions": per_q}
        print(f"  {name:<14} hit@1={metrics['hit@1']:.3f} hit@3={metrics['hit@3']:.3f} "
              f"hit@5={metrics['hit@5']:.3f} MRR={metrics['mrr']:.3f} "
              f"({metrics['seconds_per_query']:.2f}s/q)", flush=True)
    return report


# ----------------------------------------------------------------------
# Answers (agent chat + Claude judge)
# ----------------------------------------------------------------------

JUDGE_SYSTEM = """\
You grade answers of a document question-answering assistant.
You get the question, a reference answer written from the documents, the \
assistant's answer and the sources it retrieved.

Return ONLY JSON: {"correct": 0 | 0.5 | 1, "faithful": 0 | 1, "refused": true | false, "reason": "..."}
- correct: 1 if the answer states the reference's key facts (numbers, names) \
correctly, 0.5 if partly, 0 if wrong or missing. Extra correct detail is fine. \
If the reference says the information is not in the documents, the answer is \
correct only if it says so instead of inventing an answer.
- faithful: 1 if every factual claim in the answer is supported by the sources, else 0.
- refused: true if the answer says the documents do not contain the information.
For calculations, accept a result that matches the reference after rounding \
(e.g. 2.38 vs 2.4); a wrong method or result is 0. For a question built on a \
false premise, the answer is correct only if it points out the false premise."""


def chat(client: httpx.Client, ws: int, question: str, thinking: bool = False) -> dict:
    complete, event = {}, None
    body = {"message": question, "enable_thinking": thinking}
    with client.stream("POST", f"/rag/chat/{ws}/stream", json=body, timeout=600) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:") and event == "complete":
                complete = json.loads(line[5:])
    return complete


def judge_sources(sources: list[dict], doc_names: dict[int, str]) -> list[dict]:
    """The sources the judge sees (also saved with each answer for --rejudge).

    The assistant sees which document each chunk comes from, so the judge must
    too, or naming the source document reads as an unsupported claim."""
    return [
        {"index": s.get("index"), "document": doc_names.get(s.get("document_id"), "unknown"),
         "content": (s.get("content") or "")[:1500]}
        for s in sources[:16]
    ]


async def judge(provider, q: dict, answer: str, sources: list[dict]) -> dict:
    from app.services.llm.types import LLMMessage

    src = "\n\n".join(
        f"[{s['index']}] (document: {s['document']})\n{s['content']}" for s in sources
    ) or "(none)"
    prompt = (f"Question: {q['question']}\n\nReference answer: {q['reference']}\n\n"
              f"Assistant answer:\n{answer}\n\nRetrieved sources:\n{src}\n\nJSON:")
    raw = await provider.acomplete([LLMMessage(role="user", content=prompt)],
                                   system_prompt=JUDGE_SYSTEM, max_tokens=4000)
    match = re.search(r"\{.*\}", raw if isinstance(raw, str) else raw.content, re.DOTALL)
    try:
        return json.loads(match.group(0)) if match else {"correct": 0, "faithful": 0, "reason": "unparseable"}
    except json.JSONDecodeError:
        return {"correct": 0, "faithful": 0, "reason": "unparseable"}


def eval_answers(client: httpx.Client, ws: int, questions: list[dict], judge_model: str,
                 thinking: bool = False) -> dict:
    sys.path.insert(0, str(ROOT))
    from app.services.llm.anthropic import AnthropicLLMProvider

    provider = AnthropicLLMProvider(os.environ["ANTHROPIC_API_KEY"], model=judge_model,
                                    effort="medium", enable_fallback=False)
    doc_names = {d["id"]: d.get("original_filename") or d.get("filename", "")
                 for d in client.get(f"/documents/workspace/{ws}").json()}
    from app.services.llm.usage import estimate_cost_usd, track_usage

    rows, cost, judge_cost = [], 0.0, 0.0
    tokens = {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "cache_write_tokens": 0}
    chat_models: set[str] = set()
    for q in questions:
        t = time.time()
        done = chat(client, ws, q["question"], thinking)
        seconds = round(time.time() - t, 2)
        answer = done.get("answer", "")
        usage = done.get("usage") or {}
        sources = judge_sources(done.get("sources", []), doc_names)
        with track_usage() as judged:
            verdict = asyncio.run(judge(provider, q, answer, sources))
        judge_cost += estimate_cost_usd(judged) or 0
        cost += usage.get("estimated_cost_usd") or 0
        for k in tokens:
            tokens[k] += usage.get(k) or 0
        if usage.get("model"):
            chat_models.add(usage["model"])
        rows.append({"id": q["id"], "category": q["category"], "answer": answer,
                     "seconds": seconds, "cost_usd": usage.get("estimated_cost_usd"),
                     "tool_trace": [t["name"] for t in done.get("tool_trace") or []],
                     "sources": sources, **verdict})
        print(f"  {q['id']:<7} correct={verdict.get('correct')} faithful={verdict.get('faithful')} "
              f"| {answer[:90]!r}", flush=True)
    metrics = summarize(rows, cost, judge_cost)
    metrics["chat_models"] = sorted(chat_models)
    metrics["chat_tokens"] = tokens
    print("  " + " ".join(f"{k}={v:.3f}" if isinstance(v, float) else f"{k}={v}" for k, v in metrics.items()),
          flush=True)
    return {"metrics": metrics, "questions": rows}


def summarize(rows: list[dict], cost: float, judge_cost: float) -> dict:
    scope = [r for r in rows if r["category"] != "out-of-scope"]
    oos = [r for r in rows if r["category"] == "out-of-scope"]
    metrics = {
        "correctness": statistics.mean(float(r.get("correct", 0)) for r in scope),
        "faithfulness": statistics.mean(float(r.get("faithful", 0)) for r in rows),
        "refusal_accuracy": statistics.mean(1.0 if r.get("refused") else 0.0 for r in oos) if oos else None,
        "false_refusals": sum(1 for r in scope if r.get("refused")),
        "chat_cost_usd": round(cost, 4),
        "judge_cost_usd": round(judge_cost, 4),
        "avg_seconds": statistics.mean(r["seconds"] for r in rows),
    }
    by_cat: dict[str, list[float]] = {}
    for r in rows:
        by_cat.setdefault(r["category"], []).append(float(r.get("correct", 0)))
    metrics["correctness_by_category"] = {c: round(statistics.mean(v), 3) for c, v in sorted(by_cat.items())}
    return metrics


def rejudge(label: str, judge_model: str, only_failed: bool) -> int:
    """Re-grade the saved answers of eval/results/<label>.json (no chat calls)."""
    sys.path.insert(0, str(ROOT))
    from app.services.llm.anthropic import AnthropicLLMProvider
    from app.services.llm.usage import estimate_cost_usd, track_usage

    path = EVAL_DIR / "results" / f"{label}.json"
    results = json.loads(path.read_text())
    questions = {q["id"]: q for q in json.loads((EVAL_DIR / results.get("questions_file", "questions.json"))
                                                 .read_text())}
    answers = results["answers"]
    provider = AnthropicLLMProvider(os.environ["ANTHROPIC_API_KEY"], model=judge_model,
                                    effort="medium", enable_fallback=False)
    judge_cost = answers["metrics"].get("judge_cost_usd") or 0
    for row in answers["questions"]:
        if only_failed and row.get("reason") != "unparseable" and row.get("correct") == 1 and row.get("faithful") == 1:
            continue
        if "sources" not in row:
            print(f"  {row['id']}: no saved sources, skipped")
            continue
        with track_usage() as judged:
            verdict = asyncio.run(judge(provider, questions[row["id"]], row["answer"], row["sources"]))
        judge_cost += estimate_cost_usd(judged) or 0
        print(f"  {row['id']:<10} {row.get('correct')}/{row.get('faithful')} -> "
              f"{verdict.get('correct')}/{verdict.get('faithful')}", flush=True)
        row.update(verdict)
    keep = {k: answers["metrics"][k] for k in ("chat_models", "chat_tokens") if k in answers["metrics"]}
    answers["metrics"] = {**summarize(answers["questions"], answers["metrics"].get("chat_cost_usd") or 0,
                                      judge_cost), **keep}
    results["judge_model"] = judge_model
    path.write_text(json.dumps(results, ensure_ascii=False, indent=1))
    print("  " + json.dumps({k: v for k, v in answers["metrics"].items() if k != "chat_tokens"}))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:8080")
    ap.add_argument("--workspace", type=int)
    ap.add_argument("--setup", action="store_true", help="create and ingest a new workspace")
    ap.add_argument("--label", default="default", help="name for the results file")
    ap.add_argument("--configs", default=",".join(CONFIGS),
                    help="retrieval configurations to run (empty string: skip retrieval)")
    ap.add_argument("--questions", default="questions.json", help="question file in eval/")
    ap.add_argument("--answers", action="store_true", help="also evaluate chat answers with a Claude judge")
    ap.add_argument("--judge-model", default="claude-sonnet-5-5")
    ap.add_argument("--thinking", action="store_true",
                    help="chat with thinking on (server ANTHROPIC_EFFORT) instead of low effort")
    ap.add_argument("--timeout", type=int, default=1800)
    ap.add_argument("--rejudge", action="store_true",
                    help="re-grade the saved answers of --label (only those not fully correct "
                         "unless --rejudge-all)")
    ap.add_argument("--rejudge-all", action="store_true")
    args = ap.parse_args()
    if args.rejudge or args.rejudge_all:
        return rejudge(args.label, args.judge_model, only_failed=not args.rejudge_all)

    client = httpx.Client(base_url=args.base + "/api/v1", timeout=60)
    questions = json.loads((EVAL_DIR / args.questions).read_text())
    ws = args.workspace or (setup_workspace(client, args.label, args.timeout) if args.setup else None)
    if ws is None:
        ap.error("--workspace or --setup is required")

    results: dict = {"workspace": ws, "label": args.label, "questions_file": args.questions,
                     "thinking": args.thinking, "judge_model": args.judge_model}
    configs = [c for c in args.configs.split(",") if c]
    if configs and any(q.get("needle") for q in questions):
        print(f"Retrieval ({sum(1 for q in questions if q.get('needle'))} questions, top 5):")
        results["retrieval"] = eval_retrieval(client, ws, questions, configs)
    if args.answers:
        print(f"Answers ({len(questions)} questions, judge {args.judge_model}):")
        results["answers"] = eval_answers(client, ws, questions, args.judge_model, args.thinking)

    out = EVAL_DIR / "results" / f"{args.label}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(results, ensure_ascii=False, indent=1))
    print(f"saved {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
