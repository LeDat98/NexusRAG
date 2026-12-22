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
    SCHEMA_FAILED_MESSAGE,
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
    assert [c.type for c in chunks] == ["usage", "refusal", "text"]
    assert chunks[1].text == "" and chunks[-1].text == REFUSAL_MESSAGE

    # the category reaches the caller
    m = claude_message([], stop_reason="refusal")
    m.stop_details = NS(category="reasoning_extraction", explanation="x")
    install_claude_stream(p, [], m)
    chunks = await drain(p.astream([LLMMessage(role="user", content="q")]))
    assert [c.text for c in chunks if c.type == "refusal"] == ["reasoning_extraction"]


async def test_claude_truncated_tool_call_is_not_run():
    p = claude()
    tool_use = NS(type="tool_use", id="t", name="search_documents", input={"query": "x"})
    install_claude_stream(p, [], claude_message([tool_use], stop_reason="max_tokens"))
    chunks = await drain(p.astream([LLMMessage(role="user", content="q")], tools=[TOOL]))
    assert "function_call" not in [c.type for c in chunks]


# ── Sonnet 5.6 / Opus 5.6 ────────────────────────────────────────────────

def install_claude_streams(provider, turns):
    """One ``(events, final message)`` per request, in order; returns the requests sent."""
    sent = []

    def stream(**params):
        events, final = turns[len(sent)]
        sent.append(params)
        return FakeClaudeStream(events, final)

    messages_ns = NS(stream=stream)
    provider._aclient = NS(messages=messages_ns, beta=NS(messages=messages_ns))
    return sent


def _text_event(text):
    return NS(type="content_block_delta", delta=NS(type="text_delta", text=text))


def _tool_use(**args):
    return NS(type="tool_use", id="t1", name="search_documents", input=args)


@pytest.mark.parametrize("model", ["claude-sonnet-5-6", "claude-opus-5-6"])
def test_claude_5_6_request(model):
    p = claude(model)._request_params(
        [LLMMessage(role="user", content="hi")], max_tokens=100, system_prompt=None, think=False)
    assert p["thinking"] == {"type": "adaptive"} and p["output_config"] == {"effort": "low"}
    assert p["fallbacks"] == "default" and p["betas"]


async def test_claude_schema_failure_drops_the_response_and_asks_again():
    p = claude("claude-opus-5-6")
    failed = claude_message([_tool_use(query="cut of")], stop_reason="schema_enforcement_failed")
    good = claude_message([_tool_use(query="revenue")], stop_reason="tool_use")
    sent = install_claude_streams(p, [([_text_event("Let me")], failed), ([_text_event("Looking.")], good)])
    chunks = await drain(p.astream([LLMMessage(role="user", content="q")], tools=[TOOL]))
    assert [c.type for c in chunks] == ["text", "usage", "restart", "text", "usage", "function_call", "turn_end"]
    assert [c.function_call["args"] for c in chunks if c.type == "function_call"] == [{"query": "revenue"}]
    assert len(sent) == 2 and sent[0] == sent[1]


async def test_claude_schema_failure_twice_is_an_error_and_runs_nothing():
    p = claude("claude-opus-5-6")
    failed = ([], claude_message([_tool_use(query="x")], stop_reason="schema_enforcement_failed"))
    sent = install_claude_streams(p, [failed, failed])
    chunks = await drain(p.astream([LLMMessage(role="user", content="q")], tools=[TOOL]))
    # both requests are billed; no text was sent, so nothing to take back
    assert [c.type for c in chunks] == ["usage", "usage", "error", "text"]
    assert chunks[2].text == SCHEMA_FAILED_MESSAGE and len(sent) == 2


