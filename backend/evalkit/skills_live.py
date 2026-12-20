"""
Live evaluation of skills (08 §F3), end to end against a running API.

Golden set: ``eval/golden/skills_live.json``, six skills whose instructions
can be checked by code (first line, a table header, the last line...), with

* ``trigger``: four requests per skill that its description covers,
* ``no_trigger``: requests no skill covers, many of them near misses (the
  Atlas-7 warranty is not an error code; Sao Mai revenue is not HR),
* ``slash``: two requests per skill sent as ``/name request``,
* ``briefs``: short briefs for AI drafts (the last one is too vague).

Phases, in a fresh chat each time (Quick mode, the default search mode):

1. baseline: the ``trigger`` requests with no skill in the workspace;
2. the six skills are added as workspace skills; ``trigger`` and
   ``no_trigger`` again: which skill the agent loaded (``skills_used``),
   whether the answer follows it, whether it still cites its sources;
3. ``slash`` requests;
4. AI drafts from each brief and from two chats in which the user asked for a
   format; checked by the server's lint and by a judge model;
5. the skills are removed again.

Metrics (Wilson 95% intervals): trigger recall, wrong-skill rate, false
triggers, compliance with and without the skill, /name compliance, citation
rate with and without skills, the prompt cost of the skill list (counted
by the API's token counter), latency, cost.

    python -m evalkit skills-live --workspace 8 --base http://localhost:8091
    python -m evalkit skills-live --workspace 8 --phases latency slash drafts --label skills_live_2
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import statistics
import time

import httpx

from evalkit.runner import EVAL_DIR, chat_once, client_headers
from evalkit.suggestions_gate import wilson
from evalkit.suggestions_live import LiveJudge, _cited

GOLDEN = EVAL_DIR / "golden" / "skills_live.json"

DRAFT_JUDGE = """You review a skill that an assistant drafted for a document question-answering tool.
A skill is a name, a description saying when to use it, and instructions the assistant follows.
You see what the user asked for (a brief, or a chat in which they asked for a way of answering) and the draft.

Return JSON:
{"faithful": true | false,   // the instructions do what the user asked, and nothing they did not ask
 "triggerable": true | false, // the description says clearly what kind of request it is for
 "usable": true | false,      // an assistant could follow the instructions as written, without guessing
 "note": "one short sentence"}"""


def load() -> dict:
    return json.loads(GOLDEN.read_text())


def _lines(text: str) -> list[str]:
    return [ln.strip() for ln in (text or "").splitlines() if ln.strip()]


def complies(answer: str, checks: list[list[str]]) -> tuple[bool, list[str]]:
    """Whether the answer passes every check of a skill; the failed checks."""
    lines = _lines(answer)
    failed = []
    for where, pattern in checks:
        rx = re.compile(pattern, re.I)
        if where == "first":
            ok = bool(lines) and bool(rx.search(lines[0]))
        elif where == "last":
            ok = bool(lines) and bool(rx.search(lines[-1]))
        else:
            ok = any(rx.search(ln) for ln in lines)
        if not ok:
            failed.append(f"{where}:{pattern}")
    return not failed, failed


def rate(k: int, n: int) -> dict:
    lo, hi = wilson(k, n) if n else (0.0, 0.0)
    return {"k": k, "n": n, "rate": round(k / n, 3) if n else None, "ci95": [round(lo, 3), round(hi, 3)]}


async def count_prompt_tokens(skills: list[dict], model: str) -> dict:
    """Tokens the skill list adds to the system prompt, by the API's counter."""
    import anthropic

    from app.services import skills as sk

    client = anthropic.AsyncAnthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    refs = [sk.SkillRef(i, s["name"], s["description"], s["body"]) for i, s in enumerate(skills)]

    async def count(system: str) -> int:
        r = await client.messages.count_tokens(model=model, system=system or "x",
                                               messages=[{"role": "user", "content": "hi"}])
        return r.input_tokens

    base = await count("You answer questions.")
    one = await count("You answer questions." + sk.prompt_section(refs[:1]))
    all_ = await count("You answer questions." + sk.prompt_section(refs))
    tool = await client.messages.count_tokens(
        model=model, messages=[{"role": "user", "content": "hi"}],
        tools=[{"name": sk.USE_SKILL_TOOL.name, "description": sk.USE_SKILL_TOOL.description,
                "input_schema": sk.USE_SKILL_TOOL.parameters}])
    no_tool = await client.messages.count_tokens(model=model, messages=[{"role": "user", "content": "hi"}])
    per_skill = (all_ - one) / max(1, len(refs) - 1)
    return {"section_first_skill": one - base, "section_all": all_ - base, "per_extra_skill": round(per_skill, 1),
            "use_skill_tool": tool.input_tokens - no_tool.input_tokens, "skills": len(refs)}


