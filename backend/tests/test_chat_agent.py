"""Agent loop behaviour with a scripted provider (no LLM, no database)."""
from __future__ import annotations

import asyncio

from conftest import FakeProvider, FakeSearch, run_agent, text_turn, tool_turn

from app.api import chat_agent
from app.api.chat_agent import (
    NATIVE_TOOL_SYSTEM,
    OLLAMA_TOOL_REMINDER,
    OLLAMA_TOOL_SYSTEM,
    SEARCH_DOCUMENTS_TOOL,
)
from app.services.llm.types import LLMUsage, StreamChunk

from app.services.safety import SECURITY_PROMPT

SYS = "SYS" + SECURITY_PROMPT  # base prompt as the agent sends it


async def test_native_tool_call_flow(use_provider, fake_search):
    provider = use_provider(FakeProvider([
        tool_turn("detailed revenue query", preamble="Let me check. ", turn_obj="RAW-1"),
        text_turn("Revenue was 10[abcd]."),
    ]))

    events = await run_agent("Revenue?")

    # Tool + tool-usage instructions are sent on the first request
    first, second = provider.calls
    assert first["tools"] == [SEARCH_DOCUMENTS_TOOL]
    assert first["system_prompt"] == SYS + NATIVE_TOOL_SYSTEM
    # Search ran with the model's rewritten query and the default top_k
    assert fake_search.queries == [("detailed revenue query", 8)]
    # The speculative preamble tokens were rolled back
    assert "token_rollback" in events
    # The provider-native assistant turn is replayed, followed by the result
    tail = second["messages"][-2:]
    assert tail[0].role == "assistant" and "search_documents" in tail[0].content
    assert "=== DOCUMENT SOURCES ===" in tail[1].content
    assert "Now answer the question: Revenue?" in tail[1].content
    # Default providers drop the tool instructions after searching
    assert second["system_prompt"] == SYS
    assert second["tools"] == [SEARCH_DOCUMENTS_TOOL]

    done = events["complete"][0]
    assert done["answer"] == "Revenue was 10[abcd]."
    assert len(done["sources"]) == 2
    assert events["sources"]


async def test_assistant_turn_is_passed_to_build_tool_turn(use_provider, fake_search):
    seen = {}

    class Recording(FakeProvider):
        def build_tool_turn(self, assistant_turn, calls, result_text, images=None):
            seen["turn"] = assistant_turn
            seen["calls"] = calls
            seen["images"] = images
            return super().build_tool_turn(assistant_turn, calls, result_text, images)

    fake_search.with_image = True
    use_provider(Recording([tool_turn("q", turn_obj={"raw": 1}), text_turn("ok")]))
    await run_agent("question")

    assert seen["turn"] == {"raw": 1}
    assert seen["calls"][0]["id"] == "call_1"
    assert len(seen["images"]) == 1 and seen["images"][0].mime_type == "image/png"


async def test_keep_system_prompt_in_tool_loop(use_provider, fake_search):
    class Stable(FakeProvider):
        keep_system_prompt_in_tool_loop = True

    provider = use_provider(Stable([tool_turn("q"), text_turn("done")]))
    await run_agent("question")
    assert provider.calls[0]["system_prompt"] == provider.calls[1]["system_prompt"]


async def test_greeting_answers_without_search(use_provider, fake_search):
    provider = use_provider(FakeProvider([text_turn("Xin chào!")]))
    events = await run_agent("Xin chào")
    assert fake_search.queries == []
    assert len(provider.calls) == 1
    assert events["complete"][0]["answer"] == "Xin chào!"
    assert "token_rollback" not in events


async def test_prompt_based_tools_for_non_native_models(use_provider, fake_search):
    provider = use_provider(FakeProvider(
        [tool_turn("q", turn_obj=None), text_turn("answer")], native_tools=False,
    ))
    events = await run_agent("question")

    first, second = provider.calls
    assert first["tools"] is None
    assert first["system_prompt"] == SYS + "\n\n" + OLLAMA_TOOL_SYSTEM
    assert first["messages"][-1].content.endswith(OLLAMA_TOOL_REMINDER)
    # Text fallback history keeps user/assistant alternation
    assert [m.role for m in second["messages"][-2:]] == ["assistant", "user"]
    assert events["complete"][0]["answer"] == "answer"


async def test_ollama_uses_its_own_tool_prompt(use_provider, fake_search):
    class Ollamaish(FakeProvider):
        name = "ollama"

    provider = use_provider(Ollamaish([text_turn("hi")]))
    await run_agent("hello")
    assert provider.calls[0]["system_prompt"] == SYS + chat_agent.TOOL_SYSTEM_PROMPTS["ollama"]


async def test_force_search_pre_retrieves_without_tools(use_provider, fake_search):
    provider = use_provider(FakeProvider([text_turn("3 factories[abcd]")]))
    events = await run_agent("How many factories?", force_search=True)

    assert fake_search.queries == [("How many factories?", 8)]
    assert provider.calls[0]["tools"] is None
    assert "=== DOCUMENT SOURCES ===" in provider.calls[0]["messages"][-1].content
    assert events["complete"][0]["answer"] == "3 factories[abcd]"


