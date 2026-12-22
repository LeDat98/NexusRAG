"""Usage wave 1 (08 §10): billing kinds, prices, budgets that know local
models, the chat-screen budget endpoint, usage on answers, stopped turns and
ingestion charged."""
from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from conftest import FakeProvider, text_turn
from test_multi_user import BOB, _workspace, env  # noqa: F401  (fixture)
from test_research import research_on  # noqa: F401  (fixture)
from app.core.config import settings
from app.services.llm import pricing
from app.services.llm.types import LLMUsage, StreamChunk
from app.services.llm.usage import estimate_cost_usd, price_request, record_usage, track_usage, usage_to_dict


@pytest.fixture(autouse=True)
def _no_overrides(monkeypatch):
    monkeypatch.setattr(settings, "NEXUSRAG_MODEL_PRICES", "")


def _prices(monkeypatch, value: str) -> None:
    monkeypatch.setattr(settings, "NEXUSRAG_MODEL_PRICES", value)


# ---------------------------------------------------------------------------
# Billing kinds
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("provider,model,kind", [
    ("anthropic", "claude-sonnet-5-5", "paid"),
    ("anthropic", "claude-sonnet-5-5-20261101", "paid"),   # dated snapshot id
    ("", "claude-opus-5-5", "paid"),                      # provider unknown, model known
    ("gemini", "gemini-2.5-flash", "paid"),
    ("gemini", "gemini-2.5-pro", "paid"),
    ("gemini", "gemini-3.8-flash", "unpriced"),           # dated intro prices: not built in
    ("anthropic", "claude-future-9", "unpriced"),
    ("ollama", "gemma3:12b", "local"),
    ("ollama", "claude-sonnet-5-5", "local"),             # served locally whatever its name
    ("OLLAMA", "llama3", "local"),
    ("", "", "unpriced"),
])
def test_classify(provider, model, kind):
    assert pricing.classify(provider, model)[0] == kind


# The Anthropic pricing page, 2026-12-12 (platform.claude.com/docs/en/about-claude/pricing):
# input, output, 5-minute cache write, cache hit, per million tokens.
OFFICIAL_CLAUDE = {
    "claude-fable-5-2": (8, 40, 10, 0.20), "claude-mythos-5-2": (8, 40, 10, 0.20),
    "claude-fable-5-1": (10, 50, 12.50, 0.25), "claude-mythos-5-1": (10, 50, 12.50, 0.25),
    "claude-fable-5": (10, 50, 12.50, 1), "claude-mythos-5": (10, 50, 12.50, 1),
    "claude-opus-5-6": (4, 20, 5, 0.20), "claude-sonnet-5-6": (2, 10, 2.50, 0.10),  # checked 2026-12-22
    "claude-opus-5-5": (4, 20, 5, 0.20), "claude-opus-5": (5, 25, 6.25, 0.50),
    "claude-opus-4-8": (5, 25, 6.25, 0.50), "claude-opus-4-7": (5, 25, 6.25, 0.50),
    "claude-opus-4-6": (5, 25, 6.25, 0.50), "claude-opus-4-5": (5, 25, 6.25, 0.50),
    "claude-sonnet-5-5": (2, 10, 2.50, 0.10), "claude-sonnet-5": (2, 10, 2.50, 0.20),
    "claude-sonnet-4-6": (3, 15, 3.75, 0.30), "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01),
    "claude-haiku-4-5": (1, 5, 1.25, 0.10),
}


@pytest.mark.parametrize("model", sorted(OFFICIAL_CLAUDE))
def test_built_in_claude_prices_match_the_pricing_page(model):
    kind, price = pricing.classify("anthropic", model)
    assert kind == "paid"
    rates = price.rates(prompt_tokens=1)
    assert rates == pytest.approx((OFFICIAL_CLAUDE[model][0], OFFICIAL_CLAUDE[model][1],
                                   OFFICIAL_CLAUDE[model][3], OFFICIAL_CLAUDE[model][2]))


def test_every_built_in_claude_model_is_checked():
    assert {m for m in pricing.BUILTIN if m.startswith("claude-")} == set(OFFICIAL_CLAUDE)


def test_declared_prices_win_and_bad_entries_are_ignored(monkeypatch, caplog):
    _prices(monkeypatch, '{"gemini-3.8-flash": {"input": 0.75, "output": 3.75},'
                         ' "gemini-2.5-flash": "local",'
                         ' "claude-sonnet-5-5": {"input": 1, "output": 5},'
                         ' "bad-neg": {"input": -1, "output": 1},'
                         ' "bad-missing": {"input": 1},'
                         ' "bad-type": 42}')
    assert pricing.classify("gemini", "gemini-3.8-flash") == ("paid", pricing.Price(0.75, 3.75))
    assert pricing.classify("gemini", "gemini-2.5-flash")[0] == "local"
    assert pricing.classify("anthropic", "claude-sonnet-5-5")[1].input == 1
    for bad in ("bad-neg", "bad-missing", "bad-type"):
        assert pricing.classify("gemini", bad)[0] == "unpriced"
    assert "bad-neg" in caplog.text and "bad-type" in caplog.text
    # an override also marks a model served by a paid provider as local
    assert pricing.classify("anthropic", "gemini-2.5-flash")[0] == "local"


