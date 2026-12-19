"""
The reasoning timeline (v2): each saved agent step keeps when it started
(``at``, ms into the turn) and the reasoning the model wrote while it was the
latest step (``thinking``), so a reloaded chat replays the turn in order.
The classic UI's ``thinkingText`` on the analyzing step is kept as before.
"""
from __future__ import annotations

import pytest
from sqlalchemy import select

from conftest import text_turn
from test_agent_tools import Claudeish, calls_turn
from test_multi_user import _workspace, env  # noqa: F401  (fixture)

from app.core.config import settings
from app.services import notifications as svc
from app.services.llm.types import StreamChunk


@pytest.fixture
def tools_on(monkeypatch):
    monkeypatch.setattr(settings, "NEXUSRAG_AGENT_TOOLS", "all")
    monkeypatch.setattr(settings, "NEXUSRAG_SEARCH_MODE", "semantic")
    monkeypatch.setattr(settings, "NEXUSRAG_CHAT_CHARTS", False)


def think(text: str) -> StreamChunk:
    return StreamChunk(type="thinking", text=text)


PLAN = "I need the Q3 figures first. "
CHECK = "Two sources agree on 79.6. "
LATE = "The ledger also has Q4. "


def script():
    """Reasoning before the search, after the first results, and before the answer."""
    return [
        [think(PLAN), *calls_turn(("search_documents", {"query": "Q3 revenue"}))],
        [think(CHECK), *calls_turn(("search_documents", {"query": "Q4 revenue"}))],
        [think(LATE), *text_turn("Q3 revenue was 79.6.")],
    ]


async def _ask(env, ws, *, thinking=True):
    r = await env.client.post(f"/api/v1/rag/chat/{ws}/stream",
                              json={"message": "What was Q3 revenue?", "search_mode": "semantic",
                                    "enable_thinking": thinking},
                              headers=env.h("alice"))
    assert r.status_code == 200, r.text
    return r.text


async def _saved_steps(env):
    from app.models.chat_message import ChatMessage

    async with env.sf() as db:
        row = (await db.execute(select(ChatMessage).where(ChatMessage.role == "assistant"))).scalar_one()
        return row.agent_steps, row.thinking


async def test_each_step_keeps_the_reasoning_written_while_it_ran(env, fake_search, use_provider, tools_on):
    ws = await _workspace(env, "alice", "reasoning")
    use_provider(Claudeish(script()))
    body = await _ask(env, ws)
    assert body.count("event: thinking") == 3

    steps, thinking = await _saved_steps(env)
    with_text = [(s["step"], s["thinking"]) for s in steps if s.get("thinking")]
    # in order, nothing lost or repeated, each fragment on the step that was running
    assert "".join(t for _, t in with_text) == PLAN + CHECK + LATE == thinking
    assert with_text[0] == ("analyzing", PLAN)
    # the agent says "generating" before each model call after a search, so the
    # reasoning of that call belongs to it; the steps replay the turn in order
    assert [(s["step"], s.get("thinking")) for s in steps] == [
        ("analyzing", PLAN),
        ("retrieving", None), ("sources_found", None), ("generating", CHECK),
        ("retrieving", None), ("sources_found", None), ("generating", LATE),
        ("done", None),
    ]


async def test_steps_carry_their_start_time_in_order(env, fake_search, use_provider, tools_on):
    ws = await _workspace(env, "alice", "timing")
    use_provider(Claudeish(script()))
    await _ask(env, ws)
    steps, _ = await _saved_steps(env)
    at = [s["at"] for s in steps]
    assert all(isinstance(x, int) and x >= 0 for x in at)
    assert at == sorted(at)
    assert steps[0]["step"] == "analyzing" and steps[-1]["step"] == "done"


async def test_classic_thinking_text_stays_on_the_analyzing_step(env, fake_search, use_provider, tools_on):
    ws = await _workspace(env, "alice", "classic")
    use_provider(Claudeish(script()))
    await _ask(env, ws)
    steps, _ = await _saved_steps(env)
    analyzing = [s for s in steps if s["step"] == "analyzing"]
    assert len(analyzing) == 1
    assert analyzing[0]["thinkingText"] == PLAN + CHECK + LATE


async def test_no_reasoning_leaves_no_thinking_fields(env, fake_search, use_provider, tools_on):
    ws = await _workspace(env, "alice", "quick")
    use_provider(Claudeish([calls_turn(("search_documents", {"query": "Q3"})), text_turn("Q3 was 79.6.")]))
    body = await _ask(env, ws, thinking=False)
    assert "event: thinking" not in body
    steps, thinking = await _saved_steps(env)
    assert thinking is None
    assert not any("thinking" in s or "thinkingText" in s for s in steps)
    assert all("at" in s for s in steps)


async def test_history_returns_the_per_step_reasoning(env, fake_search, use_provider, tools_on):
    ws = await _workspace(env, "alice", "history")
    use_provider(Claudeish(script()))
    await _ask(env, ws)
    r = await env.client.get(f"/api/v1/rag/chat/{ws}/history", headers=env.h("alice"))
    assert r.status_code == 200, r.text
    msg = [m for m in r.json()["messages"] if m["role"] == "assistant"][0]
    assert msg["thinking"] == PLAN + CHECK + LATE
    assert "".join(s.get("thinking") or "" for s in msg["agent_steps"]) == PLAN + CHECK + LATE


def test_reasoning_preference_defaults_on_and_takes_only_booleans():
    assert svc.UI_DEFAULTS["reasoning"] is True
    svc.check_patch({"ui": {"reasoning": False}})
    with pytest.raises(svc.PreferenceError):
        svc.check_patch({"ui": {"reasoning": "yes"}})
