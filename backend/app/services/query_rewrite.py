"""
Query rewriting for retrieval
=============================

Follow-up questions ("and in 2023?", "what about its CEO?") retrieve badly on
their own. Before a forced search, the configured LLM rewrites the latest
message into a standalone query plus a few alternative phrasings (other
wording, the document's language, key terms), which the retriever searches in
parallel and fuses.

``NEXUSRAG_QUERY_REWRITE``:
  * ``auto``   — rewrite only when there is conversation history (default)
  * ``always`` — also expand first questions into alternatives
  * ``off``    — search the message as typed
"""
from __future__ import annotations

import json
import logging
import re

from app.core.config import settings
from app.services.llm.types import LLMMessage

logger = logging.getLogger(__name__)

_SYSTEM = """\
You turn a user's latest chat message into search queries for a document \
search engine (hybrid keyword + semantic search).

Return ONLY a JSON object: {"query": "...", "alternatives": ["...", "..."]}
- "query": a standalone, specific search query for the latest message. Resolve \
pronouns and references using the conversation ("it", "that year", "the second \
one"). Keep names, numbers and codes exactly as written.
- "alternatives": up to MAX_ALT other phrasings that could match differently \
worded passages: synonyms, the likely wording in the documents, or the same \
query in the other language if the conversation mixes languages.
- Never answer the question."""


def _parse(raw: str) -> tuple[str, list[str]]:
    match = re.search(r"\{.*\}", raw or "", re.DOTALL)
    if not match:
        return "", []
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return "", []
    query = str(data.get("query") or "").strip()
    alts = data.get("alternatives") or []
    if not isinstance(alts, list):
        alts = []
    return query, [str(a).strip() for a in alts if str(a).strip()]


async def rewrite_search_queries(
    message: str,
    history: list[dict] | None = None,
    provider=None,
    mode: str | None = None,
) -> list[str]:
    """Return ``[standalone_query, *alternatives]`` (just ``[message]`` when off/failing)."""
    mode = (mode or settings.NEXUSRAG_QUERY_REWRITE).lower()
    history = history or []
    if mode == "off" or (mode == "auto" and not history):
        return [message]

    if provider is None:
        from app.services.llm import get_llm_provider
        provider = get_llm_provider()

    max_alt = max(0, settings.NEXUSRAG_MAX_QUERY_VARIANTS - 1)
    convo = "\n".join(
        f"{'User' if m.get('role') == 'user' else 'Assistant'}: {str(m.get('content', ''))[:600]}"
        for m in history[-6:]
    )
    prompt = (
        (f"Conversation so far:\n{convo}\n\n" if convo else "")
        + f"Latest message: {message}\n\nJSON:"
    )
    try:
        raw = await provider.acomplete(
            [LLMMessage(role="user", content=prompt)],
            system_prompt=_SYSTEM.replace("MAX_ALT", str(max_alt)),
            max_tokens=400,
        )
        query, alternatives = _parse(raw if isinstance(raw, str) else getattr(raw, "content", ""))
    except Exception as e:  # never block retrieval on the rewrite
        logger.warning("Query rewrite failed, searching the message as typed: %s", e)
        return [message]

    if not query:
        return [message]
    queries = [query, *alternatives[:max_alt]]
    # Keep the user's own words in the mix when the rewrite drifted.
    if message.lower() not in (q.lower() for q in queries) and len(queries) <= max_alt:
        queries.append(message)
    logger.info("Query rewrite: %r → %r", message[:80], queries)
    return queries
