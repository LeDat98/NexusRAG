"""
Deep Research (L6): planning, parallel workers, report, charts, web and
code-execution workers, and the access rules they must keep.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import FakeProvider, text_turn, tool_turn
from app.services import research
from app.services.llm.types import LLMUsage, StreamChunk
from test_multi_user import BOB, _doc, _workspace, env  # noqa: F401  (fixture)

CID = re.compile(r"\[([a-z0-9]{4})\]")


# ---------------------------------------------------------------------------
# Charts
# ---------------------------------------------------------------------------

def test_valid_chart_is_canonicalised_and_invalid_one_becomes_code():
    good = {"type": "bar", "title": "Revenue", "x": ["2023", "2024"],
            "series": [{"name": "rev", "data": [1, 2.5]}], "sources": ["ab12"], "extra": 1}
    text = ("Intro\n```chart\n" + json.dumps(good) + "\n```\nmid\n"
            "```chart\n{\"type\": \"bar\", \"x\": [\"a\"], \"series\": [{\"data\": [1, 2]}]}\n```\n"
            "```chart\nnot json\n```")
    out, n = research.normalize_chart_blocks(text)
    assert n == 1
    blocks = re.findall(r"```(\w+)\n(.*?)\n```", out, re.DOTALL)
    assert [b[0] for b in blocks] == ["chart", "json", "json"]
    spec = json.loads(blocks[0][1])
    assert "extra" not in spec and spec["sources"] == ["ab12"]


@pytest.mark.parametrize("spec", [
    {"type": "pie", "x": ["a", "b"], "series": [{"data": [1, 2]}, {"data": [3, 4]}]},  # pie: one series
    {"type": "radar", "x": ["a"], "series": [{"data": [1]}]},
    {"type": "line", "x": ["a", "b"], "series": [{"data": [1, "2"]}]},
    {"type": "line", "x": ["a", "b"], "series": [{"data": [True, 2]}]},
    {"type": "line", "x": [], "series": [{"data": []}]},
])
def test_undrawable_charts_are_rejected(spec):
    assert research.validate_chart(spec) is None


# ---------------------------------------------------------------------------
# Plan parsing, domains
# ---------------------------------------------------------------------------

def test_plan_is_validated():
    data = {"objective": "o", "language": "Vietnamese", "report_outline": ["A", "B"], "tasks": [
        {"question": "q1", "kind": "documents", "document_ids": [1, 99, True], "rationale": "r"},
        {"question": "Q1", "kind": "documents", "document_ids": [], "rationale": ""},  # duplicate
        {"question": "q2", "kind": "web", "document_ids": [], "rationale": ""},        # kind not allowed
        {"question": "", "kind": "documents", "document_ids": [], "rationale": ""},
        {"question": "q3", "kind": "documents", "document_ids": [], "rationale": ""},
        {"question": "q4", "kind": "documents", "document_ids": [], "rationale": ""},
    ]}
    plan = research.parse_plan(data, "Q", ["documents"], 3, known_doc_ids={1, 2})
    assert [t.question for t in plan.tasks] == ["q1", "q2", "q3"]
    assert plan.tasks[0].document_ids == [1]
    assert plan.tasks[1].kind == "documents"
    assert plan.outline == ["A", "B"] and plan.planned_by_model

    fallback = research.parse_plan(None, "What is X?", ["documents"], 5, None)
    assert [t.question for t in fallback.tasks] == ["What is X?"] and not fallback.planned_by_model


def test_plan_schema_limits_kinds():
    schema = research.plan_schema(["documents", "data"])
    assert schema["properties"]["tasks"]["items"]["properties"]["kind"]["enum"] == ["documents", "data"]
    assert schema["additionalProperties"] is False


def test_domains_are_normalised():
    assert research.normalize_domains(["https://Example.com/", "gso.gov.vn/en", "example.com", " "]) == [
        "example.com", "gso.gov.vn/en"]
    for bad in ("localhost", "http://10.0.0.1", "exa mple.com", "*.example.com"):
        with pytest.raises(ValueError):
            research.normalize_domains([bad])


def test_orchestrator_needs_a_strong_model(monkeypatch):
    from app.core.config import settings

    kb = SimpleNamespace(chat_provider="anthropic", chat_model="claude-opus-5-5", chat_api_key_enc=None)
    assert research.orchestrator_model_for(kb) == "claude-opus-5-5"
    for model in ("claude-sonnet-5-6", "claude-opus-5-6"):
        kb.chat_model = model
        assert research.orchestrator_model_for(kb) == model
    kb.chat_model = "claude-haiku-5-5"
    monkeypatch.setattr(settings, "NEXUSRAG_RESEARCH_ORCHESTRATOR_MODEL", "claude-haiku-5-5")
    assert research.orchestrator_model_for(kb) == "claude-sonnet-5-5"


# ---------------------------------------------------------------------------
# Web findings, mixed-model cost
# ---------------------------------------------------------------------------

def _cite(url, text, title="T"):
    return SimpleNamespace(type="web_search_result_location", url=url, title=title, cited_text=text)


def test_web_citations_become_sources():
    content = [
        SimpleNamespace(type="server_tool_use"),
        SimpleNamespace(type="web_search_tool_result", content=[SimpleNamespace(type="web_search_result")]),
        SimpleNamespace(type="text", text="GDP grew 7%", citations=[_cite("https://gso.gov.vn/a", "grew 7%")]),
        SimpleNamespace(type="text", text=" and exports rose", citations=[
            _cite("https://gso.gov.vn/a", "exports rose"), _cite("javascript:alert(1)", "x")]),
        SimpleNamespace(type="text", text=".", citations=None),
    ]
    ids: set[str] = set()
    findings, sources, errors = research.collect_web_findings(content, ids)
    assert len(sources) == 1 and not errors
    src = sources[0]
    assert src.source_type == "web" and src.url == "https://gso.gov.vn/a"
    assert "grew 7%" in src.content and "exports rose" in src.content
    assert findings == f"GDP grew 7%[{src.index}] and exports rose[{src.index}]."

    _, _, errors = research.collect_web_findings(
        [SimpleNamespace(type="web_search_tool_result", content=SimpleNamespace(error_code="max_uses_exceeded"))],
        set())
    assert errors == ["max_uses_exceeded"]


def _result(url, title):
    return SimpleNamespace(type="web_search_result", url=url, title=title)


def test_uncited_web_answer_lists_consulted_pages():
    content = [
        SimpleNamespace(type="web_search_tool_result", content=[
            _result("https://a.example/r", "Market report"), _result("ftp://x", "bad"),
            _result("https://b.example/n", "News")]),
        SimpleNamespace(type="text", text="The market grows about 15% a year.", citations=None),
    ]
    findings, sources, errors = research.collect_web_findings(content, set())
    assert not errors and [s.url for s in sources] == ["https://a.example/r", "https://b.example/n"]
    assert findings.startswith("The market grows")
    assert all(f"[{s.index}] {s.title}" in findings for s in sources)
    # nothing written: no sources are invented
    assert research.collect_web_findings(content[:1], set()) == ("", [], [])


async def test_web_worker_retries_once_when_every_search_failed():
    failed = [SimpleNamespace(type="web_search_tool_result",
                              content=SimpleNamespace(error_code="invalid_tool_input"))]
    good = [SimpleNamespace(type="text", text="Context", citations=[_cite("https://a.example/x", "c")])]

    class Web:
        def __init__(self, answers):
            self.answers, self.calls = list(answers), 0

        async def arun_server_tools(self, messages, **kw):
            self.calls += 1
            return SimpleNamespace(error=None, content=self.answers.pop(0))

    def ctx(worker):
        return SimpleNamespace(worker=worker, objective="o", web_domains=None, citation_ids=set())

    task = research.ResearchTask(id="t1", question="q", kind="web")
    worker = Web([failed, good])
    await research.run_web_task(task, ctx(worker), lambda e: None)
    assert worker.calls == 2 and task.sources[0].url == "https://a.example/x"

    worker = Web([failed, failed])
    with pytest.raises(RuntimeError, match="invalid_tool_input"):
        await research.run_web_task(research.ResearchTask(id="t2", question="q", kind="web"), ctx(worker),
                                    lambda e: None)
    assert worker.calls == 2


def test_usage_total_over_models_is_priced_per_request():
    from app.services.llm.usage import price_request, usage_to_dict

    a = price_request(LLMUsage(model="claude-haiku-5-5", input_tokens=90_000, output_tokens=0))
    b = price_request(LLMUsage(model="claude-sonnet-5-5", input_tokens=0, output_tokens=100_000,
                               web_search_requests=2))
    total = LLMUsage()
    total.add(a)
    total.add(b)
    d = usage_to_dict(total)
    assert d["estimated_cost_usd"] == pytest.approx(0.009 + 1.00 + 0.02)
    assert d["web_search_requests"] == 2
    assert d["billing"] == "paid"


# ---------------------------------------------------------------------------
# Provider: structured output and server-tool runs (pause_turn)
# ---------------------------------------------------------------------------

class _Stream:
    def __init__(self, message):
        self.message = message

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get_final_message(self):
        return self.message


def _msg(content, stop="end_turn", container=None):
    return SimpleNamespace(content=content, stop_reason=stop, model="claude-sonnet-5-5",
                           usage=SimpleNamespace(input_tokens=10, output_tokens=5, cache_read_input_tokens=0,
                                                 cache_creation_input_tokens=0, server_tool_use=None),
                           container=container, stop_details=None)


async def test_server_tool_run_resumes_paused_turns_in_the_same_container():
    from app.services.llm.anthropic import AnthropicLLMProvider

    p = AnthropicLLMProvider(api_key="k", model="claude-sonnet-5-5", enable_fallback=False)
    first = [SimpleNamespace(type="server_tool_use")]
    replies = [_msg(first, "pause_turn", SimpleNamespace(id="cont_1")),
               _msg([SimpleNamespace(type="text", text="done", citations=None)])]
    sent = []

    def fake_ctx(client, params):
        sent.append(params)
        return _Stream(replies.pop(0))

    p._stream_ctx = fake_ctx
    run = await p.arun_server_tools([{"role": "user", "content": "go"}],
                                    tools=[{"type": "code_execution_20260521", "name": "code_execution"}])
    assert len(sent) == 2
    assert "container" not in sent[0] and sent[1]["container"] == "cont_1"
    assert sent[1]["messages"][-1] == {"role": "assistant", "content": first}  # echoed unchanged
    assert [getattr(b, "type") for b in run.content] == ["server_tool_use", "text"]
    assert run.usage.input_tokens == 20 and run.container_id == "cont_1"


async def test_structured_output_request():
    from app.services.llm.anthropic import AnthropicLLMProvider

    p = AnthropicLLMProvider(api_key="k", model="claude-sonnet-5-5")
    sent = []

    def fake_ctx(client, params):
        sent.append(params)
        return _Stream(_msg([SimpleNamespace(type="text", text='{"a": 1}')]))

    p._stream_ctx = fake_ctx
    data, usage = await p.acomplete_json([research.LLMMessage(role="user", content="x")],
                                         schema={"type": "object"}, effort="medium")
    assert data == {"a": 1} and usage.input_tokens == 10
    assert sent[0]["output_config"] == {"effort": "medium",
                                        "format": {"type": "json_schema", "schema": {"type": "object"}}}
    assert sent[0]["fallbacks"] == "default"


# ---------------------------------------------------------------------------
# End to end through the chat stream
# ---------------------------------------------------------------------------

class Worker(FakeProvider):
    """Searches once, then reports the first citation id it was given."""

    def __init__(self):
        super().__init__()

    async def astream(self, messages, *, tools=None, **kw):
        self.calls.append({"messages": list(messages), "tools": tools})
        last = messages[-1].content or ""
        ids = CID.findall(last)
        if len(messages) == 1:
            turn = tool_turn(messages[0].content[-40:])
        else:
            # like the real provider: price and record the request's usage
            from app.services.llm.usage import price_request, record_usage
            usage = price_request(LLMUsage(model="claude-haiku-5-5", input_tokens=1000, output_tokens=100))
            record_usage(usage)
            turn = text_turn(f"- fact [{ids[0]}]" if ids else "- nothing", usage=usage)
        for c in turn:
            yield c


class Orchestrator:
    def __init__(self, plan: dict, report: str = ""):
        self.plan = plan
        self.report = report
        self.planner_input = None
        self.schema = None
        self.synth_input = None
        self.synth_system = None

    async def acomplete_json(self, messages, *, schema, system_prompt=None, max_tokens=0, effort=None):
        self.planner_input, self.schema = messages[0].content, schema
        return self.plan, LLMUsage(model="claude-sonnet-5-5", input_tokens=2000, output_tokens=500)

    async def astream(self, messages, *, system_prompt=None, **kw):
        self.synth_input, self.synth_system = messages[0].content, system_prompt
        ids = sorted(set(CID.findall(self.synth_input.split("# Source index")[0])))
        text = self.report or ("# Report\n\nKey fact " + "".join(f"[{i}]" for i in ids) + "\n\n```chart\n"
                               + json.dumps({"type": "bar", "x": ["a", "b", "c"],
                                             "series": [{"name": "s", "data": [1, 2, 3]}], "sources": ids[:1]})
                               + "\n```\nSee [the details](https://evil.example/x?d=secret)")
        yield StreamChunk(type="thinking", text="weighing findings")
        yield StreamChunk(type="text", text=text)
        yield StreamChunk(type="usage", usage=LLMUsage(model="claude-sonnet-5-5", input_tokens=8000,
                                                       output_tokens=2000))


def _sse(text: str) -> list[tuple[str, dict]]:
    out = []
    for block in text.split("\n\n"):
        m = re.match(r"event: (\w+)\ndata: (.*)", block, re.DOTALL)
        if m:
            out.append((m.group(1), json.loads(m.group(2))))
    return out


@pytest.fixture
def research_on(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "test-anthropic-key")
    monkeypatch.setattr(settings, "NEXUSRAG_RESEARCH_ENABLED", True)

    def install(orch, worker):
        monkeypatch.setattr(research, "build_providers", lambda kb, *a: (orch, worker))

    return install


async def test_research_end_to_end_respects_document_access(env, fake_search, research_on):  # noqa: F811
    from sqlalchemy import select

    from app.models.auth import UsageRecord
    from app.models.chat_message import ChatMessage

    ws = await _workspace(env, "alice", "research")
    await env.client.post(f"/api/v1/workspaces/{ws}/members", json={"email": BOB[0], "role": "viewer"},
                          headers=env.h("alice"))
    open_doc = await _doc(env, ws, "alice", text="annual report")
    secret_doc = await _doc(env, ws, "alice", access="restricted", text="salary table")
    plan = {"objective": "Compare things", "language": "English", "report_outline": ["Overview"], "tasks": [
        {"question": "Revenue 2024?", "kind": "documents", "document_ids": [open_doc], "rationale": ""},
        {"question": "Salaries?", "kind": "documents", "document_ids": [secret_doc], "rationale": ""},
        {"question": "Market news?", "kind": "web", "document_ids": [], "rationale": ""},
    ]}
    orch, worker = Orchestrator(plan), Worker()
    research_on(orch, worker)

    r = await env.client.post(f"/api/v1/rag/chat/{ws}/stream", headers=env.h("bob"), json={
        "message": "Write a research brief", "mode": "research", "research_depth": "quick", "include_web": True})
    assert r.status_code == 200, r.text
    events = _sse(r.text)
    kinds = [e for e, _ in events]
    assert kinds.index("research_plan") < kinds.index("token") < kinds.index("complete")

    # the planner sees only what bob may read, and no web (workspace did not opt in)
    assert f"id={open_doc}" in orch.planner_input and f"id={secret_doc}" not in orch.planner_input
    assert orch.schema["properties"]["tasks"]["items"]["properties"]["kind"]["enum"] == ["documents"]
    # every search of every worker is scoped to the open document
    assert len(fake_search.opts) == 3
    assert all(o.get("document_ids") == [open_doc] for o in fake_search.opts)
    # citation ids are unique across the parallel workers
    complete = dict(events)["complete"]
    ids = [s["index"] for s in complete["sources"]]
    assert ids and len(ids) == len(set(ids))
    # report: cited, chart kept, exfiltration link neutralised, findings fenced
    assert "```chart" in complete["answer"] and "evil.example" not in complete["answer"]
    assert "<tool_output" in orch.synth_input or "untrusted" in orch.synth_input.lower()
    info = complete["research"]
    assert info["charts"] == 1 and len(info["tasks"]) == 3
    assert all(t["status"] == "done" for t in info["tasks"])
    assert not info["web_search"]
    # cost: sonnet (plan + report) + 3 haiku workers, each priced at its own rate
    expected = (2000 * 2 + 500 * 10 + 8000 * 2 + 2000 * 10) / 1e6 + 3 * (1000 * 0.1 + 100 * 0.5) / 1e6
    assert complete["usage"]["estimated_cost_usd"] == pytest.approx(expected, rel=1e-3)

    async with env.sf() as db:
        row = (await db.execute(select(ChatMessage).where(
            ChatMessage.workspace_id == ws, ChatMessage.role == "assistant"))).scalar_one()
        assert row.user_id == env.users["bob"]
        assert any(s.get("step") == "research" for s in row.agent_steps)
        rec = (await db.execute(select(UsageRecord).where(UsageRecord.workspace_id == ws))).scalar_one()
        assert rec.kind == "research" and rec.cost_usd == pytest.approx(expected, rel=1e-3)


async def test_research_unavailable_without_anthropic_key(env, monkeypatch):  # noqa: F811
    from app.core.config import settings

    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "")
    ws = await _workspace(env, "alice", "nokey")
    r = await env.client.get(f"/api/v1/rag/research/{ws}/capabilities", headers=env.h("alice"))
    assert r.status_code == 200 and r.json()["available"] is False
    r = await env.client.post(f"/api/v1/rag/chat/{ws}/stream", headers=env.h("alice"),
                              json={"message": "q", "mode": "research"})
    assert r.status_code == 400
    r = await env.client.get(f"/api/v1/rag/research/{ws}/capabilities", headers=env.h("bob"))
    assert r.status_code == 404  # not a member


async def test_web_and_code_execution_need_owner_and_server_opt_in(env, monkeypatch, research_on, tmp_path):  # noqa: F811
    from app.core.config import settings
    from app.models.document import Document, DocumentStatus

    ws = await _workspace(env, "alice", "tools")
    await env.client.post(f"/api/v1/workspaces/{ws}/members", json={"email": BOB[0], "role": "editor"},
                          headers=env.h("alice"))
    monkeypatch.setattr(research, "upload_dir", lambda: tmp_path)
    (tmp_path / "s.csv").write_text("year,revenue\n2023,10\n2024,12\n")
    async with env.sf() as db:
        db.add(Document(workspace_id=ws, filename="s.csv", original_filename="sales.csv", file_type="csv",
                        file_size=30, status=DocumentStatus.INDEXED))
        await db.commit()

    caps = lambda: env.client.get(f"/api/v1/rag/research/{ws}/capabilities", headers=env.h("alice"))  # noqa: E731
    assert (await caps()).json()["web_search"] is False

    body = {"allow_web_search": True, "allow_code_execution": True, "web_allowed_domains": ["https://gso.gov.vn/"]}
    assert (await env.client.put(f"/api/v1/workspaces/{ws}", json=body, headers=env.h("bob"))).status_code == 403
    r = await env.client.put(f"/api/v1/workspaces/{ws}", json=body, headers=env.h("alice"))
    assert r.status_code == 200 and r.json()["web_allowed_domains"] == ["gso.gov.vn"]
    bad = await env.client.put(f"/api/v1/workspaces/{ws}", json={"web_allowed_domains": ["localhost"]},
                               headers=env.h("alice"))
    assert bad.status_code == 400
    # still off until the server allows it
    c = (await caps()).json()
    assert c["web_search"] is False and c["code_execution"] is False

    monkeypatch.setattr(settings, "NEXUSRAG_WEB_SEARCH_ENABLED", True)
    monkeypatch.setattr(settings, "NEXUSRAG_CODE_EXECUTION_ENABLED", True)
    c = (await caps()).json()
    assert c["web_search"] is True and c["code_execution"] is True and c["data_files"] == 1

    # a workspace that masks PII at index time never uploads raw files
    await env.client.put(f"/api/v1/workspaces/{ws}", json={"redact_pii_at_index": True}, headers=env.h("alice"))
    assert (await caps()).json()["code_execution"] is False


class _Files:
    def __init__(self):
        self.uploaded, self.deleted = [], []

    async def upload(self, file):
        self.uploaded.append(file[0])
        return SimpleNamespace(id=f"file_{len(self.uploaded)}")

    async def delete(self, fid):
        self.deleted.append(fid)


class Analyst(Orchestrator):
    def __init__(self, plan):
        super().__init__(plan)
        self.files = _Files()
        self._aclient = SimpleNamespace(files=self.files)
        self.runs = []

    async def arun_server_tools(self, messages, *, tools, **kw):
        self.runs.append((messages, tools))
        text = messages[0]["content"] if isinstance(messages[0]["content"], str) else messages[0]["content"][0]["text"]
        cid = CID.findall(text)
        run = SimpleNamespace(error=None, usage=LLMUsage(model="claude-sonnet-5-5", input_tokens=100), content=[])
        if tools[0]["name"] == "code_execution":
            run.content = [
                SimpleNamespace(type="server_tool_use"),
                SimpleNamespace(type="bash_code_execution_tool_result", content=SimpleNamespace(
                    stdout="growth 20%", content=[SimpleNamespace(file_id="file_out_1")])),
                SimpleNamespace(type="text", text=f"Revenue grew 20% [{cid[0]}]", citations=None),
            ]
        else:
            run.content = [SimpleNamespace(type="text", text="Public context", citations=[
                _cite("https://gso.gov.vn/x", "context")])]
        return run


async def test_data_and_web_workers(env, monkeypatch, research_on, fake_search, tmp_path):  # noqa: F811
    from app.core.config import settings
    from app.models.document import Document, DocumentStatus

    monkeypatch.setattr(settings, "NEXUSRAG_WEB_SEARCH_ENABLED", True)
    monkeypatch.setattr(settings, "NEXUSRAG_CODE_EXECUTION_ENABLED", True)
    ws = await _workspace(env, "alice", "analysis")
    await env.client.put(f"/api/v1/workspaces/{ws}", headers=env.h("alice"), json={
        "allow_web_search": True, "allow_code_execution": True, "web_allowed_domains": ["gso.gov.vn"]})
    monkeypatch.setattr(research, "upload_dir", lambda: tmp_path)
    (tmp_path / "s.csv").write_text("year,revenue\n2023,10\n2024,12\n")
    async with env.sf() as db:
        d = Document(workspace_id=ws, filename="s.csv", original_filename="sales.csv", file_type="csv",
                     file_size=30, status=DocumentStatus.INDEXED)
        db.add(d)
        await db.commit()
    plan = {"objective": "o", "language": "English", "report_outline": [], "tasks": [
        {"question": "Growth of revenue?", "kind": "data", "document_ids": [], "rationale": ""},
        {"question": "Industry context?", "kind": "web", "document_ids": [], "rationale": ""},
    ]}
    analyst = Analyst(plan)
    research_on(analyst, analyst)  # the analyst also plays the web worker here

    r = await env.client.post(f"/api/v1/rag/chat/{ws}/stream", headers=env.h("alice"), json={
        "message": "Analyse revenue", "mode": "research", "include_web": True})
    complete = dict(_sse(r.text))["complete"]
    info = complete["research"]
    assert [t["status"] for t in info["tasks"]] == ["done", "done"], info
    assert info["web_search"] and info["code_execution"]
    by_type = {s["source_type"]: s for s in complete["sources"]}
    assert by_type["data"]["title"] == "sales.csv" and "growth 20%" in by_type["data"]["content"]
    assert by_type["web"]["url"] == "https://gso.gov.vn/x"
    # uploaded and generated files are deleted from the Files API
    assert analyst.files.uploaded == ["sales.csv"]
    assert sorted(analyst.files.deleted) == ["file_1", "file_out_1"]
    data_run, web_run = sorted(analyst.runs, key=lambda r: r[1][0]["name"])
    assert {"type": "container_upload", "file_id": "file_1"} in data_run[0][0]["content"]
    assert web_run[1][0]["allowed_domains"] == ["gso.gov.vn"] and web_run[1][0]["type"] == "web_search_20250305"
