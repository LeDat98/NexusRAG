"""
Proactive skill suggestions on simulated chat histories (08 F3.5).

Runs against a live server (real model, real bge-m3, real database). Each
scenario gets its own workspace; the user's messages come from the golden
wishes (``eval/golden/skill_wishes.json``) and are written into chats with a
placeholder answer (only the user's words matter for a suggestion). After
each answer the client asks ``GET /skills/suggestion`` as the app does.

Scenarios
---------
lasting    a wish meant to last: offered on that answer.
repeated   a wish said once (no card) and again in another chat, in other
           words: offered the second time.
one-off    a wish said once, not meant to last: no card.
same-chat  a wish said twice in one chat: no card (it is not a habit yet).
covered    a wish a skill the user has already does: no card.
dismissed  "Not now" on a card, then the same wish in another chat: no card.
sibling    a wish, then a near but different one in another chat: no card.
non-wish   every non-wish message (questions that mention tables, next
           time, summaries; corrections; small talk): never a card.

Then drafts are made from some of the cards and judged; nothing is saved.

Usage::

    python -m evalkit skill-wishes-live --base http://localhost:8091
"""
from __future__ import annotations

import asyncio
import json
import random
import time
from collections import defaultdict

import httpx

from evalkit.runner import EVAL_DIR, client_headers
from evalkit.skill_wishes import GOLDEN, rate
from evalkit.skills_live import DRAFT_JUDGE
from evalkit.suggestions_live import LiveJudge

PLACEHOLDER = "Here is the answer."


def scenarios(g: dict, seed: int = 7) -> list[dict]:
    """Each scenario: a list of steps (chat number, message, expected card: "lasting" | "repeated" | None),
    and optionally a skill to create first or a dismiss after a step."""
    rnd = random.Random(seed)
    msgs = g["messages"]
    by_group: dict[str, list[dict]] = defaultdict(list)
    for m in msgs:
        if m["wish"]:
            by_group[m["group"]].append(m)
    skills = {name: desc for name, desc in g["skills"]}
    covered = g["covered"]
    out: list[dict] = []

    def add(kind, steps, **kw):
        out.append({"kind": kind, "steps": steps, "group": steps[0][1]["group"], **kw})

    for grp, ms in sorted(by_group.items()):
        if grp in covered:
            for m in ms:
                add("covered", [(1, m, None)], skill=(covered[grp], skills[covered[grp]]))
            continue
        standing = [m for m in ms if m["standing"]]
        plain = [m for m in ms if not m["standing"]]
        for m in standing:
            add("lasting", [(1, m, "lasting")])
        for m in plain:
            add("one-off", [(1, m, None)])
        if len(plain) >= 2:
            a, b = rnd.sample(plain, 2)
            add("repeated", [(1, a, None), (2, b, "repeated")])
            add("same-chat", [(1, a, None), (1, b, None)])
        if standing and len(ms) >= 2:
            first = rnd.choice(standing)
            again = rnd.choice([m for m in ms if m["id"] != first["id"]])
            add("dismissed", [(1, first, "lasting"), (2, again, None)], dismiss_after=0)
    for x, y in g["siblings"]:
        px = [m for m in by_group.get(x, []) if not m["standing"]]
        py = [m for m in by_group.get(y, []) if not m["standing"]]
        if px and py and x not in covered and y not in covered:
            add("sibling", [(1, rnd.choice(px), None), (2, rnd.choice(py), None)])
    non = [m for m in msgs if not m["wish"]]
    # all non-wishes of one user, spread over chats, as one history
    out.append({"kind": "non-wish", "group": None,
                "steps": [(1 + i % 8, m, None) for i, m in enumerate(non)]})
    return out


async def _insert_turn(sf, ws: int, user_id: int | None, chat_id: int, text: str) -> str:
    import uuid

    from app.models.chat_message import ChatMessage

    mid = f"eval-{uuid.uuid4().hex[:12]}"
    async with sf() as db:
        db.add(ChatMessage(workspace_id=ws, chat_id=chat_id, message_id=f"{mid}-q", role="user", content=text,
                           user_id=user_id))
        await db.flush()
        db.add(ChatMessage(workspace_id=ws, chat_id=chat_id, message_id=mid, role="assistant",
                           content=PLACEHOLDER, user_id=user_id))
        await db.commit()
    return mid


async def _new_chat(sf, ws: int, user_id: int | None) -> int:
    from app.models.chat import Chat

    async with sf() as db:
        c = Chat(workspace_id=ws, user_id=user_id, title="eval")
        db.add(c)
        await db.commit()
        return c.id


