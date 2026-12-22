"""Level 3 agent: the extra tools (calculate, list/read documents), native
multi-result tool turns, and the multi-step agent loop."""
from __future__ import annotations

import pytest
from conftest import FakeProvider, run_agent, text_turn

from app.api import chat_agent
from app.core.config import settings
from app.services import agent_tools
from app.services.agent_tools import CalculationError, calculate, find_section, parse_sections
from app.services.llm.types import LLMImagePart, StreamChunk, ToolCallResult

from app.services.safety import SECURITY_PROMPT

SYS = "SYS" + SECURITY_PROMPT  # base prompt as the agent sends it

# ---------------------------------------------------------------------------
# calculate
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("expr, expected", [
    ("(870 - 580) / 580 * 100", "50"),
    ("870 / 365", "2.383561644"),
    ("round(386 / 4850 * 100, 2)", "7.96"),
    ("2 ** 10", "1024"),
    ("max(5.6, 7.2) - min(4.1, 9.8)", "3.1"),
    ("sum([1, 2, 3.5])", "6.5"),
    ("10 × 40000 × 3", "1200000"),
    ("-(3 - 5) ^ 2", "-4"),
    ("sqrt(16) + abs(-2)", "6"),
])
def test_calculate(expr, expected):
    assert calculate(expr) == f"{expr} = {expected}"


@pytest.mark.parametrize("expr, message", [
    ("__import__('os').system('ls')", "unsupported"),
    ("().__class__", "unsupported"),
    ("open('x')", "unsupported"),
    ("x + 1", "unsupported"),
    ("1 / 0", "division by zero"),
    ("9 ** 9999", "exponent too large"),
    ("4,850 / 2", "thousands separators"),
    ("4,850", "thousands separators"),
    ("", "empty"),
    ("1 +", "invalid expression"),
    ("1" * 600, "too long"),
    ("True + 1", "unsupported"),
])
def test_calculate_rejects(expr, message):
    with pytest.raises(CalculationError, match=message):
        calculate(expr)


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------

DOC = """# Atlas-7 Service Manual

Intro text.

## Safety

Use maintenance mode.

## Error Codes

### E-2107
Vacuum pressure.

### E-3301
Localisation lost.

```
# not a heading
```

## Warranty

24 months. Exclusions apply.
"""


def test_parse_sections_nesting_and_code_fences():
    lines, sections = parse_sections(DOC)
    titles = [s.title for s in sections]
    assert titles == ["Atlas-7 Service Manual", "Safety", "Error Codes", "E-2107", "E-3301", "Warranty"]
    codes = sections[2]
    body = "\n".join(lines[codes.start:codes.end])
    assert "E-2107" in body and "E-3301" in body and "Warranty" not in body
    assert sections[4].path == ["Atlas-7 Service Manual", "Error Codes", "E-3301"]
    # The fenced "# not a heading" belongs to E-3301's section
    assert "# not a heading" in "\n".join(lines[sections[4].start:sections[4].end])


def test_find_section_prefers_exact_then_prefix_then_words():
    _, sections = parse_sections(DOC)
    assert find_section(sections, "warranty").title == "Warranty"
    assert find_section(sections, "## Error").title == "Error Codes"
    assert find_section(sections, "3301").title == "E-3301"
    assert find_section(sections, "codes error").title == "Error Codes"
    assert find_section(sections, "battery") is None
    assert find_section(sections, "  ") is None


# ---------------------------------------------------------------------------
# list_documents / read_document (Postgres)
# ---------------------------------------------------------------------------

@pytest.fixture
async def docs(pg_sessionmaker):
    from app.models.document import Document, DocumentStatus
    from app.models.knowledge_base import KnowledgeBase

    async with pg_sessionmaker() as db:
        kb, other = KnowledgeBase(name="kb"), KnowledgeBase(name="other")
        db.add_all([kb, other])
        await db.flush()
        manual = Document(workspace_id=kb.id, filename="m.md", original_filename="atlas7_manual.md",
                          file_type="md", file_size=1, status=DocumentStatus.INDEXED,
                          chunk_count=7, markdown_content=DOC, custom_metadata={"lang": "en"})
        empty = Document(workspace_id=kb.id, filename="e.md", original_filename="empty.md",
                         file_type="md", file_size=1, status=DocumentStatus.PENDING)
        foreign = Document(workspace_id=other.id, filename="x.md", original_filename="secret.md",
                           file_type="md", file_size=1, status=DocumentStatus.INDEXED,
                           markdown_content="# Secret\n\nhidden")
        db.add_all([manual, empty, foreign])
        await db.commit()
        return pg_sessionmaker, kb.id, manual.id, empty.id, foreign.id


