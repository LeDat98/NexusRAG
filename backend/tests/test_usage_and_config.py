"""Usage accounting and settings helpers."""
from __future__ import annotations

import asyncio

import pytest

from app.core.config import Settings
from app.services.llm import usage as usage_mod
from app.services.llm.types import LLMUsage
from app.services.llm.usage import estimate_cost_usd, record_usage, track_usage


@pytest.fixture(autouse=True)
def _clean_totals():
    usage_mod.reset_totals()
    yield
    usage_mod.reset_totals()


def test_track_usage_nested_scopes():
    with track_usage() as outer:
        record_usage(LLMUsage(model="m", input_tokens=10, output_tokens=1))
        with track_usage() as inner:
            record_usage(LLMUsage(model="m", input_tokens=5, output_tokens=2))
    record_usage(LLMUsage(model="m", input_tokens=100))  # outside any scope

    assert (outer.input_tokens, outer.output_tokens) == (15, 3)
    assert (inner.input_tokens, inner.output_tokens) == (5, 2)
    (totals,) = usage_mod.get_totals()
    assert totals["input_tokens"] == 115


async def test_track_usage_is_isolated_between_tasks():
    async def work(n):
        with track_usage() as u:
            for _ in range(n):
                await asyncio.sleep(0)
                record_usage(LLMUsage(model="m", input_tokens=1))
        return u.input_tokens

    assert await asyncio.gather(work(3), work(7)) == [3, 7]


def test_cost_estimate():
    u = LLMUsage(model="claude-sonnet-5-5", input_tokens=1_000_000, output_tokens=100_000,
                 cache_read_tokens=1_000_000)
    # 1M in * $2 + 1M cache read * $0.10 + 100K out * $10
    assert estimate_cost_usd(u) == pytest.approx(2.0 + 0.1 + 1.0)
    fable = LLMUsage(model="claude-fable-5-2", input_tokens=1_000_000, output_tokens=100_000,
                     cache_read_tokens=1_000_000, cache_write_tokens=1_000_000)
    # $8 in + $0.20 cache read + $10 cache write (1.25x) + 100K out * $40
    assert estimate_cost_usd(fable) == pytest.approx(8.0 + 0.2 + 10.0 + 4.0)
    haiku = LLMUsage(model="claude-haiku-5-5", cache_read_tokens=50_000)
    assert estimate_cost_usd(haiku) == pytest.approx(50_000 * 0.01 / 1e6)  # $0.01 under 100K prompt tokens
    assert estimate_cost_usd(LLMUsage(model="gemma3:12b", input_tokens=10)) is None


@pytest.mark.parametrize("provider,expected", [
    ("gemini", "gemini-x"), ("ollama", "gemma-x"), ("anthropic", "claude-x"), ("ANTHROPIC", "claude-x"),
])
def test_active_llm_model(provider, expected):
    s = Settings(LLM_PROVIDER=provider, LLM_MODEL_FAST="gemini-x",
                 OLLAMA_MODEL="gemma-x", ANTHROPIC_MODEL="claude-x")
    assert s.active_llm_model == expected


def test_provider_factory_anthropic(monkeypatch):
    from app.core import config
    from app.services import llm

    monkeypatch.setattr(config.settings, "LLM_PROVIDER", "anthropic")
    monkeypatch.setattr(config.settings, "ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(config.settings, "ANTHROPIC_MODEL", "claude-haiku-5-5")
    llm.get_llm_provider.cache_clear()
    try:
        provider = llm.get_llm_provider()
        assert provider.name == "anthropic"
        assert provider._model == "claude-haiku-5-5"
        assert provider.keep_system_prompt_in_tool_loop is True
    finally:
        llm.get_llm_provider.cache_clear()


def test_provider_factory_requires_key(monkeypatch):
    from app.core import config
    from app.services import llm

    monkeypatch.setattr(config.settings, "LLM_PROVIDER", "anthropic")
    monkeypatch.setattr(config.settings, "ANTHROPIC_API_KEY", "")
    llm.get_llm_provider.cache_clear()
    try:
        with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
            llm.get_llm_provider()
    finally:
        llm.get_llm_provider.cache_clear()


def test_usage_endpoint():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.config import router

    app = FastAPI()
    app.include_router(router)
    record_usage(LLMUsage(model="claude-haiku-5-5", input_tokens=80_000, output_tokens=0))

    body = TestClient(app).get("/config/usage").json()
    (row,) = body["models"]
    assert row["model"] == "claude-haiku-5-5"
    assert row["input_tokens"] == 80_000
    assert row["estimated_cost_usd"] == pytest.approx(0.008)
    assert row["billing"] == "paid"