async def test_empty_response_falls_back_to_auto_search(use_provider, fake_search):
    provider = use_provider(FakeProvider([text_turn(""), text_turn("fallback answer")]))
    events = await run_agent("question")

    assert fake_search.queries == [("question", 8)]
    assert provider.calls[1]["tools"] is None
    assert provider.calls[1]["system_prompt"] == SYS
    assert events["complete"][0]["answer"] == "fallback answer"


async def test_unknown_tool_stops_loop(use_provider, fake_search):
    provider = use_provider(FakeProvider([tool_turn("q", name="delete_everything")]))
    events = await run_agent("question")
    # The unknown tool is not executed; with no text and no sources the
    # auto-search fallback makes one extra, tool-free request.
    assert len(provider.calls) == 2
    assert provider.calls[1]["tools"] is None
    assert fake_search.queries == [("question", 8)]
    assert "complete" in events


async def test_iterations_are_bounded(use_provider, fake_search):
    turns = [tool_turn(f"q{i}") for i in range(chat_agent.MAX_AGENT_ITERATIONS)]
    provider = use_provider(FakeProvider(turns + [text_turn("answer from what was found")]))
    events = await run_agent("question")
    # Still searching when the steps ran out: one more, tool-free request
    # answers from every search result gathered so far.
    assert len(provider.calls) == chat_agent.MAX_AGENT_ITERATIONS + 1
    final = provider.calls[-1]
    assert final["tools"] is None
    assert "Fact 0 about q0" in final["messages"][-1].content
    assert "Fact 0 about q1" in final["messages"][-1].content
    assert events["complete"][0]["answer"] == "answer from what was found"


async def test_top_k_is_clamped(use_provider, fake_search):
    turn = tool_turn("q")
    turn[0].function_call["args"]["top_k"] = 99
    use_provider(FakeProvider([turn, text_turn("ok")]))
    await run_agent("question")
    assert fake_search.queries == [("q", 10)]


def test_parse_search_args_handles_bad_values():
    assert chat_agent._parse_search_args({"top_k": "abc"}, "dflt") == ("dflt", 8)
    assert chat_agent._parse_search_args({"query": "x", "top_k": 0}, "d") == ("x", 1)


async def test_usage_is_summed_into_complete_event(use_provider, fake_search):
    u1 = LLMUsage(model="claude-sonnet-5-5", input_tokens=1000, output_tokens=50, latency_ms=100)
    u2 = LLMUsage(model="claude-sonnet-5-5", input_tokens=2000, output_tokens=150,
                  cache_read_tokens=900, latency_ms=200)
    t1 = tool_turn("q")
    t1.insert(-1, StreamChunk(type="usage", usage=u1))
    use_provider(FakeProvider([t1, text_turn("answer", usage=u2)]))

    events = await run_agent("question")
    usage = events["complete"][0]["usage"]
    assert usage["input_tokens"] == 3000
    assert usage["output_tokens"] == 200
    assert usage["cache_read_tokens"] == 900
    assert usage["latency_ms"] == 300
    assert usage["estimated_cost_usd"] > 0


async def test_concurrent_chats_keep_their_own_tool_turns(use_provider, monkeypatch):
    """Regression: per-request tool-call state must not leak between chats.

    The old Gemini/Ollama providers stored the last assistant turn on the
    shared provider instance; interleaved requests could replay each other's
    turn. Now it travels on the stream's ``turn_end`` chunk.
    """
    def first_turn(messages):
        question = messages[-1].content
        return tool_turn(question, turn_obj=f"TURN-FOR-{question}")

    def answer_turn(messages):
        return text_turn("done")

    class Interleaving(FakeProvider):
        def __init__(self):
            super().__init__(delay=0.01)
            self.replayed: dict[str, object] = {}

        async def astream(self, messages, **kw):
            has_tool_result = any("DOCUMENT SOURCES" in (m.content or "") for m in messages)
            self.script = [answer_turn if has_tool_result else first_turn]
            async for chunk in super().astream(messages, **kw):
                yield chunk

        def build_tool_turn(self, assistant_turn, calls, result_text, images=None):
            self.replayed[calls[0]["args"]["query"]] = assistant_turn
            return super().build_tool_turn(assistant_turn, calls, result_text, images)

    class SlowSearch(FakeSearch):
        async def __call__(self, workspace_id, query, top_k, db, existing_ids):
            # Varying DB latency makes requests finish out of order
            await asyncio.sleep(0.02 * (5 - int(query[1:])))
            return await super().__call__(workspace_id, query, top_k, db, existing_ids)

    monkeypatch.setattr(chat_agent, "_execute_search_documents", SlowSearch())
    provider = use_provider(Interleaving())

    await asyncio.gather(*(run_agent(f"Q{i}") for i in range(5)))

    assert provider.replayed == {f"Q{i}": f"TURN-FOR-Q{i}" for i in range(5)}