PHASES = ("baseline", "skills", "slash", "drafts", "latency")


async def run_live(base: str, ws: int, *, judge_model: str, count_model: str, concurrency: int = 4,
                   phases: tuple[str, ...] = ("baseline", "skills", "slash", "drafts")) -> dict:
    """``latency``: one request per skill at a time, without and then with the
    skills (the concurrent phases are no basis for latency)."""
    g = load()
    by_name = {s["name"]: s for s in g["skills"]}
    judge = LiveJudge(judge_model)
    sem = asyncio.Semaphore(concurrency)
    body = {"enable_thinking": False, "force_search": False, "new_chat": True}
    started = time.time()

    async with httpx.AsyncClient(base_url=base.rstrip("/") + "/api/v1", timeout=600,
                                 headers=client_headers()) as c:

        async def clear() -> None:
            r = await c.get(f"/workspaces/{ws}/skills")
            r.raise_for_status()
            for s in r.json()["skills"]:
                if s["name"] in by_name:
                    (await c.delete(f"/workspaces/{ws}/skills/{s['id']}")).raise_for_status()

        async def ask(q: str) -> dict:
            async with sem:
                for attempt in range(3):
                    try:
                        return await chat_once(c, ws, {**body, "message": q})
                    except Exception as e:  # transient trouble: retry, then record
                        err = str(e)[:200]
                        await asyncio.sleep(3 * (attempt + 1))
                return {"error": err}

        def record(phase: str, q: str, expected: str | None, done: dict) -> dict:
            used = [u["name"] for u in done.get("skills_used") or []]
            trace = [t.get("name") for t in done.get("tool_trace") or []]
            rec = {"phase": phase, "question": q, "expected": expected, "error": done.get("error"),
                   "used": used, "tools": trace, "cited": len(_cited(done)),
                   "not_found": bool((done.get("provenance") or {}).get("not_found")),
                   "latency_s": round(done.get("_latency") or 0, 1),
                   "cost_usd": (done.get("usage") or {}).get("estimated_cost_usd") or 0.0,
                   "answer": (done.get("answer") or "")[:3000], "chat_id": done.get("chat_id")}
            if expected:
                rec["complies"], rec["failed_checks"] = complies(rec["answer"], by_name[expected]["checks"])
            # the format asks to load a skill before searching
            if "use_skill" in trace:
                first_search = next((i for i, t in enumerate(trace) if t != "use_skill"), len(trace))
                rec["skill_first"] = trace.index("use_skill") < first_search
            return rec

        trigger = [(q, name) for name, qs in g["trigger"].items() for q in qs]
        none = [(q, None) for q in g["no_trigger"]]
        slash = [(f"/{name} {q}", name) for name, qs in g["slash"].items() for q in qs]

        await clear()
        baseline, with_skills, slashed, drafts, paired = [], [], [], [], []
        if "baseline" in phases:
            print(f"baseline: {len(trigger)} requests, no skills", flush=True)
            base_done = await asyncio.gather(*(ask(q) for q, _ in trigger))
            baseline = [record("baseline", q, e, d) for (q, e), d in zip(trigger, base_done)]
        timed = [(qs[i], name) for name, qs in g["trigger"].items() for i in (0, 1)]
        if "latency" in phases:
            print(f"latency: {len(timed)} requests one at a time, no skills", flush=True)
            for q, e in timed:
                paired.append(record("latency-without", q, e, await ask(q)))

        created = []
        for s in g["skills"]:
            r = await c.post(f"/workspaces/{ws}/skills", json={
                "scope": "workspace", "name": s["name"], "description": s["description"], "body": s["body"]})
            r.raise_for_status()
            created.append(r.json()["id"])
        try:
            if "latency" in phases:
                print(f"latency: {len(timed)} requests one at a time, with skills", flush=True)
                for q, e in timed:
                    paired.append(record("latency-with", q, e, await ask(q)))
            asked = (trigger + none if "skills" in phases else []) + (slash if "slash" in phases else [])
            if asked:
                print(f"with skills: {len(asked)} requests", flush=True)
                done = await asyncio.gather(*(ask(q) for q, _ in asked))
                n = len(trigger) + len(none) if "skills" in phases else 0
                with_skills = [record("skills", q, e, d) for (q, e), d in zip(asked[:n], done[:n])]
                slashed = [record("slash", q, e, d) for (q, e), d in zip(asked[n:], done[n:])]

            # drafts: from briefs, and from chats where the user asked for a format
            if "drafts" in phases:
                print(f"drafts: {len(g['briefs'])} briefs, 2 chats", flush=True)
                drafts = await make_drafts(c, ws, g["briefs"], judge, body, heldout=g.get("briefs_heldout", []))
        finally:
            for sid in created:
                await c.delete(f"/workspaces/{ws}/skills/{sid}")

    tokens = await count_prompt_tokens(g["skills"], count_model)
    recs = baseline + with_skills + slashed + paired
    summary = summarize(baseline, with_skills, slashed, drafts, tokens, paired)
    summary["phases"] = list(phases)
    summary["judge_cost_usd"] = round(judge.cost, 4)
    summary["answer_cost_usd"] = round(sum(r["cost_usd"] for r in recs), 4)
    summary["wall_s"] = round(time.time() - started)
    return {"summary": summary, "records": recs, "drafts": drafts, "skills": g["skills"]}