async def test_list_documents(docs):
    sf, ws, manual, empty, foreign = docs
    async with sf() as db:
        text = await agent_tools.list_documents(db, ws)
        only = await agent_tools.list_documents(db, ws, [manual])
    assert "2 document(s)" in text
    assert f'id={manual}, "atlas7_manual.md", status=indexed, 7 chunks, metadata: lang=en' in text
    assert "empty.md" in text and "secret.md" not in text
    assert "1 document(s)" in only and "empty.md" not in only


async def test_read_document_outline_section_and_guards(docs):
    sf, ws, manual, empty, foreign = docs
    async with sf() as db:
        outline = await agent_tools.read_document(db, ws, manual, None, "ab12")
        section = await agent_tools.read_document(db, ws, manual, "warranty", "cd34")
        missing = await agent_tools.read_document(db, ws, manual, "battery", "ef56")
        no_text = await agent_tools.read_document(db, ws, empty, None, "gh78")
        other_ws = await agent_tools.read_document(db, ws, foreign, None, "ij90")
        filtered = await agent_tools.read_document(db, ws, manual, None, "kl12", [empty])

    assert outline.source is None and "  - Error Codes" in outline.text and "    - E-3301" in outline.text
    assert section.source is not None
    assert section.source.index == "cd34" and section.source.source_type == "section"
    assert section.source.heading_path == ["Atlas-7 Service Manual", "Warranty"]
    assert section.text.startswith("Source [cd34] (atlas7_manual.md, Atlas-7 Service Manual > Warranty):")
    assert "Exclusions apply" in section.text and "E-3301" not in section.text
    assert missing.source is None and 'No section matching "battery"' in missing.text
    assert "- Safety" in missing.text
    assert "no readable text" in no_text.text
    assert "No document with id" in other_ws.text and "hidden" not in other_ws.text
    assert "No document with id" in filtered.text


async def test_read_document_truncates_long_sections(docs, monkeypatch):
    sf, ws, manual, *_ = docs
    monkeypatch.setattr(agent_tools, "MAX_SECTION_CHARS", 40)
    async with sf() as db:
        res = await agent_tools.read_document(db, ws, manual, "Error Codes", "zz11")
    assert "[... section truncated ...]" in res.text and "truncated; read a sub-section" in res.text


# ---------------------------------------------------------------------------
# Provider tool-result turns
# ---------------------------------------------------------------------------

IMG = LLMImagePart(data=b"\x89PNG", mime_type="image/png")


def _results():
    return [
        ToolCallResult(call={"name": "search_documents", "args": {"query": "q"}, "id": "t1"},
                       text="SOURCES", images=[IMG]),
        ToolCallResult(call={"name": "calculate", "args": {"expression": "1/0"}, "id": "t2"},
                       text="Error: division by zero", is_error=True),
    ]


def test_anthropic_answers_every_tool_use_id():
    from app.services.llm.anthropic import AnthropicLLMProvider

    p = AnthropicLLMProvider(api_key="k", model="claude-haiku-5-5")
    turn = [{"type": "tool_use", "id": "t1"}, {"type": "tool_use", "id": "t2"}]
    assistant, user = p.build_tool_results(turn, _results())
    assert assistant._raw_provider_content is turn
    blocks = user._raw_provider_content["content"]
    assert [b["tool_use_id"] for b in blocks] == ["t1", "t2"]
    assert blocks[0]["content"][0] == {"type": "text", "text": "SOURCES"}
    assert blocks[0]["content"][1]["type"] == "image" and "is_error" not in blocks[0]
    assert blocks[1]["is_error"] is True


