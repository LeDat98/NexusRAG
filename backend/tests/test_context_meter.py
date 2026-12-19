"""Context window meter (08 §10.7): exact total from the provider, estimated
split by part, window from the provider / a setting / the built-in table."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from conftest import FakeProvider, run_agent, text_turn, tool_turn
from test_multi_user import _workspace, env  # noqa: F401  (fixture)
from app.core.config import settings
from app.services.llm import context as cx
from app.services.llm.context import ContextTracker, estimate_tokens, window_for
from app.services.llm.types import LLMUsage, StreamChunk, ToolSpec


@pytest.fixture(autouse=True)
def _no_declared(monkeypatch):
    monkeypatch.setattr(settings, "NEXUSRAG_MODEL_CONTEXT", "")
    cx._declared.cache_clear()
    yield
    cx._declared.cache_clear()


def _tool(name, desc="d" * 400):
    return ToolSpec(name=name, description=desc, parameters={"type": "object", "properties": {}})


def _usage(provider="anthropic", model="claude-sonnet-5-5", **tok):
    return LLMUsage(provider=provider, model=model, **tok)


# ---------------------------------------------------------------------------
# Estimates
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text,tokens", [
    ("", 0), (None, 0), ("a", 1), ("abcd" * 100, 100),
    # accented Vietnamese letters take 2-3 bytes, so a larger share
    ("ế" * 100, 75),
])
def test_estimate_tokens(text, tokens):
    assert estimate_tokens(text) == tokens


@pytest.mark.parametrize("parts,total", [
    ({"a": 1, "b": 1, "c": 1}, 100),
    ({"a": 10, "b": 0, "c": 30}, 7),
    ({"a": 3, "b": 3}, 1),
    ({"a": 999, "b": 1}, 50_000),
])
def test_scale_adds_up_and_keeps_proportions(parts, total):
    out = cx._scale(parts, total)
    assert sum(out.values()) == total
    est = sum(parts.values())
    for k, v in parts.items():
        assert abs(out[k] - v * total / est) < 1
    assert out.get("b", 0) == 0 or parts["b"] > 0


def test_scale_without_estimate_puts_all_in_messages():
    assert cx._scale({"messages": 0, "system": 0}, 42) == {"messages": 42, "system": 0}


# ---------------------------------------------------------------------------
# Tracker
# ---------------------------------------------------------------------------

def _begin(t: ContextTracker, *, system="S" * 400, tools=(), msgs=("m" * 800,), results=(), images=0, **kw):
    t.begin(system=system, tools=list(tools), messages=list(msgs), results=list(results), images=images, **kw)


def test_parts_are_split_by_kind():
    t = ContextTracker()
    skill_text = "skill " * 50
    mcp_text = "outside tools " * 20
    _begin(t, system="base " * 80 + skill_text + mcp_text,
           tools=[_tool("search_documents"), _tool("use_skill"), _tool("crm__find", "x" * 4000)],
           results=["r" * 1200], images=2,
           skill_texts=[skill_text, "not in the prompt"], mcp_texts=[mcp_text],
           is_mcp=lambda n: n.startswith("crm__"), is_skill=lambda n: n == "use_skill")
    req = t._pending
    assert req.parts["messages"] == 200
    assert req.parts["results"] == 300 + 2 * cx.IMAGE_TOKENS
    assert req.parts["skills"] == estimate_tokens(skill_text) + cx.tool_tokens(_tool("use_skill"))
    assert req.parts["mcp"] == estimate_tokens(mcp_text) + cx.tool_tokens(_tool("crm__find", "x" * 4000))
    assert req.parts["tools"] == cx.tool_tokens(_tool("search_documents"))
    assert req.parts["system"] == estimate_tokens("base " * 80 + skill_text + mcp_text) \
        - estimate_tokens(skill_text) - estimate_tokens(mcp_text)
    assert [x["kind"] for x in req.tools] == ["tools", "skills", "mcp"]


def test_the_largest_request_is_kept_and_its_size_is_exact():
    t = ContextTracker(history_total=3, history_sent=3)
    _begin(t)
    t.end(_usage(input_tokens=1_000))
    _begin(t, results=["r" * 4000])
    t.end(_usage(input_tokens=500, cache_read_tokens=2_000, cache_write_tokens=300))
    _begin(t)
    t.end(_usage(input_tokens=900))
    snap = t.snapshot(None, None)
    assert snap["used"] == 2_800 and snap["exact"] is True and snap["requests"] == 3
    assert sum(p["tokens"] for p in snap["parts"]) == 2_800
    assert {p["key"] for p in snap["parts"]} >= {"messages", "results", "system"}
    assert "percent" not in snap and snap["window"] is None and snap["window_source"] is None
    assert snap["history_dropped"] == 0


def test_end_without_begin_or_usage_is_ignored():
    t = ContextTracker()
    t.end(_usage(input_tokens=10))
    _begin(t)
    t.end(None)
    assert t.snapshot(1000, "table") is None and t.used is None and t.model == (None, None)


def test_window_gives_percent_and_free_space():
    t = ContextTracker()
    _begin(t)
    t.end(_usage(input_tokens=6_000))
    snap = t.snapshot(8_000, "provider")
    assert snap["percent"] == 75.0 and snap["window_source"] == "provider"
    by = {p["key"]: p["tokens"] for p in snap["parts"]}
    assert by["free"] == 2_000 and "reserved" not in by
    assert sum(by.values()) == 8_000
    assert snap["parts"][-1]["key"] == "free" and snap["truncated"] is False


@pytest.mark.parametrize("used,reserved,expect_reserved,expect_free", [
    (2_000, 1_000, 1_000, 5_000),
    (7_500, 1_000, 500, 0),     # the reserve only takes what is left
    (8_000, 1_000, None, 0),
])
def test_reserved_output(used, reserved, expect_reserved, expect_free):
    t = ContextTracker()
    _begin(t, msgs=["m" * used * 4])
    t.end(_usage(provider="ollama", model="qwen", input_tokens=used))
    by = {p["key"]: p["tokens"] for p in t.snapshot(8_000, "provider", reserved_output=reserved)["parts"]}
    assert by.get("reserved") == expect_reserved and by["free"] == expect_free


def test_ollama_cache_hit_uses_the_estimate():
    """Ollama counts only the re-evaluated part of a cached prompt."""
    t = ContextTracker()
    _begin(t, system="", msgs=["m" * 40_000])  # ~10,000 tokens
    t.end(_usage(provider="ollama", model="qwen", input_tokens=120))
    snap = t.snapshot(None, None)
    assert snap["exact"] is False and snap["used"] == 10_000


@pytest.mark.parametrize("reported,exact", [(6_000, True), (5_999, False)])
def test_ollama_threshold(reported, exact):
    t = ContextTracker()
    _begin(t, system="", msgs=["m" * 40_000])
    t.end(_usage(provider="ollama", model="qwen", input_tokens=reported))
    assert t.snapshot(None, None)["exact"] is exact


def test_cache_hit_rule_is_only_for_ollama():
    t = ContextTracker()
    _begin(t, system="", msgs=["m" * 40_000])
    t.end(_usage(input_tokens=120))
    assert t.snapshot(None, None)["exact"] is True and t.used == 120


@pytest.mark.parametrize("provider,truncated", [("ollama", True), ("anthropic", False)])
def test_truncated_when_the_prompt_is_larger_than_the_window(provider, truncated):
    t = ContextTracker()
    _begin(t, system="", msgs=["m" * 40_000])  # ~10,000 tokens into 8,192
    t.end(_usage(provider=provider, model="m", input_tokens=8_100))
    assert t.snapshot(8_192, "provider")["truncated"] is truncated


def test_tool_list_is_sorted_and_capped():
    t = ContextTracker()
    tools = [_tool(f"t{i}", "x" * (i * 10)) for i in range(60)]
    _begin(t, tools=tools)
    t.end(_usage(input_tokens=50_000))
    snap = t.snapshot(None, None)
    assert snap["tool_count"] == 60 and len(snap["tools"]) == cx.TOP_TOOLS
    assert snap["tools"][0]["name"] == "t59"
    sizes = [x["tokens"] for x in snap["tools"]]
    assert sizes == sorted(sizes, reverse=True)


def test_history_dropped():
    t = ContextTracker(history_total=14, history_sent=10)
    _begin(t)
    t.end(_usage(input_tokens=10))
    snap = t.snapshot(None, None)
    assert (snap["history_sent"], snap["history_dropped"]) == (10, 4)


# ---------------------------------------------------------------------------
# Window: setting > provider > table
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("provider,model,size", [
    ("anthropic", "claude-sonnet-5-5", 1_000_000),
    ("anthropic", "claude-haiku-4-5", 200_000),
    ("anthropic", "claude-haiku-4-5-20251001", 200_000),
    ("gemini", "gemini-2.5-flash", 1_048_576),
    ("ollama", "qwen2.5:1.5b", None),
    ("anthropic", None, None),
    ("gemini", "gemini-9-ultra", None),
])
def test_table_window(provider, model, size):
    assert cx.table_window(provider, model) == size


def test_declared_window(monkeypatch):
    monkeypatch.setattr(settings, "NEXUSRAG_MODEL_CONTEXT",
                        '{"qwen2.5:1.5b": 32768, "claude-x": 5000, "bad": "big", "neg": -1, "flag": true}')
    assert cx.declared_window("qwen2.5:1.5b") == 32_768
    assert cx.declared_window("claude-x-20260101") == 5_000
    assert cx.declared_window("bad") is None and cx.declared_window("neg") is None
    assert cx.declared_window("flag") is None and cx.declared_window(None) is None


@pytest.mark.parametrize("raw", ["not json", "[1, 2]", "  "])
def test_declared_window_ignores_bad_settings(monkeypatch, raw):
    monkeypatch.setattr(settings, "NEXUSRAG_MODEL_CONTEXT", raw)
    assert cx.declared_window("anything") is None


class _Asks:
    name = "anthropic"

    def __init__(self, answer=None, error=None):
        self.answer, self.error, self.asked = answer, error, []

    async def context_window(self, model):
        self.asked.append(model)
        if self.error:
            raise self.error
        return self.answer


async def test_window_order(monkeypatch):
    asks = _Asks(answer=(300_000, "provider"))
    assert await window_for(asks, "claude-sonnet-5-5") == (300_000, "provider")
    monkeypatch.setattr(settings, "NEXUSRAG_MODEL_CONTEXT", '{"claude-sonnet-5-5": 64000}')
    assert await window_for(asks, "claude-sonnet-5-5") == (64_000, "setting")
    assert asks.asked == ["claude-sonnet-5-5"]


@pytest.mark.parametrize("asks", [_Asks(error=RuntimeError("down")), _Asks(answer=None), _Asks(answer=(0, "provider")),
                                  SimpleNamespace(name="anthropic")])
async def test_window_falls_back_to_the_table(asks):
    assert await window_for(asks, "claude-sonnet-5-5") == (1_000_000, "table")


async def test_unknown_window():
    assert await window_for(_Asks(), "mystery-model") == (None, None)
    assert await window_for(_Asks(), None) == (None, None)


# ---------------------------------------------------------------------------
# Provider lookups
# ---------------------------------------------------------------------------

async def test_anthropic_asks_the_models_api_once(monkeypatch):
    from app.services.llm import anthropic as an

    monkeypatch.setattr(an, "_WINDOWS", {})
    calls = []

    class Models:
        async def retrieve(self, model):
            calls.append(model)
            if model == "claude-down":
                raise RuntimeError("503")
            return SimpleNamespace(max_input_tokens=1_000_000 if model != "claude-none" else None)

    p = an.AnthropicLLMProvider.__new__(an.AnthropicLLMProvider)
    p._aclient = SimpleNamespace(models=Models())
    assert await p.context_window("claude-sonnet-5-5") == (1_000_000, "provider")
    assert await p.context_window("claude-sonnet-5-5") == (1_000_000, "provider")
    assert await p.context_window("claude-none") is None
    assert await p.context_window("claude-none") is None
    assert await p.context_window("claude-down") is None
    assert await p.context_window("claude-down") is None  # a failure is asked again
    assert calls == ["claude-sonnet-5-5", "claude-none", "claude-down", "claude-down"]


async def test_gemini_asks_models_get_once(monkeypatch):
    from app.services.llm import gemini as ge

    monkeypatch.setattr(ge, "_WINDOWS", {})
    calls = []

    class Models:
        async def get(self, *, model):
            calls.append(model)
            return SimpleNamespace(input_token_limit=1_048_576)

    p = ge.GeminiLLMProvider.__new__(ge.GeminiLLMProvider)
    p._client = SimpleNamespace(aio=SimpleNamespace(models=Models()))
    assert await p.context_window("gemini-2.5-flash") == (1_048_576, "provider")
    assert await p.context_window("gemini-2.5-flash") == (1_048_576, "provider")
    assert calls == ["gemini-2.5-flash"]


def _ollama(monkeypatch, *, running=(), parameters="", fail_ps=False, fail_show=False):
    import ollama

    from app.services.llm import ollama as ol

    class Client:
        def __init__(self, host):
            pass

        async def ps(self):
            if fail_ps:
                raise ConnectionError("down")
            return SimpleNamespace(models=[SimpleNamespace(model=m, name=m, context_length=n) for m, n in running])

        async def show(self, model):
            if fail_show:
                raise ConnectionError("down")
            return SimpleNamespace(parameters=parameters)

    monkeypatch.setattr(ollama, "AsyncClient", Client)
    p = ol.OllamaLLMProvider.__new__(ol.OllamaLLMProvider)
    p._host = "http://x"
    return p


@pytest.mark.parametrize("kw,expected", [
    ({"running": [("other", 2048), ("qwen", 8192)]}, (8192, "provider")),
    ({"running": [("other", 2048)], "parameters": 'stop "<|im_end|>"\nnum_ctx                        16384'},
     (16384, "provider")),
    ({"running": [("qwen", 0)], "parameters": "num_ctx 4000"}, (4000, "provider")),
    ({"parameters": "temperature 0.2"}, (cx.OLLAMA_DEFAULT_CONTEXT, "default")),
    ({"fail_ps": True, "fail_show": True}, (cx.OLLAMA_DEFAULT_CONTEXT, "default")),
    ({"fail_ps": True, "parameters": "num_ctx 2048"}, (2048, "provider")),
])
async def test_ollama_window(monkeypatch, kw, expected):
    assert await _ollama(monkeypatch, **kw).context_window("qwen") == expected


def test_gemini_cached_tokens_are_not_counted_twice(monkeypatch):
    """prompt_token_count already includes the cached tokens."""
    from app.services.llm import gemini as ge

    monkeypatch.setattr(ge, "record_usage", lambda u: u)
    p = ge.GeminiLLMProvider.__new__(ge.GeminiLLMProvider)
    p._model = "gemini-2.5-flash"
    meta = SimpleNamespace(prompt_token_count=10_000, cached_content_token_count=4_000,
                           candidates_token_count=100, thoughts_token_count=50)
    u = p._record_usage(SimpleNamespace(usage_metadata=meta), started=0.0)
    assert (u.input_tokens, u.cache_read_tokens, u.output_tokens) == (6_000, 4_000, 150)
    meta.cached_content_token_count = None
    u = p._record_usage(SimpleNamespace(usage_metadata=meta), started=0.0)
    assert (u.input_tokens, u.cache_read_tokens) == (10_000, 0)


# ---------------------------------------------------------------------------
# In the agent
# ---------------------------------------------------------------------------

def _with_usage(turn, usage):
    turn.insert(-1, StreamChunk(type="usage", usage=usage))
    return turn


class _Windowed(FakeProvider):
    window = (8_000, "provider")

    async def context_window(self, model):
        self.asked = model
        return self.window


async def test_agent_reports_the_context_of_its_largest_request(use_provider, fake_search):
    provider = use_provider(_Windowed([
        _with_usage(tool_turn("revenue"), _usage(input_tokens=2_000)),
        text_turn("Revenue was 10.", usage=_usage(input_tokens=1_500, cache_read_tokens=3_000)),
    ]))
    events = await run_agent("Revenue?", history=[{"role": "user", "content": "hi"},
                                                  {"role": "assistant", "content": "hello"}])
    ctx = events["complete"][0]["usage"]["context"]
    assert provider.asked == "claude-sonnet-5-5"
    assert ctx["used"] == 4_500 and ctx["exact"] is True and ctx["requests"] == 2
    assert ctx["window"] == 8_000 and ctx["percent"] == 56.2
    by = {p["key"]: p["tokens"] for p in ctx["parts"]}
    assert by["results"] > 0 and by["messages"] > 0 and by["system"] > 0 and by["tools"] > 0
    assert by["free"] == 3_500 and sum(by.values()) == 8_000
    assert ctx["tools"][0]["name"] == "search_documents"
    assert (ctx["history_sent"], ctx["history_dropped"]) == (2, 0)


@pytest.mark.parametrize("tool_set", ["search", "all"])
async def test_results_are_not_counted_as_messages(use_provider, fake_search, monkeypatch, tool_set):
    """Search results sent back to the model are "Documents & tool results",
    in the single-search loop and in the loop with every tool."""
    monkeypatch.setattr(settings, "NEXUSRAG_AGENT_TOOLS", tool_set)
    use_provider(_Windowed([
        _with_usage(tool_turn("revenue"), _usage(input_tokens=2_000)),
        text_turn("Revenue was 10.", usage=_usage(input_tokens=4_000)),
    ]))
    ctx = (await run_agent("Revenue?"))["complete"][0]["usage"]["context"]
    by = {p["key"]: p["tokens"] for p in ctx["parts"]}
    assert by["results"] > 5 * by["messages"] > 0


def test_a_request_reported_without_input_uses_the_estimate():
    t = ContextTracker()
    _begin(t, system="", msgs=["m" * 4_000])
    t.end(_usage(input_tokens=0, output_tokens=50))
    snap = t.snapshot(None, None)
    assert snap["exact"] is False and snap["used"] == 1_000


async def test_first_request_without_results_has_none(use_provider, fake_search):
    use_provider(_Windowed([text_turn("Hi.", usage=_usage(input_tokens=900))]))
    ctx = (await run_agent("Hello"))["complete"][0]["usage"]["context"]
    assert "results" not in {p["key"] for p in ctx["parts"]}


async def test_fallback_request_is_measured(use_provider, fake_search):
    use_provider(_Windowed([
        [StreamChunk(type="usage", usage=_usage(input_tokens=700)), StreamChunk(type="turn_end", assistant_turn=None)],
        text_turn("From the sources.", usage=_usage(input_tokens=1_200)),
    ]))
    ctx = (await run_agent("Revenue?"))["complete"][0]["usage"]["context"]
    assert ctx["used"] == 1_200 and ctx["requests"] == 2
    assert {p["key"] for p in ctx["parts"]} >= {"results", "system"}


async def test_long_history_reports_what_was_left_out(use_provider, fake_search):
    use_provider(_Windowed([text_turn("ok", usage=_usage(input_tokens=900))]))
    history = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i}"} for i in range(14)]
    ctx = (await run_agent("next", history=history))["complete"][0]["usage"]["context"]
    assert (ctx["history_sent"], ctx["history_dropped"]) == (10, 4)


async def test_no_reported_usage_means_no_meter(use_provider, fake_search):
    use_provider(_Windowed([text_turn("ok")]))
    assert "context" not in (await run_agent("q"))["complete"][0]["usage"]


async def test_a_failing_window_lookup_keeps_the_answer(use_provider, fake_search):
    class Broken(FakeProvider):
        async def context_window(self, model):
            raise TimeoutError("slow")

    use_provider(Broken([text_turn("ok", usage=_usage(input_tokens=900))]))
    done = (await run_agent("q"))["complete"][0]
    assert done["answer"] == "ok"
    assert done["usage"]["context"]["window"] == 1_000_000
    assert done["usage"]["context"]["window_source"] == "table"


async def test_local_model_reserves_room_for_the_answer(use_provider, fake_search, monkeypatch):
    monkeypatch.setattr(settings, "LLM_MAX_OUTPUT_TOKENS", 1_000)

    class Local(_Windowed):
        window = (8_192, "provider")

    use_provider(Local([text_turn("ok", usage=_usage(provider="ollama", model="qwen", input_tokens=3_000))]))
    ctx = (await run_agent("q"))["complete"][0]["usage"]["context"]
    by = {p["key"]: p["tokens"] for p in ctx["parts"]}
    assert by["reserved"] == 1_000 and by["free"] == 8_192 - 3_000 - 1_000


async def test_meter_is_stored_with_the_answer(env, fake_search, use_provider):
    ws = await _workspace(env, "alice", "context-meter")
    use_provider(_Windowed([text_turn("answer", usage=_usage(input_tokens=6_000))]))
    r = await env.client.post(f"/api/v1/rag/chat/{ws}/stream", json={"message": "q"}, headers=env.h("alice"))
    assert r.status_code == 200
    hist = (await env.client.get(f"/api/v1/rag/chat/{ws}/history", headers=env.h("alice"))).json()
    msgs = hist["messages"] if isinstance(hist, dict) else hist
    (answer,) = [m for m in msgs if m["role"] == "assistant"]
    ctx = answer["usage"]["context"]
    assert ctx["used"] == 6_000 and ctx["percent"] == 75.0