@pytest.mark.parametrize("raw", ["not json", "[1, 2]", "  "])
def test_invalid_price_setting_is_ignored(monkeypatch, raw):
    _prices(monkeypatch, raw)
    assert pricing.classify("gemini", "gemini-2.5-flash")[0] == "paid"
    assert pricing.classify("gemini", "gemini-3.8-flash")[0] == "unpriced"


# ---------------------------------------------------------------------------
# Cost of one request: worked by hand
# ---------------------------------------------------------------------------

M = 1_000_000


@pytest.mark.parametrize("model,tokens,usd", [
    # Sonnet 5.5: $2 in, $10 out, $0.10 cache read, cache write 1.25 x $2
    ("claude-sonnet-5-5", dict(input_tokens=10_000, output_tokens=1_000), 10_000 * 2 / M + 1_000 * 10 / M),
    ("claude-sonnet-5-5", dict(input_tokens=1_000, output_tokens=0, cache_read_tokens=50_000,
                               cache_write_tokens=4_000), (1_000 * 2 + 50_000 * 0.10 + 4_000 * 2.5) / M),
    # Opus 5.5: $4 / $20, cache read $0.20
    ("claude-opus-5-5", dict(input_tokens=3_000, output_tokens=2_000, cache_read_tokens=10_000),
     (3_000 * 4 + 2_000 * 20 + 10_000 * 0.2) / M),
    # Fable 5.1: cache hits $0.25 (not 0.1 x input); Fable 5: the usual $1.00
    ("claude-fable-5-1", dict(input_tokens=0, output_tokens=0, cache_read_tokens=100_000), 100_000 * 0.25 / M),
    ("claude-fable-5", dict(input_tokens=0, output_tokens=0, cache_read_tokens=100_000), 100_000 * 1.0 / M),
    # Opus 4.5 (a dated id from the Models API): $5 / $25, write $6.25, read $0.50
    ("claude-opus-4-5-20251101", dict(input_tokens=1_000, output_tokens=100, cache_read_tokens=2_000,
                                      cache_write_tokens=3_000), (1_000 * 5 + 100 * 25 + 2_000 * 0.5 + 3_000 * 6.25) / M),
    # Haiku 5.5: base card up to 100K prompt tokens, $0.50 / $2.50 above
    ("claude-haiku-5-5", dict(input_tokens=100_000, output_tokens=1_000), (100_000 * 0.10 + 1_000 * 0.50) / M),
    ("claude-haiku-5-5", dict(input_tokens=100_001, output_tokens=1_000), (100_001 * 0.50 + 1_000 * 2.50) / M),
    # the tier counts cached prompt tokens too
    ("claude-haiku-5-5", dict(input_tokens=1_000, output_tokens=0, cache_read_tokens=100_000),
     (1_000 * 0.50 + 100_000 * 0.05) / M),
    # Gemini 2.5 Flash $0.30 / $2.50 / $0.03; Pro $1.25 / $10, $2.50 / $15 above 200K
    ("gemini-2.5-flash", dict(input_tokens=20_000, output_tokens=2_000, cache_read_tokens=10_000),
     (20_000 * 0.30 + 2_000 * 2.50 + 10_000 * 0.03) / M),
    ("gemini-2.5-pro", dict(input_tokens=200_000, output_tokens=1_000), (200_000 * 1.25 + 1_000 * 10) / M),
    ("gemini-2.5-pro", dict(input_tokens=200_001, output_tokens=1_000), (200_001 * 2.50 + 1_000 * 15) / M),
])
def test_request_cost_by_hand(model, tokens, usd):
    u = price_request(LLMUsage(model=model, **tokens))
    assert u.paid_requests == 1 and u.billing == "paid"
    assert u.cost_usd == pytest.approx(round(usd, 6), abs=1e-9)
    assert estimate_cost_usd(u) == pytest.approx(round(usd, 6), abs=1e-9)


