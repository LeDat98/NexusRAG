"""Provider request/response mapping, with the vendor SDK clients faked."""
from __future__ import annotations

import base64
from types import SimpleNamespace as NS

import pytest

from app.services.llm.types import LLMImagePart, LLMMessage, ToolSpec
from app.services.llm.usage import track_usage

TOOL = ToolSpec(
    name="search_documents",
    description="Search.",
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "tags": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["query"],
    },
)
IMG = LLMImagePart(data=b"\x89PNGdata", mime_type="image/png")


async def drain(agen):
    return [c async for c in agen]


# ---------------------------------------------------------------------------
# Anthropic
# ---------------------------------------------------------------------------

from app.services.llm.anthropic import (  # noqa: E402
    REFUSAL_MESSAGE,
    AnthropicLLMProvider,
    build_tool_result_message,
    to_anthropic_tools,
)


def claude(model="claude-sonnet-5-5", **kw) -> AnthropicLLMProvider:
    return AnthropicLLMProvider(api_key="test", model=model, **kw)


class FakeClaudeStream:
    """Async context manager + iterator mimicking ``messages.stream``."""

    def __init__(self, events, final):
        self.events, self.final = events, final

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def __aiter__(self):
        async def gen():
            for e in self.events:
                yield e
        return gen()

    async def get_final_message(self):
        return self.final


def install_claude_stream(provider, events, final):
    captured = {}

    def stream(**params):
        captured.update(params)
        return FakeClaudeStream(events, final)

    messages_ns = NS(stream=stream)
    provider._aclient = NS(messages=messages_ns, beta=NS(messages=messages_ns))
    return captured


def claude_message(content, stop_reason="end_turn"):
    return NS(
        content=content, stop_reason=stop_reason, model="claude-sonnet-5-5",
        stop_details=None,
        usage=NS(input_tokens=1200, output_tokens=80,
                 cache_read_input_tokens=1000, cache_creation_input_tokens=0),
    )


def test_claude_message_mapping():
    system, msgs = AnthropicLLMProvider._to_messages([
        LLMMessage(role="assistant", content="dangling"),   # dropped: must start with user
        LLMMessage(role="system", content="KG rules"),
        LLMMessage(role="user", content="look", images=[IMG]),
        LLMMessage(role="assistant", content=""),            # empty assistant dropped
        LLMMessage(role="user", content="next"),
    ], system_prompt="BASE")

    assert system == "BASE\n\nKG rules"
    assert msgs[0]["role"] == "user"
    image, text = msgs[0]["content"]
    assert image["source"]["data"] == base64.standard_b64encode(IMG.data).decode()
    assert text == {"type": "text", "text": "look"}
    assert [m["role"] for m in msgs] == ["user", "user"]


