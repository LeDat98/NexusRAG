"""
Contextual chunk enrichment ("contextual retrieval")
====================================================

A chunk such as "Revenue grew 50% to USD 87 million" loses its subject once it
is cut out of its document. Before indexing, the LLM writes one or two
sentences that situate each chunk in the whole document ("From Helios
Robotics' 2024 annual report, financial results section; ...").

The context is prepended to the chunk for embedding, BM25 and reranking, while
users still see the original chunk text.

The document goes in the system prompt, which the Claude provider marks as a
prompt-cache breakpoint: the first request writes it to the cache and every
following chunk reads it at a tenth of the input price. The first chunk is
therefore processed alone, the rest concurrently.

Off by default (``NEXUSRAG_CONTEXTUAL_CHUNKS``) since it costs one LLM call
per chunk; ``NEXUSRAG_CONTEXTUAL_MODEL`` picks a cheaper Claude model for it.
"""
from __future__ import annotations

import asyncio
import logging

from app.core.config import settings
from app.services.llm.types import LLMMessage

logger = logging.getLogger(__name__)

_INSTRUCTIONS = """\
You situate excerpts of a document for a search index.
For the excerpt in the user message, write one or two short sentences that \
place it in the document: which document (title, organisation, period) and \
which part or topic it belongs to, plus any subject that the excerpt only \
refers to implicitly (e.g. "the company" → its name). Write in the language of \
the document. Answer with the context sentences only, no preamble, and do not \
repeat the excerpt."""


def _contextual_provider():
    from app.services.llm import get_llm_provider

    provider = get_llm_provider()
    model = settings.NEXUSRAG_CONTEXTUAL_MODEL
    if model and getattr(provider, "name", "") == "anthropic":
        from app.services.llm.anthropic import AnthropicLLMProvider

        return AnthropicLLMProvider(
            api_key=settings.ANTHROPIC_API_KEY,
            model=model,
            effort="low",
            enable_fallback=False,
            base_url=settings.ANTHROPIC_BASE_URL or None,
        )
    return provider


def _document_window(document: str, chunk: str, max_chars: int) -> str:
    """The whole document if it fits, else a window centred on the chunk."""
    if len(document) <= max_chars:
        return document
    anchor = document.find(chunk[:80]) if chunk else -1
    if anchor < 0:
        anchor = 0
    start = max(0, min(anchor - max_chars // 2, len(document) - max_chars))
    return document[start:start + max_chars]


async def contextualize_chunks(
    document: str,
    chunks: list[str],
    title: str = "",
    provider=None,
) -> list[str]:
    """One context string per chunk ("" when generation failed for it)."""
    if not chunks or not document.strip():
        return [""] * len(chunks)
    provider = provider or _contextual_provider()
    # Long documents: each chunk gets a window around it (cached per window).
    max_chars = max(2000, settings.NEXUSRAG_CONTEXTUAL_MAX_DOC_CHARS)
    header = f"Document title: {title}\n\n" if title else ""

    async def one(chunk: str) -> str:
        window = _document_window(document, chunk, max_chars)
        system = f"{_INSTRUCTIONS}\n\n<document>\n{header}{window}\n</document>"
        try:
            text = await provider.acomplete(
                [LLMMessage(role="user", content=f"<excerpt>\n{chunk}\n</excerpt>")],
                system_prompt=system,
                max_tokens=200,
            )
            text = text if isinstance(text, str) else getattr(text, "content", "")
            return " ".join((text or "").split())[:600]
        except Exception as e:
            logger.warning("Chunk context generation failed: %s", e)
            return ""

    # Warm the prompt cache with the first chunk, then fan out.
    results = [await one(chunks[0])]
    sem = asyncio.Semaphore(max(1, settings.NEXUSRAG_CONTEXTUAL_CONCURRENCY))

    async def limited(chunk: str) -> str:
        async with sem:
            return await one(chunk)

    results += await asyncio.gather(*(limited(c) for c in chunks[1:]))
    done = sum(1 for r in results if r)
    logger.info("Contextualised %d/%d chunks", done, len(chunks))
    return results