def test_declared_price_with_tier_and_cache_write(monkeypatch):
    _prices(monkeypatch, '{"my-model": {"input": 1, "output": 2, "cache_read": 0.5, "cache_write": 3,'
                         ' "above": {"tokens": 1000, "input": 10, "output": 20}}}')
    small = price_request(LLMUsage(model="my-model", input_tokens=500, output_tokens=100, cache_write_tokens=100))
    assert small.cost_usd == pytest.approx((500 * 1 + 100 * 2 + 100 * 3) / M)
    big = price_request(LLMUsage(model="my-model", input_tokens=1001, output_tokens=100, cache_read_tokens=10))
    # above the tier: its input/output, cache read 0.1 x tier input
    assert big.cost_usd == pytest.approx((1001 * 10 + 100 * 20 + 10 * 1.0) / M)


def test_web_search_is_added_per_request():
    u = price_request(LLMUsage(model="claude-sonnet-5-5", output_tokens=1_000, web_search_requests=3))
    assert u.cost_usd == pytest.approx(1_000 * 10 / M + 0.03)


def test_pricing_is_idempotent_and_record_usage_classifies():
    u = LLMUsage(model="claude-sonnet-5-5", input_tokens=1_000)
    price_request(u)
    first = u.cost_usd
    price_request(u)
    assert u.cost_usd == first and u.paid_requests == 1
    raw = LLMUsage(provider="ollama", model="gemma3", input_tokens=5)
    with track_usage() as scope:
        record_usage(raw)
    assert raw.local_requests == 1 and scope.billing == "local" and estimate_cost_usd(scope) == 0.0


def test_pricing_a_total_again_keeps_it():
    """A total of several requests is never re-priced as one request: two
    60K-token Haiku 5.5 calls are each below the 100K tier, their sum is not."""
    total = LLMUsage()
    for _ in range(2):
        total.add(price_request(LLMUsage(provider="anthropic", model="claude-haiku-5-5", input_tokens=60_000)))
    total.add(price_request(LLMUsage(provider="ollama", model="gemma3", input_tokens=7)))
    before = (total.cost_usd, total.paid_requests, total.local_requests, total.unpriced_requests)
    assert before == (pytest.approx(2 * 60_000 * 0.10 / 1e6), 2, 1, 0)
    price_request(total)
    assert (total.cost_usd, total.paid_requests, total.local_requests, total.unpriced_requests) == before
    assert total.billing == "paid"  # mixed paid + local is still all priced


# ---------------------------------------------------------------------------
# Totals: local is free, unpriced is never $0
# ---------------------------------------------------------------------------

def _req(provider, model, **tok):
    return price_request(LLMUsage(provider=provider, model=model, **tok))


def test_totals_by_kind():
    paid = _req("anthropic", "claude-sonnet-5-5", input_tokens=1_000, output_tokens=100)
    local = _req("ollama", "gemma3", input_tokens=10_000, output_tokens=1_000)
    unpriced = _req("gemini", "gemini-3.8-flash", input_tokens=2_000, output_tokens=200)

    def total(*parts):
        t = LLMUsage()
        for p in parts:
            t.add(p)
        return t

    t = total(local)
    assert t.billing == "local" and usage_to_dict(t)["estimated_cost_usd"] == 0.0
    t = total(unpriced)
    d = usage_to_dict(t)
    assert d["billing"] == "unpriced" and d["estimated_cost_usd"] is None and d["unpriced_requests"] == 1
    t = total(paid, local)
    assert t.billing == "paid" and estimate_cost_usd(t) == pytest.approx(paid.cost_usd)
    t = total(paid, unpriced)
    d = usage_to_dict(t)
    assert d["billing"] == "mixed" and d["estimated_cost_usd"] == pytest.approx(paid.cost_usd)
    assert d["input_tokens"] == 3_000
    assert LLMUsage().billing is None


def test_unclassified_usage_is_priced_as_one_request():
    d = usage_to_dict(LLMUsage(model="gemma3:12b", input_tokens=10))
    assert d["billing"] == "unpriced" and d["estimated_cost_usd"] is None
    d = usage_to_dict(LLMUsage(provider="ollama", model="gemma3:12b", input_tokens=10))
    assert d["billing"] == "local" and d["estimated_cost_usd"] == 0.0


def test_providers_tag_their_usage():
    from app.services.llm.anthropic import AnthropicLLMProvider
    from app.services.llm.gemini import GeminiLLMProvider
    from app.services.llm.ollama import OllamaLLMProvider

    a = AnthropicLLMProvider(api_key="test", model="claude-opus-5-5")
    # a server-side fallback answers with another model: priced as that model
    msg = SimpleNamespace(model="claude-opus-4-8", usage=SimpleNamespace(
        input_tokens=1_000, output_tokens=100, cache_read_input_tokens=0, cache_creation_input_tokens=0,
        server_tool_use=None))
    u = a._usage(msg, 0.0)
    assert (u.provider, u.model, u.billing) == ("anthropic", "claude-opus-4-8", "paid")
    assert u.cost_usd == pytest.approx((1_000 * 5 + 100 * 25) / M)

    g = GeminiLLMProvider(api_key="test", model="gemini-2.5-flash")
    u = g._record_usage(SimpleNamespace(usage_metadata=SimpleNamespace(
        prompt_token_count=1_000, candidates_token_count=50, thoughts_token_count=150,
        cached_content_token_count=0)), 0.0)
    assert (u.provider, u.billing) == ("gemini", "paid")
    assert u.cost_usd == pytest.approx((1_000 * 0.30 + 200 * 2.50) / M)

    o = OllamaLLMProvider(host="http://localhost:1", model="gemma3:12b")
    u = o._record_usage(SimpleNamespace(prompt_eval_count=900, eval_count=60), 0.0)
    assert (u.provider, u.billing, u.cost_usd) == ("ollama", "local", 0.0)