def test_claude_request_params():
    p = claude("claude-haiku-5-5")._request_params(
        [LLMMessage(role="user", content="hi")], max_tokens=100, system_prompt=None, think=False,
    )
    assert "temperature" not in p
    assert p["thinking"] == {"type": "adaptive"}
    assert p["output_config"] == {"effort": "low"}
    assert "betas" not in p and "fallbacks" not in p       # Haiku: no server fallback

    p = claude("claude-sonnet-5-5", effort="xhigh")._request_params(
        [LLMMessage(role="user", content="hi")], max_tokens=100, system_prompt="S",
        think=True, tools=[TOOL],
    )
    assert p["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert p["output_config"] == {"effort": "xhigh"}
    assert p["fallbacks"] == "default" and p["betas"]
    assert p["tool_choice"] == {"type": "auto", "disable_parallel_tool_use": True}  # single tool
    multi = claude("claude-sonnet-5-5")._request_params(
        [LLMMessage(role="user", content="hi")], max_tokens=100, system_prompt=None,
        think=False, tools=[TOOL, TOOL],
    )
    assert multi["tool_choice"] == {"type": "auto"}  # several tools: parallel calls allowed
    assert p["tools"][0]["input_schema"]["additionalProperties"] is False
    assert p["system"] == [{"type": "text", "text": "S", "cache_control": {"type": "ephemeral"}}]


def test_claude_invalid_effort_falls_back_to_high():
    assert claude(effort="turbo")._effort == "high"


def test_to_anthropic_tools_does_not_mutate_spec():
    tools = to_anthropic_tools([TOOL])
    assert tools[0]["strict"] is True
    assert "additionalProperties" not in TOOL.parameters


def test_claude_tool_result_message_answers_every_id():
    msg = build_tool_result_message(["a", "b"], "RESULT", [IMG])
    first, second = msg["content"]
    assert first["tool_use_id"] == "a"
    assert first["content"][0] == {"type": "text", "text": "RESULT"}
    assert first["content"][1]["type"] == "image"
    assert second["tool_use_id"] == "b"


async def test_claude_astream_tool_call():
    p = claude()
    tool_use = NS(type="tool_use", id="toolu_1", name="search_documents", input={"query": "x"})
    final = claude_message(
        [NS(type="thinking", thinking="hmm"), NS(type="text", text="Let me look."), tool_use],
        stop_reason="tool_use",
    )
    events = [
        NS(type="content_block_delta", delta=NS(type="thinking_delta", thinking="hmm")),
        NS(type="content_block_delta", delta=NS(type="text_delta", text="Let me look.")),
    ]
    captured = install_claude_stream(p, events, final)

    with track_usage() as usage:
        chunks = await drain(p.astream([LLMMessage(role="user", content="q")], tools=[TOOL]))

    types_ = [c.type for c in chunks]
    assert types_ == ["thinking", "text", "usage", "function_call", "turn_end"]
    fc = chunks[3].function_call
    assert fc == {"name": "search_documents", "args": {"query": "x"}, "id": "toolu_1"}
    turn = chunks[4].assistant_turn
    assert turn["role"] == "assistant" and turn["content"] == final.content
    assert captured["tools"][0]["name"] == "search_documents"
    assert usage.input_tokens == 1200 and usage.cache_read_tokens == 1000

    # build_tool_turn replays the content unchanged + tool_result
    msgs = p.build_tool_turn(turn, [fc], "RESULT", [IMG])
    assert msgs[0]._raw_provider_content is turn
    assert msgs[1]._raw_provider_content["content"][0]["tool_use_id"] == "toolu_1"


async def test_claude_astream_refusal():
    p = claude()
    install_claude_stream(p, [], claude_message([], stop_reason="refusal"))
    chunks = await drain(p.astream([LLMMessage(role="user", content="q")]))
    assert [c.type for c in chunks] == ["usage", "text"]
    assert chunks[-1].text == REFUSAL_MESSAGE


async def test_claude_truncated_tool_call_is_not_run():
    p = claude()
    tool_use = NS(type="tool_use", id="t", name="search_documents", input={"query": "x"})
    install_claude_stream(p, [], claude_message([tool_use], stop_reason="max_tokens"))
    chunks = await drain(p.astream([LLMMessage(role="user", content="q")], tools=[TOOL]))
    assert "function_call" not in [c.type for c in chunks]


def test_claude_fallback_echo_rule():
    c = [NS(type="thinking"), NS(type="text", text="a"), NS(type="tool_use"),
         NS(type="fallback"), NS(type="thinking", thinking="t"), NS(type="text", text="b")]
    echo = AnthropicLLMProvider._echoable_content(c)
    assert [b.type for b in echo] == ["text", "fallback", "thinking", "text"]
    assert AnthropicLLMProvider._extract(NS(content=c)) == ("b", "t")


def test_claude_build_tool_turn_without_ids_uses_text_fallback():
    msgs = claude().build_tool_turn(None, [{"name": "search_documents", "args": {"query": "q"}}], "R")
    assert msgs[0].content.startswith("[Called search_documents(")
    assert msgs[1].content == "R"


# ---------------------------------------------------------------------------
# Gemini
# ---------------------------------------------------------------------------

from google.genai import types as gtypes  # noqa: E402

from app.services.llm.gemini import GeminiLLMProvider, to_gemini_tools  # noqa: E402


def test_gemini_tool_conversion():
    (tool,) = to_gemini_tools([TOOL])
    decl = tool.function_declarations[0]
    assert decl.name == "search_documents"
    params = decl.parameters
    assert params.type == gtypes.Type.OBJECT
    assert params.properties["query"].type == gtypes.Type.STRING
    assert params.properties["tags"].items.type == gtypes.Type.STRING
    assert params.required == ["query"]


def test_gemini_native_tools_pass_through():
    native = gtypes.Tool(function_declarations=[])
    assert to_gemini_tools([native]) == [native]


async def test_gemini_astream_emits_turn_end_with_full_content():
    p = GeminiLLMProvider(api_key="test", model="gemini-3.1-flash-lite")
    parts = [
        gtypes.Part(text="thinking...", thought=True),
        gtypes.Part(function_call=gtypes.FunctionCall(name="search_documents", args={"query": "x"})),
    ]
    stream_chunks = [
        NS(candidates=[NS(content=NS(parts=[parts[0]]))], usage_metadata=None),
        NS(candidates=[NS(content=NS(parts=[parts[1]]))],
           usage_metadata=NS(prompt_token_count=500, candidates_token_count=20,
                             thoughts_token_count=30, cached_content_token_count=0)),
    ]
    captured = {}

    async def fake_stream(**kw):
        captured.update(kw)

        async def gen():
            for c in stream_chunks:
                yield c
        return gen()

    p._client = NS(aio=NS(models=NS(generate_content_stream=fake_stream)))
    chunks = await drain(p.astream([LLMMessage(role="user", content="q")], tools=[TOOL], think=True))

    assert [c.type for c in chunks] == ["thinking", "function_call", "usage", "turn_end"]
    assert chunks[1].function_call["args"] == {"query": "x"}
    assert chunks[2].usage.input_tokens == 500 and chunks[2].usage.output_tokens == 50
    turn = chunks[3].assistant_turn
    assert isinstance(turn, gtypes.Content) and len(turn.parts) == 2
    assert captured["config"].tools[0].function_declarations[0].name == "search_documents"
    assert not hasattr(p, "last_response_content")

    msgs = p.build_tool_turn(turn, [chunks[1].function_call], "RESULT", [IMG])
    assert msgs[0]._raw_provider_content is turn
    fr = msgs[1]._raw_provider_content.parts[0].function_response
    assert fr.name == "search_documents" and fr.response == {"result": "RESULT"}
    assert msgs[2].images == [IMG]


# ---------------------------------------------------------------------------
# Ollama
# ---------------------------------------------------------------------------

from app.services.llm.ollama import OllamaLLMProvider, to_ollama_tools  # noqa: E402


def test_ollama_tool_conversion():
    (tool,) = to_ollama_tools([TOOL])
    assert tool["type"] == "function"
    assert tool["function"]["parameters"] == TOOL.parameters


@pytest.fixture
def fake_ollama(monkeypatch):
    import ollama

    state = {"chunks": [], "kwargs": None}

    class FakeAsyncClient:
        def __init__(self, host=None, **kw):
            pass

        async def chat(self, **kwargs):
            state["kwargs"] = kwargs

            async def gen():
                for c in state["chunks"]:
                    yield c
            return gen()

    monkeypatch.setattr(ollama, "AsyncClient", FakeAsyncClient)
    return state


def ollama_chunk(content="", thinking="", tool_calls=None, done=False):
    return NS(
        message=NS(content=content, thinking=thinking, tool_calls=tool_calls),
        done=done, prompt_eval_count=300 if done else None, eval_count=40 if done else None,
    )


async def test_ollama_native_tool_stream(fake_ollama):
    p = OllamaLLMProvider(model="gemma4:e4b")
    p._thinking_supported = False
    call = NS(function=NS(name="search_documents", arguments={"query": "x"}))
    fake_ollama["chunks"] = [
        ollama_chunk(content="ok "),
        ollama_chunk(tool_calls=[call], done=True),
    ]
    chunks = await drain(p.astream([LLMMessage(role="user", content="q")], tools=[TOOL]))

    assert [c.type for c in chunks] == ["text", "function_call", "usage", "turn_end"]
    assert fake_ollama["kwargs"]["tools"][0]["function"]["name"] == "search_documents"
    turn = chunks[-1].assistant_turn
    assert turn["tool_calls"][0]["function"]["name"] == "search_documents"
    assert chunks[2].usage.input_tokens == 300

    msgs = p.build_tool_turn(turn, [chunks[1].function_call], "RESULT", [IMG])
    assert [m.role for m in msgs] == ["assistant", "tool", "user"]
    assert msgs[1]._raw_provider_content == {"role": "tool", "content": "RESULT"}


async def test_ollama_prompt_based_tool_call(fake_ollama):
    p = OllamaLLMProvider(model="gemma3:12b")
    p._thinking_supported = False
    fake_ollama["chunks"] = [
        ollama_chunk(content='<tool_call>{"name": "search_documents", '),
        ollama_chunk(content='"arguments": {"query": "x"}}</tool_call>', done=True),
    ]
    chunks = await drain(p.astream([LLMMessage(role="user", content="q")]))
    calls = [c for c in chunks if c.type == "function_call"]
    assert calls[0].function_call == {"name": "search_documents", "args": {"query": "x"}}
    assert chunks[-1].type == "turn_end" and chunks[-1].assistant_turn is None
    # No native turn → text exchange that keeps user/assistant alternation
    msgs = p.build_tool_turn(None, [calls[0].function_call], "RESULT")
    assert [m.role for m in msgs] == ["assistant", "user"]


# ---------------------------------------------------------------------------
# LiteLLM
# ---------------------------------------------------------------------------

import litellm  # noqa: E402
import numpy as np  # noqa: E402

from app.services.llm.litellm import LiteLLMEmbeddingProvider, LiteLLMProvider  # noqa: E402
from app.services.llm.types import LLMResult, ToolCallResult  # noqa: E402


def lite(model="openai/gpt-4.1-mini", info=None, **kw) -> LiteLLMProvider:
    p = LiteLLMProvider(model=model, **kw)
    if info is not None:
        p._info = info  # skip the capability lookup
    return p


def lite_response(content="Answer.", reasoning=None):
    return NS(
        choices=[NS(message=NS(content=content, reasoning_content=reasoning))],
        usage=NS(prompt_tokens=120, completion_tokens=30, prompt_tokens_details=NS(cached_tokens=100)),
    )


def lite_delta(content=None, reasoning=None, tool_calls=None):
    return NS(choices=[NS(delta=NS(content=content, reasoning_content=reasoning, tool_calls=tool_calls))], usage=None)


def tool_delta(index, id=None, name=None, arguments=None):
    return NS(index=index, id=id, function=NS(name=name, arguments=arguments))


@pytest.fixture
def fake_litellm(monkeypatch):
    state = {"calls": [], "response": lite_response(), "chunks": []}

    def completion(**kwargs):
        state["calls"].append(kwargs)
        return state["response"]

    async def acompletion(**kwargs):
        state["calls"].append(kwargs)
        if kwargs.get("stream"):
            async def gen():
                for c in state["chunks"]:
                    yield c
            return gen()
        return state["response"]

    monkeypatch.setattr(litellm, "completion", completion)
    monkeypatch.setattr(litellm, "acompletion", acompletion)
    return state


def test_litellm_message_mapping():
    raw = {"role": "tool", "tool_call_id": "c1", "content": "r"}
    msgs = LiteLLMProvider._to_messages(
        [
            LLMMessage(role="user", content="look", images=[IMG]),
            LLMMessage(role="tool", _raw_provider_content=raw),
        ],
        system_prompt="sys",
    )
    assert msgs[0] == {"role": "system", "content": "sys"}
    assert msgs[1]["content"][0] == {"type": "text", "text": "look"}
    url = msgs[1]["content"][1]["image_url"]["url"]
    assert url == "data:image/png;base64," + base64.b64encode(IMG.data).decode()
    assert msgs[2] is raw


def test_litellm_complete_params_and_usage(fake_litellm):
    p = lite(info={})
    with track_usage() as usage:
        out = p.complete([LLMMessage(role="user", content="q")], temperature=0.3, max_tokens=50)

    assert out == "Answer."
    call = fake_litellm["calls"][0]
    assert call["model"] == "openai/gpt-4.1-mini" and call["drop_params"] is True
    assert call["temperature"] == 0.3 and call["max_tokens"] == 50
    # Blank key/base are left out so LiteLLM reads the provider's env vars
    assert "api_key" not in call and "api_base" not in call and "reasoning_effort" not in call
    assert usage.input_tokens == 120 and usage.output_tokens == 30 and usage.cache_read_tokens == 100


def test_litellm_forwards_key_base_and_reasoning(fake_litellm):
    fake_litellm["response"] = lite_response(content="42", reasoning="thinking...")
    p = lite("litellm_proxy/smart", info={"supports_reasoning": True},
             api_key="sk-proxy", api_base="http://proxy:4000/", thinking_level="high")
    out = p.complete([LLMMessage(role="user", content="q")], think=True)

    assert out == LLMResult(content="42", thinking="thinking...")
    call = fake_litellm["calls"][0]
    assert call["api_key"] == "sk-proxy" and call["api_base"] == "http://proxy:4000"
    assert call["reasoning_effort"] == "high"


def test_litellm_complete_error_returns_empty(monkeypatch):
    def boom(**kwargs):
        raise litellm.exceptions.AuthenticationError("bad key", llm_provider="openai", model="m")

    monkeypatch.setattr(litellm, "completion", boom)
    assert lite(info={}).complete([LLMMessage(role="user", content="q")]) == ""


async def test_litellm_astream_assembles_tool_calls(fake_litellm):
    fake_litellm["chunks"] = [
        lite_delta(content="Let me look."),
        lite_delta(tool_calls=[tool_delta(0, id="call_a", name="search_documents", arguments='{"que')]),
        lite_delta(tool_calls=[tool_delta(0, arguments='ry": "x"}')]),
        lite_delta(tool_calls=[tool_delta(1, id="call_b", name="calculate", arguments="{}")]),
        NS(choices=[], usage=NS(prompt_tokens=10, completion_tokens=5, prompt_tokens_details=None)),
    ]
    p = lite(info={})
    chunks = await drain(p.astream([LLMMessage(role="user", content="q")], tools=[TOOL]))

    assert [c.type for c in chunks] == ["text", "function_call", "function_call", "usage", "turn_end"]
    call = fake_litellm["calls"][0]
    assert call["stream"] is True and call["stream_options"] == {"include_usage": True}
    assert call["tools"][0]["function"]["name"] == "search_documents"
    assert chunks[1].function_call == {"name": "search_documents", "args": {"query": "x"}, "id": "call_a"}
    turn = chunks[-1].assistant_turn
    assert turn["content"] == "Let me look."
    assert [tc["id"] for tc in turn["tool_calls"]] == ["call_a", "call_b"]

    # Every tool call id is answered, the first with the result
    msgs = p.build_tool_turn(turn, [chunks[1].function_call, chunks[2].function_call], "RESULT", [IMG])
    assert [m.role for m in msgs] == ["assistant", "tool", "tool", "user"]
    assert msgs[1]._raw_provider_content == {"role": "tool", "tool_call_id": "call_a", "content": "RESULT"}
    assert msgs[2]._raw_provider_content["tool_call_id"] == "call_b"


async def test_litellm_astream_without_tool_calls(fake_litellm):
    fake_litellm["chunks"] = [lite_delta(reasoning="hmm"), lite_delta(content="Hi")]
    chunks = await drain(lite(info={}).astream([LLMMessage(role="user", content="q")], think=True))
    assert [c.type for c in chunks] == ["thinking", "text", "turn_end"]
    assert chunks[-1].assistant_turn is None


def test_litellm_build_tool_results_marks_errors():
    turn = {"role": "assistant", "content": None, "tool_calls": []}
    results = [
        ToolCallResult(call={"name": "a", "args": {}, "id": "c1"}, text="ok"),
        ToolCallResult(call={"name": "b", "args": {}, "id": "c2"}, text="boom", is_error=True),
    ]
    msgs = lite(info={}).build_tool_results(turn, results)
    assert [m._raw_provider_content["content"] for m in msgs[1:]] == ["ok", "Error: boom"]


def test_litellm_capabilities_from_proxy_model_info(monkeypatch):
    seen = {}

    def fake_get(url, headers=None, timeout=None):
        seen.update(url=url, headers=headers)
        data = {"data": [
            {"model_name": "other", "model_info": {"supports_vision": False}},
            {"model_name": "smart", "model_info": {
                "supports_vision": True, "supports_function_calling": True, "supports_reasoning": False,
            }},
        ]}
        return NS(raise_for_status=lambda: None, json=lambda: data)

    monkeypatch.setattr("app.services.llm.litellm.httpx.get", fake_get)
    p = lite("litellm_proxy/smart", api_key="sk-proxy", api_base="http://proxy:4000")

    assert p.supports_vision() and p.supports_native_tools() and not p.supports_thinking()
    assert seen == {"url": "http://proxy:4000/model/info", "headers": {"Authorization": "Bearer sk-proxy"}}


def test_litellm_unknown_model_defaults(monkeypatch):
    def unmapped(model):
        raise Exception("This model isn't mapped yet.")

    monkeypatch.setattr(litellm, "get_model_info", unmapped)
    p = lite("custom/unmapped")
    assert p.supports_native_tools() is True
    assert p.supports_vision() is False and p.supports_thinking() is False


def test_litellm_known_model_without_tools(monkeypatch):
    monkeypatch.setattr(litellm, "get_model_info", lambda model: {"supports_function_calling": False})
    assert lite("openai/gpt-3.5-turbo-instruct").supports_native_tools() is False


def test_litellm_embedding_batches_and_failures(monkeypatch):
    calls = []

    def embedding(**kwargs):
        calls.append(kwargs)
        if kwargs["input"] == ["bad"]:
            raise litellm.exceptions.BadRequestError("nope", model="m", llm_provider="openai")
        n = len(kwargs["input"])
        # Out of order on purpose: vectors must follow the input order
        return NS(data=[{"index": i, "embedding": [float(i), 1.0]} for i in reversed(range(n))])

    monkeypatch.setattr(litellm, "embedding", embedding)
    emb = LiteLLMEmbeddingProvider(model="text-embedding-3-small", api_base="http://proxy:4000")
    emb._BATCH_SIZE = 2

    out = emb.embed_sync(["a", "", "c"])
    assert out.shape == (3, 2) and out[1].tolist() == [1.0, 1.0]
    assert calls[0]["input"] == ["a", "[empty]"] and calls[0]["api_base"] == "http://proxy:4000"
    assert calls[0]["drop_params"] is True and "api_key" not in calls[0]

    assert emb.embed_sync(["bad"]).tolist() == [[0.0, 0.0]]  # dimension probed, zeros on failure


async def test_litellm_async_embedding(monkeypatch):
    async def aembedding(**kwargs):
        return NS(data=[NS(index=0, embedding=[0.5, 0.25, 0.125])])

    monkeypatch.setattr(litellm, "aembedding", aembedding)
    out = await LiteLLMEmbeddingProvider(model="emb").embed(["x"])
    assert isinstance(out, np.ndarray) and out.tolist() == [[0.5, 0.25, 0.125]]


def test_litellm_factories(monkeypatch):
    from app.core import config
    from app.services import llm

    monkeypatch.setattr(config.settings, "LLM_PROVIDER", "litellm")
    monkeypatch.setattr(config.settings, "LITELLM_MODEL", "bedrock/anthropic.claude-sonnet")
    monkeypatch.setattr(config.settings, "KG_EMBEDDING_PROVIDER", "litellm")
    monkeypatch.setattr(config.settings, "KG_EMBEDDING_MODEL", "text-embedding-3-small")
    llm.get_llm_provider.cache_clear()
    llm.get_embedding_provider.cache_clear()
    try:
        provider = llm.get_llm_provider()
        assert isinstance(provider, LiteLLMProvider) and provider.name == "litellm"
        assert config.settings.active_llm_model == "bedrock/anthropic.claude-sonnet"
        assert isinstance(llm.get_embedding_provider(), LiteLLMEmbeddingProvider)

        monkeypatch.setattr(config.settings, "LITELLM_MODEL", "")
        llm.get_llm_provider.cache_clear()
        with pytest.raises(ValueError, match="LITELLM_MODEL"):
            llm.get_llm_provider()
    finally:
        llm.get_llm_provider.cache_clear()
        llm.get_embedding_provider.cache_clear()
