"""
Chat Agent — Semi-Agentic SSE Streaming for NexusRAG
====================================================

Provides an SSE streaming endpoint where the LLM decides whether to call
``search_documents`` or answer directly, streaming thinking + tokens in real-time.

SSE Event Types:
  - status:         {"step": str, "detail": str}
  - thinking:       {"text": str}
  - sources:        {"sources": [...]}
  - images:         {"image_refs": [...]}
  - token:          {"text": str}
  - token_rollback: {}
  - complete:       {"answer": str, "sources": [...], ...}
  - error:          {"message": str}
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import string
import time
import uuid
from typing import AsyncGenerator, Optional

from fastapi import Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_db
from app.models.knowledge_base import KnowledgeBase
from app.models.document import DocumentImage
from app.schemas.rag import (
    ChatRequest,
    ChatSourceChunk,
    ChatImageRef,
)
from app.services import agent_tools
from app.services.agent_tools import (
    CALCULATE_TOOL,
    LIST_DOCUMENTS_TOOL,
    READ_DOCUMENT_TOOL,
    CalculationError,
)
from app.services import activity, safety
from app.services.file_search import FileSearchError
from app.services.file_tools import FILE_TOOL_NAMES, FILE_TOOLS, FileToolRunner, file_tools_prompt
from app.services.llm.context import ContextTracker, window_for
from app.services.llm.types import LLMImagePart, LLMMessage, ToolCallResult, ToolSpec

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

MAX_AGENT_ITERATIONS = 3
MAX_VISION_IMAGES = 3
SSE_HEARTBEAT_INTERVAL = 15  # seconds

_CITATION_ID_CHARS = string.ascii_lowercase + string.digits


def _generate_citation_id(existing: set[str]) -> str:
    """Generate a unique 4-char alphanumeric citation ID."""
    while True:
        cid = "".join(random.choices(_CITATION_ID_CHARS, k=4))
        if any(c.isalpha() for c in cid) and cid not in existing:
            return cid


# ---------------------------------------------------------------------------
# Tool definitions
# ---------------------------------------------------------------------------

# One provider-neutral definition; each provider converts it to its native
# format (Gemini FunctionDeclaration, Claude tool, Ollama/OpenAI function).
SEARCH_DOCUMENTS_TOOL = ToolSpec(
    name="search_documents",
    description=(
        "Search the knowledge base for relevant document sections. "
        "Use this tool when the user asks about document content, data, or facts. "
        "IMPORTANT: Rewrite the user's question as a detailed, specific search query "
        "to get better retrieval results. "
        "Do NOT use this tool for greetings, chitchat, or non-document questions."
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": (
                    "A rewritten, detailed search query based on the user's question. "
                    "Examples: 'revenue?' → 'total revenue figures and financial performance metrics'. "
                    "'AI là gì?' → 'định nghĩa trí tuệ nhân tạo, lịch sử và ứng dụng'"
                ),
            },
            "alternative_queries": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Optional: up to 3 differently worded queries searched in parallel with "
                    "'query' (synonyms, the wording the documents likely use, the other language, "
                    "key names/codes on their own). Use them for ambiguous or multi-part questions."
                ),
            },
            "top_k": {
                "type": "integer",
                "description": "Number of relevant chunks to retrieve (default: 8, max: 10)",
            },
        },
        "required": ["query"],
    },
)


# ---------------------------------------------------------------------------
# Ollama prompt-based tool calling — MANDATORY search before answering
# ---------------------------------------------------------------------------

OLLAMA_TOOL_SYSTEM = """\
## TOOL: search_documents

You have ONE tool: search_documents.  You call it by outputting EXACTLY:

<tool_call>{"name": "search_documents", "arguments": {"query": "<rewritten query>"}}</tool_call>

### ABSOLUTE RULES (violations are FATAL errors)

1. **Except for simple conversational messages, ALWAYS CALL search_documents FIRST.**
   Simple conversational messages that do NOT require a tool call:
   - Greetings: "hello", "xin chào", "hi", "hey", "good morning", etc.
   - Acknowledgements: "cảm ơn", "thank you", "thanks", "ok", "got it", etc.
   - Farewells: "bye", "goodbye", "tạm biệt", etc.
   For ALL other messages — questions, requests, factual queries, analysis — you MUST
   call search_documents before answering. Your knowledge is UNRELIABLE; only document
   sources are trustworthy. If you are unsure whether a message needs a search, SEARCH.

2. **Your ENTIRE first response to a searchable query must be ONLY the <tool_call> block.**
   No text before it. No text after it. No explanation. Just the tool call.

3. **NEVER say "the documents do not contain this information" UNLESS you have already
   called search_documents in THIS turn.** Even if previous context seems sufficient,
   you MUST search again — previous results may be incomplete.

4. **Rewrite the query** to be specific and detailed.
   "doanh thu" → "doanh thu thuần, tổng doanh thu theo năm, tăng trưởng doanh thu"
   "AI model" → "AI model architecture, performance benchmarks, training details"

5. After receiving search results, answer using ONLY those sources with citations.
   Format: claim text[source_id]. Example: Doanh thu đạt 4.850 tỷ VNĐ[a3x9].

6. **ALWAYS include relevant rich content from sources:**
   - Images/Diagrams/Charts: reference as [IMG-xxxx]
   - Tables: reproduce key data preserving structure
   - Math formulas: include LaTeX exactly as in sources
   - Code snippets: include with language tags
"""

OLLAMA_TOOL_REMINDER = (
    "\n\n[SYSTEM REMINDER] If this is a question or request, you MUST call search_documents FIRST. "
    "Output ONLY: <tool_call>{\"name\": \"search_documents\", \"arguments\": {\"query\": \"...\"}}</tool_call> "
    "Exception: simple greetings, thanks, or farewells do NOT require a tool call — respond directly. "
    "For everything else, searching is MANDATORY."
)

# ---------------------------------------------------------------------------
# Gemini system prompt reinforcement — enforce tool calling for questions
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Ollama native tool calling (Gemma 4, Qwen 3.5, Llama 4, etc.)
# ---------------------------------------------------------------------------

OLLAMA_NATIVE_TOOL_SYSTEM = """\

## Tool Usage (MANDATORY)

You have a tool called `search_documents` that searches the knowledge base.

### ABSOLUTE RULES:
1. For ALL user questions, requests, factual queries, or analysis — you MUST call \
`search_documents` FIRST before answering. Your knowledge is UNRELIABLE; only \
document sources are trustworthy.
2. Only skip the tool call for simple conversational messages:
   - Greetings: "hello", "xin chào", "hi", "hey", etc.
   - Acknowledgements: "cảm ơn", "thank you", "thanks", "ok", etc.
   - Farewells: "bye", "goodbye", "tạm biệt", etc.
3. NEVER say "the documents do not contain this information" or similar UNLESS you \
have already called `search_documents` in THIS turn. Even if previous context \
seems sufficient, you MUST search again — previous results may be incomplete.
4. Rewrite the user's query to be specific and detailed for better retrieval.
5. After receiving search results, answer using ONLY those sources with citations.
   Format: claim text[source_id]. Example: Doanh thu đạt 4.850 tỷ VNĐ[a3x9].
6. ALWAYS include relevant rich content from sources in your answer:
   - **Images/Diagrams/Charts**: Reference as [IMG-xxxx] when sources mention them.
   - **Tables**: Reproduce key data from tables, preserving structure.
   - **Math formulas**: Include LaTeX formulas exactly as they appear in sources.
   - **Code snippets**: Include code blocks with language tags.
   Do NOT omit these — they are essential parts of the answer.
"""

NATIVE_TOOL_SYSTEM = """\

## Tool Usage (MANDATORY)

You have a tool called `search_documents` that searches the knowledge base.

### ABSOLUTE RULES:
1. For ALL user questions, requests, factual queries, or analysis — you MUST call \
`search_documents` FIRST before answering. Even if the conversation history \
contains relevant information, you MUST search again to get fresh, accurate sources.
2. Only skip the tool call for simple conversational messages:
   - Greetings: "hello", "xin chào", "hi", "hey", etc.
   - Acknowledgements: "cảm ơn", "thank you", "thanks", "ok", etc.
   - Farewells: "bye", "goodbye", "tạm biệt", etc.
3. NEVER answer a question using information from previous turns without searching. \
Your previous answers may contain outdated or incomplete information.
4. NEVER say "the documents do not contain this information" or similar UNLESS you \
have already called `search_documents` in THIS turn.
5. NEVER reuse citation IDs from previous answers. Each answer must have its own \
fresh sources from a new search.
6. Rewrite the user's query to be specific and detailed for better retrieval.
7. ALWAYS include relevant rich content from sources in your answer:
   - **Images/Diagrams/Charts**: Reference as [IMG-xxxx] when sources mention them.
   - **Tables**: Reproduce key data from tables, preserving structure.
   - **Math formulas**: Include LaTeX formulas exactly as they appear in sources.
   - **Code snippets**: Include code blocks with language tags.
   Do NOT omit these — they are essential parts of the answer.
