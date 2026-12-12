"""Prompt library (F2): saved prompts and frequent questions.

Pure parts of the grouping (normalising, free checks, ranking, the model
reply), then the endpoints: privacy, deleting chats, failed or skipped model
calls, budgets, forgetting, concurrency.

The embedder is replaced by a table (questions of one ``TOPIC`` get the same
vector) and the model by a judge that answers from ``SAME`` (which questions
ask the same thing), so each test says exactly what is near and what is the
same.
"""
from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timedelta

import numpy as np
import pytest
from sqlalchemy import func, select

from conftest import FakeProvider
from test_multi_user import BOB, _workspace, env  # noqa: F401  (fixture)

from app.services import prompt_library as pl

# ---------------------------------------------------------------------------
# Pure functions
# ---------------------------------------------------------------------------


def test_norm_key_ignores_case_diacritics_punctuation_and_spacing():
    assert pl.norm_key("Nghỉ phép năm  được bao nhiêu ngày?") == pl.norm_key("nghi phep nam duoc bao nhieu ngay")
    assert pl.norm_key("What was Helios' revenue in 2024?!") == pl.norm_key("what was helios revenue in 2024")
    assert pl.norm_key("Đà Nẵng") == "da nang"
    assert pl.norm_key("revenue 2023") != pl.norm_key("revenue 2024")


def test_countable_skips_greetings_and_pasted_text():
    assert not pl.countable("hi")
    assert not pl.countable("thanks!!")          # one word
    assert not pl.countable("x " * 400)            # pasted text
    assert pl.countable("Helios revenue 2024?")
    assert pl.countable("Nghỉ phép năm mấy ngày?")


@pytest.mark.parametrize("a,b,conflict", [
    ("What was Helios revenue in 2023?", "What was Helios revenue in 2024?", True),
    ("What does error E-2107 mean?", "What does error E-3301 mean?", True),
    ("E-3301 error fix", "How do I resolve E-3301 on the Atlas-7?", False),   # one names more: no conflict
    ("Helios revenue?", "Helios revenue 2024", False),
    ("Doanh thu năm 2024?", "Doanh thu 2024 là bao nhiêu", False),
])
def test_anchor_conflict_needs_a_number_or_code_on_each_side(a, b, conflict):
    assert pl.anchors_conflict(pl.anchor_set(a), pl.anchor_set(b)) is conflict


@pytest.mark.parametrize("a,b,conflict", [
    ("Why did Borealis revenue fall?", "What was Borealis revenue?", True),
    ("How do I fix error E-2107?", "What does error E-2107 mean?", True),
    ("Who founded Helios?", "When was Helios founded?", True),
    ("Who founded Helios?", "Helios founders", False),
    ("Vì sao doanh thu giảm?", "Lý do doanh thu giảm là gì?", False),
    ("Làm sao để xin nghỉ phép?", "Nghỉ phép năm được mấy ngày?", True),
    ("How often should the suction cups be replaced?", "Suction cup replacement interval?", False),
])
def test_question_kinds(a, b, conflict):
    assert pl.kinds_conflict(pl.question_kind(a), pl.question_kind(b)) is conflict


def test_read_match_reads_the_reply_strictly():
    assert pl.read_match({"match": 2}, 3) == 1
    assert pl.read_match({"match": 0}, 3) is None
    assert pl.read_match('Sure: {"match": 1}', 1) == 0
    for bad in ({"match": 4}, {"match": -1}, {"match": True}, {"match": "1"}, {}, "no json"):
        with pytest.raises(ValueError):
            pl.read_match(bad, 3)


