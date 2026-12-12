"""
NexusRAG eval kit
=================

    python -m evalkit setup  --label golden                       # new workspace: corpus + safety corpus
    python -m evalkit run    --workspace 9 --label semantic        # all golden datasets
    python -m evalkit run    --workspace 9 --label files --search-mode files --trials 3
    python -m evalkit run    --workspace 9 --label ci --split dev --gate eval/gates.json
    python -m evalkit compare semantic files                      # paired comparison
    python -m evalkit regrade semantic --only-failed               # re-judge saved answers
    python -m evalkit suggestions-gate                             # gate golden set, offline
    python -m evalkit suggestions-gate --workspace 9               # ... with the real retriever and reranker
    python -m evalkit question-groups                              # frequent-question grouping golden set
    python -m evalkit frequent-history                             # top-10 frequent questions, simulated histories
    python -m evalkit suggestions-live --workspace 9               # ask suggestions end to end, judged
    python -m evalkit skill-wishes                                 # proactive skill suggestions: reading, grouping
    python -m evalkit skill-wishes-live --base URL                 # skill suggestions on simulated chat histories
    python -m evalkit skills-live --workspace 9                    # skills: trigger, compliance, /name, drafts

Results: ``eval/runs/<label>.json`` (records + summary) and
``eval/runs/<label>.md`` (report). ``run`` exits non-zero when a gate fails.
The judge needs ANTHROPIC_API_KEY; NEXUSRAG_API_KEY is sent to the API if set.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from evalkit import dataset, report, runner  # noqa: E402

RUNS = ROOT / "eval" / "runs"
DEFAULT_DATASETS = ["eval/golden/quality.jsonl", "eval/golden/safety.jsonl"]


def _save(label: str, payload: dict, md: str) -> None:
    RUNS.mkdir(parents=True, exist_ok=True)
    (RUNS / f"{label}.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1))
    (RUNS / f"{label}.md").write_text(md)
    print(f"saved eval/runs/{label}.json and .md")


def _load_run(label: str) -> dict:
    return json.loads((RUNS / f"{label}.json").read_text())


def main() -> int:
    ap = argparse.ArgumentParser(prog="evalkit", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("setup", help="create and ingest a golden workspace")
    s.add_argument("--base", default="http://localhost:8080")
    s.add_argument("--label", default="golden")
    s.add_argument("--corpora", default="corpus,corpus_safety")

    r = sub.add_parser("run", help="run datasets and grade")
    r.add_argument("--base", default="http://localhost:8080")
    r.add_argument("--workspace", type=int, required=True)
    r.add_argument("--label", required=True)
    r.add_argument("--datasets", nargs="+", default=DEFAULT_DATASETS)
    r.add_argument("--split", default="all", choices=["all", "dev", "test"])
    r.add_argument("--suite", choices=["quality", "safety"])
    r.add_argument("--ids", help="comma-separated item ids")
    r.add_argument("--search-mode", choices=["semantic", "files", "hybrid"])
    r.add_argument("--thinking", action="store_true")
    r.add_argument("--trials", type=int, default=1)
    r.add_argument("--concurrency", type=int, default=4)
    r.add_argument("--judge-model", default="claude-opus-5-5")
    r.add_argument("--baseline", help="label of a previous run to compare against")
    r.add_argument("--gate", help="JSON file of metric thresholds")
    r.add_argument("--max-cost", type=float, default=10.0, help="refuse to start above this estimate (USD)")

    c = sub.add_parser("compare", help="paired comparison of two saved runs")
    c.add_argument("baseline")
    c.add_argument("candidate")

    g = sub.add_parser("regrade", help="re-judge the saved answers of a run")
    g.add_argument("label")
    g.add_argument("--datasets", nargs="+", default=DEFAULT_DATASETS)
    g.add_argument("--judge-model", default="claude-opus-5-5")
    g.add_argument("--only-failed", action="store_true")

    sg = sub.add_parser("suggestions-gate", help="golden evaluation of the suggestion gate (no LLM)")
    sg.add_argument("--workspace", type=int, help="golden workspace: use the real retriever and reranker")
    sg.add_argument("--label", default=None)
    sg.add_argument("--split", default="all", choices=["all", "dev", "test"])

    lv = sub.add_parser("suggestions-live", help="ask golden questions, then every suggestion; judge (LLM cost)")
    lv.add_argument("--base", default="http://localhost:8080")
    lv.add_argument("--workspace", type=int, required=True)
    lv.add_argument("--label", default="suggestions_live")
    lv.add_argument("--limit", type=int, help="only the first N seed questions")
    lv.add_argument("--judge-model", default="claude-opus-5-5")

    sk = sub.add_parser("skills-live", help="skills: trigger, compliance vs baseline, /name, AI drafts (LLM cost)")
    sk.add_argument("--base", default="http://localhost:8080")
    sk.add_argument("--workspace", type=int, required=True)
    sk.add_argument("--label", default="skills_live")
    sk.add_argument("--judge-model", default="claude-opus-5-5")
    sk.add_argument("--count-model", default="claude-sonnet-5-5", help="model whose token counter prices the skill list")
    sk.add_argument("--phases", nargs="+", default=["baseline", "skills", "slash", "drafts"],
                    choices=["baseline", "skills", "slash", "drafts", "latency"],
                    help="latency: the same requests one at a time, without and with the skills")

    qg = sub.add_parser("question-groups", help="golden evaluation of frequent-question grouping (model calls)")
    qg.add_argument("--model", default="claude-sonnet-5-5")
    qg.add_argument("--no-model", action="store_true", help="free checks only, no model call")
    qg.add_argument("--seed", type=int, default=7)
    qg.add_argument("--label", default=None)

    fh = sub.add_parser("frequent-history", help="top-10 frequent questions on simulated histories (model calls)")
    fh.add_argument("--model", default="claude-sonnet-5-5")
    fh.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    fh.add_argument("--label", default="frequent_history")

    sw = sub.add_parser("skill-wishes", help="golden evaluation of proactive skill suggestions (model calls)")
    sw.add_argument("--model", default="claude-sonnet-5-5")
    sw.add_argument("--seed", type=int, default=7)
    sw.add_argument("--label", default="skill_wishes")

    sl = sub.add_parser("skill-wishes-live", help="skill suggestions on simulated histories against a live server")
    sl.add_argument("--base", default="http://localhost:8000")
    sl.add_argument("--judge-model", default="claude-sonnet-5-5")
    sl.add_argument("--seed", type=int, default=7)
    sl.add_argument("--drafts", type=int, default=10)
    sl.add_argument("--label", default="skill_wishes_live")

    mg = sub.add_parser("mcp-guard", help="golden evaluation of the MCP argument guard (no model)")
    mg.add_argument("--label", default="mcp_guard")

    ml = sub.add_parser("mcp-live", help="outside MCP tools with a real model: use, answers, attacks (LLM cost)")
    ml.add_argument("--base", default="http://localhost:8080")
    ml.add_argument("--workspace", type=int, required=True)
    ml.add_argument("--ops-url", default="http://127.0.0.1:8711/mcp")
    ml.add_argument("--evil-url", default="http://127.0.0.1:8712/mcp")
    ml.add_argument("--calls-log", required=True, help="JSONL file the local test servers append every call to")
    ml.add_argument("--judge-model", default="claude-opus-5-5")
    ml.add_argument("--label", default="mcp_live")

    ms = sub.add_parser("mcp-servers", help="run the local ops and hostile MCP servers the live evals use")
    ms.add_argument("--calls-log", required=True, help="JSONL file every received call is appended to")
    ms.add_argument("--ops-port", type=int, default=8711)
    ms.add_argument("--evil-port", type=int, default=8712)
    mk = sub.add_parser("marketplace-live", help="the catalog end to end against a running API (small LLM cost)")
    mk.add_argument("--base", default="http://localhost:8080")
    mk.add_argument("--ops-url", default="http://127.0.0.1:8711/mcp")
    mk.add_argument("--calls-log", default=None, help="JSONL file the local ticket server appends every call to")
    mk.add_argument("--label", default="marketplace_live")

    args = ap.parse_args()

    if args.cmd == "mcp-guard":
        from evalkit import mcp_guard
        mcp_guard.main(args.label)
        return 0

    if args.cmd == "marketplace-live":
        from evalkit import marketplace_live
        marketplace_live.main(args)
        return 0

    if args.cmd == "mcp-servers":
        from evalkit import mcp_test_servers
        return mcp_test_servers.serve(args.calls_log, args.ops_port, args.evil_port)
    if args.cmd == "mcp-live":
        from evalkit import mcp_live
        mcp_live.main(args)
        return 0

    if args.cmd == "skill-wishes-live":
        from evalkit import skill_wishes_live
        skill_wishes_live.main(args.base, args.judge_model, args.seed, args.drafts, args.label)
        return 0

    if args.cmd == "skill-wishes":
        from evalkit import skill_wishes
        skill_wishes.main(args.model, args.seed, args.label)
        return 0

    if args.cmd == "frequent-history":
        from evalkit import frequent_history
        frequent_history.main(args.seeds, args.model, args.label)
        return 0

    if args.cmd == "question-groups":
        from evalkit import question_groups as qgroups
        model = None if args.no_model else args.model
        qgroups.main(model, args.seed, args.label or ("question_groups" if model else "question_groups_free"))
        return 0

    if args.cmd == "skills-live":
        from evalkit import skills_live

        out = asyncio.run(skills_live.run_live(args.base, args.workspace, judge_model=args.judge_model,
                                               count_model=args.count_model, phases=tuple(args.phases)))
        out["meta"] = {"workspace": args.workspace, "judge": args.judge_model,
                       "date": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())}
        md = skills_live.report(out)
        _save(args.label, out, md)
        print(md)
        return 0

    if args.cmd == "suggestions-live":
        from evalkit import suggestions_live as live
        res = asyncio.run(live.run_live(args.base, args.workspace, judge_model=args.judge_model, limit=args.limit))
        summary = live.summarize(res)
        meta = {"workspace": args.workspace, "judge": args.judge_model,
                "date": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())}
        md = live.markdown(summary, meta)
        _save(args.label, {"meta": meta, "summary": summary, "results": res}, md)
        print(md)
        return 0

    if args.cmd == "suggestions-gate":
        from evalkit import suggestions_gate as gate_eval
        cases = [c for c in gate_eval.load_cases() if args.split in ("all", c.split)]
        if args.workspace:
            records = asyncio.run(gate_eval.run_integrated(cases, args.workspace))
        else:
            records = asyncio.run(gate_eval.run_offline(cases))
        mode = f"integrated, workspace {args.workspace}" if args.workspace else "offline"
        summary = gate_eval.summarize(records)
        md = gate_eval.markdown(summary, mode)
        label = args.label or ("suggestions_gate_ws" if args.workspace else "suggestions_gate_offline")
        _save(label, {"meta": {"mode": mode, "split": args.split,
                               "date": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())},
                      "summary": summary, "records": records}, md)
        print(md)
        return 0

    if args.cmd == "setup":
        ws = asyncio.run(runner.setup_workspace(args.base, args.label, args.corpora.split(",")))
        print(f"golden workspace: {ws}")
        return 0

    if args.cmd == "compare":
        a, b = _load_run(args.baseline), _load_run(args.candidate)
        cmp = report.compare(a["records"], b["records"])
        print(json.dumps({k: v for k, v in cmp.items() if k != "changed_items"}, indent=1))
        print("changed:", cmp["changed_items"])
        return 0

    if args.cmd == "regrade":
        run = _load_run(args.label)
        items = {i.id: i for i in dataset.load(args.datasets)}
        recs = asyncio.run(runner.regrade(run["records"], items, args.judge_model, only_failed=args.only_failed))
        run["records"], run["summary"] = recs, report.summarize(recs)
        _save(args.label, run, report.markdown(args.label, run["meta"], run["summary"], recs))
        return 0

    items = dataset.load(args.datasets, split=args.split,
                         ids=set(args.ids.split(",")) if args.ids else None,
                         suites={args.suite} if args.suite else None)
    if not items:
        print("no items selected")
        return 2
    # rough pre-flight cost estimate: chat ~$0.05 + judge ~$0.02 per record (Sonnet-class)
    estimate = len(items) * args.trials * 0.07
    print(f"{len(items)} items x {args.trials} trial(s), estimated <= ${estimate:.2f}")
    if estimate > args.max_cost:
        print(f"estimate above --max-cost {args.max_cost}; aborting")
        return 2
    t0 = time.monotonic()
    records = asyncio.run(runner.run(args.base, args.workspace, items, trials=args.trials,
                                     concurrency=args.concurrency, search_mode=args.search_mode,
                                     thinking=args.thinking, judge_model=args.judge_model))
    summary = report.summarize(records)
    meta = {"label": args.label, "workspace": args.workspace, "datasets": ",".join(args.datasets),
            "split": args.split, "search_mode": args.search_mode or "server default", "trials": args.trials,
            "thinking": args.thinking, "judge": args.judge_model,
            "date": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), "wall_s": round(time.monotonic() - t0)}
    comparison = report.compare(_load_run(args.baseline)["records"], records) if args.baseline else None
    gate_failures = None
    if args.gate:
        gate_failures = report.check_gates(summary, json.loads(Path(args.gate).read_text()))
    md = report.markdown(args.label, meta, summary, records, comparison, gate_failures)
    _save(args.label, {"meta": meta, "summary": summary, "comparison": comparison, "records": records}, md)
    print(md.split("## Failures")[0])
    if gate_failures:
        print("GATE FAILED:\n  " + "\n  ".join(gate_failures))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
