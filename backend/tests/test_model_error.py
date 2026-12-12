"""A request the provider rejects (a retired model, a bad key) is reported as
a model failure with the provider's reason, never as "not found in your
documents" (U4 live check)."""
from __future__ import annotations

import pytest

from conftest import FakeProvider, run_agent, text_turn, tool_turn
from test_multi_user import _workspace, env  # noqa: F401  (fixture)
from app.api.chat_agent import provider_reason
from app.services.llm.types import LLMUsage, StreamChunk

RETIRED = ("Error code: 404 - {'type': 'error', 'error': {'type': 'not_found_error', 'message': "
           "'model: claude-sonnet-4-5 was not found. It was retired on 2026-11-30. See "
           "https://platform.claude.com/docs/en/about-claude/model-deprecations'}, 'request_id': 'req_1'}")


def error_turn(text: str = RETIRED) -> list[StreamChunk]:
    """What the Claude and Gemini providers yield when the API call fails."""
    return [StreamChunk(type="error", text=text[:500]), StreamChunk(type="text", text="")]


# ---------------------------------------------------------------------------
# The reason shown to the user
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw,reason", [
    (RETIRED, "model: claude-sonnet-4-5 was not found. It was retired on 2026-11-30."),
    ('Error code: 401 - {"type":"error","error":{"type":"authentication_error","message":"invalid x-api-key"}}',
     "invalid x-api-key."),
    ("Error code: 529 - {'error': {'message': \"Overloaded, it's busy\"}}", "Overloaded, it's busy."),
    ("Connection refused", "Connection refused."),
    ("model 'qwen9' not found (status code: 404)", "model 'qwen9' not found (status code: 404)."),
    ("Rate limited. Visit https://example.com/limits", "Rate limited."),
    ("", "the provider returned an error."),
    ("   ", "the provider returned an error."),
    ("Already a sentence.", "Already a sentence."),
])
def test_provider_reason(raw, reason):
    assert provider_reason(raw) == reason


def test_a_long_reason_is_cut():
    out = provider_reason("x" * 900)
    assert len(out) == 240 and out.endswith("…")


# ---------------------------------------------------------------------------
# The agent
# ---------------------------------------------------------------------------

async def test_a_rejected_request_is_reported_as_a_model_failure(use_provider, fake_search):
    provider = use_provider(FakeProvider([error_turn()]))
    done = (await run_agent("What does the handbook say about on-call?"))["complete"][0]
    assert done["answer"] == ("The model could not answer: model: claude-sonnet-4-5 was not found. "
                              "It was retired on 2026-11-30.")
    failure = done["model_error"]
    assert failure["message"].startswith("model: claude-sonnet-4-5 was not found")
    assert failure["provider"] == "fake" and failure["model"]
    # The same request would fail again: no retry, and no search for a
    # fallback answer that would end as "not found in your documents".
    assert len(provider.calls) == 1
    assert fake_search.queries == [] and done["searched"] == []


async def test_the_model_named_is_the_workspace_model(use_provider, fake_search):
    class Retired(FakeProvider):
        name = "anthropic"
        _model = "claude-sonnet-4-5"

    use_provider(Retired([error_turn()]))
    failure = (await run_agent("q"))["complete"][0]["model_error"]
    assert (failure["provider"], failure["model"]) == ("anthropic", "claude-sonnet-4-5")


async def test_an_answer_is_not_a_failure(use_provider, fake_search):
    use_provider(FakeProvider([text_turn("Fine.")]))
    done = (await run_agent("q"))["complete"][0]
    assert done["answer"] == "Fine." and done["model_error"] is None


async def test_an_empty_answer_without_an_error_keeps_the_fallback(use_provider, fake_search):
    """Small local models sometimes say nothing: that is not a provider error,
    so the agent still searches and asks again."""
    provider = use_provider(FakeProvider([text_turn(""), text_turn("From the documents.")]))
    done = (await run_agent("q"))["complete"][0]
    assert done["answer"] == "From the documents." and done["model_error"] is None
    assert len(provider.calls) == 2 and fake_search.queries


async def test_a_failure_after_a_search_still_tries_to_answer_from_it(use_provider, fake_search):
    """The documents were read before the request failed: one more request
    that only has to write the answer is worth it."""
    provider = use_provider(FakeProvider([tool_turn("on-call"), error_turn(), text_turn("Weekly rotation.")]))
    done = (await run_agent("q"))["complete"][0]
    assert done["answer"] == "Weekly rotation." and done["model_error"] is None
    assert len(provider.calls) == 3


async def test_a_failing_retry_reports_its_own_reason(use_provider, fake_search):
    use_provider(FakeProvider([tool_turn("on-call"), error_turn("first failure"),
                               error_turn("Error code: 529 - {'error': {'message': 'Overloaded'}}")]))
    done = (await run_agent("q"))["complete"][0]
    assert done["model_error"]["message"] == "Overloaded."
    assert done["answer"] == "The model could not answer: Overloaded."


async def test_a_failure_then_an_answer_in_the_tool_loop_is_an_answer(use_provider, fake_search):
    """An error that a later request of the turn recovers from is not shown."""
    provider = use_provider(FakeProvider([tool_turn("on-call"), text_turn("Weekly.")]))
    provider.script.insert(0, [StreamChunk(type="error", text="transient"),
                               *tool_turn("on-call", call_id="c0")])
    done = (await run_agent("q"))["complete"][0]
    assert done["answer"] == "Weekly." and done["model_error"] is None


async def test_a_failure_is_stored_without_a_not_found_notice(env, fake_search, use_provider):
    ws = await _workspace(env, "alice", "model-error")
    use_provider(FakeProvider([error_turn()]))
    r = await env.client.post(f"/api/v1/rag/chat/{ws}/stream", json={"message": "q"}, headers=env.h("alice"))
    assert r.status_code == 200
    assert '"model_error"' in r.text
    hist = (await env.client.get(f"/api/v1/rag/chat/{ws}/history", headers=env.h("alice"))).json()
    msgs = hist["messages"] if isinstance(hist, dict) else hist
    (answer,) = [m for m in msgs if m["role"] == "assistant"]
    prov = answer["provenance"]
    assert prov["model_error"]["message"].startswith("model: claude-sonnet-4-5 was not found")
    assert "not_found" not in prov and prov["traces"] == []
    assert answer["content"].startswith("The model could not answer:")


# ---------------------------------------------------------------------------
# Ollama says why too
# ---------------------------------------------------------------------------

async def test_ollama_stream_failure_yields_the_reason(monkeypatch):
    import ollama
    from app.services.llm.ollama import OllamaLLMProvider

    class Down:
        def __init__(self, host=None):
            pass

        async def chat(self, **kwargs):
            raise ConnectionError("model 'qwen9' not found (status code: 404)")

    monkeypatch.setattr(ollama, "AsyncClient", Down)
    p = OllamaLLMProvider(host="http://localhost:1", model="qwen9")
    chunks = [c async for c in p.astream([], tools=None)]
    kinds = [c.type for c in chunks]
    assert kinds[0] == "error" and "qwen9" in chunks[0].text
    assert "usage" not in kinds and kinds[-1] == "turn_end"
    assert not isinstance(getattr(chunks[0], "usage", None), LLMUsage)