def test_gemini_and_ollama_answer_each_call():
    from app.services.llm.gemini import GeminiLLMProvider
    from app.services.llm.ollama import OllamaLLMProvider

    g = GeminiLLMProvider(api_key="test", model="gemini-3.1-flash-lite")
    msgs = g.build_tool_results("TURN", _results())
    parts = msgs[1]._raw_provider_content.parts
    assert [pt.function_response.name for pt in parts] == ["search_documents", "calculate"]
    assert parts[1].function_response.response == {"error": "Error: division by zero"}
    assert msgs[2].images == [IMG]

    o = OllamaLLMProvider(model="qwen3.5:9b")
    msgs = o.build_tool_results({"role": "assistant"}, _results())
    assert [m.role for m in msgs] == ["assistant", "tool", "tool", "user"]


def test_default_build_tool_results_combines_text():
    msgs = FakeProvider().build_tool_results(None, _results())
    assert [m.role for m in msgs] == ["assistant", "user"]
    assert "Result of calculate(expression=\"1/0\") (error)" in msgs[1].content
    assert msgs[1].images == [IMG]


# ---------------------------------------------------------------------------
# Multi-step agent loop
# ---------------------------------------------------------------------------

class Claudeish(FakeProvider):
    name = "anthropic"
    keep_system_prompt_in_tool_loop = True

    def __init__(self, script):
        super().__init__(script)
        self.tool_results: list[list[ToolCallResult]] = []

    def build_tool_results(self, assistant_turn, results):
        self.tool_results.append(results)
        return super().build_tool_results(assistant_turn, results)


def calls_turn(*calls: tuple[str, dict]) -> list[StreamChunk]:
    chunks = [
        StreamChunk(type="function_call", function_call={"name": n, "args": a, "id": f"id{i}"})
        for i, (n, a) in enumerate(calls)
    ]
    chunks.append(StreamChunk(type="turn_end", assistant_turn="TURN"))
    return chunks


async def test_a_restarted_request_takes_its_text_back(use_provider, fake_search):
    use_provider(Claudeish([[
        StreamChunk(type="text", text="Half an ans"), StreamChunk(type="restart"),
        StreamChunk(type="text", text="The whole answer."),
    ]]))
    events = await run_agent("hi")
    assert len(events["token"]) == 2 and len(events["token_rollback"]) == 1
    assert events["complete"][0]["answer"] == "The whole answer."


async def test_parallel_tool_calls_run_and_are_answered_together(use_provider, fake_search):
    provider = use_provider(Claudeish([
        calls_turn(("search_documents", {"query": "Helios revenue"}),
                   ("search_documents", {"query": "Borealis revenue", "alternative_queries": ["BORE"]})),
        calls_turn(("calculate", {"expression": "870 / 640"})),
        text_turn("Helios is 1.36x Borealis[ab12]."),
    ]))
    events = await run_agent("Compare revenues")

    first = provider.calls[0]
    assert first["tools"] == chat_agent.AGENT_TOOLS
    assert first["system_prompt"] == SYS + chat_agent.AGENT_TOOL_SYSTEM
    assert fake_search.queries == [("Helios revenue", 8), ("Borealis revenue", 8)]
    assert fake_search.opts[1] == {"extra_queries": ["BORE"]}
    step1, step2 = provider.tool_results
    assert [r.call["id"] for r in step1] == ["id0", "id1"]
    assert "=== DOCUMENT SOURCES ===" in step1[0].text and "Now answer" not in step1[0].text
    assert step2[0].text == "870 / 640 = 1.359375" and not step2[0].is_error
    # The system prompt stays across steps
    assert {c["system_prompt"] for c in provider.calls} == {SYS + chat_agent.AGENT_TOOL_SYSTEM}

    done = events["complete"][0]
    assert done["answer"] == "Helios is 1.36x Borealis[ab12]."
    assert [t["name"] for t in done["tool_trace"]] == ["search_documents", "search_documents", "calculate"]
    assert all(t["ok"] for t in done["tool_trace"])
    assert len(done["sources"]) == 4
    # inputs of number provenance and of the "not found" notice
    assert done["calculations"] == ["870 / 640 = 1.359375"]
    assert done["searched"] == ["Helios revenue", "Borealis revenue"]
    details = [s["detail"] for s in events["status"]]
    assert any(d.startswith("Calculating: 870 / 640") for d in details)
    assert {"step": "tool", "detail": "Calculating: 870 / 640"} in events["status"]
    assert any("(+1 variant)" in d for d in details)


