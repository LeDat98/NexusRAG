"""Edge cases of the suggestion endpoints (app.api.suggestions).

The happy paths are in test_suggestions.py; here: concurrent requests,
failed or unreadable model replies, budgets, per-user caches, access and
the conversation the gate compares against.
"""
from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import select

from conftest import text_turn
from test_multi_user import BOB, _doc, _workspace, env  # noqa: F401  (fixture)
from test_suggestions import EMAIL, REPORT, JSONProvider, _answer_with_sources, fake_retriever  # noqa: F401

GOOD = {"question": "Why is Asia-Pacific gross margin the lowest of the three regions?", "basis": "a1"}
SUPPLIER = {"question": "Which second supplier did Helios qualify for Atlas-8?", "basis": "b2"}


class SlowProvider(JSONProvider):
    """Holds each suggestion call open long enough for requests to overlap."""

    async def acomplete(self, messages, **kw):
        self.prompts.append(messages[-1].content)
        await asyncio.sleep(0.3)
        return '{"suggestions": [%s]}' % ",".join(
            '{"question": "%s", "basis": "%s"}' % (c["question"], c["basis"]) for c in (GOOD, SUPPLIER))


class FlakyProvider(JSONProvider):
    """Replies from ``outcomes`` in order: an exception, raw text or a dict."""

    def __init__(self, script=None, outcomes=()):
        super().__init__(script)
        self.outcomes = list(outcomes)
        self.systems: list[str] = []

    async def acomplete(self, messages, *, system_prompt=None, **kw):
        self.prompts.append(messages[-1].content)
        self.systems.append(system_prompt or "")
        out = self.outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        if isinstance(out, dict):
            import json
            return json.dumps(out)
        return out


async def _stored(env, ws, mid):
    from app.models.chat_message import ChatMessage

    async with env.sf() as db:
        return (await db.execute(select(ChatMessage.suggestions).where(
            ChatMessage.workspace_id == ws, ChatMessage.message_id == mid))).scalar_one()


async def _setup(env, name, provider, use_provider, *, who="alice"):
    ws = await _workspace(env, "alice", name)
    d1, d2 = await _doc(env, ws, "alice"), await _doc(env, ws, "alice")
    use_provider(provider)
    mid = await _answer_with_sources(env, ws, who, [d1, d2])
    return ws, mid, f"/api/v1/rag/chat/{ws}/messages/{mid}/suggestions"


# ---------------------------------------------------------------------------
# Concurrency
# ---------------------------------------------------------------------------

async def test_concurrent_requests_generate_once(env, fake_search, use_provider, fake_retriever):
    from app.models.auth import UsageRecord

    provider = SlowProvider([text_turn("Asia-Pacific rose 65.0%.")])
    ws, mid, url = await _setup(env, "race", provider, use_provider)

    rs = await asyncio.gather(*(env.client.get(url, headers=env.h("alice")) for _ in range(4)))
    assert all(r.status_code == 200 for r in rs), [r.text for r in rs]
    lists = [[s["text"] for s in r.json()["suggestions"]] for r in rs]
    assert lists[0] == [GOOD["question"], SUPPLIER["question"]]
    assert all(x == lists[0] for x in lists)          # every caller sees the same stored list
    assert len(provider.prompts) == 1                  # one model call, not four
    async with env.sf() as db:
        n = len((await db.execute(select(UsageRecord.id).where(
            UsageRecord.workspace_id == ws, UsageRecord.kind == "suggestions"))).all())
    assert n <= 1                                      # and charged at most once


async def test_concurrent_starter_requests_generate_once(env, use_provider, fake_retriever):
    from app.models.document_chunk import DocumentChunk

    ws = await _workspace(env, "alice", "race-starters")
    d = await _doc(env, ws, "alice")
    async with env.sf() as db:
        db.add(DocumentChunk(id=f"{d}-4", document_id=d, workspace_id=ws, chunk_index=4, content=REPORT.text,
                             meta={}))
        await db.commit()

    class Slow(JSONProvider):
        async def acomplete(self, messages, **kw):
            self.prompts.append(messages[-1].content)
            await asyncio.sleep(0.3)
            return '{"suggestions": [{"question": "%s", "basis": "p1"}]}' % GOOD["question"]

    provider = use_provider(Slow())
    url = f"/api/v1/rag/chat/{ws}/suggestions/starters"
    rs = await asyncio.gather(*(env.client.get(url, headers=env.h("alice")) for _ in range(3)))
    assert [len(r.json()["suggestions"]) for r in rs] == [1, 1, 1]
    assert len(provider.prompts) == 1