async def run(base: str, *, judge_model: str, seed: int = 7, drafts: int = 8, concurrency: int = 4,
              keep: bool = False) -> dict:
    from sqlalchemy import func, select

    from app.core.database import async_session_maker as sf
    from app.models.auth import UsageRecord
    from app.models.skill import Skill
    from app.models.skill_wish import SkillWish

    g = json.loads(GOLDEN.read_text(encoding="utf-8"))
    plan = scenarios(g, seed)
    sem = asyncio.Semaphore(concurrency)
    results: list[dict] = []
    started = time.time()

    async with httpx.AsyncClient(base_url=base.rstrip("/") + "/api/v1", timeout=120,
                                 headers=client_headers()) as c:
        me = (await c.get("/auth/me")).json()
        user_id = me.get("id")

        async def play(i: int, sc: dict) -> dict:
            async with sem:
                r = await c.post("/workspaces", json={"name": f"wish-eval-{sc['kind']}-{i}-{int(started)}"})
                r.raise_for_status()
                ws = r.json()["id"]
                if sc.get("skill"):
                    name, desc = sc["skill"]
                    r = await c.post(f"/workspaces/{ws}/skills", json={
                        "scope": "workspace", "name": name, "description": desc,
                        "body": "1. Search the documents.\n2. " + desc.split(". Use when")[0] + ", with citations."})
                    r.raise_for_status()
                chats: dict[int, int] = {}
                steps = []
                for k, (chat_no, m, expected) in enumerate(sc["steps"]):
                    if chat_no not in chats:
                        chats[chat_no] = await _new_chat(sf, ws, user_id)
                    mid = await _insert_turn(sf, ws, user_id, chats[chat_no], m["text"])
                    t0 = time.monotonic()
                    for attempt in range(3):
                        r = await c.get(f"/workspaces/{ws}/skills/suggestion", params={"message_id": mid})
                        if r.status_code == 200:
                            break
                        await asyncio.sleep(2 * (attempt + 1))
                    ms = (time.monotonic() - t0) * 1000
                    got = r.json().get("suggestion") if r.status_code == 200 else {"error": r.status_code}
                    steps.append({"text": m["text"], "id": m["id"], "group": m.get("group"), "wish": m["wish"],
                                  "split": m["split"], "expected": expected, "got": got, "ms": round(ms),
                                  "status": r.status_code})
                    if sc.get("dismiss_after") == k and got and got.get("id"):
                        (await c.post(f"/workspaces/{ws}/skills/suggestions/{got['id']}/dismiss")).raise_for_status()
                async with sf() as db:
                    states = dict((await db.execute(select(SkillWish.state, func.count()).where(
                        SkillWish.workspace_id == ws).group_by(SkillWish.state))).all())
                    usage = (await db.execute(select(func.count(), func.coalesce(func.sum(UsageRecord.cost_usd), 0))
                                              .where(UsageRecord.workspace_id == ws,
                                                     UsageRecord.kind == "skill_suggest"))).one()
                return {"kind": sc["kind"], "group": sc["group"], "ws": ws, "steps": steps, "states": states,
                        "requests_with_model": usage[0], "cost_usd": float(usage[1])}

        results = await asyncio.gather(*(play(i, sc) for i, sc in enumerate(plan)))
        print(f"played {len(results)} scenarios in {time.time() - started:.0f}s", flush=True)

        # drafts from cards that were offered (one per group), judged; nothing saved
        judge = LiveJudge(judge_model)
        offered = []
        seen = set()
        for res in results:
            for s in res["steps"]:
                got = s["got"] or {}
                if got.get("id") and res["kind"] in ("lasting", "repeated") and s["group"] not in seen:
                    seen.add(s["group"])
                    offered.append((res["ws"], s, got))
        random.Random(seed).shuffle(offered)
        made = []
        for ws, s, got in offered[:drafts]:
            async with sf() as db:
                before = await db.scalar(select(func.count()).select_from(Skill).where(Skill.workspace_id == ws))
            t0 = time.monotonic()
            r = await c.post(f"/workspaces/{ws}/skills/draft", json={"suggestion_id": got["id"]}, timeout=300)
            out = r.json() if r.status_code == 200 else {}
            async with sf() as db:
                after = await db.scalar(select(func.count()).select_from(Skill).where(Skill.workspace_id == ws))
                state = await db.scalar(select(SkillWish.suggestion).where(SkillWish.id == got["id"]))
            d = {"wish": got["wish"], "message": s["text"], "status": r.status_code,
                 "latency_s": round(time.monotonic() - t0, 1), "saved": after != before, "marked": state, **out}
            if out.get("draft"):
                d["judge"] = await judge._ask(DRAFT_JUDGE, f"The user asked for:\n{s['text']}\n\nDraft:\n"
                                              + json.dumps(out["draft"], ensure_ascii=False, indent=1) + "\n\nJSON:")
            made.append(d)

        if not keep:
            for res in results:
                await c.delete(f"/workspaces/{res['ws']}")

    return {"base": base, "seed": seed, "judge_model": judge_model, "scenarios": results, "drafts": made,
            "judge_cost_usd": round(judge.cost, 4), "summary": summarize(results, made)}