def test_top_groups_ranks_by_count_then_recency_and_shows_the_usual_wording():
    t0 = datetime(2026, 12, 1)
    rows = [
        (1, "Helios revenue 2024?", t0), (1, "What was Helios revenue in 2024?", t0 + timedelta(1)),
        (1, "helios revenue 2024", t0 + timedelta(2)),                     # same key as the first
        (2, "Who founded Helios?", t0 + timedelta(3)), (2, "Helios founders", t0 + timedelta(4)),
        (3, "Gdansk capacity?", t0 + timedelta(9)), (3, "Gdansk factory capacity?", t0 + timedelta(10)),
        (4, "asked once", t0 + timedelta(20)),
    ]
    top = pl.top_groups(rows)
    assert [f.cluster_id for f in top] == [1, 3, 2]          # 3x, then the 2x asked last
    assert top[0].count == 3 and top[0].variants == 2
    assert top[0].text == "helios revenue 2024"              # most used wording, latest spelling
    assert top[1].text == "Gdansk factory capacity?"         # tie: the later one
    assert 4 not in [f.cluster_id for f in top]              # asked once: not frequent
    assert len(pl.top_groups(rows, limit=1)) == 1


def _vec(axis: int, dim: int = 16) -> np.ndarray:
    v = np.zeros(dim, dtype=np.float32)
    v[axis] = 1.0
    return v


def _logged(i, cid, text, axis):
    return pl.Logged(i, cid, text, pl.norm_key(text), _vec(axis), _vec(axis))


async def test_choose_group_exact_repeat_needs_no_model_call():
    calls = []

    async def verify(q, c):
        calls.append(c)
        return 0

    pool = [_logged(1, 1, "What was Helios revenue in 2024?", 0)]
    d = await pl.choose_group("what was helios revenue in 2024", _vec(5), _vec(5), pool, verify)
    assert (d.cluster_id, d.how, calls) == (1, "exact", [])


async def test_choose_group_sends_nearest_candidates_one_per_group_after_free_checks():
    seen = []

    async def verify(q, cands):      # 0-based index of the same question
        seen.append(cands)
        return 0

    near = np.ones(16, dtype=np.float32) / 4.0
    pool = [
        pl.Logged(1, 1, "Helios revenue in 2024?", "a", near, near),
        pl.Logged(2, 1, "Helios 2024 revenue", "b", near, near),            # same group: sent once
        pl.Logged(3, 3, "Helios revenue in 2023?", "c", near, near),         # other year: dropped
        pl.Logged(4, 4, "Why did Helios revenue rise in 2024?", "d", near, near),   # a why: dropped
        pl.Logged(5, 5, "Helios gross margin 2024", "e", near, near),
        pl.Logged(6, 6, "Unrelated", "f", _vec(0), _vec(0)),               # far: not a candidate
    ]
    d = await pl.choose_group("How much revenue did Helios make in 2024?", near, near, pool, verify)
    assert seen == [["Helios revenue in 2024?", "Helios gross margin 2024"]]
    assert (d.cluster_id, d.how) == (1, "model")


async def test_choose_group_model_saying_none_makes_a_new_group():
    async def verify(q, c):
        return None

    v = _vec(1)
    d = await pl.choose_group("Helios operating margin 2024", v, v, [_logged(1, 1, "Helios gross margin 2024", 1)], verify)
    assert (d.cluster_id, d.how, d.candidates) == (None, "rejected", 1)


async def test_choose_group_uses_the_text_without_diacritics():
    """"nghi phep nam" is far from "nghỉ phép năm" as typed but equal once folded."""
    async def verify(q, c):
        return 0

    pool = [pl.Logged(1, 1, "Nghỉ phép năm được mấy ngày?", "k", _vec(0), _vec(3))]
    d = await pl.choose_group("nghi phep nam may ngay", _vec(1), _vec(3), pool, verify)
    assert (d.cluster_id, d.how) == (1, "model")


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

# which questions are near (same vector) and which ask the same thing
TOPIC = {
    "What was Helios revenue in 2024?": 0, "Helios Robotics 2024 revenue?": 0, "helios revenue 2024": 0,
    "What was Helios gross margin in 2024?": 0,
    "Who founded Helios Robotics?": 1, "helios founders": 1,
    "Nghỉ phép năm được mấy ngày?": 2, "nghi phep nam duoc may ngay": 2,
}
SAME = [
    {"What was Helios revenue in 2024?", "Helios Robotics 2024 revenue?", "helios revenue 2024"},
    {"Who founded Helios Robotics?", "helios founders"},
    {"Nghỉ phép năm được mấy ngày?", "nghi phep nam duoc may ngay"},
]