# ---------------------------------------------------------------------------
# Failed and unreadable model replies
# ---------------------------------------------------------------------------

async def test_a_failed_model_call_is_not_stored_and_is_retried(env, fake_search, use_provider, fake_retriever):
    provider = FlakyProvider([text_turn("ok")], outcomes=[RuntimeError("overloaded"), {"suggestions": [GOOD]}])
    ws, mid, url = await _setup(env, "flaky", provider, use_provider)

    r = await env.client.get(url, headers=env.h("alice"))
    assert r.status_code == 200 and r.json()["suggestions"] == []
    assert await _stored(env, ws, mid) is None         # not remembered as "nothing to suggest"

    r = await env.client.get(url, headers=env.h("alice"))
    assert [s["text"] for s in r.json()["suggestions"]] == [GOOD["question"]]
    assert len(provider.prompts) == 2
    assert (await _stored(env, ws, mid))["items"][0]["text"] == GOOD["question"]


@pytest.mark.parametrize("reply", [
    "Sorry, I cannot help with that.",                 # prose
    '{"suggestions": [{"question": "Why',              # cut off
    '{"questions": ["Why?"]}',                         # wrong shape
])
async def test_an_unreadable_reply_is_not_stored(env, fake_search, use_provider, fake_retriever, reply):
    provider = FlakyProvider([text_turn("ok")], outcomes=[reply])
    ws, mid, url = await _setup(env, "garbled", provider, use_provider)
    r = await env.client.get(url, headers=env.h("alice"))
    assert r.status_code == 200 and r.json()["suggestions"] == []
    assert await _stored(env, ws, mid) is None


async def test_an_empty_list_from_the_model_is_a_real_answer(env, fake_search, use_provider, fake_retriever):
    provider = FlakyProvider([text_turn("ok")], outcomes=[{"suggestions": []}])
    ws, mid, url = await _setup(env, "nothing", provider, use_provider)
    assert (await env.client.get(url, headers=env.h("alice"))).json()["suggestions"] == []
    assert (await env.client.get(url, headers=env.h("alice"))).json()["suggestions"] == []
    assert len(provider.prompts) == 1                  # stored: not asked again
    assert (await _stored(env, ws, mid))["items"] == []


async def test_a_failed_starter_call_is_not_cached(env, use_provider, fake_retriever):
    from app.models.document_chunk import DocumentChunk
    from app.models.suggestion_set import SuggestionSet

    ws = await _workspace(env, "alice", "starters-flaky")
    d = await _doc(env, ws, "alice")
    async with env.sf() as db:
        db.add(DocumentChunk(id=f"{d}-4", document_id=d, workspace_id=ws, chunk_index=4, content=REPORT.text,
                             meta={}))
        await db.commit()
    good = {"suggestions": [{"question": GOOD["question"], "basis": "p1"}]}
    provider = use_provider(FlakyProvider(outcomes=[TimeoutError(), good]))
    url = f"/api/v1/rag/chat/{ws}/suggestions/starters"
    assert (await env.client.get(url, headers=env.h("alice"))).json()["suggestions"] == []
    async with env.sf() as db:
        assert (await db.execute(select(SuggestionSet).where(SuggestionSet.workspace_id == ws))).first() is None
    r = await env.client.get(url, headers=env.h("alice"))
    assert [s["text"] for s in r.json()["suggestions"]] == [GOOD["question"]]
    assert len(provider.prompts) == 2


# ---------------------------------------------------------------------------
# Budget
# ---------------------------------------------------------------------------

async def _spend(env, ws, who, usd):
    from app.models.auth import UsageRecord
    from app.models.knowledge_base import KnowledgeBase

    async with env.sf() as db:
        kb = await db.get(KnowledgeBase, ws)
        kb.monthly_budget_usd = 1.0
        db.add(UsageRecord(user_id=env.users[who], workspace_id=ws, kind="chat", model="m",
                           input_tokens=1, output_tokens=1, cost_usd=usd))
        await db.commit()