async def test_claude_structured_output_that_misses_the_schema():
    p = claude("claude-sonnet-5-6")
    ask = [LLMMessage(role="user", content="q")]
    failed = ([], claude_message([NS(type="text", text='{"a": ')], stop_reason="schema_enforcement_failed"))
    good = ([], claude_message([NS(type="text", text='{"a": 1}')]))
    install_claude_streams(p, [failed, good])
    data, usage = await p.acomplete_json(ask, schema={"type": "object"})
    assert data == {"a": 1}
    assert usage.input_tokens == 2 * 1200 and usage.output_tokens == 2 * 80  # both requests counted

    # cut-short JSON that happens to parse is not used either
    failed = ([], claude_message([NS(type="text", text="{}")], stop_reason="schema_enforcement_failed"))
    sent = install_claude_streams(p, [failed, failed])
    data, usage = await p.acomplete_json(ask, schema={"type": "object"})
    assert data is None and usage.output_tokens == 2 * 80 and len(sent) == 2


def test_claude_forget_reasoning_drops_only_thinking_blocks():
    turn = {"role": "assistant", "content": [
        NS(type="thinking", thinking="t"), {"type": "redacted_thinking"}, NS(type="text", text="a"), _tool_use(query="x")]}
    result = {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "R"}]}
    before = [LLMMessage(role="user", content="q"), LLMMessage(role="assistant", _raw_provider_content=turn),
              LLMMessage(role="user", _raw_provider_content=result)]
    after = claude("claude-opus-5-6").forget_reasoning(before)
    assert after[0] is before[0] and after[2] is before[2]
    assert [b.type for b in after[1]._raw_provider_content["content"]] == ["text", "tool_use"]
    assert len(turn["content"]) == 4  # the given turn is untouched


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
# Outside (MCP) tool schemas (F4)
# ---------------------------------------------------------------------------

OUTSIDE = ToolSpec(
    name="hf__hub_repo_details", description="Repo details",
    parameters={"type": "object", "properties": {
        "repo_ids": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 10},
        "limit": {"type": "integer", "minimum": 1, "maximum": 50},
        "q": {"type": "string", "maxLength": 200}}, "required": ["repo_ids"]},
    strict=False)


def test_outside_tools_are_sent_without_strict_and_as_written():
    """Strict mode accepts only part of JSON Schema; the API refused a real server's maxItems."""
    ours, outside = to_anthropic_tools([TOOL, OUTSIDE])
    assert ours["strict"] is True and ours["input_schema"]["additionalProperties"] is False
    assert "strict" not in outside
    assert outside["input_schema"] == OUTSIDE.parameters  # maxItems, minimum, maxLength kept
    assert "additionalProperties" not in OUTSIDE.parameters  # the spec is not changed


def test_tool_spec_is_strict_unless_said_otherwise():
    assert ToolSpec(name="a", description="", parameters={}).strict is True


async def test_claude_failure_is_reported_as_an_error_chunk():
    import anthropic
    p = claude()

    def stream(**params):
        raise anthropic.BadRequestError("tools.7.custom: For 'array' type, property 'maxItems' is not supported",
                                        response=NS(status_code=400, headers={}, request=None), body=None)
    messages_ns = NS(stream=stream)
    p._aclient = NS(messages=messages_ns, beta=NS(messages=messages_ns))
    chunks = await drain(p.astream([LLMMessage(role="user", content="q")], tools=[OUTSIDE]))
    assert [c.type for c in chunks] == ["error", "text"]
    assert "maxItems" in chunks[0].text and chunks[1].text == ""


async def test_gemini_tool_definitions_it_cannot_take_are_an_error_not_a_crash(monkeypatch):
    import app.services.llm.gemini as gem
    p = GeminiLLMProvider(api_key="test", model="gemini-3.1-flash-lite")

    def refuse(tools):
        raise ValueError("Extra inputs are not permitted: $defs")
    monkeypatch.setattr(gem, "to_gemini_tools", refuse)
    chunks = await drain(p.astream([LLMMessage(role="user", content="q")], tools=[OUTSIDE]))
    assert [c.type for c in chunks] == ["error", "text"]
    assert "$defs" in chunks[0].text


# ---------------------------------------------------------------------------
# Models from before adaptive thinking (found in the U4 live check: Opus 4.5
# answered 400 "adaptive thinking is not supported on this model")
# ---------------------------------------------------------------------------