# ---------------------------------------------------------------------------
# Levels and forecast
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ratio,expected", [
    (0.0, None), (0.4999, None), (0.5, "notice"), (0.7999, "notice"), (0.8, "warn"), (0.9999, "warn"),
    (1.0, "exceeded"), (3.0, "exceeded"),
])
def test_levels(ratio, expected):
    from app.services.budget import level
    assert level(ratio) == expected


def test_month_end_and_forecast():
    from app.services.budget import forecast, month_end

    assert month_end(datetime(2026, 12, 12, 9)) == datetime(2027, 1, 1)
    assert month_end(datetime(2026, 2, 28, 23)) == datetime(2026, 3, 1)
    now = datetime(2026, 12, 11)  # 10 days in
    # $40 in 10 days = $4/day; $60 left of $100 → 15 more days → Dec 26
    assert forecast(40, 100, now) == datetime(2026, 12, 26)
    assert forecast(10, 100, now) is None           # would run out after the month ends
    assert forecast(0, 100, now) is None            # nothing spent
    assert forecast(100, 100, now) is None          # already used up
    assert forecast(40, 100, datetime(2026, 12, 1, 20)) is None  # under a day of data


# ---------------------------------------------------------------------------
# Budgets: local models, warn-only, research
# ---------------------------------------------------------------------------

async def _spend(env, who: str, ws: int, usd: float, billing: str = "paid") -> None:
    from app.models.auth import UsageRecord

    async with env.sf() as db:
        db.add(UsageRecord(user_id=env.users[who], workspace_id=ws, kind="chat", model="m", cost_usd=usd,
                           billing=billing))
        await db.commit()


async def _set_ws(env, ws: int, **fields) -> None:
    from app.models.knowledge_base import KnowledgeBase

    async with env.sf() as db:
        kb = await db.get(KnowledgeBase, ws)
        for k, v in fields.items():
            setattr(kb, k, v)
        await db.commit()


async def _user_budget(env, who: str, usd: float) -> None:
    r = await env.client.patch(f"/api/v1/users/{env.users[who]}", json={"monthly_budget_usd": usd},
                               headers=env.h("admin"))
    assert r.status_code == 200, r.text


async def test_local_workspace_is_never_blocked_by_budget(env, fake_search, use_provider, monkeypatch):
    ws = await _workspace(env, "alice", "local")
    paid_ws = await _workspace(env, "alice", "paid")
    await _user_budget(env, "alice", 1.0)
    await _spend(env, "alice", paid_ws, 1.5)          # used up in another workspace
    r = await env.client.post(f"/api/v1/rag/chat/{paid_ws}/stream", json={"message": "hi"}, headers=env.h("alice"))
    assert r.status_code == 402

    await _set_ws(env, ws, chat_provider="ollama", chat_model="gemma3:12b")
    from app.services import llm as llm_pkg
    monkeypatch.setattr(llm_pkg, "get_chat_provider", lambda kb, *a: FakeProvider([text_turn("free", usage=LLMUsage(
        provider="ollama", model="gemma3:12b", input_tokens=100, output_tokens=10))]))
    r = await env.client.post(f"/api/v1/rag/chat/{ws}/stream", json={"message": "hi"}, headers=env.h("alice"))
    assert r.status_code == 200 and "free" in r.text
    hist = (await env.client.get(f"/api/v1/rag/chat/{ws}/history", headers=env.h("alice"))).json()
    msgs = hist["messages"] if isinstance(hist, dict) else hist
    (answer,) = [m for m in msgs if m["role"] == "assistant"]
    assert answer["usage"]["billing"] == "local" and answer["usage"]["estimated_cost_usd"] == 0.0
    body = (await env.client.get(f"/api/v1/workspaces/{ws}/budget", headers=env.h("alice"))).json()
    assert body["model"]["billing"] == "local" and body["blocked"] is False
    assert body["limits"][0]["level"] == "exceeded"  # still shown, but does not block
    # Deep Research runs on Claude: the used-up budget refuses it before any work
    r = await env.client.post(f"/api/v1/rag/chat/{ws}/stream", json={"message": "hi", "mode": "research"},
                              headers=env.h("alice"))
    assert r.status_code == 402


