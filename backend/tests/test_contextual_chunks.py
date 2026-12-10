"""Contextual chunk enrichment with a fake provider."""
from __future__ import annotations

import asyncio

from app.core.config import settings
from app.services import contextual_chunks as cc


class FakeProvider:
    name = "fake"

    def __init__(self, fail_on: str | None = None):
        self.fail_on = fail_on
        self.calls: list[tuple[str, str]] = []
        self.active = 0
        self.max_active = 0

    async def acomplete(self, messages, *, system_prompt=None, max_tokens=4096, **_):
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            excerpt = messages[-1].content
            self.calls.append((system_prompt, excerpt))
            await asyncio.sleep(0.01)
            if self.fail_on and self.fail_on in excerpt:
                raise RuntimeError("overloaded")
            chunk = excerpt.split("\n")[1]
            return f"  Context for\n{chunk}.  "
        finally:
            self.active -= 1


async def test_one_context_per_chunk_first_call_alone(monkeypatch):
    monkeypatch.setattr(settings, "NEXUSRAG_CONTEXTUAL_CONCURRENCY", 3)
    provider = FakeProvider(fail_on="chunk-2")
    doc = "Helios report. " + " ".join(f"chunk-{i}" for i in range(6))
    chunks = [f"chunk-{i}" for i in range(6)]

    contexts = await cc.contextualize_chunks(doc, chunks, title="helios.pdf", provider=provider)

    assert contexts[0] == "Context for chunk-0."  # whitespace normalised
    assert contexts[2] == ""  # failure isolated to its chunk
    assert all(contexts[i] == f"Context for chunk-{i}." for i in (1, 3, 4, 5))
    # Every request carries the same system prompt (→ one cache entry) with the document.
    systems = {s for s, _ in provider.calls}
    assert len(systems) == 1 and "helios.pdf" in next(iter(systems)) and doc in next(iter(systems))
    assert provider.calls[0][1].endswith("chunk-0\n</excerpt>")
    assert 1 < provider.max_active <= 3


async def test_long_documents_use_a_window_around_the_chunk(monkeypatch):
    monkeypatch.setattr(settings, "NEXUSRAG_CONTEXTUAL_MAX_DOC_CHARS", 2000)
    doc = "A" * 5000 + " needle chunk text " + "B" * 5000
    provider = FakeProvider()
    await cc.contextualize_chunks(doc, ["needle chunk text"], provider=provider)
    system = provider.calls[0][0]
    assert "needle chunk text" in system
    assert system.count("A") < 1500 and system.count("B") < 1500


async def test_empty_inputs():
    assert await cc.contextualize_chunks("", ["x"], provider=FakeProvider()) == [""]
    assert await cc.contextualize_chunks("doc", [], provider=FakeProvider()) == []


def test_document_window_bounds():
    doc = "0123456789" * 100
    assert cc._document_window(doc, "x", 5000) == doc
    w = cc._document_window(doc, "56789012", 100)
    assert len(w) == 100 and "56789012" in w
