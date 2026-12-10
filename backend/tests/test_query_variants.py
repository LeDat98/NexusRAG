"""Multi-query search, query rewriting and chat-level filters."""
from __future__ import annotations

from conftest import FakeProvider, run_agent, text_turn

from app.api import chat_agent
from app.core.config import settings
from app.services.llm.anthropic import to_anthropic_tools
from app.services.llm.gemini import to_gemini_tools
from app.services.llm.types import StreamChunk
from app.services.query_rewrite import rewrite_search_queries


def _tool_call(args: dict) -> list[StreamChunk]:
    return [
        StreamChunk(type="function_call",
                    function_call={"name": "search_documents", "args": args, "id": "c1"}),
        StreamChunk(type="turn_end", assistant_turn="TURN"),
    ]


class RewritingProvider(FakeProvider):
    """FakeProvider whose ``acomplete`` answers the query-rewrite prompt."""

    def __init__(self, script, rewrite_reply):
        super().__init__(script)
        self.rewrite_reply = rewrite_reply
        self.rewrite_prompts: list[str] = []

    async def acomplete(self, messages, *, temperature=0.0, max_tokens=4096,
                        system_prompt=None, think=False):
        self.rewrite_prompts.append(messages[-1].content)
        if isinstance(self.rewrite_reply, Exception):
            raise self.rewrite_reply
        return self.rewrite_reply


async def test_tool_alternative_queries_are_searched(use_provider, fake_search):
    use_provider(FakeProvider([
        _tool_call({"query": "Atlas-7 launch date",
                    "alternative_queries": ["when was Atlas-7 released", "", "Atlas-7 ra mắt", "x", "y"]}),
        text_turn("March 2023."),
    ]))
    events = await run_agent("When did Atlas-7 launch?")
    assert fake_search.queries == [("Atlas-7 launch date", 8)]
    assert fake_search.opts[0]["extra_queries"] == ["when was Atlas-7 released", "Atlas-7 ra mắt", "x"]
    status = [e["detail"] for e in events["status"] if e.get("step") == "retrieving"]
    assert status == ["Searching: Atlas-7 launch date... (+3 variants)"]


async def test_filters_apply_to_every_search(use_provider, fake_search):
    use_provider(FakeProvider([_tool_call({"query": "q"}), text_turn("a")]))
    await run_agent("q?", document_ids=[3, 4], metadata_filter={"year": 2024})
    assert fake_search.opts == [{"document_ids": [3, 4], "metadata_filter": {"year": 2024}}]


async def test_force_search_rewrites_follow_up_with_history(use_provider, fake_search):
    provider = use_provider(RewritingProvider(
        [text_turn("It was 58.")],
        'Sure: {"query": "Helios revenue 2023", "alternatives": ["doanh thu Helios năm 2023"]}',
    ))
    history = [{"role": "user", "content": "What was Helios revenue in 2024?"},
               {"role": "assistant", "content": "USD 87 million."}]
    events = await run_agent("and in 2023?", history=history, force_search=True)

    assert "What was Helios revenue in 2024?" in provider.rewrite_prompts[0]
    assert fake_search.queries == [("Helios revenue 2023", 8)]
    assert fake_search.opts[0]["extra_queries"] == ["doanh thu Helios năm 2023", "and in 2023?"]
    assert events["status"][0]["detail"] == "Searching: Helios revenue 2023..."


async def test_force_search_without_history_skips_rewrite(use_provider, fake_search):
    provider = use_provider(RewritingProvider([text_turn("ok")], '{"query": "never used"}'))
    await run_agent("How many factories?", force_search=True)
    assert provider.rewrite_prompts == []
    assert fake_search.queries == [("How many factories?", 8)]
    assert "extra_queries" not in fake_search.opts[0]


async def test_rewrite_failures_fall_back_to_the_message():
    for reply in (RuntimeError("API down"), "no json here", '{"query": ""}', "{broken"):
        provider = RewritingProvider([], reply)
        assert await rewrite_search_queries("and 2023?", [{"role": "user", "content": "x"}],
                                            provider=provider) == ["and 2023?"]


async def test_rewrite_modes(monkeypatch):
    provider = RewritingProvider([], '{"query": "q1", "alternatives": ["q2", "q3", "q4", "q5"]}')
    assert await rewrite_search_queries("m", [], provider=provider, mode="off") == ["m"]
    assert await rewrite_search_queries("m", [], provider=provider, mode="auto") == ["m"]
    monkeypatch.setattr(settings, "NEXUSRAG_MAX_QUERY_VARIANTS", 3)
    assert await rewrite_search_queries("m", [], provider=provider, mode="always") == ["q1", "q2", "q3"]


def test_search_tool_schema_converts_for_every_provider():
    claude = to_anthropic_tools([chat_agent.SEARCH_DOCUMENTS_TOOL])[0]
    props = claude["input_schema"]["properties"]
    assert props["alternative_queries"] == {**props["alternative_queries"], "type": "array",
                                            "items": {"type": "string"}}
    assert claude["input_schema"]["additionalProperties"] is False

    gemini = to_gemini_tools([chat_agent.SEARCH_DOCUMENTS_TOOL])[0]
    params = gemini.function_declarations[0].parameters
    assert params.properties["alternative_queries"].type.name == "ARRAY"
    assert params.properties["alternative_queries"].items.type.name == "STRING"