async def test_budget_set_to_warn_answers_and_warns(env, fake_search, use_provider):
    ws = await _workspace(env, "alice", "warn")
    r = await env.client.put(f"/api/v1/workspaces/{ws}", json={"monthly_budget_usd": 1.0, "budget_action": "warn"},
                             headers=env.h("alice"))
    assert r.status_code == 200 and r.json()["budget_action"] == "warn"
    await _spend(env, "alice", ws, 1.2)
    use_provider(FakeProvider([text_turn("still here", usage=LLMUsage(model="claude-haiku-5-5", input_tokens=10))]))
    r = await env.client.post(f"/api/v1/rag/chat/{ws}/stream", json={"message": "hi"}, headers=env.h("alice"))
    assert r.status_code == 200 and "still here" in r.text and "event: budget" in r.text
    # back to block: refused
    await env.client.put(f"/api/v1/workspaces/{ws}", json={"budget_action": "block"}, headers=env.h("alice"))
    r = await env.client.post(f"/api/v1/rag/chat/{ws}/stream", json={"message": "hi"}, headers=env.h("alice"))
    assert r.status_code == 402
    r = await env.client.put(f"/api/v1/workspaces/{ws}", json={"budget_action": "maybe"}, headers=env.h("alice"))
    assert r.status_code == 422


async def test_user_budget_action_setting(env, monkeypatch, fake_search, use_provider):
    ws = await _workspace(env, "alice", "user-warn")
    await _user_budget(env, "alice", 1.0)
    await _spend(env, "alice", ws, 1.0)
    monkeypatch.setattr(settings, "NEXUSRAG_BUDGET_ACTION", "warn")
    use_provider(FakeProvider([text_turn("ok")]))
    r = await env.client.post(f"/api/v1/rag/chat/{ws}/stream", json={"message": "hi"}, headers=env.h("alice"))
    assert r.status_code == 200
    monkeypatch.setattr(settings, "NEXUSRAG_BUDGET_ACTION", "block")
    r = await env.client.post(f"/api/v1/rag/chat/{ws}/stream", json={"message": "hi"}, headers=env.h("alice"))
    assert r.status_code == 402


# ---------------------------------------------------------------------------
# The chat-screen budget endpoint
# ---------------------------------------------------------------------------

async def test_budget_endpoint_levels_and_privacy(env):
    ws = await _workspace(env, "alice", "endpoint")
    await env.client.post(f"/api/v1/workspaces/{ws}/members", json={"email": BOB[0], "role": "viewer"},
                          headers=env.h("alice"))
    # no budgets: nothing to show, model of the server default (gemini in tests)
    body = (await env.client.get(f"/api/v1/workspaces/{ws}/budget", headers=env.h("bob"))).json()
    assert body["limits"] == [] and body["blocked"] is False
    assert body["model"] == {"provider": "gemini", "model": settings.LLM_MODEL_FAST, "billing": "paid",
                             "price": pricing.describe("gemini", settings.LLM_MODEL_FAST)["price"]}
    assert body["thresholds"] == {"notice": 0.5, "warn": 0.8}
    assert body["resets_at"].endswith("Z")

    await env.client.put(f"/api/v1/workspaces/{ws}", json={"monthly_budget_usd": 10.0}, headers=env.h("alice"))
    await _user_budget(env, "bob", 2.0)
    await _spend(env, "alice", ws, 5.5)
    await _spend(env, "bob", ws, 1.7)
    await _spend(env, "bob", ws, 0.0, billing="unpriced")
    await _spend(env, "alice", ws, 0.0, billing="mixed")

    owner = (await env.client.get(f"/api/v1/workspaces/{ws}/budget", headers=env.h("alice"))).json()
    (w,) = owner["limits"]
    assert (w["scope"], w["spent_usd"], w["limit_usd"], w["level"]) == ("workspace", 7.2, 10.0, "notice")
    assert owner["unpriced_requests"] == 2  # owner: the whole workspace

    member = (await env.client.get(f"/api/v1/workspaces/{ws}/budget", headers=env.h("bob"))).json()
    by = {x["scope"]: x for x in member["limits"]}
    assert by["user"]["spent_usd"] == 1.7 and by["user"]["level"] == "warn"
    assert by["workspace"]["spent_usd"] is None and by["workspace"]["limit_usd"] is None
    assert by["workspace"]["ratio"] == pytest.approx(0.72) and by["workspace"]["level"] == "notice"
    assert member["unpriced_requests"] == 1  # a member: only their own

    # outsiders get nothing
    other = await _workspace(env, "bob", "other")
    r = await env.client.get(f"/api/v1/workspaces/{other}/budget", headers=env.h("alice"))
    assert r.status_code in (403, 404)