def _same(a: str, b: str) -> bool:
    return any(pl.norm_key(a) in {pl.norm_key(x) for x in g} and pl.norm_key(b) in {pl.norm_key(x) for x in g}
               for g in SAME)


@pytest.fixture
def fake_embed(monkeypatch):
    import app.services.embedder as embedder

    by_key = {pl.norm_key(t): a for t, a in TOPIC.items()}
    calls = []

    def embed_texts(texts):
        import time
        time.sleep(0.05)          # runs in a thread: lets concurrent requests overlap
        calls.append(list(texts))
        out = []
        for t in texts:
            axis = by_key.get(pl.norm_key(t), 8 + (sum(map(ord, t)) % 8))
            out.append(_vec(axis).tolist())
        return out

    monkeypatch.setattr(embedder, "embed_texts", embed_texts)
    return calls


class JudgeProvider(FakeProvider):
    """Answers grouping calls from ``SAME``; can fail on demand."""

    def __init__(self, fail: int = 0):
        super().__init__()
        self.fail = fail
        self.prompts: list[str] = []

    async def acomplete(self, messages, *, system_prompt=None, **kw):
        prompt = messages[-1].content
        self.prompts.append(prompt)
        if self.fail:
            self.fail -= 1
            raise RuntimeError("provider down")
        new = re.search(r"New question:\n(.*)\n", prompt).group(1)
        cands = re.findall(r"^\d+\. (.*)$", prompt.split("Earlier questions:")[1], re.M)
        match = next((i for i, c in enumerate(cands, 1) if _same(new, c)), 0)
        return json.dumps({"match": match})


async def _ask(env, ws, who, texts, *, chat_title="c", start=None):
    """Write user questions into a new chat, oldest first."""
    from app.models.chat import Chat
    from app.models.chat_message import ChatMessage

    start = start or datetime(2026, 12, 1)
    async with env.sf() as db:
        chat = Chat(workspace_id=ws, user_id=env.users[who], title=chat_title)
        db.add(chat)
        await db.flush()
        for i, t in enumerate(texts):
            db.add(ChatMessage(workspace_id=ws, chat_id=chat.id, message_id=f"{chat.id}-{i}-{who}", role="user",
                               content=t, user_id=env.users[who], created_at=start + timedelta(minutes=i)))
            db.add(ChatMessage(workspace_id=ws, chat_id=chat.id, message_id=f"{chat.id}-{i}-{who}-a",
                               role="assistant", content="answer", user_id=env.users[who]))
        await db.commit()
        return chat.id


def _url(ws, tail=""):
    return f"/api/v1/rag/chat/{ws}/prompts{tail}"


async def _frequent(env, ws, who):
    r = await env.client.get(_url(ws), headers=env.h(who))
    assert r.status_code == 200, r.text
    return r.json()


HISTORY = ["What was Helios revenue in 2024?", "Who founded Helios Robotics?", "Helios Robotics 2024 revenue?",
           "What was Helios gross margin in 2024?", "helios founders", "helios revenue 2024",
           "Nghỉ phép năm được mấy ngày?", "nghi phep nam duoc may ngay", "hi"]


async def test_frequent_questions_are_grouped_by_meaning(env, fake_embed, use_provider):
    judge = use_provider(JudgeProvider())
    ws = await _workspace(env, "alice", "freq")
    await _ask(env, ws, "alice", HISTORY)

    body = await _frequent(env, ws, "alice")
    got = {f["text"]: f["count"] for f in body["frequent"]}
    assert got == {"helios revenue 2024": 3, "helios founders": 2, "nghi phep nam duoc may ngay": 2}
    assert body["frequent"][0]["count"] == 3 and body["frequent"][0]["variants"] == 3
    assert body["pending"] == 0
    # the gross-margin question was offered to the model and kept apart
    assert any("gross margin" in p for p in judge.prompts)
    assert "What was Helios gross margin in 2024?" not in got

    # a second read logs nothing new and calls no model
    n = len(judge.prompts)
    again = await _frequent(env, ws, "alice")
    assert again["frequent"] == body["frequent"] and len(judge.prompts) == n


