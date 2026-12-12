"""
Shared fixtures for the NexusRAG backend test suite.

The suite runs without Postgres, ChromaDB, model downloads or LLM APIs:
the LLM provider and document retrieval are replaced with scripted fakes.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import AsyncGenerator, Optional

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

# Deterministic settings, independent of any local .env
os.environ.setdefault("LLM_PROVIDER", "gemini")
os.environ.setdefault("GOOGLE_AI_API_KEY", "test-key")
os.environ.setdefault("NEXUSRAG_WARM_MODELS", "false")  # never load real models in tests

# The vector store imports chromadb, which the light test environment does not
# install; tests never talk to Chroma, so a stub module is enough.
try:  # pragma: no cover - depends on environment
    import chromadb  # noqa: F401
except ImportError:  # pragma: no cover
    import types
    from unittest.mock import MagicMock

    class _Stub(types.ModuleType):
        def __getattr__(self, name):
            if name.startswith("__"):
                raise AttributeError(name)
            return MagicMock(name=f"{self.__name__}.{name}")

    for _name in ("chromadb", "chromadb.config"):
        _mod = _Stub(_name)
        _mod.__path__ = []
        sys.modules[_name] = _mod

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://postgres:postgres@localhost:5432/nexusrag_test",
)

from app.schemas.rag import ChatImageRef, ChatSourceChunk  # noqa: E402
from app.services.llm.base import LLMProvider  # noqa: E402
from app.services.llm.types import (  # noqa: E402
    LLMMessage,
    LLMResult,
    LLMUsage,
    StreamChunk,
)


class FakeProvider(LLMProvider):
    """Scripted LLM provider.

    ``script`` is a list of turns; each turn is a list of StreamChunks that
    one ``astream`` call yields (or a callable ``(messages) -> list`` for
    request-dependent turns). Every call is recorded in ``calls``.
    """

    name = "fake"

    def __init__(self, script=None, *, native_tools: bool = True, delay: float = 0.0):
        self.script = list(script or [])
        self.native_tools = native_tools
        self.delay = delay
        self.calls: list[dict] = []

    def complete(self, messages, *, temperature=0.0, max_tokens=4096,
                 system_prompt: Optional[str] = None, think=False):
        return LLMResult(content="ok") if think else "ok"

    async def astream(self, messages, *, temperature=0.0, max_tokens=4096,
                      system_prompt=None, think=False, tools=None
                      ) -> AsyncGenerator[StreamChunk, None]:
        self.calls.append({
            "messages": list(messages),
            "system_prompt": system_prompt,
            "tools": tools,
            "think": think,
        })
        turn = self.script.pop(0) if self.script else [StreamChunk(type="text", text="")]
        if callable(turn):
            turn = turn(messages)
        for chunk in turn:
            if self.delay:
                await asyncio.sleep(self.delay)
            yield chunk

    def supports_vision(self) -> bool:
        return True

    def supports_native_tools(self) -> bool:
        return self.native_tools


def text_turn(text: str, *, usage: LLMUsage | None = None) -> list[StreamChunk]:
    chunks = [StreamChunk(type="text", text=text)]
    if usage:
        chunks.append(StreamChunk(type="usage", usage=usage))
    chunks.append(StreamChunk(type="turn_end", assistant_turn=None))
    return chunks


def tool_turn(query: str, *, preamble: str = "", turn_obj: object = "TURN",
              call_id: str = "call_1", name: str = "search_documents") -> list[StreamChunk]:
    chunks = []
    if preamble:
        chunks.append(StreamChunk(type="text", text=preamble))
    chunks.append(StreamChunk(
        type="function_call",
        function_call={"name": name, "args": {"query": query}, "id": call_id},
    ))
    chunks.append(StreamChunk(type="turn_end", assistant_turn=turn_obj))
    return chunks


class FakeSearch:
    """Stand-in for ``chat_agent._execute_search_documents``."""

    def __init__(self, n_sources: int = 2, with_image: bool = False):
        self.n_sources = n_sources
        self.with_image = with_image
        self.queries: list[tuple[str, int]] = []
        self.opts: list[dict] = []

    async def __call__(self, workspace_id, query, top_k, db, existing_ids, **opts):
        from app.api.chat_agent import _generate_citation_id

        self.queries.append((query, top_k))
        self.opts.append(opts)
        sources, parts = [], []
        for i in range(self.n_sources):
            cid = _generate_citation_id(existing_ids)
            existing_ids.add(cid)
            content = f"Fact {i} about {query}"
            sources.append(ChatSourceChunk(
                index=cid, chunk_id=f"c{i}", content=content, document_id=1, page_no=i + 1,
            ))
            parts.append(f"Source [{cid}]:\n{content}")
        images, img_parts = [], []
        if self.with_image:
            rid = _generate_citation_id(existing_ids)
            existing_ids.add(rid)
            images.append(ChatImageRef(ref_id=rid, image_id="img1", document_id=1, page_no=1))
            img_parts.append({
                "inline_data": {"mime_type": "image/png", "data": b"\x89PNG"},
                "img_ref_id": rid, "page_no": 1,
            })
        return "\n\n---\n\n".join(parts), sources, images, img_parts


@pytest.fixture
def fake_search(monkeypatch):
    from app.api import chat_agent

    search = FakeSearch()
    monkeypatch.setattr(chat_agent, "_execute_search_documents", search)
    return search


@pytest.fixture
def use_provider(monkeypatch):
    """Install a provider instance as the result of ``get_llm_provider()``."""
    import app.services.llm as llm_pkg

    def _install(provider: LLMProvider) -> LLMProvider:
        monkeypatch.setattr(llm_pkg, "get_llm_provider", lambda: provider)
        return provider

    return _install


async def collect(agen) -> dict[str, list]:
    events: dict[str, list] = {}
    async for ev in agen:
        events.setdefault(ev["event"], []).append(ev["data"])
    return events


def run_agent(message: str, *, history=None, thinking=False, force_search=False,
              system_prompt: str = "SYS", **kwargs):
    from app.api.chat_agent import agent_chat_stream

    return collect(agent_chat_stream(
        workspace_id=1, message=message, history=history or [],
        enable_thinking=thinking, db=None, system_prompt=system_prompt,
        force_search=force_search, **kwargs,
    ))


__all__ = [
    "FakeProvider", "FakeSearch", "text_turn", "tool_turn", "run_agent", "LLMMessage",
]


@pytest.fixture
async def pg_sessionmaker():
    """Fresh schema on a real Postgres; skipped when none is reachable
    (unless REQUIRE_TEST_DATABASE=1, as in CI)."""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.models  # noqa: F401  (register every table)
    from app.core.database import Base

    engine = create_async_engine(TEST_DATABASE_URL)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)
    except Exception as e:  # pragma: no cover - environment dependent
        await engine.dispose()
        if os.environ.get("REQUIRE_TEST_DATABASE"):
            raise
        pytest.skip(f"Postgres not available at {TEST_DATABASE_URL}: {e}")
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()