async def test_budget_endpoint_follows_workspace_model(env, monkeypatch):
    ws = await _workspace(env, "alice", "models")
    for provider, model, kind in (("ollama", "gemma3:12b", "local"), ("gemini", "gemini-3.8-flash", "unpriced"),
                                  ("anthropic", "claude-opus-5-5", "paid")):
        await _set_ws(env, ws, chat_provider=provider, chat_model=model)
        m = (await env.client.get(f"/api/v1/workspaces/{ws}/budget", headers=env.h("alice"))).json()["model"]
        assert (m["provider"], m["model"], m["billing"]) == (provider, model, kind)
    _prices(monkeypatch, '{"claude-opus-5-5": "local"}')
    m = (await env.client.get(f"/api/v1/workspaces/{ws}/budget", headers=env.h("alice"))).json()["model"]
    assert m["billing"] == "local" and m["price"] is None


# ---------------------------------------------------------------------------
# Usage on answers, reports, stopped turns, ingestion
# ---------------------------------------------------------------------------

async def test_answer_keeps_its_usage(env, fake_search, use_provider):
    from app.models.auth import UsageRecord

    ws = await _workspace(env, "alice", "answer-usage")
    use_provider(FakeProvider([text_turn("answer", usage=LLMUsage(
        model="claude-sonnet-5-5", input_tokens=12_000, output_tokens=800, cache_read_tokens=3_000))]))
    r = await env.client.post(f"/api/v1/rag/chat/{ws}/stream", json={"message": "q"}, headers=env.h("alice"))
    assert r.status_code == 200
    expected = round((12_000 * 2 + 800 * 10 + 3_000 * 0.1) / M, 6)
    hist = (await env.client.get(f"/api/v1/rag/chat/{ws}/history", headers=env.h("alice"))).json()
    msgs = hist["messages"] if isinstance(hist, dict) else hist
    (answer,) = [m for m in msgs if m["role"] == "assistant"]
    assert answer["usage"]["billing"] == "paid" and answer["usage"]["estimated_cost_usd"] == pytest.approx(expected)
    assert answer["usage"]["input_tokens"] == 12_000
    (user_msg,) = [m for m in msgs if m["role"] == "user"]
    assert user_msg.get("usage") is None
    async with env.sf() as db:
        (row,) = (await db.execute(select(UsageRecord).where(UsageRecord.workspace_id == ws))).scalars().all()
    assert row.cost_usd == pytest.approx(expected) and row.billing == "paid" and row.note is None

    report = (await env.client.get(f"/api/v1/workspaces/{ws}/usage", headers=env.h("alice"))).json()
    assert report["by_kind"]["chat"]["requests"] == 1 and report["unpriced_requests"] == 0
    assert report["by_model"][0]["billing"] == "paid"


def _haiku_60k():
    """One Haiku 5.5 request below its 100K tier; two of them summed are above it."""
    return LLMUsage(model="claude-haiku-5-5", input_tokens=60_000)


async def _answer_usage(env, ws):
    hist = (await env.client.get(f"/api/v1/rag/chat/{ws}/history", headers=env.h("alice"))).json()
    msgs = hist["messages"] if isinstance(hist, dict) else hist
    (answer,) = [m for m in msgs if m["role"] == "assistant"]
    return answer["usage"]


@pytest.mark.parametrize("path", ["tool loop", "fallback after an empty turn"])
async def test_each_request_of_a_turn_is_priced_on_its_own(env, fake_search, use_provider, path):
    """A turn with two model requests costs the sum of two requests, never one
    request of the summed size (which would cross Haiku's price tier)."""
    from conftest import tool_turn
    from app.services.llm.types import StreamChunk

    ws = await _workspace(env, "alice", f"two-requests-{path.split()[0]}")
    if path == "tool loop":
        first = tool_turn("revenue")
        first.insert(-1, StreamChunk(type="usage", usage=_haiku_60k()))
    else:
        first = [StreamChunk(type="usage", usage=_haiku_60k()), StreamChunk(type="turn_end", assistant_turn=None)]
    use_provider(FakeProvider([first, text_turn("answer", usage=_haiku_60k())]))
    r = await env.client.post(f"/api/v1/rag/chat/{ws}/stream", json={"message": "q"}, headers=env.h("alice"))
    assert r.status_code == 200
    usage = await _answer_usage(env, ws)
    assert usage["input_tokens"] == 120_000
    assert usage["billing"] == "paid"
    assert usage["estimated_cost_usd"] == pytest.approx(2 * 60_000 * 0.10 / M)