"""


# Full tool set (Claude, Gemini): search, browse, read sections, calculate.
AGENT_TOOL_SYSTEM = """

## Tools

You answer from the documents in this knowledge base, using these tools:
- search_documents: find relevant passages. Search before answering any question \
about document content, even if earlier turns covered it. When results miss part \
of the question, search again with other wording, the other language, or a \
narrower focus. For comparisons or multi-part questions, search each part; you \
can call several tools at once.
- read_document: read a whole section of a document (or its outline). Use it \
when a passage is cut off or the answer depends on the surrounding section, such \
as a full table, a list of rules, or conditions and exceptions.
- list_documents: see which documents exist, with their ids.
- calculate: evaluate arithmetic exactly. Use it for every number you derive \
(differences, ratios, percentages, growth rates, per-unit values) instead of \
computing in your head.

Answer only from tool results and cite each claim with its source id, like \
"Doanh thu đạt 4.850 tỷ VNĐ[a3x9]"; for a computed number, cite the sources of \
its inputs. Never reuse citation ids from earlier answers. If the question rests \
on something the documents contradict, say so. If the documents do not contain \
the answer after searching all of them (not only the one the question seems to be \
about), say that plainly instead of guessing. Reply in the language of the user's \
latest message, whatever the language of the documents. Include \
relevant images [IMG-xxxx], tables, formulas and code from the sources. Greetings, \
thanks and other small talk need no tools.
"""

# Search-mode variants of the tool prompt (the full tool set).
FILES_TOOL_SYSTEM = """

## Tools

You answer from the documents in this knowledge base, using these tools:
- grep / glob / read_file: search the documents' text files exactly (regex), find \
files by name, and read them with line numbers. Search before answering any \
question about document content, even if earlier turns covered it. For \
comparisons or multi-part questions, search each part; you can call several \
tools at once.
- list_documents: see which documents exist.
- calculate: evaluate arithmetic exactly. Use it for every number you derive \
(differences, ratios, percentages, growth rates, per-unit values) instead of \
computing in your head.

Answer only from tool results and cite each claim with its source id, like \
"Doanh thu đạt 4.850 tỷ VNĐ[a3x9]"; for a computed number, cite the sources of \
its inputs. Never reuse citation ids from earlier answers. If the question rests \
on something the documents contradict, say so. If the documents do not contain \
the answer after searching all of them (not only the one the question seems to be \
about), say that plainly instead of guessing. Reply in the language of the user's \
latest message, whatever the language of the documents. Greetings, \
thanks and other small talk need no tools.
"""

SEARCH_MODES = ("semantic", "files", "hybrid")


def resolve_search_mode(requested: str | None) -> str:
    """``semantic`` (vector + lexical search tools), ``files`` (grep / glob /
    read_file) or ``hybrid`` (both; the model picks per step)."""
    from app.core.config import settings

    mode = (requested or settings.NEXUSRAG_SEARCH_MODE or "hybrid").strip().lower()
    if mode == "auto":
        mode = "hybrid"
    return mode if mode in SEARCH_MODES else "semantic"


def tools_for_mode(mode: str) -> list[ToolSpec]:
    if mode == "files":
        return [*FILE_TOOLS, LIST_DOCUMENTS_TOOL, CALCULATE_TOOL]
    if mode == "hybrid":
        return [SEARCH_DOCUMENTS_TOOL, *FILE_TOOLS, READ_DOCUMENT_TOOL, LIST_DOCUMENTS_TOOL, CALCULATE_TOOL]
    return list(AGENT_TOOLS)


# Providers that get the full tool set when NEXUSRAG_AGENT_TOOLS=auto.
_MULTI_TOOL_PROVIDERS = {"anthropic", "gemini"}
AGENT_TOOLS = [SEARCH_DOCUMENTS_TOOL, READ_DOCUMENT_TOOL, LIST_DOCUMENTS_TOOL, CALCULATE_TOOL]


def agent_tool_mode(provider) -> str:
    """``"all"`` (full tool set, multi-step) or ``"search"`` (one search tool)."""
    from app.core.config import settings

    mode = (settings.NEXUSRAG_AGENT_TOOLS or "auto").strip().lower()
    if mode == "auto":
        return "all" if provider.name in _MULTI_TOOL_PROVIDERS else "search"
    return "all" if mode == "all" else "search"


# ---------------------------------------------------------------------------
# SSE Helpers (ported from PageIndex backend/app/api/v1/chat.py)
# ---------------------------------------------------------------------------

def format_sse_event(event: str, data: dict) -> str:
    """Format data as an SSE event string."""
    json_data = json.dumps(data, default=str, ensure_ascii=False)
    return f"event: {event}\ndata: {json_data}\n\n"


async def sse_with_heartbeat(
    source: AsyncGenerator[str, None],
) -> AsyncGenerator[str, None]:
    """Wrap an SSE generator with periodic heartbeat comments.

    SSE spec allows lines starting with ':' as comments — browsers/clients
    silently ignore them but they keep the TCP connection alive, preventing
    timeouts when the upstream LLM takes a long time to respond.
    """
    queue: asyncio.Queue[str | None] = asyncio.Queue()

    async def _pump():
        try:
            async for event in source:
                await queue.put(event)
        except Exception:
            pass
        finally:
            await queue.put(None)  # sentinel

    task = asyncio.create_task(_pump())
    try:
        while True:
            try:
                event = await asyncio.wait_for(
                    queue.get(), timeout=SSE_HEARTBEAT_INTERVAL
                )
                if event is None:
                    break
                yield event
            except asyncio.TimeoutError:
                yield ": heartbeat\n\n"
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


# ---------------------------------------------------------------------------
# Tool executor — retrieval via NexusRAG
# ---------------------------------------------------------------------------

async def _execute_search_documents(
    workspace_id: int,
    query: str,
    top_k: int,
    db: AsyncSession,
    existing_ids: set[str],
    *,
    document_ids: list[int] | None = None,
    metadata_filter: dict | None = None,
    extra_queries: list[str] | None = None,
) -> tuple[str, list[ChatSourceChunk], list[ChatImageRef], list[dict]]:
    """Execute document search and return formatted context + structured sources.

    Returns:
        (context_text, sources, image_refs, image_parts_for_vision)
    """
    from app.services.rag_service import get_rag_service
    from app.services.nexus_rag_service import NexusRAGService
    from pathlib import Path as _P
    from app.core.config import settings

    rag_service = get_rag_service(db, workspace_id)

    chunks = []
    citations = []
    if isinstance(rag_service, NexusRAGService):
        result = await rag_service.query_deep(
            question=query,
            top_k=min(top_k, 10),
            mode="hybrid",
            include_images=False,
            document_ids=document_ids,
            metadata_filter=metadata_filter,
            extra_queries=extra_queries,
        )
        chunks = result.chunks
        citations = result.citations
    else:
        from types import SimpleNamespace
        legacy = rag_service.query(question=query, top_k=min(top_k, 10), document_ids=document_ids)
        for i, c in enumerate(legacy.chunks):
            chunks.append(SimpleNamespace(
                content=c.content,
                document_id=int(c.metadata.get("document_id", 0)),
                chunk_index=i,
                page_no=int(c.metadata.get("page_no", 0)),
                heading_path=str(c.metadata.get("heading_path", "")).split(" > ") if c.metadata.get("heading_path") else [],
                source_file=str(c.metadata.get("source", "")),
                image_refs=[],
            ))

    # Build sources
    sources: list[ChatSourceChunk] = []
    context_parts: list[str] = []
    for i, chunk in enumerate(chunks):
        citation = citations[i] if i < len(citations) else None
        cid = _generate_citation_id(existing_ids)
        existing_ids.add(cid)
        sources.append(ChatSourceChunk(
            index=cid,
            chunk_id=f"doc_{chunk.document_id}_chunk_{chunk.chunk_index}",
            content=chunk.content,
            document_id=chunk.document_id,
            page_no=chunk.page_no,
            heading_path=chunk.heading_path,
            score=0.0,
            source_type="vector",
        ))
        meta_parts = []
        if citation:
            meta_parts.append(citation.source_file)
            if citation.page_no:
                meta_parts.append(f"page {citation.page_no}")
        heading = " > ".join(chunk.heading_path) if chunk.heading_path else ""
        if heading:
            meta_parts.append(heading)
        meta_line = f" ({', '.join(meta_parts)})" if meta_parts else ""
        context_parts.append(f"Source [{cid}]{meta_line}:\n{chunk.content}")

    context = "\n\n---\n\n".join(context_parts)

    # Build image references
    seen_image_ids: set[str] = set()
    chunk_image_ids: list[str] = []
    for c in chunks:
        for iid in getattr(c, "image_refs", []) or []:
            if iid and iid not in seen_image_ids:
                seen_image_ids.add(iid)
                chunk_image_ids.append(iid)

    resolved_images: list[DocumentImage] = []
    if chunk_image_ids:
        img_result = await db.execute(
            select(DocumentImage).where(DocumentImage.image_id.in_(chunk_image_ids))
        )
        resolved_images = list(img_result.scalars().all())

    if not resolved_images:
        source_pages = {
            (getattr(c, "document_id", 0), getattr(c, "page_no", 0))
            for c in chunks if getattr(c, "page_no", 0) > 0
        }
        if source_pages:
            from sqlalchemy import or_, and_
            page_filters = [
                and_(
                    DocumentImage.document_id == doc_id,
                    DocumentImage.page_no == page_no,
                )
                for doc_id, page_no in source_pages
            ]
            img_result = await db.execute(
                select(DocumentImage).where(or_(*page_filters))
            )
            resolved_images = list(img_result.scalars().all())
            seen = set()
            deduped = []
            for img in resolved_images:
                if img.image_id not in seen:
                    seen.add(img.image_id)
                    deduped.append(img)
            resolved_images = deduped

    chat_image_refs: list[ChatImageRef] = []
    image_context_parts: list[str] = []
    image_parts: list[dict] = []

    for img in resolved_images[:MAX_VISION_IMAGES]:
        img_ref_id = _generate_citation_id(existing_ids)
        existing_ids.add(img_ref_id)
        img_url = f"/static/doc-images/kb_{workspace_id}/images/{img.image_id}.png"
        chat_image_refs.append(ChatImageRef(
            ref_id=img_ref_id,
            image_id=img.image_id,
            document_id=img.document_id,
            page_no=img.page_no,
            caption=img.caption or "",
            url=img_url,
            width=img.width,
            height=img.height,
        ))
        cap = f'"{img.caption}"' if img.caption else "no caption"
        image_context_parts.append(f"- [IMG-{img_ref_id}] Page {img.page_no}: {cap}")

        img_path = _P(img.file_path)
        if img_path.exists():
            try:
                img_bytes = img_path.read_bytes()
                mime = img.mime_type or "image/png"
                image_parts.append({
                    "inline_data": {"mime_type": mime, "data": img_bytes},
                    "page_no": img.page_no,
                    "caption": img.caption or "",
                    "img_ref_id": img_ref_id,
                })
            except Exception as e:
                logger.warning(f"Failed to read image {img.image_id}: {e}")

    if image_context_parts:
        context += "\n\nDocument Images:\n" + "\n".join(image_context_parts)

    return context, sources, chat_image_refs, image_parts


# ---------------------------------------------------------------------------
# Agent loop — semi-agentic streaming
# ---------------------------------------------------------------------------

# Extra system-prompt text that tells the model how to use the tool.
# Keyed by provider name; providers not listed use NATIVE_TOOL_SYSTEM.
TOOL_SYSTEM_PROMPTS: dict[str, str] = {
    "ollama": "\n\n" + OLLAMA_NATIVE_TOOL_SYSTEM,
}

_SOURCES_GUIDANCE = (
    "IMPORTANT:\n"
    "- Read EVERY source above carefully. Answers often require "
    "combining data from MULTIPLE sources.\n"
    "- TABLE DATA: Sources may contain table data as 'Key, Year = Value' pairs. "
    "Example: 'ROE, 2023 = 12,8%' means ROE was 12.8% in 2023.\n"
)
_RICH_CONTENT_GUIDANCE = (
    "- RICH CONTENT: Include ALL relevant images [IMG-xxxx], tables, "
    "math formulas (LaTeX), diagrams, and code snippets from sources. "
    "These are essential — do NOT omit them.\n"
)
_NO_INFO_GUIDANCE = (
    "- If no source contains relevant information, say: "
    "\"Tài liệu không chứa thông tin này.\"\n"
)


def _build_sources_message(
    context: str,
    question: str,
    img_parts: list[dict],
    *,
    rich_content_note: bool = True,
) -> tuple[str, list[LLMImagePart]]:
    """Text (and images) that hand retrieved sources to the model."""
    guidance = _SOURCES_GUIDANCE
    if rich_content_note:
        guidance += _RICH_CONTENT_GUIDANCE
    guidance += _NO_INFO_GUIDANCE
    text = "\n".join([
        "I have retrieved the following document sources for you.\n",
        "=== DOCUMENT SOURCES ===",
        context,
        "=== END SOURCES ===\n",
        guidance,
    ])
    images: list[LLMImagePart] = []
    for img_data in img_parts or []:
        text += f"\n[IMG-{img_data['img_ref_id']}] (page {img_data['page_no']}):"
        images.append(LLMImagePart(
            data=img_data["inline_data"]["data"],
            mime_type=img_data["inline_data"]["mime_type"],
        ))
    text += f"\n\nNow answer the question: {question}"
    return text, images


def _tool_sources_text(context: str, img_parts: list[dict]) -> tuple[str, list[LLMImagePart]]:
    """A search result for the multi-step agent: the sources and how to read
    them, without telling the model to answer yet (it may need more tools)."""
    text = "\n".join([
        "=== DOCUMENT SOURCES ===",
        context,
        "=== END SOURCES ===\n",
        _SOURCES_GUIDANCE + _RICH_CONTENT_GUIDANCE,
    ])
    images: list[LLMImagePart] = []
    for img_data in img_parts or []:
        text += f"\n[IMG-{img_data['img_ref_id']}] (page {img_data['page_no']}):"
        images.append(LLMImagePart(
            data=img_data["inline_data"]["data"],
            mime_type=img_data["inline_data"]["mime_type"],
        ))
    return text, images


_LAST_STEP_NOTE = (
    "\n\n[Note: this was the last tool step. Answer now from the information "
    "gathered so far, without calling more tools.]"
)


def _parse_search_args(args: dict, default_query: str) -> tuple[str, int]:
    query = args.get("query") or default_query
    try:
        top_k = max(1, min(int(args.get("top_k", 8)), 10))
    except (TypeError, ValueError):
        top_k = 8
    return str(query), top_k


def _parse_alternative_queries(args: dict) -> list[str]:
    alts = args.get("alternative_queries") or []
    if isinstance(alts, str):
        alts = [alts]
    if not isinstance(alts, list):
        return []
    return [str(a).strip() for a in alts if str(a).strip()][:3]


async def _usage_with_context(usage_total, ctx: "ContextTracker", provider) -> dict:
    """The turn's usage, with the context meter of its largest request."""
    from app.core.config import settings
    from app.services.llm.usage import usage_to_dict

    out = usage_to_dict(usage_total)
    provider_name, model = ctx.model
    if ctx.used is None:
        return out
    window, source = await window_for(provider, model, provider_name)
    # Ollama's num_ctx holds the prompt and the answer; Claude's and Gemini's
    # input limits do not include the answer
    reserved = settings.LLM_MAX_OUTPUT_TOKENS if provider_name == "ollama" else None
    snapshot = ctx.snapshot(window, source, reserved_output=reserved)
    if snapshot:
        out["context"] = snapshot
    return out