async def test_an_exhausted_budget_stops_new_suggestions_but_not_stored_ones(env, fake_search, use_provider,
                                                                            fake_retriever):
    provider = FlakyProvider([text_turn("one"), text_turn("two")],
                             outcomes=[{"suggestions": [GOOD]}, {"suggestions": [GOOD]}])
    ws, first, url = await _setup(env, "budget", provider, use_provider)
    assert len((await env.client.get(url, headers=env.h("alice"))).json()["suggestions"]) == 1

    second = await _answer_with_sources(env, ws, "alice", [1, 2])
    await _spend(env, ws, "alice", 5.0)

    r = await env.client.get(f"/api/v1/rag/chat/{ws}/messages/{second}/suggestions", headers=env.h("alice"))
    assert r.status_code == 402 and "budget" in r.json()["detail"].lower()
    assert len(provider.prompts) == 1                  # no model call past the limit
    assert await _stored(env, ws, second) is None      # and nothing stored, so it can run later

    r = await env.client.get(url, headers=env.h("alice"))   # already generated: still served
    assert r.status_code == 200 and len(r.json()["suggestions"]) == 1

    r = await env.client.get(f"/api/v1/rag/chat/{ws}/suggestions/starters", headers=env.h("alice"))
    assert r.status_code == 402


# ---------------------------------------------------------------------------
# Access
# ---------------------------------------------------------------------------

async def test_starters_are_cached_per_reader(env, use_provider, fake_retriever):
    """Two members who can read different documents never share starters:
    the cache key is the set of documents each one may read."""
    from app.models.document_chunk import DocumentChunk

    ws = await _workspace(env, "alice", "per-reader")
    await env.client.post(f"/api/v1/workspaces/{ws}/members", json={"email": BOB[0], "role": "viewer"},
                          headers=env.h("alice"))
    public = await _doc(env, ws, "alice")
    secret = await _doc(env, ws, "alice", access="restricted")
    async with env.sf() as db:
        db.add(DocumentChunk(id=f"{public}-4", document_id=public, workspace_id=ws, chunk_index=4,
                             content=REPORT.text, meta={}))
        db.add(DocumentChunk(id=f"{secret}-0", document_id=secret, workspace_id=ws, chunk_index=0,
                             content=EMAIL.text, meta={}))
        await db.commit()

    class ByPrompt(JSONProvider):
        async def acomplete(self, messages, **kw):
            p = messages[-1].content
            self.prompts.append(p)
            pid = "p2" if "Atlas-8" in p and "[p2]" in p else "p1"
            return '{"suggestions": [{"question": "%s", "basis": "%s"}]}' % (
                SUPPLIER["question"] if "Atlas-8" in p else GOOD["question"], pid)

    provider = use_provider(ByPrompt())
    url = f"/api/v1/rag/chat/{ws}/suggestions/starters"

    bob = await env.client.get(url, headers=env.h("bob"))
    assert [s["text"] for s in bob.json()["suggestions"]] == [GOOD["question"]]
    assert "Atlas-8" not in provider.prompts[0]        # the restricted text never reached the model

    alice = await env.client.get(url, headers=env.h("alice"))
    assert len(provider.prompts) == 2                  # her document set differs: not bob's cache
    assert all(s["basis"]["document_id"] in (public, secret) for s in alice.json()["suggestions"])

    await env.client.get(url, headers=env.h("bob"))
    await env.client.get(url, headers=env.h("alice"))
    assert len(provider.prompts) == 2                  # each is cached for its own reader


async def test_only_the_author_of_an_answer_gets_its_suggestions(env, fake_search, use_provider, fake_retriever):
    provider = FlakyProvider([text_turn("ok")], outcomes=[{"suggestions": [GOOD]}])
    ws, mid, url = await _setup(env, "author", provider, use_provider)
    await env.client.post(f"/api/v1/workspaces/{ws}/members", json={"email": BOB[0], "role": "owner"},
                          headers=env.h("alice"))
    assert (await env.client.get(url, headers=env.h("bob"))).status_code == 404   # even an owner
    other = await _workspace(env, "bob", "elsewhere")
    r = await env.client.get(f"/api/v1/rag/chat/{other}/messages/{mid}/suggestions", headers=env.h("bob"))
    assert r.status_code == 404                        # a message id from another workspace
    r = await env.client.get(f"/api/v1/rag/chat/{ws}/suggestions/starters", headers=env.h("admin"))
    assert r.status_code in (403, 404) or r.json() == {"suggestions": []}
    assert provider.prompts == []