async def test_stopped_turn_is_charged_for_finished_requests(env, fake_search, monkeypatch):
    """The client goes away after the first model request: its tokens are
    still charged (marked "stopped"), and no answer is stored."""
    import app.api.chat_agent as ca
    from app.models.auth import UsageRecord

    ws = await _workspace(env, "alice", "stopped")
    first = LLMUsage(model="claude-sonnet-5-5", input_tokens=5_000, output_tokens=300)

    async def agent(**kw):
        sink = kw["usage_sink"]
        sink.add(price_request(first))
        yield {"event": "token", "data": {"text": "partial"}}
        raise RuntimeError("client went away")

    monkeypatch.setattr(ca, "agent_chat_stream", agent)
    r = await env.client.post(f"/api/v1/rag/chat/{ws}/stream", json={"message": "q"}, headers=env.h("alice"))
    assert r.status_code == 200
    async with env.sf() as db:
        rows = (await db.execute(select(UsageRecord).where(UsageRecord.workspace_id == ws))).scalars().all()
    (row,) = rows
    assert row.note == "stopped" and row.input_tokens == 5_000
    assert row.cost_usd == pytest.approx((5_000 * 2 + 300 * 10) / M)


async def test_turn_without_model_calls_is_not_charged(env, fake_search, monkeypatch):
    import app.api.chat_agent as ca
    from app.models.auth import UsageRecord

    ws = await _workspace(env, "alice", "no-calls")

    async def agent(**kw):
        raise RuntimeError("failed before any request")
        yield  # pragma: no cover

    monkeypatch.setattr(ca, "agent_chat_stream", agent)
    await env.client.post(f"/api/v1/rag/chat/{ws}/stream", json={"message": "q"}, headers=env.h("alice"))
    async with env.sf() as db:
        assert (await db.execute(select(UsageRecord).where(UsageRecord.workspace_id == ws))).scalars().all() == []


async def test_research_that_fails_while_writing_is_charged_for_plan_and_workers(env, fake_search, research_on):
    """The report never comes: the plan and the finished workers are charged."""
    from test_multi_user import _doc
    from test_research import Orchestrator, Worker
    from app.models.auth import UsageRecord

    class Broken(Orchestrator):
        async def astream(self, messages, **kw):
            raise RuntimeError("writer down")
            yield  # pragma: no cover

    ws = await _workspace(env, "alice", "research-stop")
    doc = await _doc(env, ws, "alice", text="annual report")
    plan = {"objective": "o", "language": "English", "report_outline": ["A"], "tasks": [
        {"question": "Revenue?", "kind": "documents", "document_ids": [doc], "rationale": ""},
        {"question": "Costs?", "kind": "documents", "document_ids": [doc], "rationale": ""}]}
    research_on(Broken(plan), Worker())
    r = await env.client.post(f"/api/v1/rag/chat/{ws}/stream", headers=env.h("alice"), json={
        "message": "brief", "mode": "research", "research_depth": "quick"})
    assert r.status_code == 200 and "event: error" in r.text
    async with env.sf() as db:
        (row,) = (await db.execute(select(UsageRecord).where(UsageRecord.workspace_id == ws))).scalars().all()
    plan_usd = (2000 * 2 + 500 * 10) / M
    worker_usd = (1000 * 0.10 + 100 * 0.50) / M
    assert (row.kind, row.note) == ("research", "stopped")
    assert row.cost_usd == pytest.approx(plan_usd + 2 * worker_usd)


async def test_ingestion_is_charged_to_uploader_and_workspace(env, monkeypatch):
    from app.models.auth import UsageRecord
    from app.models.document import Document, DocumentStatus
    from app.models.ingestion_job import IngestionJob
    from app.services import ingestion_queue as iq
    from app.services.llm.usage import record_usage as rec

    ws = await _workspace(env, "alice", "ingest")
    calls = {"n": 0}

    class Rag:
        async def process_document(self, document_id, path):
            calls["n"] += 1
            rec(LLMUsage(provider="anthropic", model="claude-haiku-5-5", input_tokens=40_000, output_tokens=2_000))
            rec(LLMUsage(provider="ollama", model="gemma3", input_tokens=9_000, output_tokens=100))
            if calls["n"] == 1:
                raise RuntimeError("parser crashed")

        async def delete_document(self, document_id):
            return None

    monkeypatch.setattr("app.services.rag_service.get_rag_service", lambda *a, **k: Rag())
    monkeypatch.setattr(iq, "upload_path", lambda name: SimpleNamespace(exists=lambda: True, __str__=lambda s: name))
    async with env.sf() as db:
        doc = Document(workspace_id=ws, filename="x.md", original_filename="x.md", file_type="md", file_size=1,
                       status=DocumentStatus.PENDING, uploaded_by=env.users["alice"])
        db.add(doc)
        await db.commit()
        job = IngestionJob(document_id=doc.id, workspace_id=ws, kind="ingest", attempts=1)
        db.add(job)
        await db.commit()
        await db.refresh(job)
        db.expunge(job)  # like the worker: the claimed job is not in the processing session
    async with env.sf() as db:
        with pytest.raises(RuntimeError):
            await iq.process_ingestion_job(job, db)
    job.attempts = 2
    async with env.sf() as db:
        out = await iq.process_ingestion_job(job, db)
    assert out["billing"] == "paid"
    async with env.sf() as db:
        rows = (await db.execute(select(UsageRecord).where(UsageRecord.workspace_id == ws)
                                 .order_by(UsageRecord.id))).scalars().all()
    assert [r.kind for r in rows] == ["ingest", "ingest"]
    assert all(r.user_id == env.users["alice"] for r in rows)
    assert rows[0].note.endswith("attempt 1, failed") and rows[1].note.endswith("attempt 2")
    each = (40_000 * 0.10 + 2_000 * 0.50) / M  # the local part is free
    assert [r.cost_usd for r in rows] == [pytest.approx(each), pytest.approx(each)]
    assert rows[1].input_tokens == 49_000