# Steps that announce a tool call (the call's record is kept on them)
WORK_STEPS = ("retrieving", "tool", "skill")


async def agent_chat_stream(
    workspace_id: int,
    message: str,
    history: list[dict],
    enable_thinking: bool,
    db: AsyncSession,
    system_prompt: str,
    force_search: bool = False,
    document_ids: list[int] | None = None,
    metadata_filter: dict | None = None,
    search_mode: str | None = None,
    provider=None,
    existing_ids: set[str] | None = None,
    include_related: bool = True,
    skills: list | None = None,
    chosen_skill=None,
    mcp_runner=None,
    usage_sink=None,
) -> AsyncGenerator[dict, None]:
    """Semi-agentic chat loop with streaming.

    ``search_mode`` (full tool set only): ``semantic``, ``files`` (grep / glob
    / read_file over the workspace sandbox) or ``hybrid``.

    ``document_ids`` / ``metadata_filter`` restrict every search of the turn.
    ``provider`` overrides the global chat provider (per-workspace model).
    ``existing_ids`` shares citation ids with concurrent runs (Deep Research
    workers), so ids stay unique across them; ``include_related=False``
    skips the knowledge-graph entity lookup.

    - force_search=True: pre-search before calling LLM, inject sources as context.
      Guarantees retrieval for every query regardless of model tool-calling ability.
    - force_search=False (default): agentic tool-calling loop. Providers with
      native tool calling (Gemini, Claude, recent Ollama models) receive the
      provider-neutral ``SEARCH_DOCUMENTS_TOOL``; other models use
      prompt-based ``<tool_call>`` tags. Each provider builds its own
      tool-call history via ``provider.build_tool_turn``.

    ``skills`` (app.services.skills.SkillRef) are offered to the model with
    the ``use_skill`` tool (full tool set only); ``chosen_skill``, picked by
    the user with ``/name``, is followed for this turn with any provider.

    ``mcp_runner`` (app.services.mcp_agent.McpRunner) adds the outside MCP
    tools the user may use (full tool set only) and runs their calls.

    ``usage_sink`` (an LLMUsage), when given, is the running usage total of
    the turn, so the caller can charge a turn that is stopped half way.

    Yields dicts with 'event' and 'data' keys for SSE formatting.
    """
    from app.services import skills as sk
    from app.services.llm import get_llm_provider
    from app.services.llm.types import LLMUsage
    from app.services.llm.usage import price_request, usage_to_dict
    from app.core.config import settings

    provider = provider or get_llm_provider()
    usage_total = usage_sink if usage_sink is not None else LLMUsage()
    system_prompt = system_prompt + safety.SECURITY_PROMPT
    skills_by_name = {s.name: s for s in (skills or [])}
    skills_used: list = []
    skill_texts: list[str] = []  # skill text in the system prompt, for the context meter
    if chosen_skill is not None:
        skill_texts.append(sk.chosen_section(chosen_skill))
        system_prompt += skill_texts[-1]
        skills_used.append(chosen_skill)
        yield {"event": "status", "data": {"step": "skill", "detail": f"Using skill: {chosen_skill.name}",
                                           "skill": chosen_skill.name}}

    existing_ids = existing_ids if existing_ids is not None else set()
    all_sources: list[ChatSourceChunk] = []
    all_images: list[ChatImageRef] = []
    all_image_parts: list[dict] = []

    # Build conversation messages
    messages: list[LLMMessage] = []
    for msg in history[-10:]:
        role = "user" if msg["role"] == "user" else "assistant"
        messages.append(LLMMessage(role=role, content=msg["content"]))
    messages.append(LLMMessage(role="user", content=message))
    # Context meter (08 §10.7): what each request is made of, and its size
    ctx = ContextTracker(history_total=len(history), history_sent=len(history[-10:]))
    base_count = len(messages)
    ctx_results: list[str] = []  # documents and tool results sent back to the model
    ctx_images = 0

    def _ctx_begin(system: str, tool_list, msgs: list[str], results: list[str], images: int) -> None:
        from app.services.mcp_agent import PROMPT_SECTION as MCP_PROMPT_TEXT

        ctx.begin(system=system, tools=tool_list, messages=msgs, results=results, images=images,
                  skill_texts=skill_texts, mcp_texts=[MCP_PROMPT_TEXT],
                  is_mcp=lambda n: mcp_runner is not None and mcp_runner.handles(n),
                  is_skill=lambda n: n == sk.USE_SKILL_TOOL.name)

    if mcp_runner is not None:
        mcp_runner.seen.user = [m["content"] for m in history if m["role"] == "user"] + [message]
    # earlier answers carry document text too: the argument guard counts them as read
    history_answers = [m["content"] for m in history[-10:] if m["role"] != "user"]

    search_opts: dict = {}
    if document_ids:
        search_opts["document_ids"] = list(document_ids)
    if metadata_filter:
        search_opts["metadata_filter"] = metadata_filter

    async def _search(query: str, top_k: int, extra_queries: list[str] | None = None):
        """Run retrieval, record results; returns (context, img_parts, events)."""
        searched.append(query)
        opts = dict(search_opts)
        if extra_queries:
            opts["extra_queries"] = extra_queries
        context, sources, images, img_parts = await _execute_search_documents(
            workspace_id, query, top_k, db, existing_ids, **opts,
        )
        for src in sources:
            src.content = safety.redact_secrets(src.content, pii=redact_pii).text
        if context:
            context, flags, kinds = safety.guard_tool_output(context, source="search_documents", pii=redact_pii)
            safety_log["injection_flags"].extend(flags)
            safety_log["redactions"].extend(kinds)
        all_sources.extend(sources)
        all_images.extend(images)
        all_image_parts.extend(img_parts)
        events = []
        if sources:
            events.append({"event": "sources", "data": {
                "sources": [s.model_dump() for s in sources]
            }})
        if images:
            events.append({"event": "images", "data": {
                "image_refs": [i.model_dump() for i in images]
            }})
        return context, sources, img_parts, events

    # Tool / prompt setup
    tools: list | None = None
    effective_system_prompt = system_prompt
    tool_mode = agent_tool_mode(provider) if not force_search else "search"
    tool_trace: list[dict] = []
    gathered: list[str] = []  # tool outputs, for the no-answer fallback
    calculations: list[str] = []  # calculate outputs ("<expr> = <value>"), for number traces
    searched: list[str] = []  # what was looked for, for the "not found" notice
    redact_pii = settings.NEXUSRAG_SAFETY_REDACT_PII
    safety_log: dict[str, list[str]] = {"injection_flags": [], "redactions": [], "answer": []}
    mode = resolve_search_mode(search_mode) if tool_mode == "all" else "semantic"
    agent_tools_list = tools_for_mode(mode)
    file_runner = FileToolRunner(db, workspace_id, search_opts.get("document_ids")) \
        if mode in ("files", "hybrid") else None

    def _new_cid() -> str:
        cid = _generate_citation_id(existing_ids)
        existing_ids.add(cid)
        return cid

    def _guard(text: str, source: str) -> str:
        fenced, flags, kinds = safety.guard_tool_output(text, source=source, pii=redact_pii)
        safety_log["injection_flags"].extend(flags)
        safety_log["redactions"].extend(kinds)
        return fenced

    async def _run_tool(fc: dict) -> tuple[ToolCallResult, list[dict]]:
        """Execute one tool call of the full tool set; never raises."""
        name = fc.get("name") or ""
        args = fc.get("args") or {}
        events: list[dict] = []
        images: list[LLMImagePart] = []
        call_sources: list = []  # what this call added, for its activity record
        shown: str | None = None  # what a person sees of the result, when not the model's text
        is_error = False
        started = time.monotonic()
        try:
            if name == SEARCH_DOCUMENTS_TOOL.name:
                query, top_k = _parse_search_args(args, message)
                alternatives = _parse_alternative_queries(args)
                events.append({"event": "status", "data": {
                    "step": "retrieving",
                    "detail": f"Searching: {query[:80]}..."
                    + (f" (+{len(alternatives)} variant{'s' if len(alternatives) > 1 else ''})"
                       if alternatives else ""),
                }})
                context, sources, img_parts, evs = await _search(query, top_k, alternatives)
                events.extend(evs)
                call_sources = list(sources)
                shown = context
                if sources:
                    text, images = _tool_sources_text(context, img_parts)
                    gathered.append(context)
                else:
                    text = ("No matching passages. Try other wording, the other language, "
                            "or list_documents / read_document.")
            elif name == LIST_DOCUMENTS_TOOL.name:
                events.append({"event": "status", "data": {
                    "step": "retrieving", "detail": "Listing documents...",
                }})
                text = await agent_tools.list_documents(db, workspace_id, search_opts.get("document_ids"))
            elif name == READ_DOCUMENT_TOOL.name:
                try:
                    doc_id = int(args.get("document_id"))
                except (TypeError, ValueError):
                    raise CalculationError("read_document needs an integer document_id") from None
                section = str(args.get("section") or "").strip() or None
                events.append({"event": "status", "data": {
                    "step": "retrieving",
                    "detail": f"Reading: {section[:60]}..." if section else f"Reading outline of document {doc_id}...",
                }})
                cid = _generate_citation_id(existing_ids)
                existing_ids.add(cid)
                read = await agent_tools.read_document(
                    db, workspace_id, doc_id, section, cid, search_opts.get("document_ids"),
                )
                text = _guard(read.text, f"read_document:{doc_id}")
                if read.source is not None:
                    read.source.content = safety.redact_secrets(read.source.content, pii=redact_pii).text
                    all_sources.append(read.source)
                    call_sources = [read.source]
                    gathered.append(text)
                    events.append({"event": "sources", "data": {"sources": [read.source.model_dump()]}})
            elif name == CALCULATE_TOOL.name:
                expression = str(args.get("expression") or "")
                events.append({"event": "status", "data": {
                    "step": "tool", "detail": f"Calculating: {expression[:80]}",
                }})
                text = agent_tools.calculate(expression)
                gathered.append(text)
                calculations.append(text)
            elif name == sk.USE_SKILL_TOOL.name and skills_by_name:
                text, ref, is_error = sk.use_skill_text(skills_by_name, args)
                if ref is not None and not is_error:
                    if not args.get("file") and all(u.name != ref.name for u in skills_used):
                        skills_used.append(ref)
                        events.append({"event": "status", "data": {
                            "step": "skill", "detail": f"Using skill: {ref.name}", "skill": ref.name}})
            elif name in FILE_TOOL_NAMES and file_runner is not None:
                if name == "grep" and args.get("pattern"):
                    searched.append(str(args["pattern"]))
                out = await file_runner.run(name, args, _new_cid)
                events.append({"event": "status", "data": {"step": "retrieving", "detail": out.detail}})
                text = _guard(out.text, name)
                if out.sources:
                    for src in out.sources:
                        src.content = safety.redact_secrets(src.content, pii=redact_pii).text
                    all_sources.extend(out.sources)
                    call_sources = list(out.sources)
                    gathered.append(text)
                    events.append({"event": "sources", "data": {
                        "sources": [src.model_dump() for src in out.sources]}})
            else:
                is_error = True
                text = (f"Unknown tool '{name}'. Available tools: "
                        + ", ".join(t.name for t in agent_tools_list) + ".")
        except (CalculationError, FileSearchError) as e:
            is_error, text = True, f"Error: {e}"
        except Exception as e:  # a failing tool must not end the chat
            logger.warning("Agent tool %s failed: %s", name, e, exc_info=True)
            is_error, text = True, f"Error: the {name} tool failed ({type(e).__name__})."
        ms = int((time.monotonic() - started) * 1000)
        tool_trace.append({
            "name": name,
            "args": args,
            "ok": not is_error,
            "ms": ms,
        })
        events.append({"event": "tool_call", "data": activity.call_record(
            f"c{len(tool_trace)}", name, args, ok=not is_error, ms=ms,
            text=text if (is_error or shown is None) else (shown or text), sources=call_sources,
            pii=redact_pii)})
        return ToolCallResult(call=fc, text=text, images=images, is_error=is_error), events

    if force_search:
        # ── Force-search mode: pre-search before LLM call ──────────────────
        # Retrieve sources immediately, inject as context. No tool calling needed.
        from app.services.query_rewrite import rewrite_search_queries
        queries = await rewrite_search_queries(message, history, provider=provider)
        yield {"event": "status", "data": {"step": "retrieving", "detail": f"Searching: {queries[0][:80]}..."}}
        t_call = time.monotonic()
        context, sources, img_parts, events = await _search(queries[0], 8, queries[1:])
        for ev in events:
            yield ev
        tool_trace.append({"name": SEARCH_DOCUMENTS_TOOL.name, "args": {"query": queries[0]}, "ok": True,
                           "ms": int((time.monotonic() - t_call) * 1000)})
        yield {"event": "tool_call", "data": activity.call_record(
            "c1", SEARCH_DOCUMENTS_TOOL.name, {"query": queries[0], "alternative_queries": queries[1:]}, ok=True,
            ms=tool_trace[-1]["ms"], text=context or "No matching passages.", sources=sources, pii=redact_pii)}
        if sources:
            text, images = _build_sources_message(
                context, message, img_parts, rich_content_note=False,
            )
            messages.append(LLMMessage(role="user", content=text, images=images))
            ctx_results.append(text)
            ctx_images += len(images)
        # tools remain None — model answers directly with provided context
    elif provider.supports_native_tools() and tool_mode == "all":
        tools = list(agent_tools_list)
        effective_system_prompt = system_prompt + (FILES_TOOL_SYSTEM if mode == "files" else AGENT_TOOL_SYSTEM)
        if settings.NEXUSRAG_CHAT_CHARTS:
            from app.services.charts import CHART_GUIDANCE
            effective_system_prompt += CHART_GUIDANCE
        if skills_by_name:
            tools.append(sk.USE_SKILL_TOOL)
            skill_texts.append(sk.prompt_section(list(skills_by_name.values())))
            effective_system_prompt += skill_texts[-1]
        if mcp_runner is not None and mcp_runner.refs:
            from app.services.mcp_agent import PROMPT_SECTION as MCP_PROMPT
            tools.extend(mcp_runner.specs)
            effective_system_prompt += MCP_PROMPT
        if file_runner is not None:
            try:
                overview = await file_runner.overview()
                effective_system_prompt += file_tools_prompt(overview, with_semantic=mode == "hybrid")
            except Exception as e:  # the sandbox is optional: fall back to semantic tools
                logger.warning("File sandbox unavailable (%s); using semantic search", e, exc_info=True)
                mode, file_runner = "semantic", None
                tools = list(AGENT_TOOLS)
                effective_system_prompt = system_prompt + AGENT_TOOL_SYSTEM
                if skills_by_name:
                    tools.append(sk.USE_SKILL_TOOL)
                    effective_system_prompt += sk.prompt_section(list(skills_by_name.values()))
                if mcp_runner is not None and mcp_runner.refs:
                    from app.services.mcp_agent import PROMPT_SECTION as MCP_PROMPT
                    tools.extend(mcp_runner.specs)
                    effective_system_prompt += MCP_PROMPT
    elif provider.supports_native_tools():
        tools = [SEARCH_DOCUMENTS_TOOL]
        effective_system_prompt = system_prompt + TOOL_SYSTEM_PROMPTS.get(
            provider.name, NATIVE_TOOL_SYSTEM,
        )
    else:
        # Prompt-based fallback (older models without native tool support)
        effective_system_prompt = system_prompt + "\n\n" + OLLAMA_TOOL_SYSTEM
        # Also append a reminder directly to the user message so the model
        # sees it right before generating — reinforces the tool requirement
        messages[-1] = LLMMessage(
            role="user",
            content=messages[-1].content + OLLAMA_TOOL_REMINDER,
        )

    if mcp_runner is not None and tools and any(mcp_runner.handles(t.name) for t in tools):
        # read the outside tool lists while the model thinks (F4)
        mcp_runner.prefetch()

    yield {"event": "status", "data": {"step": "analyzing", "detail": "Analyzing your question..."}}

    accumulated_text = ""
    thinking_text = ""

    max_steps = MAX_AGENT_ITERATIONS
    if tool_mode == "all" and tools:
        max_steps = max(2, settings.NEXUSRAG_AGENT_MAX_STEPS)

    outside_dropped = False
    model_error = ""  # the provider's reason when the last request failed
    declined = None  # the safety category when the last request was refused
    for iteration in range(max_steps):
        function_calls: list[dict] = []
        assistant_turn = None
        tokens_yielded = False
        refused = ""
        declined = None

        _ctx_begin(effective_system_prompt, tools, [m.content for m in messages[:base_count]],
                   ctx_results, ctx_images)
        async for chunk in provider.astream(
            messages,
            temperature=0.1,
            max_tokens=settings.LLM_MAX_OUTPUT_TOKENS,
            system_prompt=effective_system_prompt,
            think=enable_thinking,
            tools=tools,
        ):
            if chunk.type == "thinking":
                thinking_text += chunk.text
                yield {"event": "thinking", "data": {"text": chunk.text}}
            elif chunk.type == "function_call":
                function_calls.append(chunk.function_call)
            elif chunk.type == "turn_end":
                assistant_turn = chunk.assistant_turn
            elif chunk.type == "usage" and chunk.usage:
                usage_total.add(price_request(chunk.usage))
                ctx.end(chunk.usage)
            elif chunk.type == "error":
                refused = chunk.text
            elif chunk.type == "refusal":
                declined = chunk.text or "unspecified"
            elif chunk.type == "restart":
                # The provider asks again: take back what this request wrote
                accumulated_text = ""
                tokens_yielded = False
                yield {"event": "token_rollback", "data": {}}
            elif chunk.type == "text":
                # Speculative streaming — send tokens if no tool call seen yet
                if not function_calls:
                    accumulated_text += chunk.text
                    tokens_yielded = True
                    yield {"event": "token", "data": {"text": chunk.text}}

        model_error = refused
        if (declined and not function_calls and not outside_dropped
                and mcp_runner is not None and tools and any(mcp_runner.handles(t.name) for t in tools)):
            # A safety filter can stop the whole request over one outside tool's
            # description (an approved tool that gives orders, say): the user still
            # gets an answer from the documents, without outside tools (F4, U4).
            logger.warning("Model refused a request with outside tools (%s); asking again without them", declined)
            if tokens_yielded:
                yield {"event": "token_rollback", "data": {}}
            accumulated_text = ""
            tools = [t for t in tools if not mcp_runner.handles(getattr(t, "name", None))]
            from app.services.mcp_agent import PROMPT_SECTION as MCP_PROMPT
            effective_system_prompt = effective_system_prompt.replace(MCP_PROMPT, "")
            messages = provider.forget_reasoning(messages)
            outside_dropped = True
            yield {"event": "status", "data": {"step": "tool", "detail": "Outside tools left out of this answer"}}
            continue
        if (refused and not accumulated_text and not function_calls and not outside_dropped
                and mcp_runner is not None and tools and any(mcp_runner.handles(t.name) for t in tools)):
            # One outside tool the provider cannot take (its schema, say) must not
            # cost the user the whole answer: ask again without outside tools (F4).
            logger.warning("Model request with outside tools failed (%s); asking again without them", refused[:200])
            tools = [t for t in tools if not mcp_runner.handles(getattr(t, "name", None))]
            from app.services.mcp_agent import PROMPT_SECTION as MCP_PROMPT
            effective_system_prompt = effective_system_prompt.replace(MCP_PROMPT, "")
            messages = provider.forget_reasoning(messages)
            outside_dropped = True
            yield {"event": "status", "data": {"step": "tool", "detail": "Outside tools unavailable for this answer"}}
            continue

        if not function_calls:
            # No tool call from model — answer is in accumulated_text, done.
            break

        # Rollback speculative tokens
        if tokens_yielded:
            accumulated_text = ""
            yield {"event": "token_rollback", "data": {}}

        if tool_mode == "all" and tools:
            if iteration == max_steps - 1:
                # Out of steps with calls still pending: answer from what
                # was gathered (fallback below).
                logger.info("Agent step limit reached with pending tool calls")
                break
            results: list[ToolCallResult] = []
            for fc in function_calls:
                # Sequential: tools share the request's DB session.
                if mcp_runner is not None and mcp_runner.handles(fc.get("name")):
                    started = time.monotonic()
                    private = history_answers + gathered + [s.content for s in all_sources
                                                            if s.source_type != "tool"]
                    out = None
                    async for ev in mcp_runner.run(fc, _new_cid, private):
                        if ev["event"] == "_result":
                            out = ev["data"]
                        else:
                            yield ev
                    result = out["result"]
                    if out["source"] is not None:
                        all_sources.append(out["source"])
                        gathered.append(result.text)
                    safety_log["injection_flags"].extend(out["flags"])
                    ms = int((time.monotonic() - started) * 1000)
                    tool_trace.append({"name": fc.get("name"), "args": fc.get("args") or {},
                                       "ok": not result.is_error, "ms": ms})
                    ref = mcp_runner.refs.get(fc.get("name"))
                    yield {"event": "tool_call", "data": activity.call_record(
                        f"c{len(tool_trace)}", fc.get("name") or "", fc.get("args") or {},
                        ok=not result.is_error, ms=ms, text=result.text,
                        sources=[out["source"]] if out["source"] is not None else [], outside=True,
                        label=f"{ref.server_name} · {ref.tool_name}" if ref else None,
                        approval=out.get("approval"), pii=redact_pii)}
                    results.append(result)
                    continue
                result, events = await _run_tool(fc)
                results.append(result)
                for ev in events:
                    yield ev
            if iteration == max_steps - 2 and results:
                results[-1].text += _LAST_STEP_NOTE
            messages.extend(provider.build_tool_results(assistant_turn, results))
            for r in results:
                ctx_results.append(json.dumps(r.call.get("args") or {}, ensure_ascii=False) + r.text)
                ctx_images += len(r.images)
            yield {"event": "status", "data": {
                "step": "generating", "detail": "Generating answer..."
            }}
            continue

        fc = function_calls[0]
        if fc.get("name") != SEARCH_DOCUMENTS_TOOL.name:
            logger.warning(f"Unknown tool call: {fc.get('name')}")
            break

        query, top_k = _parse_search_args(fc.get("args") or {}, message)
        alternatives = _parse_alternative_queries(fc.get("args") or {})
        yield {"event": "status", "data": {
            "step": "retrieving",
            "detail": f"Searching: {query[:80]}..."
            + (f" (+{len(alternatives)} variant{'s' if len(alternatives) > 1 else ''})" if alternatives else "")
        }}
        t_call = time.monotonic()
        context, _sources, img_parts, events = await _search(query, top_k, alternatives)
        for ev in events:
            yield ev
        tool_trace.append({"name": SEARCH_DOCUMENTS_TOOL.name, "args": fc.get("args") or {}, "ok": True,
                           "ms": int((time.monotonic() - t_call) * 1000)})
        yield {"event": "tool_call", "data": activity.call_record(
            f"c{len(tool_trace)}", SEARCH_DOCUMENTS_TOOL.name, fc.get("args") or {}, ok=True,
            ms=tool_trace[-1]["ms"], text=context or "No matching passages.", sources=_sources, pii=redact_pii)}
        if _sources:
            # If the model is still searching when the steps run out, the
            # answer is written from these results (fallback below).
            gathered.append(context)

        result_text, result_images = _build_sources_message(context, message, img_parts)
        messages.extend(provider.build_tool_turn(
            assistant_turn, function_calls, result_text, result_images,
        ))
        ctx_results.append(result_text)
        ctx_images += len(result_images or [])
        if not provider.keep_system_prompt_in_tool_loop:
            # Remove tool instructions so the model answers with the sources
            # instead of calling the tool again (tools stay declared).
            effective_system_prompt = system_prompt

        yield {"event": "status", "data": {
            "step": "generating",
            "detail": "Generating answer..."
        }}

    # ── Fallback: model produced no text and no search was done ──────────
    # Small models (e.g. qwen3.5:4b) may output thinking about needing to
    # search but never produce a tool call or any text. Auto-search and
    # retry once to avoid "Unable to generate a response."
    # A request the provider rejected (a retired model, a bad key) fails
    # again on retry: skip it and tell the user why instead (U4).
    if not accumulated_text and (not all_sources or gathered) and not (model_error and not gathered):
        context = "\n\n---\n\n".join(gathered)
        if not context:
            logger.warning(
                "LLM produced no text and no tool call — fallback to auto-search"
            )
            yield {"event": "status", "data": {
                "step": "retrieving",
                "detail": f"Searching: {message[:80]}..."
            }}
            context, sources, img_parts, events = await _search(message, 8)
            for ev in events:
                yield ev
            if not sources:
                context = ""

        if context:
            fallback_content, _ = _build_sources_message(context, message, [])
            # Build CLEAN messages for retry — only keep recent history
            # and the user question with sources.  Drop the tool-calling
            # prompt that already failed, so the model focuses on answering.
            fallback_msgs: list[LLMMessage] = []
            for msg in history[-6:]:
                role = "user" if msg["role"] == "user" else "assistant"
                fallback_msgs.append(LLMMessage(role=role, content=msg["content"]))
            fallback_msgs.append(LLMMessage(role="user", content=fallback_content))

            yield {"event": "status", "data": {
                "step": "generating", "detail": "Generating answer..."
            }}

            _ctx_begin(system_prompt, None, [m["content"] for m in history[-6:]], [fallback_content],
                       len(fallback_msgs[-1].images or []))
            async for chunk in provider.astream(
                fallback_msgs,
                temperature=0.1,
                max_tokens=settings.LLM_MAX_OUTPUT_TOKENS,
                system_prompt=system_prompt,  # original prompt without tool instructions
                think=enable_thinking,
                tools=None,
            ):
                if chunk.type == "thinking":
                    thinking_text += chunk.text
                    yield {"event": "thinking", "data": {"text": chunk.text}}
                elif chunk.type == "usage" and chunk.usage:
                    usage_total.add(price_request(chunk.usage))
                    ctx.end(chunk.usage)
                elif chunk.type == "error":
                    model_error = chunk.text
                elif chunk.type == "refusal":
                    declined = chunk.text or "unspecified"
                elif chunk.type == "text":
                    accumulated_text += chunk.text
                    yield {"event": "token", "data": {"text": chunk.text}}

    # Extract related entities from KG (best-effort)
    related_entities: list[str] = []
    # The knowledge graph spans every document of the workspace and cannot be
    # filtered per document, so a scoped turn never consults it.
    try:
        if document_ids or not include_related:
            raise LookupError("scoped turn")
        from app.api.rag import _get_kg_service
        kg = await _get_kg_service(workspace_id)
        entities = await kg.get_entities(limit=200)
        entity_names = {e["name"].lower(): e["name"] for e in entities}
        text_lower = accumulated_text.lower()
        for lower_name, original_name in entity_names.items():
            if len(lower_name) >= 2 and lower_name in text_lower:
                related_entities.append(original_name)
    except Exception:
        pass

    # Strip artifacts
    if accumulated_text:
        accumulated_text = re.sub(r'<unused\d+>:?\s*', '', accumulated_text).strip()
        allowed_urls = safety.urls_in(message)
        for src in all_sources:
            allowed_urls |= safety.urls_in(src.content)
        cleaned = safety.sanitize_answer(accumulated_text, allowed_urls=allowed_urls, pii=redact_pii)
        if cleaned.kinds:
            logger.warning("Answer sanitised | workspace=%s removed=%s", workspace_id, cleaned.kinds)
            safety_log["answer"].extend(cleaned.kinds)
            accumulated_text = cleaned.text
        if settings.NEXUSRAG_CHAT_CHARTS and "```chart" in accumulated_text:
            from app.services.charts import normalize_chart_blocks
            accumulated_text, _ = normalize_chart_blocks(accumulated_text)

    if not usage_total.model:
        usage_total.model = settings.active_llm_model
    logger.info(
        "Chat usage | workspace=%s model=%s in=%d out=%d cache_read=%d latency=%dms",
        workspace_id, usage_total.model, usage_total.input_tokens,
        usage_total.output_tokens, usage_total.cache_read_tokens, usage_total.latency_ms,
    )

    failure = None
    if not accumulated_text and model_error:
        failure = {"message": provider_reason(model_error),
                   "provider": getattr(provider, "name", None) or usage_total.provider or None,
                   "model": getattr(provider, "_model", None) or usage_total.model or None}
        logger.warning("Answer failed at the provider | workspace=%s model=%s: %s",
                       workspace_id, usage_total.model, failure["message"])

    yield {"event": "complete", "data": {
        "answer": accumulated_text or (f"The model could not answer: {failure['message']}" if failure
                                       else "Unable to generate a response."),
        "model_error": failure,
        "declined": {"category": declined} if declined and accumulated_text else None,
        "sources": [s.model_dump() for s in all_sources],
        "image_refs": [i.model_dump() for i in all_images],
        "thinking": thinking_text or None,
        "related_entities": related_entities[:30],
        "usage": await _usage_with_context(usage_total, ctx, provider),
        "tool_trace": tool_trace,
        "search_mode": mode,
        "safety": {k: sorted(set(v)) for k, v in safety_log.items()},
        "calculations": calculations,
        "searched": list(dict.fromkeys(searched)),
        "skills_used": [{"id": u.id, "name": u.name} for u in skills_used],
    }}


