"""Model and effort per chat, and the owner's limits on them."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from conftest import FakeProvider, text_turn
from test_mcp_agent import _events
from test_multi_user import BOB, _workspace, env  # noqa: F401  (fixture)

from app.core.config import settings
from app.services.llm import choice, get_chat_provider, pricing
from app.services.llm.anthropic import effort_for, supported_efforts
from app.services.llm.choice import Choice, ChoiceError


@pytest.fixture(autouse=True)
def claude_server(monkeypatch):
    monkeypatch.setattr(settings, "LLM_PROVIDER", "anthropic")
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(settings, "ANTHROPIC_MODEL", "claude-sonnet-5-5")
    monkeypatch.setattr(settings, "ANTHROPIC_EFFORT", "high")
    monkeypatch.setattr(settings, "NEXUSRAG_CHAT_MODELS", "")
    monkeypatch.setattr(choice, "_ollama_cache", None)


def ws_row(**kw):
    base = dict(id=1, chat_provider=None, chat_model=None, chat_api_key_enc=None, chat_effort=None,
                allowed_models=None)
    return SimpleNamespace(**{**base, **kw})


# -- which efforts a model takes -----------------------------------------------------

@pytest.mark.parametrize("model,levels", [
    ("claude-opus-5-6", ("low", "medium", "high", "xhigh", "max")),
    ("claude-haiku-5-5", ("low", "medium", "high", "xhigh", "max")),
    ("claude-opus-4-6", ("low", "medium", "high", "max")),
    ("claude-opus-4-5-20251101", ("low", "medium", "high")),
    ("claude-haiku-4-5", ()),
])
def test_supported_efforts(model, levels):
    assert supported_efforts(model) == levels
    assert choice.efforts_of("anthropic", model) == levels


def test_effort_a_model_lacks_becomes_the_next_lower_one():
    assert effort_for("claude-opus-4-6", "xhigh") == "high"
    assert effort_for("claude-sonnet-4-6", "max") == "max"
    assert choice.efforts_of("gemini", "gemini-2.5-pro") == () == choice.efforts_of("ollama", "gemma3:12b")


# -- listed and allowed models ---------------------------------------------------------

async def test_listed_models_always_hold_the_default(monkeypatch):
    listed = await choice.listed_models(ws_row())
    assert "claude-opus-5-6" in listed and "claude-sonnet-5-5" in listed
    # a workspace model outside the list comes first
    assert (await choice.listed_models(ws_row(chat_provider="anthropic", chat_model="claude-opus-4-8")))[0] \
        == "claude-opus-4-8"
    monkeypatch.setattr(settings, "NEXUSRAG_CHAT_MODELS", " claude-haiku-5-5, claude-haiku-5-5 ,")
    assert await choice.listed_models(ws_row()) == ["claude-sonnet-5-5", "claude-haiku-5-5"]
    # the server's list is for the server's provider
    assert "gemini-2.5-pro" in await choice.listed_models(ws_row(chat_provider="gemini"))


async def test_every_built_in_model_has_a_price():
    for provider, models in choice.BUILTIN.items():
        for m in models:
            assert pricing.classify(provider, m)[0] == "paid", m


async def test_owner_limit_keeps_the_default(monkeypatch):
    kb = ws_row(allowed_models=["claude-haiku-5-5", "not-listed"])
    assert set(await choice.allowed_models(kb)) == {"claude-sonnet-5-5", "claude-haiku-5-5"}


async def test_ollama_lists_installed_chat_models(monkeypatch):
    import httpx

    real, asked = httpx.AsyncClient, []

    def handler(request):
        asked.append(str(request.url))
        return httpx.Response(200, json={"models": [
            {"name": "qwen3:8b", "details": {"family": "qwen3"}},
            {"name": "bge-m3:latest", "details": {"family": "bert"}},
            {"name": "nomic-embed-text:latest", "details": {"family": "nomic"}},
        ]})

    monkeypatch.setattr(httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(settings, "OLLAMA_MODEL", "gemma3:12b")
    kb = ws_row(chat_provider="ollama")
    assert await choice.listed_models(kb) == ["gemma3:12b", "qwen3:8b"]
    await choice.listed_models(kb)
    assert len(asked) == 1  # cached


async def test_ollama_down_still_offers_the_default(monkeypatch):
    monkeypatch.setattr(settings, "OLLAMA_HOST", "http://127.0.0.1:9")
    monkeypatch.setattr(settings, "OLLAMA_MODEL", "gemma3:12b")
    assert await choice.listed_models(ws_row(chat_provider="ollama")) == ["gemma3:12b"]


# -- resolving a turn's choice ---------------------------------------------------------

async def test_resolve():
    kb = ws_row(allowed_models=["claude-opus-5-6", "claude-haiku-5-5"])
    kept = Choice("claude-opus-5-6", "max")
    assert await choice.resolve(kb, None, None) == Choice()
    assert await choice.resolve(kb, None, None, kept) == kept
    assert await choice.resolve(kb, "claude-haiku-5-5", None, kept) == Choice("claude-haiku-5-5", "max")
    assert await choice.resolve(kb, "default", "default", kept) == Choice()
    assert await choice.resolve(kb, None, "low", kept) == Choice("claude-opus-5-6", "low")
    with pytest.raises(ChoiceError, match="claude-fable-5-2"):
        await choice.resolve(kb, "claude-fable-5-2", None)
    # the owner took a remembered model away: back to the default, no error
    assert (await choice.resolve(kb, None, None, Choice("claude-fable-5-2", None))).model is None


async def test_resolve_drops_an_effort_the_model_does_not_take():
    kb = ws_row(chat_provider="anthropic", chat_model="claude-haiku-4-5")
    assert await choice.resolve(kb, None, "high") == Choice(None, None)
    kb.chat_provider, kb.chat_model = "gemini", None
    assert await choice.resolve(kb, None, "high") == Choice(None, None)


# -- providers -------------------------------------------------------------------------

def test_provider_is_built_from_the_choice():
    kb = ws_row(id=901)
    p = get_chat_provider(kb, "claude-opus-5-6", "xhigh")
    assert (p._model, p._effort) == ("claude-opus-5-6", "xhigh")
    assert get_chat_provider(kb, "claude-opus-5-6", "xhigh") is p
    assert get_chat_provider(kb, "claude-opus-5-6", "low") is not p
    # the workspace's own effort is the default one, and a new setting is picked up
    kb.chat_effort = "medium"
    assert get_chat_provider(kb)._effort == "medium"
    assert get_chat_provider(kb, "claude-opus-5-6")._effort == "medium"
    assert get_chat_provider(kb, "claude-opus-5-6", "low")._effort == "low"


def test_research_uses_the_choice_when_it_is_strong_enough():
    from app.services import research

    kb = ws_row(id=902)
    orch, worker = research.build_providers(kb, "claude-opus-5-6", "max")
    assert (orch._model, orch._effort) == ("claude-opus-5-6", "max")
    assert worker._model == settings.NEXUSRAG_RESEARCH_WORKER_MODEL
    orch, _ = research.build_providers(kb, "claude-haiku-5-5", None)
    assert (orch._model, orch._effort) == (settings.NEXUSRAG_RESEARCH_ORCHESTRATOR_MODEL,
                                           settings.NEXUSRAG_RESEARCH_EFFORT)
    kb.chat_effort = "low"
    assert research.build_providers(kb)[0]._effort == "low"


# -- over the API ----------------------------------------------------------------------

@pytest.fixture
def used(monkeypatch):
    """(model, effort) each turn asked a provider for."""
    from app.services import llm as llm_pkg

    seen = []

    def fake(kb, model=None, effort=None):
        seen.append((model, effort))
        return FakeProvider([text_turn("ok")])

    monkeypatch.setattr(llm_pkg, "get_chat_provider", fake)
    return seen


async def _send(env, ws, who="alice", **body):  # noqa: F811
    r = await env.client.post(f"/api/v1/rag/chat/{ws}/stream", json={"message": "hi", **body}, headers=env.h(who))
    return r, (_events(r.text).get("chat") or [None])[0] if r.status_code == 200 else None


async def test_a_chat_remembers_its_model_and_effort(env, fake_search, used):  # noqa: F811
    ws = await _workspace(env, "alice", "choice")
    _, chat = await _send(env, ws, new_chat=True, model="claude-opus-5-6", effort="xhigh")
    assert (chat["model"], chat["effort"]) == ("claude-opus-5-6", "xhigh")
    await _send(env, ws, chat_id=chat["id"])                       # a client that sends no choice
    await _send(env, ws, chat_id=chat["id"], effort="low")
    await _send(env, ws, chat_id=chat["id"], model="default", effort="default")
    _, other = await _send(env, ws, new_chat=True)
    assert used == [("claude-opus-5-6", "xhigh"), ("claude-opus-5-6", "xhigh"), ("claude-opus-5-6", "low"),
                    (None, None), (None, None)]
    assert other["model"] is None
    await _send(env, ws, chat_id=other["id"], model="claude-haiku-5-5")
    chats = (await env.client.get(f"/api/v1/rag/chat/{ws}/chats", headers=env.h("alice"))).json()["chats"]
    assert {c["id"]: (c["model"], c["effort"]) for c in chats} == {
        chat["id"]: (None, None), other["id"]: ("claude-haiku-5-5", None)}


async def test_owner_limits_the_models_and_members_cannot(env, fake_search, used):  # noqa: F811
    ws = await _workspace(env, "alice", "limits")
    await env.client.post(f"/api/v1/workspaces/{ws}/members", json={"email": BOB[0], "role": "editor"},
                          headers=env.h("alice"))
    url = f"/api/v1/workspaces/{ws}"
    _, chat = await _send(env, ws, "bob", new_chat=True, model="claude-opus-5-6")
    for body in ({"allowed_models": []}, {"chat_effort": "max"}):
        assert (await env.client.put(url, json=body, headers=env.h("bob"))).status_code == 403
    r = await env.client.put(url, json={"allowed_models": ["claude-haiku-5-5"], "chat_effort": "medium"},
                             headers=env.h("alice"))
    assert r.json()["allowed_models"] == ["claude-haiku-5-5"] and r.json()["chat_effort"] == "medium"

    r, _ = await _send(env, ws, "bob", new_chat=True, model="claude-opus-5-6")
    assert r.status_code == 400 and "not available" in r.json()["detail"]
    r, _ = await _send(env, ws, "bob", chat_id=chat["id"])          # remembered, now not allowed
    assert r.status_code == 200 and used[-1] == (None, None)

    opts = (await env.client.get(f"{url}/models", headers=env.h("bob"))).json()
    assert opts["default_model"] == "claude-sonnet-5-5" and opts["default_effort"] == "medium"
    by = {m["model"]: m for m in opts["models"]}
    assert [m for m, x in by.items() if x["allowed"]] == ["claude-sonnet-5-5", "claude-haiku-5-5"]
    assert by["claude-opus-5-6"]["price"]["output"] == 20.0 and by["claude-opus-5-6"]["efforts"][-1] == "max"
    assert by["claude-haiku-5-5"]["research_model"] == "claude-sonnet-5-5"
    assert by["claude-opus-5-6"]["research_model"] == "claude-opus-5-6"

    # [] and "" go back to the server's settings; another provider drops the list
    r = await env.client.put(url, json={"allowed_models": [], "chat_effort": ""}, headers=env.h("alice"))
    assert r.json()["allowed_models"] is None and r.json()["chat_effort"] is None
    await env.client.put(url, json={"allowed_models": ["claude-haiku-5-5"]}, headers=env.h("alice"))
    # naming the provider the server already uses is no change of provider
    r = await env.client.put(url, json={"chat_provider": "anthropic", "chat_model": "claude-opus-5-6"},
                             headers=env.h("alice"))
    assert r.json()["allowed_models"] == ["claude-haiku-5-5"]
    r = await env.client.put(url, json={"chat_provider": "gemini"}, headers=env.h("alice"))
    assert r.json()["allowed_models"] is None
    assert (await env.client.put(url, json={"chat_effort": "turbo"}, headers=env.h("alice"))).status_code == 422


async def test_models_and_choice_stay_inside_the_workspace(env, fake_search, used):  # noqa: F811
    ws = await _workspace(env, "alice", "mine")
    assert (await env.client.get(f"/api/v1/workspaces/{ws}/models", headers=env.h("bob"))).status_code in (403, 404)
    # another provider's model is refused, as is an unknown chat
    r, _ = await _send(env, ws, new_chat=True, model="gemini-2.5-pro")
    assert r.status_code == 400
    r, _ = await _send(env, ws, chat_id=999_999, model="claude-opus-5-6")
    assert r.status_code == 404
    assert used == []


async def test_the_picked_model_decides_the_budget_check(env, fake_search, used, monkeypatch):  # noqa: F811
    """A used-up budget refuses a paid model and lets a local one answer."""
    from test_usage_billing import _spend

    ws = await _workspace(env, "alice", "budget")
    await env.client.put(f"/api/v1/workspaces/{ws}", json={"monthly_budget_usd": 1.0}, headers=env.h("alice"))
    await _spend(env, "alice", ws, 1.5)
    monkeypatch.setattr(settings, "NEXUSRAG_MODEL_PRICES", '{"claude-haiku-5-5": "local"}')
    r, _ = await _send(env, ws, new_chat=True)
    assert r.status_code == 402
    r, _ = await _send(env, ws, new_chat=True, model="claude-haiku-5-5")
    assert r.status_code == 200