def summarize(results: list[dict], made: list[dict]) -> dict:
    steps = [(r["kind"], s) for r in results for s in r["steps"]]
    shown = [(k, s) for k, s in steps if s["got"] and s["got"].get("id")]

    def card_ok(k, s) -> bool:
        # a card is right when the message holds a wish no skill does yet and was not dismissed before
        return s["wish"] and k not in ("covered",) and not (k == "dismissed" and s["expected"] is None)

    by_kind = defaultdict(list)
    for r in results:
        by_kind[r["kind"]].append(r)

    def offered_by(r: dict) -> bool:
        """A card for the scenario's wish at or before the step that should carry one
        (a repeated wish read as meant to last is offered earlier, which is right too)."""
        k = next(i for i, s in enumerate(r["steps"]) if s["expected"])
        return any((s["got"] or {}).get("id") for s in r["steps"][:k + 1])

    def expected_hits(kind: str, split: str | None = None) -> dict:
        rs = [r for r in by_kind[kind] if split is None or r["steps"][-1]["split"] == split]
        return rate(sum(offered_by(r) for r in rs), len(rs))

    def none_shown(kind: str, last_only: bool = False) -> dict:
        rs = by_kind[kind]
        ss = [r["steps"][-1] for r in rs] if last_only else [s for r in rs for s in r["steps"] if not s["expected"]]
        bad = [s for s in ss if s["got"] and s["got"].get("id")]
        return {**rate(len(bad), len(ss)), "examples": [s["text"] for s in bad][:5]}

    ms_all = [s["ms"] for k, s in steps if s["status"] == 200]
    judged = [d for d in made if isinstance(d.get("judge"), dict) and "faithful" in d["judge"]]
    good = [d for d in judged if all(d["judge"].get(x) for x in ("faithful", "triggerable", "usable"))]


    return {
        "cards_shown": len(shown),
        "wrong_language": sum(_lang(s["got"]["wish"]) != _lang(s["text"]) for k, s in shown),
        "cards_correct": rate(sum(card_ok(k, s) for k, s in shown), len(shown)),
        "wrong_cards": [{"kind": k, "text": s["text"]} for k, s in shown if not card_ok(k, s)],
        "lasting_offered_same_chat": expected_hits("lasting"),
        "lasting_by_split": {sp: expected_hits("lasting", sp) for sp in ("dev", "test")},
        "repeated_offered_by_2nd": expected_hits("repeated"),
        "repeated_by_split": {sp: expected_hits("repeated", sp) for sp in ("dev", "test")},
        "repeated_first_time_shown": none_shown("repeated"),
        "one_off_shown": none_shown("one-off"),
        "same_chat_shown": none_shown("same-chat", last_only=True),
        "covered_shown": none_shown("covered"),
        "dismissed_reoffered": none_shown("dismissed", last_only=True),
        "dismissed_first_offered": expected_hits("dismissed"),
        "sibling_shown": none_shown("sibling", last_only=True),
        "non_wish_shown": none_shown("non-wish"),
        "non_wish_read_by_model": sum(r["states"].get(st, 0) for r in by_kind["non-wish"] for st in ("none", "wish")),
        "non_wish_messages": sum(len(r["steps"]) for r in by_kind["non-wish"]),
        "errors": sum(s["status"] != 200 for k, s in steps),
        "latency_ms": _lat(ms_all),
        "latency_ms_with_model": _lat([s["ms"] for k, s in steps if s["status"] == 200 and k != "non-wish"]),
        "requests_with_model": sum(r["requests_with_model"] for r in results),
        "requests": len(steps),
        "suggest_cost_usd": round(sum(r["cost_usd"] for r in results), 4),
        "drafts": len(made),
        "drafts_good": rate(len(good), len(judged)),
        "drafts_saved": sum(d["saved"] for d in made),
        "drafts_marked": sum(d["marked"] == "drafted" for d in made),
        "draft_notes": [d["judge"].get("note") for d in judged if d not in good],
    }