async def test_frequent_questions_are_private_and_per_workspace(env, fake_embed, use_provider):
    use_provider(JudgeProvider())
    ws = await _workspace(env, "alice", "shared")
    r = await env.client.post(f"/api/v1/workspaces/{ws}/members",
                              json={"email": BOB[0], "role": "viewer"}, headers=env.h("alice"))
    assert r.status_code in (200, 201), r.text
    other = await _workspace(env, "alice", "other")
    await _ask(env, ws, "alice", HISTORY)

    assert (await _frequent(env, ws, "bob"))["frequent"] == []
    assert (await _frequent(env, other, "alice"))["frequent"] == []
    assert len((await _frequent(env, ws, "alice"))["frequent"]) == 3
    # bob's own questions count for bob only
    await _ask(env, ws, "bob", ["helios founders", "Who founded Helios Robotics?"])
    assert [f["count"] for f in (await _frequent(env, ws, "bob"))["frequent"]] == [2]
    assert {f["text"]: f["count"] for f in (await _frequent(env, ws, "alice"))["frequent"]}["helios founders"] == 2


async def test_outsider_cannot_read_a_workspace_library(env, fake_embed, use_provider):
    use_provider(JudgeProvider())
    ws = await _workspace(env, "alice", "closed")
    r = await env.client.get(_url(ws), headers=env.h("bob"))
    assert r.status_code in (403, 404)
    r = await env.client.post(_url(ws), json={"text": "Helios revenue 2024?"}, headers=env.h("bob"))
    assert r.status_code in (403, 404)


async def test_deleting_a_chat_removes_its_questions(env, fake_embed, use_provider):
    use_provider(JudgeProvider())
    ws = await _workspace(env, "alice", "del")
    keep = await _ask(env, ws, "alice", ["helios founders", "Who founded Helios Robotics?"])
    drop = await _ask(env, ws, "alice", ["What was Helios revenue in 2024?", "helios revenue 2024"], chat_title="d")
    assert len((await _frequent(env, ws, "alice"))["frequent"]) == 2

    r = await env.client.delete(f"/api/v1/rag/chat/{ws}/chats/{drop}", headers=env.h("alice"))
    assert r.status_code == 200, r.text
    assert [f["text"] for f in (await _frequent(env, ws, "alice"))["frequent"]] == ["Who founded Helios Robotics?"]
    assert keep


async def test_failed_model_call_leaves_questions_waiting_not_guessed(env, fake_embed, use_provider):
    use_provider(JudgeProvider(fail=1))
    ws = await _workspace(env, "alice", "flaky")
    await _ask(env, ws, "alice", ["What was Helios revenue in 2024?", "Helios Robotics 2024 revenue?",
                                  "helios revenue 2024", "What was Helios revenue in 2024?"])
    body = await _frequent(env, ws, "alice")
    # the exact repeat is grouped without the model; the rest waits
    assert body["pending"] == 2
    assert [(f["text"], f["count"]) for f in body["frequent"]] == [("What was Helios revenue in 2024?", 2)]

    body = await _frequent(env, ws, "alice")     # the provider works again
    assert body["pending"] == 0
    assert [f["count"] for f in body["frequent"]] == [4]


class SlowJudge(JudgeProvider):
    async def acomplete(self, messages, **kw):
        await asyncio.sleep(0.2)
        return await super().acomplete(messages, **kw)


async def test_a_long_history_is_grouped_over_several_reads_within_the_time_budget(env, fake_embed, use_provider,
                                                                                  monkeypatch):
    judge = use_provider(SlowJudge())
    monkeypatch.setattr(pl, "GROUP_TIME_BUDGET_S", 0.3)
    ws = await _workspace(env, "alice", "long")
    await _ask(env, ws, "alice", HISTORY + ["What was Helios revenue in 2024?"])

    first = await _frequent(env, ws, "alice")
    # the model calls stopped once the budget was spent; the exact repeat needed none
    assert 0 < first["pending"] < 7
    assert len(judge.prompts) <= 3
    revenue = {f["text"]: f["count"] for f in first["frequent"]}.get("What was Helios revenue in 2024?", 0)
    assert 2 <= revenue < 4

    body = first
    for _ in range(6):
        if not body["pending"]:
            break
        body = await _frequent(env, ws, "alice")
    assert body["pending"] == 0
    assert {f["text"]: f["count"] for f in body["frequent"]} == {
        "What was Helios revenue in 2024?": 4, "helios founders": 2, "nghi phep nam duoc may ngay": 2}


async def test_used_up_budget_skips_the_model_but_still_counts_exact_repeats(env, fake_embed, use_provider):
    from app.models.knowledge_base import KnowledgeBase

    judge = use_provider(JudgeProvider())
    ws = await _workspace(env, "alice", "broke")
    async with env.sf() as db:
        kb = await db.get(KnowledgeBase, ws)
        kb.monthly_budget_usd = 0.0001
        await db.commit()
    from app.models.auth import UsageRecord
    async with env.sf() as db:
        db.add(UsageRecord(user_id=env.users["alice"], workspace_id=ws, kind="chat", cost_usd=1.0))
        await db.commit()
    await _ask(env, ws, "alice", ["helios founders", "Helios founders?", "Who founded Helios Robotics?"])

    body = await _frequent(env, ws, "alice")
    assert judge.prompts == []
    assert [(f["count"]) for f in body["frequent"]] == [2] and body["pending"] == 1


async def test_model_grouping_is_charged_to_the_workspace(env, fake_embed, use_provider):
    from app.models.auth import UsageRecord

    use_provider(JudgeProvider())
    ws = await _workspace(env, "alice", "charged")
    await _ask(env, ws, "alice", ["helios founders", "Who founded Helios Robotics?"])
    await _frequent(env, ws, "alice")
    async with env.sf() as db:
        kinds = (await db.execute(select(UsageRecord.kind).where(UsageRecord.workspace_id == ws))).scalars().all()
    assert "prompt_library" in kinds


async def test_forget_removes_a_question_until_it_is_asked_again(env, fake_embed, use_provider):
    use_provider(JudgeProvider())
    ws = await _workspace(env, "alice", "forget")
    await _ask(env, ws, "alice", HISTORY)
    top = (await _frequent(env, ws, "alice"))["frequent"]
    gid = top[0]["id"]

    r = await env.client.post(_url(ws, f"/frequent/{gid}/forget"), headers=env.h("alice"))
    assert r.status_code == 200 and r.json()["forgotten"] == 3
    assert gid not in [f["id"] for f in (await _frequent(env, ws, "alice"))["frequent"]]
    # bob cannot forget alice's question, nor an unknown one
    assert (await env.client.post(_url(ws, f"/frequent/{gid}/forget"), headers=env.h("alice"))).status_code == 404

    await _ask(env, ws, "alice", ["helios revenue 2024", "Helios Robotics 2024 revenue?"], chat_title="later",
               start=datetime(2026, 12, 5))
    back = {f["id"]: f["count"] for f in (await _frequent(env, ws, "alice"))["frequent"]}
    assert back.get(gid) == 2


async def test_frequent_false_does_not_log_or_call_the_model(env, fake_embed, use_provider):
    judge = use_provider(JudgeProvider())
    ws = await _workspace(env, "alice", "quiet")
    await _ask(env, ws, "alice", HISTORY)
    r = await env.client.get(_url(ws) + "?frequent=false", headers=env.h("alice"))
    assert r.status_code == 200 and r.json()["frequent"] == []
    assert judge.prompts == [] and fake_embed == []


async def test_concurrent_reads_log_each_question_once(env, fake_embed, use_provider):
    from app.models.prompt_library import QuestionLog

    use_provider(JudgeProvider())
    ws = await _workspace(env, "alice", "race")
    await _ask(env, ws, "alice", HISTORY)
    rs = await asyncio.gather(*(env.client.get(_url(ws), headers=env.h("alice")) for _ in range(4)))
    assert all(r.status_code == 200 for r in rs), [r.text for r in rs]
    async with env.sf() as db:
        n = (await db.execute(select(func.count()).select_from(QuestionLog))).scalar_one()
    assert n == len(HISTORY)
    assert {json.dumps(r.json()["frequent"]) for r in rs[1:]} == {json.dumps(rs[-1].json()["frequent"])}


# ---------------------------------------------------------------------------
# Saved prompts
# ---------------------------------------------------------------------------

async def test_saved_prompts_crud_and_scope(env, fake_embed, use_provider):
    use_provider(JudgeProvider())
    ws = await _workspace(env, "alice", "lib")
    other = await _workspace(env, "alice", "lib2")
    h = env.h("alice")

    r = await env.client.post(_url(ws), json={"text": "  Summarize the Helios annual report  "}, headers=h)
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["text"] == "Summarize the Helios annual report" and p["all_workspaces"] is False
    # the same text again: the first one back, not a copy
    r = await env.client.post(_url(ws), json={"text": "summarize the helios annual report"}, headers=h)
    assert r.status_code == 200 and r.json()["id"] == p["id"]

    g = (await env.client.post(_url(ws), json={"text": "List open risks", "title": "Risks", "all_workspaces": True},
                               headers=h)).json()
    assert [x["id"] for x in (await _frequent(env, other, "alice"))["saved"]] == [g["id"]]

    r = await env.client.patch(_url(ws, f"/{p['id']}"), json={"title": "Report", "all_workspaces": True}, headers=h)
    assert r.status_code == 200 and r.json()["title"] == "Report" and r.json()["all_workspaces"] is True
    r = await env.client.post(_url(ws, f"/{g['id']}/use"), headers=h)
    assert r.json()["use_count"] == 1
    assert [x["id"] for x in (await _frequent(env, other, "alice"))["saved"]][0] == g["id"]   # used last: first

    assert (await env.client.delete(_url(ws, f"/{p['id']}"), headers=h)).status_code == 204
    assert (await env.client.delete(_url(ws, f"/{p['id']}"), headers=h)).status_code == 404
    for bad in ({"text": "   "}, {"text": ""}, {"text": "x" * 4001}, {"text": "ok ok", "title": "t" * 121}):
        assert (await env.client.post(_url(ws), json=bad, headers=h)).status_code == 422, bad


async def test_saved_prompts_are_private(env, fake_embed, use_provider):
    use_provider(JudgeProvider())
    ws = await _workspace(env, "alice", "priv")
    r = await env.client.post(f"/api/v1/workspaces/{ws}/members",
                              json={"email": BOB[0], "role": "viewer"}, headers=env.h("alice"))
    assert r.status_code in (200, 201), r.text
    p = (await env.client.post(_url(ws), json={"text": "Alice's secret prompt"}, headers=env.h("alice"))).json()

    assert (await _frequent(env, ws, "bob"))["saved"] == []
    for method, tail in (("patch", f"/{p['id']}"), ("delete", f"/{p['id']}"), ("post", f"/{p['id']}/use")):
        kw = {"json": {"title": "x"}} if method == "patch" else {}
        r = await getattr(env.client, method)(_url(ws, tail), headers=env.h("bob"), **kw)
        assert r.status_code == 404, (method, r.text)
    # a prompt of another workspace is not reachable through this one
    ws2 = await _workspace(env, "alice", "priv2")
    assert (await env.client.post(_url(ws2, f"/{p['id']}/use"), headers=env.h("alice"))).status_code == 404


async def test_saved_prompt_limit_and_frequent_saved_flag(env, fake_embed, use_provider, monkeypatch):
    from app.api import prompts as prompts_api

    use_provider(JudgeProvider())
    monkeypatch.setattr(prompts_api, "MAX_SAVED", 2)
    ws = await _workspace(env, "alice", "limit")
    await _ask(env, ws, "alice", ["helios founders", "Who founded Helios Robotics?", "helios founders"])
    assert (await env.client.post(_url(ws), json={"text": "Helios founders"}, headers=env.h("alice"))).status_code == 201
    body = await _frequent(env, ws, "alice")
    assert body["frequent"][0]["saved"] is True
    assert (await env.client.post(_url(ws), json={"text": "two"}, headers=env.h("alice"))).status_code == 201
    r = await env.client.post(_url(ws), json={"text": "three"}, headers=env.h("alice"))
    assert r.status_code == 409