from app.services.llm.anthropic import budget_thinking, effort_for, thinking_params  # noqa: E402


@pytest.mark.parametrize("model,legacy", [
    ("claude-opus-4-5", True), ("claude-opus-4-5-20251101", True), ("claude-haiku-4-5-20251001", True),
    ("claude-haiku-4-5", True), ("claude-sonnet-4-5", True), ("claude-opus-4-1", True), ("claude-opus-4", True),
    ("claude-opus-4-6", False), ("claude-sonnet-4-6", False), ("claude-opus-4-7", False),
    ("claude-opus-4-8", False), ("claude-sonnet-5-5", False), ("claude-haiku-5-5", False),
    ("claude-fable-5-2", False), ("claude-opus-4-55", False), ("", False),
])
def test_which_models_take_a_thinking_budget(model, legacy):
    assert budget_thinking(model) is legacy


@pytest.mark.parametrize("model,effort,sent", [
    ("claude-opus-4-5", "low", "low"), ("claude-opus-4-5", "high", "high"),
    ("claude-opus-4-5-20251101", "xhigh", "high"), ("claude-opus-4-5", "max", "high"),
    ("claude-haiku-4-5", "low", None), ("claude-haiku-4-5-20251001", "high", None),
    ("claude-sonnet-5-5", "xhigh", "xhigh"), ("claude-opus-4-6", "max", "max"),
])
def test_effort_sent_per_model(model, effort, sent):
    assert effort_for(model, effort) == sent


def test_legacy_thinking_uses_a_budget_below_max_tokens():
    assert thinking_params("claude-opus-4-5", True, "high", 8_000) == {
        "thinking": {"type": "enabled", "budget_tokens": 4_000}, "output_config": {"effort": "high"}}
    # the budget is at least 1024 and must stay below max_tokens
    assert thinking_params("claude-haiku-4-5", True, "high", 1_500) == {
        "thinking": {"type": "enabled", "budget_tokens": 1_024}}
    assert thinking_params("claude-haiku-4-5", True, "high", 1_024) == {}
    # no thinking asked: none sent (omitting it means no thinking on these models)
    assert thinking_params("claude-opus-4-5", False, "low", 8_000) == {"output_config": {"effort": "low"}}
    assert thinking_params("claude-haiku-4-5", False, "low", 8_000) == {}


def test_current_models_keep_adaptive_thinking():
    assert thinking_params("claude-sonnet-5-5", False, "low", 100) == {
        "thinking": {"type": "adaptive"}, "output_config": {"effort": "low"}}
    assert thinking_params("claude-opus-5-5", True, "xhigh", 100) == {
        "thinking": {"type": "adaptive", "display": "summarized"}, "output_config": {"effort": "xhigh"}}


def test_request_params_for_a_legacy_model():
    msgs = [LLMMessage(role="user", content="hi")]
    p = claude("claude-opus-4-5-20251101", effort="xhigh")._request_params(
        msgs, max_tokens=4_096, system_prompt=None, think=True)
    assert p["thinking"] == {"type": "enabled", "budget_tokens": 2_048}
    assert p["output_config"] == {"effort": "high"}
    p = claude("claude-haiku-4-5")._request_params(msgs, max_tokens=4_096, system_prompt=None, think=False)
    assert "thinking" not in p and "output_config" not in p


async def test_structured_call_on_haiku_4_5_sends_no_effort(monkeypatch):
    p = claude("claude-haiku-4-5")
    sent = {}

    class Stream:
        async def __aenter__(self):
            import anthropic, httpx
            raise anthropic.APIConnectionError(request=httpx.Request("POST", "https://x"))

        async def __aexit__(self, *a):
            return False

    def ctx(client, params):
        sent.update(params)
        return Stream()

    monkeypatch.setattr(p, "_stream_ctx", ctx)
    await p.acomplete_json([LLMMessage(role="user", content="hi")], schema={"type": "object"}, effort="high")
    assert sent["output_config"] == {"format": {"type": "json_schema", "schema": {"type": "object"}}}
    assert "thinking" not in sent