def _lang(text: str) -> str:
    """vi when the text has Vietnamese letters, other for other accented letters, else en."""
    import unicodedata

    vi = set("ăâđêôơưĂÂĐÊÔƠƯ") | {c for c in "ạảãàáặẳẵằắậẩẫầấẹẻẽèéệểễềếịỉĩìíọỏõòóộổỗồốợởỡờớụủũùúựửữừứỵỷỹỳý"}
    t = unicodedata.normalize("NFC", text or "")
    if any(c.lower() in vi for c in t):
        return "vi"
    return "other" if any(c.isalpha() and not c.isascii() for c in t) else "en"


def _lat(xs: list[int]) -> dict:
    xs = sorted(xs)
    if not xs:
        return {"n": 0}
    return {"p50": xs[len(xs) // 2], "p90": xs[int(0.9 * (len(xs) - 1))], "n": len(xs)}


def markdown(r: dict) -> str:
    s = r["summary"]

    def pct(x: dict) -> str:
        return f"{x['k']}/{x['n']} ({x['rate']:.0%}, 95% CI {x['ci95'][0]:.0%}–{x['ci95'][1]:.0%})" if x["n"] else "n/a"

    rows = [
        ("Cards that were right", pct(s["cards_correct"])),
        ("Lasting wish offered in the same chat", pct(s["lasting_offered_same_chat"])),
        ("Repeated wish offered by its 2nd occurrence (another chat)", pct(s["repeated_offered_by_2nd"])),
        ("Wish lines in another language than the message", str(s["wrong_language"])),
        ("Card on the 1st occurrence of a repeated wish", pct(s["repeated_first_time_shown"])),
        ("Card on a one-off wish", pct(s["one_off_shown"])),
        ("Card on a wish said twice in one chat", pct(s["same_chat_shown"])),
        ("Card despite a skill that does it", pct(s["covered_shown"])),
        ("Offered again after Not now", pct(s["dismissed_reoffered"])),
        ("Card on a near but different wish", pct(s["sibling_shown"])),
        ("Card on a non-wish message", pct(s["non_wish_shown"])),
        ("Non-wish messages read by the model", f"{s['non_wish_read_by_model']}/{s['non_wish_messages']}"),
        ("Requests that called the model", f"{s['requests_with_model']}/{s['requests']}"),
        ("Latency, all requests (p50 / p90)", f"{s['latency_ms']['p50']} / {s['latency_ms']['p90']} ms"),
        ("Latency, wish scenarios (p50 / p90)",
         f"{s['latency_ms_with_model'].get('p50')} / {s['latency_ms_with_model'].get('p90')} ms"),
        ("Drafts judged good (faithful, triggerable, usable)", pct(s["drafts_good"])),
        ("Drafts saved without the person", f"{s['drafts_saved']}/{s['drafts']}"),
        ("Cost of suggestions", f"${s['suggest_cost_usd']}"),
        ("Errors", str(s["errors"])),
    ]
    out = ["# Skill suggestions on simulated histories", "",
           f"Seed {r['seed']}; judge {r['judge_model']}; {len(r['scenarios'])} scenarios.", "",
           "| Metric | Result |", "|---|---|"] + [f"| {a} | {b} |" for a, b in rows]
    out += ["", "By split (thresholds were chosen on dev):", ""]
    for key in ("lasting_by_split", "repeated_by_split"):
        out.append(f"- {key}: " + ", ".join(f"{sp} {pct(v)}" for sp, v in s[key].items()))
    if s["wrong_cards"]:
        out += ["", "Wrong cards:", ""] + [f"- {w['kind']}: {w['text']}" for w in s["wrong_cards"]]
    misses = [(res["kind"], " / ".join(st["text"] for st in res["steps"])) for res in r["scenarios"]
              if res["kind"] in ("lasting", "repeated", "dismissed")
              and not any((st["got"] or {}).get("id") for st in res["steps"])]
    if misses:
        out += ["", "Missed cards:", ""] + [f"- {k}: {t}" for k, t in misses]
    if s["draft_notes"]:
        out += ["", "Drafts not judged good:", ""] + [f"- {n}" for n in s["draft_notes"]]
    return "\n".join(out) + "\n"


def main(base: str, judge_model: str, seed: int, drafts: int, label: str) -> None:
    r = asyncio.run(run(base, judge_model=judge_model, seed=seed, drafts=drafts))
    runs = EVAL_DIR / "runs"
    runs.mkdir(exist_ok=True)
    (runs / f"{label}.json").write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    (runs / f"{label}.md").write_text(markdown(r), encoding="utf-8")
    print(markdown(r))