# ---------------------------------------------------------------------------
# Number provenance
# ---------------------------------------------------------------------------

_REASON = re.compile(r"""['"]message['"]\s*:\s*(['"])(.+?)\1""")


def provider_reason(error: str) -> str:
    """A short, readable reason from a provider error (the SDK's text holds
    the HTTP body; its ``message`` field is what a person needs)."""
    text = (error or "").strip()
    m = _REASON.search(text)
    if m:
        text = m.group(2)
    text = re.sub(r"\s*(See|Visit) https?://\S+\s*$", "", text).strip() or "the provider returned an error"
    if len(text) > 240:
        text = text[:239].rstrip() + "…"
    return text if text.endswith((".", "…")) else text + "."


async def _answer_provenance(db: AsyncSession, workspace_id: int, data: dict) -> dict | None:
    """Traces and the "not found" notice for a finished answer; never raises.

    Best-effort: an answer without provenance still renders (no underlines)."""
    from app.services.provenance import build_provenance, not_found_signal
    answer = data.get("answer") or ""
    sources = data.get("sources") or []
    try:
        if data.get("model_error") or data.get("declined"):
            # Nothing was answered: no traces, and not a miss in the documents.
            prov = build_provenance("", [], None)
            for key in ("model_error", "declined"):
                if data.get(key):
                    prov[key] = data[key]
            return prov
        prov = build_provenance(answer, sources, data.get("calculations"))
        miss = not_found_signal(answer, sources, data.get("searched"))
        if miss is not None:
            from sqlalchemy import func
            from app.models.document import Document, DocumentStatus
            miss["indexing_documents"] = int(await db.scalar(
                select(func.count()).select_from(Document).where(
                    Document.workspace_id == workspace_id,
                    Document.status.notin_([DocumentStatus.INDEXED, DocumentStatus.FAILED]),
                )
            ) or 0)
            prov["not_found"] = miss
        return prov
    except Exception as e:
        logger.warning("Provenance failed | workspace=%s: %s", workspace_id, e, exc_info=True)
        return None