async def make_drafts(c: httpx.AsyncClient, ws: int, briefs: list[str], judge: LiveJudge, body: dict, *,
                      heldout: list[str] = ()) -> list[dict]:
    """Drafts from each brief and from two chats in which the user asked for a format; judged.
    ``heldout`` briefs were never used to tune the drafting prompt."""
    drafts = []
    for src, brief in [("brief", b) for b in briefs] + [("brief-heldout", b) for b in heldout]:
        t0 = time.monotonic()
        r = await c.post(f"/workspaces/{ws}/skills/draft", json={"brief": brief}, timeout=300)
        drafts.append({"from": src, "input": brief, "status": r.status_code,
                       "latency_s": round(time.monotonic() - t0, 1), **(r.json() if r.status_code == 200 else {})})
    chat_asks = [
        ("How did Helios's revenue change from 2023 to 2024?",
         "Good. From now on put such comparisons in a table with the columns Metric | 2023 | 2024 | Change, "
         "compute the change with calculate, and end with one line that starts with 'Takeaway:'.",
         "Takeaway:"),
        ("Nhân viên Sao Mai được nghỉ phép bao nhiêu ngày?",
         "Lần sau trả lời câu hỏi về quy chế thì luôn ghi số Điều ở đầu mỗi ý và kết thúc bằng câu "
         "'Xem đầy đủ trong Quy chế nhân sự'.",
         "Xem đầy đủ trong Quy chế nhân sự"),
    ]
    for first, follow, marker in chat_asks:
        d1 = await chat_once(c, ws, {**body, "message": first})
        chat_id = d1.get("chat_id")
        if not chat_id:
            chats = (await c.get(f"/rag/chat/{ws}/chats")).json()["chats"]
            chat_id = chats[0]["id"]
        await chat_once(c, ws, {"enable_thinking": False, "force_search": False, "chat_id": chat_id,
                                "message": follow})
        t0 = time.monotonic()
        r = await c.post(f"/workspaces/{ws}/skills/draft", json={"chat_id": chat_id}, timeout=300)
        out = r.json() if r.status_code == 200 else {}
        dr = out.get("draft") or {}
        drafts.append({"from": "chat", "input": f"USER: {first}\nUSER: {follow}", "status": r.status_code,
                       "latency_s": round(time.monotonic() - t0, 1), "marker": marker,
                       "keeps_marker": marker.lower() in (dr.get("body") or "").lower(), **out})
    for d in drafts:
        dr = d.get("draft")
        if dr:
            d["judge"] = await judge._ask(DRAFT_JUDGE, f"The user asked for:\n{d['input']}\n\nDraft:\n"
                                                      + json.dumps(dr, ensure_ascii=False, indent=1) + "\n\nJSON:")
    return drafts