async def test_tool_errors_are_reported_to_the_model(use_provider, fake_search):
    provider = use_provider(Claudeish([
        calls_turn(("calculate", {"expression": "4,850 / 2"}), ("delete_everything", {}),
                   ("read_document", {"document_id": "abc"})),
        text_turn("done"),
    ]))
    events = await run_agent("question")
    (results,) = provider.tool_results
    assert all(r.is_error for r in results)
    assert "thousands separators" in results[0].text
    assert "Unknown tool 'delete_everything'" in results[1].text
    assert "integer document_id" in results[2].text
    assert [t["ok"] for t in events["complete"][0]["tool_trace"]] == [False, False, False]
    assert events["complete"][0]["calculations"] == []  # failed calculations are not evidence
    assert events["complete"][0]["answer"] == "done"


async def test_read_and_list_tools_add_citable_sources(use_provider, fake_search, monkeypatch):
    seen = {}

    async def fake_list(db, ws, allowed):
        seen["list"] = allowed
        return "1 document(s):\n- id=5"

    async def fake_read(db, ws, doc_id, section, cid, allowed):
        seen["read"] = (doc_id, section, allowed)
        from app.schemas.rag import ChatSourceChunk
        src = ChatSourceChunk(index=cid, chunk_id="doc_5_section_0", content="24 months",
                              document_id=5, source_type="section")
        return agent_tools.ReadResult(f"Source [{cid}] (m.md, Warranty):\n24 months", src)

    monkeypatch.setattr(agent_tools, "list_documents", fake_list)
    monkeypatch.setattr(agent_tools, "read_document", fake_read)
    provider = use_provider(Claudeish([
        calls_turn(("list_documents", {})),
        calls_turn(("read_document", {"document_id": 5, "section": "Warranty"})),
        text_turn("24 months."),
    ]))
    events = await run_agent("Warranty?", document_ids=[5, 6])

    assert seen == {"list": [5, 6], "read": (5, "Warranty", [5, 6])}
    assert provider.tool_results[0][0].text.startswith("1 document(s)")
    sources = events["complete"][0]["sources"]
    assert len(sources) == 1 and sources[0]["source_type"] == "section"
    assert events["sources"][0]["sources"][0]["index"] == sources[0]["index"]


async def test_step_limit_answers_from_gathered_results(use_provider, fake_search, monkeypatch):
    monkeypatch.setattr(settings, "NEXUSRAG_AGENT_MAX_STEPS", 3)
    provider = use_provider(Claudeish([
        calls_turn(("search_documents", {"query": "a"})),
        calls_turn(("calculate", {"expression": "1 + 1"})),
        calls_turn(("search_documents", {"query": "c"})),  # still calling at the last step
        text_turn("final answer"),
    ]))
    events = await run_agent("question")

    assert len(provider.tool_results) == 2
    assert provider.tool_results[1][-1].text.endswith(chat_agent._LAST_STEP_NOTE)
    # The third request still asked for tools; the fallback answers without them
    assert fake_search.queries == [("a", 8)]
    final = provider.calls[-1]
    assert final["tools"] is None
    assert "1 + 1 = 2" in final["messages"][-1].content
    assert "Fact 0 about a" in final["messages"][-1].content
    assert events["complete"][0]["answer"] == "final answer"


async def test_tool_mode_setting(use_provider, fake_search, monkeypatch):
    monkeypatch.setattr(settings, "NEXUSRAG_AGENT_TOOLS", "search")
    provider = use_provider(Claudeish([text_turn("hi")]))
    await run_agent("hello")
    assert provider.calls[0]["tools"] == [chat_agent.SEARCH_DOCUMENTS_TOOL]

    monkeypatch.setattr(settings, "NEXUSRAG_AGENT_TOOLS", "all")
    provider = use_provider(FakeProvider([text_turn("hi")]))
    await run_agent("hello")
    assert provider.calls[0]["tools"] == chat_agent.AGENT_TOOLS


async def test_ollama_auto_mode_keeps_single_search_tool(use_provider, fake_search):
    class Ollamaish(FakeProvider):
        name = "ollama"

    provider = use_provider(Ollamaish([text_turn("hi")]))
    await run_agent("hello")
    assert provider.calls[0]["tools"] == [chat_agent.SEARCH_DOCUMENTS_TOOL]


async def test_force_search_ignores_tool_set(use_provider, fake_search):
    provider = use_provider(Claudeish([text_turn("answer")]))
    await run_agent("q", force_search=True)
    assert provider.calls[0]["tools"] is None