# ---------------------------------------------------------------------------
# SSE Streaming endpoint
# ---------------------------------------------------------------------------

SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"}


def _start_research_run(db: AsyncSession, kb, principal, workspace_id: int, chat_id: int,
                        request: ChatRequest, event_generator) -> StreamingResponse:
    """Run a research turn apart from this request (08 §13, C3) and stream
    its log. The run has its own session: it may outlive the request."""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.services import research_runs
    from app.services.research import ResearchControl

    run = research_runs.Run(user_id=principal.user_id, workspace_id=workspace_id, chat_id=chat_id,
                            question=request.message, control=ResearchControl(can_review=request.can_review))
    factory = async_sessionmaker(bind=db.bind, expire_on_commit=False)
    kb_type, kb_id = type(kb), kb.id

    async def drive(run) -> None:
        try:
            async with factory() as rdb:
                rkb = await rdb.get(kb_type, kb_id)
                async for sse in event_generator(rdb, rkb, run):
                    run.append(sse)
        finally:
            # cancelled (stopped) runs are not reported: the person stopped it
            if run.control.background and not (run.task is not None and run.task.cancelling()):
                from app.services.notify_events import research_finished
                try:
                    async with factory() as ndb:
                        await research_finished(ndb, user_id=run.user_id, workspace_id=run.workspace_id,
                                                chat_id=run.chat_id, question=run.question,
                                                ok=run.status == "running")
                except Exception as e:  # never fail the run over its notification
                    logger.warning("Research run %s: notification failed: %s", run.id, e)

    research_runs.start(run, drive)
    return StreamingResponse(sse_with_heartbeat(research_runs.watch(run)), media_type="text/event-stream",
                             headers=SSE_HEADERS)