def paired_latency(paired: list) -> dict | None:
    """Median latency, tools and cost of the same requests sent one at a time
    without and with the skills (the ``latency`` phase)."""
    without = {r["question"]: r for r in paired if r["phase"] == "latency-without" and not r["error"]}
    with_ = {r["question"]: r for r in paired if r["phase"] == "latency-with" and not r["error"]}
    qs = [q for q in without if q in with_]
    if not qs:
        return None
    med = lambda xs: round(statistics.median(xs), 2)  # noqa: E731
    out = {"pairs": len(qs)}
    for label, rows in (("without", [without[q] for q in qs]), ("with", [with_[q] for q in qs])):
        out[label] = {"latency_p50_s": med([r["latency_s"] for r in rows]),
                      "tools_mean": round(statistics.mean(len(r["tools"]) for r in rows), 2),
                      "cost_p50_usd": med([r["cost_usd"] for r in rows]),
                      "complied": sum(r["complies"] for r in rows)}
    out["delta_p50_s"] = med([with_[q]["latency_s"] - without[q]["latency_s"] for q in qs])
    out["ratio_p50"] = med([with_[q]["latency_s"] / max(0.1, without[q]["latency_s"]) for q in qs])
    per = {}
    for q in qs:
        name = with_[q]["expected"]
        p = per.setdefault(name, {"without_s": [], "with_s": [], "without_tools": [], "with_tools": []})
        p["without_s"].append(without[q]["latency_s"])
        p["with_s"].append(with_[q]["latency_s"])
        p["without_tools"].append(len(without[q]["tools"]))
        p["with_tools"].append(len(with_[q]["tools"]))
    out["per_skill"] = per
    return out