async def test_questions_have_no_suggestions(env, fake_search, use_provider, fake_retriever):
    from app.models.chat_message import ChatMessage

    provider = FlakyProvider([text_turn("ok")], outcomes=[])
    ws, _, _ = await _setup(env, "user-row", provider, use_provider)
    async with env.sf() as db:
        q = (await db.execute(select(ChatMessage.message_id).where(
            ChatMessage.workspace_id == ws, ChatMessage.role == "user"))).scalars().first()
    r = await env.client.get(f"/api/v1/rag/chat/{ws}/messages/{q}/suggestions", headers=env.h("alice"))
    assert r.status_code == 404 and provider.prompts == []


async def test_an_answer_without_sources_gets_none_without_a_model_call(env, fake_search, use_provider):
    from app.models.chat_message import ChatMessage

    ws = await _workspace(env, "alice", "no-sources")
    provider = use_provider(FlakyProvider([text_turn("Hello! Ask me about your documents.")], outcomes=[]))
    r = await env.client.post(f"/api/v1/rag/chat/{ws}/stream", json={"message": "hi"}, headers=env.h("alice"))
    assert r.status_code == 200
    async with env.sf() as db:
        mid = (await db.execute(select(ChatMessage.message_id).where(
            ChatMessage.workspace_id == ws, ChatMessage.role == "assistant"))).scalars().first()
    url = f"/api/v1/rag/chat/{ws}/messages/{mid}/suggestions"
    assert (await env.client.get(url, headers=env.h("alice"))).json()["suggestions"] == []
    assert (await env.client.get(url, headers=env.h("alice"))).json()["suggestions"] == []
    assert provider.prompts == []


async def test_starters_can_be_turned_off(env, use_provider, fake_retriever, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "NEXUSRAG_SUGGESTIONS", False)
    ws = await _workspace(env, "alice", "starters-off")
    await _doc(env, ws, "alice")
    provider = use_provider(FlakyProvider(outcomes=[]))
    r = await env.client.get(f"/api/v1/rag/chat/{ws}/suggestions/starters", headers=env.h("alice"))
    assert r.json() == {"suggestions": []} and provider.prompts == []


# ---------------------------------------------------------------------------
# What the gate compares against
# ---------------------------------------------------------------------------

async def test_a_question_asked_earlier_in_the_chat_is_not_suggested_again(env, fake_search, use_provider,
                                                                         fake_retriever):
    provider = FlakyProvider([text_turn("one"), text_turn("two")], outcomes=[
        {"suggestions": [GOOD]},
        {"suggestions": [{"question": "How did Asia-Pacific do?", "basis": "a1"}, SUPPLIER]},
    ])
    ws, first, _ = await _setup(env, "asked", provider, use_provider)
    await env.client.get(f"/api/v1/rag/chat/{ws}/messages/{first}/suggestions", headers=env.h("alice"))
    second = await _answer_with_sources(env, ws, "alice", [1, 2])
    r = await env.client.get(f"/api/v1/rag/chat/{ws}/messages/{second}/suggestions", headers=env.h("alice"))
    # the first proposal repeats what the user already asked in this chat
    assert [s["text"] for s in r.json()["suggestions"]] == [SUPPLIER["question"]]
    assert (await _stored(env, ws, second))["stats"]["rejected"].get("repeat") == 1


async def test_suggestions_follow_the_language_of_the_question(env, fake_search, use_provider, fake_retriever):
    from app.models.chat_message import ChatMessage

    provider = FlakyProvider([text_turn("ok")], outcomes=[{"suggestions": []}])
    ws, mid, url = await _setup(env, "lang", provider, use_provider)
    async with env.sf() as db:
        q = (await db.execute(select(ChatMessage).where(
            ChatMessage.workspace_id == ws, ChatMessage.role == "user"))).scalars().first()
        q.content = "Khu vực châu Á - Thái Bình Dương tăng trưởng thế nào?"
        await db.commit()
    await env.client.get(url, headers=env.h("alice"))
    assert "Vietnamese" in provider.systems[0]
    assert "Question: Khu vực châu Á" in provider.prompts[0]