async def test_ingestion_without_model_calls_is_not_charged(env, monkeypatch):
    from app.models.auth import UsageRecord
    from app.models.document import Document, DocumentStatus
    from app.models.ingestion_job import IngestionJob
    from app.services import ingestion_queue as iq

    ws = await _workspace(env, "alice", "ingest-free")

    class Rag:
        async def process_document(self, document_id, path):
            return None

    monkeypatch.setattr("app.services.rag_service.get_rag_service", lambda *a, **k: Rag())
    monkeypatch.setattr(iq, "upload_path", lambda name: SimpleNamespace(exists=lambda: True))
    async with env.sf() as db:
        doc = Document(workspace_id=ws, filename="y.md", original_filename="y.md", file_type="md", file_size=1,
                       status=DocumentStatus.PENDING, uploaded_by=env.users["alice"])
        db.add(doc)
        await db.commit()
        job = IngestionJob(document_id=doc.id, workspace_id=ws, kind="ingest", attempts=1)
        db.add(job)
        await db.commit()
        await iq.process_ingestion_job(job, db)
        assert (await db.execute(select(UsageRecord).where(UsageRecord.workspace_id == ws))).scalars().all() == []


def test_stream_chunk_usage_unclassified_is_priced_in_turn_total():
    """A usage chunk that skipped record_usage is still classified in the
    turn total (the chat adds price_request(chunk.usage))."""
    chunk = StreamChunk(type="usage", usage=LLMUsage(model="claude-sonnet-5-5", input_tokens=100))
    total = LLMUsage()
    total.add(price_request(chunk.usage))
    assert total.billing == "paid" and total.cost_usd > 0


# ---------------------------------------------------------------------------
# Local speed: time spent writing, without reading the prompt (U4 live check:
# a 1.5B model on CPU showed "≈0 tok/s" because prefill dominated)
# ---------------------------------------------------------------------------

def test_ollama_reports_the_time_spent_writing():
    from app.services.llm.ollama import OllamaLLMProvider
    o = OllamaLLMProvider(host="http://localhost:1", model="qwen2.5:1.5b")
    u = o._record_usage(SimpleNamespace(prompt_eval_count=3_275, eval_count=21, eval_duration=4_200_000_000), 0.0)
    assert (u.gen_tokens, u.gen_ms) == (21, 4_200)
    # no duration, or nothing written: nothing to measure
    u = o._record_usage(SimpleNamespace(prompt_eval_count=10, eval_count=21), 0.0)
    assert (u.gen_tokens, u.gen_ms) == (0, 0)
    u = o._record_usage(SimpleNamespace(prompt_eval_count=10, eval_count=0, eval_duration=5_000_000), 0.0)
    assert (u.gen_tokens, u.gen_ms) == (0, 0)
    # a very short write still counts as at least 1 ms
    u = o._record_usage(SimpleNamespace(prompt_eval_count=10, eval_count=1, eval_duration=200_000), 0.0)
    assert u.gen_ms == 1


def test_generation_time_adds_up_and_reaches_the_answer():
    from app.services.llm.usage import usage_to_dict
    total = LLMUsage()
    total.add(LLMUsage(provider="ollama", model="m", output_tokens=20, gen_tokens=20, gen_ms=4_000))
    total.add(LLMUsage(provider="ollama", model="m", output_tokens=30, gen_tokens=30, gen_ms=6_000))
    total.add(LLMUsage(provider="ollama", model="m", output_tokens=5))  # not timed
    assert (total.gen_tokens, total.gen_ms) == (50, 10_000)
    assert usage_to_dict(total)["generation"] == {"tokens": 50, "ms": 10_000}
    assert "generation" not in usage_to_dict(LLMUsage(provider="anthropic", model="claude-sonnet-5-5", output_tokens=5))