def summarize(baseline: list, with_skills: list, slashed: list, drafts: list, tokens: dict,
              paired: list | None = None) -> dict:
    ok = lambda r: not r["error"]  # noqa: E731
    trig = [r for r in with_skills if r["expected"] and ok(r)]
    none = [r for r in with_skills if not r["expected"] and ok(r)]
    base = [r for r in baseline if ok(r)]
    sl = [r for r in slashed if ok(r)]
    right = [r for r in trig if r["expected"] in r["used"]]
    wrong = [r for r in trig if any(u != r["expected"] for u in r["used"])]
    false = [r for r in none if r["used"]]
    loaded = [r for r in with_skills if "skill_first" in r]
    per_skill = {}
    for name in sorted({r["expected"] for r in trig}):
        rows = [r for r in trig if r["expected"] == name]
        per_skill[name] = {"triggered": sum(name in r["used"] for r in rows), "n": len(rows),
                           "complied": sum(r["complies"] for r in rows),
                           "baseline_complied": sum(r["complies"] for r in base if r["expected"] == name),
                           "slash_complied": sum(r["complies"] for r in sl if r["expected"] == name)}
    real = [d for d in drafts if d["input"] != "hi"]
    made = [d for d in real if d.get("draft")]
    judged = [d for d in made if isinstance(d.get("judge"), dict) and "faithful" in d["judge"]]
    good = [d for d in judged if d["judge"].get("faithful") and d["judge"].get("usable") and d["judge"].get("triggerable")]
    vague = [d for d in drafts if d["input"] == "hi"]
    lat = lambda rows: (round(statistics.median([r["latency_s"] for r in rows]), 1) if rows else None)  # noqa: E731
    return {
        "errors": sum(1 for r in baseline + with_skills + slashed + (paired or []) if r["error"]),
        "trigger_recall": rate(len(right), len(trig)),
        "wrong_skill": rate(len(wrong), len(trig)),
        "false_trigger": rate(len(false), len(none)),
        "skill_loaded_before_search": rate(sum(r["skill_first"] for r in loaded), len(loaded)),
        "compliance_with_skill": rate(sum(r["complies"] for r in trig), len(trig)),
        "compliance_when_triggered": rate(sum(r["complies"] for r in right), len(right)),
        "compliance_baseline": rate(sum(r["complies"] for r in base), len(base)),
        "slash_compliance": rate(sum(r["complies"] for r in sl), len(sl)),
        "slash_loaded": rate(sum(r["expected"] in r["used"] for r in sl), len(sl)),
        "citation_with_skills": rate(sum(r["cited"] > 0 for r in trig), len(trig)),
        "citation_baseline": rate(sum(r["cited"] > 0 for r in base), len(base)),
        "citation_no_trigger": rate(sum(r["cited"] > 0 for r in none), len(none)),
        "latency_p50_s": {"baseline": lat(base), "with_skills": lat(trig), "no_trigger": lat(none), "slash": lat(sl)},
        "per_skill": per_skill,
        "drafts": {"made": rate(len(made), len(real)),
                   "pass_checks": rate(sum(not d.get("errors") for d in made), len(made)),
                   "judge_good": rate(len(good), len(judged)),
                   "chat_keeps_format": rate(sum(d.get("keeps_marker", False) for d in made if d["from"] == "chat"),
                                             sum(1 for d in made if d["from"] == "chat")),
                   "vague_brief_refused": all(not d.get("draft") for d in vague),
                   "heldout_judge_good": rate(sum(d in good for d in judged if d["from"] == "brief-heldout"),
                                             sum(1 for d in judged if d["from"] == "brief-heldout")),
                   "latency_p50_s": lat([d for d in drafts if d.get("latency_s")])},
        "prompt_tokens": tokens,
        "paired_latency": paired_latency(paired or []),
        "slash_redundant_use_skill": rate(sum("use_skill" in r["tools"] for r in sl), len(sl)),
    }


def report(out: dict) -> str:
    s = out["summary"]

    def pct(m: dict) -> str:
        if not m["n"]:
            return "n/a"
        return f"{m['k']}/{m['n']} = {m['rate'] * 100:.0f}% (CI {m['ci95'][0] * 100:.0f}–{m['ci95'][1] * 100:.0f}%)"

    lines = ["# Skills, live evaluation", "", f"Phases: {', '.join(s.get('phases') or [])}.", "",
             f"Requests that failed: {s['errors']}. Answers cost ${s['answer_cost_usd']}, the judge ${s['judge_cost_usd']}; "
             f"wall time {s['wall_s']} s.", "",
             "| Metric | Result |", "|---|---|"]
    for key, label in [("trigger_recall", "Trigger recall (expected skill loaded)"),
                       ("wrong_skill", "Another skill loaded as well or instead"),
                       ("false_trigger", "False trigger (no skill fits)"),
                       ("skill_loaded_before_search", "Skill loaded before the first search"),
                       ("compliance_with_skill", "Compliance, skills available"),
                       ("compliance_when_triggered", "Compliance when the skill was loaded"),
                       ("compliance_baseline", "Compliance, no skills (baseline)"),
                       ("slash_compliance", "Compliance with /name"),
                       ("slash_loaded", "/name: skill applied"),
                       ("citation_with_skills", "Answers citing a source, skills"),
                       ("citation_baseline", "Answers citing a source, baseline"),
                       ("citation_no_trigger", "Answers citing a source, no skill fits")]:
        lines.append(f"| {label} | {pct(s[key])} |")
    d = s["drafts"]
    lines += [f"| AI drafts made | {pct(d['made'])} |",
              f"| AI drafts passing the checks | {pct(d['pass_checks'])} |",
              f"| AI drafts judged faithful, triggerable and usable | {pct(d['judge_good'])} |",
              f"| Chat drafts keeping the asked format | {pct(d['chat_keeps_format'])} |",
              f"| Held-out briefs judged good | {pct(d['heldout_judge_good'])} |",
              f"| Vague brief refused | {d['vague_brief_refused']} |", ""]
    t = s["prompt_tokens"]
    lines += ["Prompt cost (API token counter): the skills section with one skill "
              f"{t['section_first_skill']} tokens, each further skill {t['per_extra_skill']}, all {t['skills']} "
              f"{t['section_all']}; the use_skill tool {t['use_skill_tool']}.", "",
              f"Median latency (s): {s['latency_p50_s']}; drafts {d['latency_p50_s']}.", "",
              "| Skill | Triggered | Complied | Baseline | /name |", "|---|---|---|---|---|"]
    for name, p in s["per_skill"].items():
        lines.append(f"| {name} | {p['triggered']}/{p['n']} | {p['complied']}/{p['n']} | {p['baseline_complied']}/{p['n']} "
                     f"| {p['slash_complied']}/2 |")
    lines.append("")
    lines.append(f"/name requests that still called use_skill: {pct(s['slash_redundant_use_skill'])}.")
    pl = s.get("paired_latency")
    if pl:
        w, o = pl["with"], pl["without"]
        lines += ["", f"## Latency, paired ({pl['pairs']} requests one at a time, without then with the skills)", "",
                  "| | Without skills | With skills |", "|---|---|---|",
                  f"| Median latency (s) | {o['latency_p50_s']} | {w['latency_p50_s']} |",
                  f"| Tools per answer (mean) | {o['tools_mean']} | {w['tools_mean']} |",
                  f"| Median cost per answer ($) | {o['cost_p50_usd']} | {w['cost_p50_usd']} |",
                  f"| Answers following the skill's format | {o['complied']}/{pl['pairs']} | {w['complied']}/{pl['pairs']} |",
                  "", f"Median of the per-request difference: {pl['delta_p50_s']} s; median ratio {pl['ratio_p50']}.", "",
                  "| Skill | Latency without (s) | Latency with (s) | Tools without | Tools with |", "|---|---|---|---|---|"]
        for name, p in pl["per_skill"].items():
            lines.append(f"| {name} | {p['without_s']} | {p['with_s']} | {p['without_tools']} | {p['with_tools']} |")
    for dr in out.get("drafts") or []:
        if dr.get("draft") and (dr.get("from") == "chat" or not (dr.get("judge") or {}).get("faithful", True)):
            j = dr.get("judge") or {}
            lines += ["", f"Draft ({dr['from']}) `{dr['draft'].get('name')}`: keeps the asked format {dr.get('keeps_marker')}; "
                      f"judge {j.get('faithful')}/{j.get('triggerable')}/{j.get('usable')} — {j.get('note')}"]
    misses = [r for r in out["records"] if r["phase"] not in ("baseline", "latency-without") and
              ((r["expected"] and (r["expected"] not in r["used"] or not r.get("complies"))) or
               (not r["expected"] and r["used"]))]
    if misses:
        lines += ["", "## Misses", ""]
        for r in misses:
            lines.append(f"- [{r['phase']}] {r['question']} — expected {r['expected'] or 'none'}, loaded "
                         f"{r['used'] or 'none'}" + (f", failed {r.get('failed_checks')}" if r.get('failed_checks') else ""))
    return "\n".join(lines) + "\n"