async def chat_stream_endpoint(
    workspace_id: int,
    request: ChatRequest,
    db: AsyncSession,
    principal=None,
):
    """SSE streaming chat endpoint.

    Called from rag.py router — not a standalone router to avoid circular imports.
    """
    from app.core.auth import LOCAL_ADMIN
    from app.core.authz import require_workspace, scope_document_ids, visible_document_ids
    from app.services.budget import enforce_budget, record_usage
    from app.services.llm import get_chat_provider

    principal = principal or LOCAL_ADMIN
    kb = await require_workspace(db, principal, workspace_id, "viewer")
    # The model and effort of this chat; an unknown chat_id is a 404 here
    from app.services import chats as chat_svc
    from app.services.llm import choice as model_choice
    before = await chat_svc.existing_chat(db, workspace_id, principal.user_id, request.chat_id, request.new_chat)
    stored = model_choice.Choice(before.model, before.effort) if before is not None else model_choice.Choice()
    try:
        picked = await model_choice.resolve(kb, request.model, request.effort, stored)
    except model_choice.ChoiceError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from None
    budget = await enforce_budget(db, principal, kb, research=request.mode == "research", model=picked.model)
    # Every search of the turn (vector, files sandbox, list/read document)
    # sees only the documents this caller may read.
    document_ids = scope_document_ids(
        request.document_ids, await visible_document_ids(db, principal, workspace_id))
    research_mode = request.mode == "research"
    if research_mode:
        from app.services.research import research_capabilities
        caps = await research_capabilities(db, kb, document_ids, picked.model)
        if not caps.available:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, caps.reason)
        provider = None
    else:
        provider = get_chat_provider(kb, picked.model, picked.effort)

    # Build system prompt
    from app.api.chat_prompt import DEFAULT_SYSTEM_PROMPT, HARD_SYSTEM_PROMPT
    system_prompt = (kb.system_prompt or DEFAULT_SYSTEM_PROMPT) + HARD_SYSTEM_PROMPT

    # Build history
    history = [{"role": m.role, "content": m.content} for m in request.history]

    # Skills (F3): those the caller may use here; "/name" at the start picks one
    skill_refs: list = []
    chosen_skill = None
    model_message = request.message
    from app.core.config import settings
    if not research_mode and settings.NEXUSRAG_SKILLS:
        from app.services import skills as sk
        try:
            skill_refs = await sk.usable(db, principal.user_id, workspace_id)
        except Exception as e:   # skills are optional: answer without them
            logger.warning("Could not load skills | workspace=%s: %s", workspace_id, e)
        chosen_skill, rest = sk.split_slash(request.message, {s.name: s for s in skill_refs})
        if chosen_skill is not None and rest:
            model_message = rest

    # The chat this turn belongs to (D1); an unknown chat_id is a 404 here,
    # before anything streams.
    chat, chat_created = await chat_svc.resolve_chat(
        db, workspace_id, principal.user_id, request.chat_id, request.new_chat, request.message)
    if request.model is not None:
        chat.model = picked.model
    if request.effort is not None or request.model is not None:
        chat.effort = picked.effort
    chat_info = chat_svc.chat_dict(chat)
    chat_info["created"] = chat_created
    chat_id = chat.id

    # Outside MCP tools (F4) this user may use here
    mcp_runner = None
    if not research_mode and settings.NEXUSRAG_MCP:
        from app.services import mcp_agent
        try:
            refs = await mcp_agent.usable_tools(db, principal, workspace_id)
        except Exception as e:  # outside tools are optional: answer without them
            logger.warning("Could not load outside tools | workspace=%s: %s", workspace_id, e)
            refs = []
        if refs:
            mcp_runner = mcp_agent.McpRunner(db, refs, workspace_id=workspace_id, user_id=principal.user_id,
                                             chat_id=chat_id, can_approve=request.can_approve)

    # Persist user message immediately
    try:
        from app.models.chat_message import ChatMessage as ChatMessageModel
        user_row = ChatMessageModel(
            workspace_id=workspace_id,
            chat_id=chat_id,
            message_id=str(uuid.uuid4()),
            role="user",
            content=request.message,
            user_id=principal.user_id,
        )
        db.add(user_row)
        await db.commit()
    except Exception as e:
        logger.warning(f"Failed to persist user message: {e}")
        await db.rollback()

    async def event_generator(db: AsyncSession = db, kb=kb, run=None) -> AsyncGenerator[str, None]:
        """The turn as SSE strings; persists the answer and charges usage at
        the end. A research ``run`` (08 §13) brings its own session and
        workspace row, since it may outlive the request."""
        final_answer = ""
        final_sources = []
        final_images = []
        final_thinking = None
        final_entities = []
        final_usage = None
        from app.services.llm.types import LLMUsage
        spent = LLMUsage()  # running usage of the turn (charged if it stops half way)
        final_skills: list[int] = []
        final_provenance = None
        # known up front so the client can keep pointing at this answer once saved
        assistant_message_id = str(uuid.uuid4())

        # Collect agent steps for persistence (ThinkingTimeline survives reload)
        collected_steps: list[dict] = []
        step_counter = 0
        # Each step keeps when it started (ms into the turn) and the reasoning
        # the model wrote while it was the latest step, so the v2 timeline can
        # replay the turn in order after a reload.
        turn_t0 = time.monotonic()
        pending_thinking = ""

        def _add_step(step: dict) -> None:
            nonlocal pending_thinking
            step["at"] = int((time.monotonic() - turn_t0) * 1000)
            if pending_thinking:
                step["thinking"] = pending_thinking
                pending_thinking = ""
            collected_steps.append(step)

        saved_answer = False

        async def _save_answer() -> None:
            nonlocal saved_answer
            saved_answer = True
            try:
                from app.models.chat_message import ChatMessage as ChatMessageModel
                db.add(ChatMessageModel(
                    workspace_id=workspace_id,
                    chat_id=chat_id,
                    message_id=assistant_message_id,
                    role="assistant",
                    content=final_answer,
                    sources=final_sources if final_sources else None,
                    related_entities=final_entities[:30] if final_entities else None,
                    image_refs=final_images if final_images else None,
                    thinking=final_thinking,
                    agent_steps=collected_steps if collected_steps else None,
                    provenance=final_provenance,
                    usage=final_usage,
                    user_id=principal.user_id,
                ))
                await db.commit()
            except Exception as e:
                logger.warning(f"Failed to persist assistant message: {e}")
                await db.rollback()
        # Track sources/images as they arrive so sources_found inserts BEFORE generating
        streaming_sources: list[dict] = []
        streaming_images: list[dict] = []

        try:
            yield format_sse_event("chat", chat_info)
            if run is not None:
                yield format_sse_event("research_run", run.public())
            if budget.warnings:
                yield format_sse_event("budget", {"warning": budget.message(), "kinds": budget.warnings})
            if research_mode:
                from app.services.research import run_research
                events = run_research(
                    db=db, kb=kb, question=request.message, history=history,
                    document_ids=document_ids, depth=request.research_depth,
                    include_web=request.include_web, search_mode=request.search_mode,
                    usage_sink=spent, control=run.control if run is not None else None,
                    model=picked.model, effort=picked.effort,
                )
            else:
                events = agent_chat_stream(
                    workspace_id=workspace_id,
                    message=model_message,
                    history=history,
                    enable_thinking=request.enable_thinking,
                    db=db,
                    system_prompt=system_prompt,
                    force_search=request.force_search,
                    document_ids=document_ids,
                    metadata_filter=request.metadata_filter,
                    search_mode=request.search_mode,
                    provider=provider,
                    skills=skill_refs,
                    chosen_skill=chosen_skill,
                    mcp_runner=mcp_runner,
                    usage_sink=spent,
                )
            async for event in events:
                event_type = event["event"]
                event_data = event["data"]

                # Collect status steps; insert sources_found before "generating"
                if event_type == "status":
                    step_name = event_data.get("step", "analyzing")
                    # a detail quotes what the agent searched for: no credentials
                    # in the timeline (08 §13)
                    if event_data.get("detail"):
                        event_data["detail"] = safety.redact_secrets(
                            event_data["detail"], pii=settings.NEXUSRAG_SAFETY_REDACT_PII).text

                    # When generating starts, insert sources_found first (correct order)
                    if step_name == "generating" and streaming_sources:
                        step_counter += 1
                        badges = list(dict.fromkeys(
                            s.get("index", "") for s in streaming_sources[:6]
                        ))
                        _add_step({
                            "id": f"step-{step_counter}",
                            "step": "sources_found",
                            "detail": f"Found {len(streaming_sources)} source{'s' if len(streaming_sources) != 1 else ''}",
                            "status": "completed",
                            "timestamp": 0,
                            "sourceCount": len(streaming_sources),
                            "imageCount": len(streaming_images),
                            "sourceBadges": badges,
                        })
                        streaming_sources.clear()
                        streaming_images.clear()

                    step_counter += 1
                    _add_step({
                        "id": f"step-{step_counter}",
                        "step": step_name,
                        "detail": event_data.get("detail", ""),
                        "status": "completed",
                        "timestamp": 0,
                    })
                    if event_data.get("skill"):
                        collected_steps[-1]["skill"] = event_data["skill"]

                # Track sources/images as they arrive
                elif event_type == "sources":
                    streaming_sources.extend(event_data.get("sources", []))

                elif event_type == "images":
                    streaming_images.extend(event_data.get("image_refs", []))

                # A finished tool call belongs to the step that announced it
                # (08 §13); a call without one gets its own step. Calls of
                # Deep Research workers are kept with their worker instead.
                elif event_type == "tool_call" and not event_data.get("task"):
                    last = collected_steps[-1] if collected_steps else None
                    if last is None or last.get("call") or last["step"] not in WORK_STEPS:
                        step_counter += 1
                        _add_step({
                            "id": f"step-{step_counter}",
                            "step": "tool",
                            "detail": event_data.get("label") or event_data.get("name") or "Tool",
                            "status": "completed",
                            "timestamp": 0,
                        })
                        last = collected_steps[-1]
                    last["call"] = event_data

                # Attach thinking text to the analyzing step
                elif event_type == "thinking":
                    thinking_fragment = event_data.get("text", "")
                    for s in collected_steps:
                        if s["step"] == "analyzing":
                            s["thinkingText"] = (s.get("thinkingText") or "") + thinking_fragment
                            break
                    if collected_steps:
                        last = collected_steps[-1]
                        last["thinking"] = (last.get("thinking") or "") + thinking_fragment
                    else:
                        pending_thinking += thinking_fragment

                elif event_type == "complete":
                    final_answer = event_data.get("answer", "")
                    final_sources = event_data.get("sources", [])
                    final_images = event_data.get("image_refs", [])
                    final_thinking = event_data.get("thinking")
                    final_entities = event_data.get("related_entities", [])
                    final_usage = event_data.get("usage")
                    final_skills = [u["id"] for u in event_data.get("skills_used") or []]
                    final_provenance = await _answer_provenance(db, workspace_id, event_data)
                    if final_provenance:
                        event_data["provenance"] = final_provenance
                    event_data["message_id"] = assistant_message_id
                    if event_data.get("research"):
                        step_counter += 1
                        _add_step({
                            "id": f"step-{step_counter}",
                            "step": "research",
                            "detail": f"Deep Research: {len(event_data['research'].get('tasks', []))} sub-questions",
                            "status": "completed",
                            "timestamp": 0,
                            "research": event_data["research"],
                        })

                    # Fallback: if sources arrived but generating step was never emitted
                    if streaming_sources and not any(s["step"] == "sources_found" for s in collected_steps):
                        step_counter += 1
                        badges = list(dict.fromkeys(
                            s.get("index", "") for s in streaming_sources[:6]
                        ))
                        _add_step({
                            "id": f"step-{step_counter}",
                            "step": "sources_found",
                            "detail": f"Found {len(streaming_sources)} source{'s' if len(streaming_sources) != 1 else ''}",
                            "status": "completed",
                            "timestamp": 0,
                            "sourceCount": len(streaming_sources),
                            "imageCount": len(streaming_images),
                            "sourceBadges": badges,
                        })

                    # Done step
                    step_counter += 1
                    _add_step({
                        "id": f"step-{step_counter}",
                        "step": "done",
                        "detail": "Done",
                        "status": "completed",
                        "timestamp": 0,
                    })
                    # Save before telling the client: it asks for follow-ups
                    # of this message as soon as ``complete`` arrives.
                    if final_answer:
                        await _save_answer()

                yield format_sse_event(event_type, event_data)

        except Exception as e:
            logger.error(f"Stream error: {e}", exc_info=True)
            yield format_sse_event("error", {"message": "The assistant failed to answer; see server logs"})
        finally:
            if run is not None and not final_answer:
                run.status = "failed"
            if mcp_runner is not None:
                mcp_runner.close()
            # Persist assistant message (normally done before ``complete`` went out)
            if final_answer and not saved_answer:
                await _save_answer()
            if final_skills:
                try:
                    from app.services.skills import mark_used
                    await mark_used(db, final_skills)
                except Exception as e:
                    logger.warning(f"Failed to count skill use: {e}")
                    await db.rollback()
            # A turn stopped half way (or that failed) is charged for the
            # requests that finished.
            charge, note = final_usage, None
            if not charge and (spent.input_tokens or spent.output_tokens):
                from app.services.llm.usage import usage_to_dict
                charge, note = usage_to_dict(spent), "stopped"
            if charge:
                try:
                    await record_usage(db, principal, workspace_id,
                                       "research" if research_mode else "chat", charge, note=note)
                except Exception as e:
                    logger.warning(f"Failed to record usage: {e}")
                    await db.rollback()

    if research_mode:
        return _start_research_run(db, kb, principal, workspace_id, chat_id, request, event_generator)

    return StreamingResponse(
        sse_with_heartbeat(event_generator()),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )
