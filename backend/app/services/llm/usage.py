"""
LLM usage tracking
==================
Collects token usage / latency reported by providers.

Providers call :func:`record_usage` after each request. Callers that want the
total for one unit of work (a chat turn, a document ingestion) wrap it in
:func:`track_usage`::

    with track_usage() as usage:
        await provider.acomplete(...)
    print(usage.input_tokens, estimate_cost_usd(usage))

Scopes are tracked with a ``ContextVar``, so concurrent requests (asyncio
tasks) each get their own totals. Process-wide totals are kept as well.
"""
from __future__ import annotations

import contextlib
import logging
import threading
from contextvars import ContextVar
from typing import Iterator

from app.services.llm.types import LLMUsage

logger = logging.getLogger(__name__)

_current: ContextVar[list[LLMUsage] | None] = ContextVar("llm_usage_scopes", default=None)
_totals_lock = threading.Lock()
_totals: dict[str, LLMUsage] = {}

# USD per million tokens: (input, output, cache read). 5-minute cache writes
# are billed at 1.25x the input rate. A cache-read price of None means 0.1x the
# input rate. Unknown models → no estimate. Claude Haiku 5.5 has a higher rate
# card above 100K prompt tokens; the estimate uses the base card.
_PRICES_PER_MTOK: dict[str, tuple[float, float, float | None]] = {
    "claude-haiku-5-5": (0.10, 0.50, None),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-fable-5-2": (8.00, 40.00, 0.20),
}

# Web search: $10 per 1,000 searches.
WEB_SEARCH_USD = 0.01


def record_usage(usage: LLMUsage) -> None:
    """Add one request's usage to every active scope and to process totals."""
    scopes = _current.get()
    if scopes:
        for scope in scopes:
            scope.add(usage)
    key = usage.model or "unknown"
    with _totals_lock:
        _totals.setdefault(key, LLMUsage(model=key)).add(usage)
    logger.debug(
        "LLM usage | model=%s in=%d out=%d cache_read=%d cache_write=%d latency=%dms",
        usage.model, usage.input_tokens, usage.output_tokens,
        usage.cache_read_tokens, usage.cache_write_tokens, usage.latency_ms,
    )


@contextlib.contextmanager
def track_usage() -> Iterator[LLMUsage]:
    """Accumulate the usage of every LLM request made inside the block."""
    total = LLMUsage()
    scopes = list(_current.get() or [])
    scopes.append(total)
    token = _current.set(scopes)
    try:
        yield total
    finally:
        _current.reset(token)


def price_request(usage: LLMUsage) -> LLMUsage:
    """Set ``usage.cost_usd`` for one request (tokens plus server tools)."""
    cost = estimate_cost_usd(usage, allow_summed=False)
    if cost is not None:
        usage.cost_usd = round(cost + usage.web_search_requests * WEB_SEARCH_USD, 6)
    return usage


def estimate_cost_usd(usage: LLMUsage, allow_summed: bool = True) -> float | None:
    """Rough USD cost of ``usage`` for known (Claude) models, else None.

    A total built from priced requests (``cost_usd``) is returned as is, so
    mixed-model totals stay right."""
    if allow_summed and usage.cost_usd:
        return round(usage.cost_usd, 6)
    prices = _PRICES_PER_MTOK.get(usage.model)
    if prices is None:
        return None
    inp, out, cache_read = prices
    if cache_read is None:
        cache_read = inp * 0.1
    cost = (
        usage.input_tokens * inp
        + usage.cache_read_tokens * cache_read
        + usage.cache_write_tokens * inp * 1.25
        + usage.output_tokens * out
    ) / 1_000_000
    return round(cost, 6)


def usage_to_dict(usage: LLMUsage) -> dict:
    """JSON-friendly summary (used in SSE events and API responses)."""
    return {
        "model": usage.model,
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "cache_read_tokens": usage.cache_read_tokens,
        "cache_write_tokens": usage.cache_write_tokens,
        "latency_ms": usage.latency_ms,
        **({"web_search_requests": usage.web_search_requests} if usage.web_search_requests else {}),
        "estimated_cost_usd": estimate_cost_usd(usage),
    }


def get_totals() -> list[dict]:
    """Process-wide usage per model since startup."""
    with _totals_lock:
        return [usage_to_dict(u) for u in _totals.values()]


def reset_totals() -> None:
    with _totals_lock:
        _totals.clear()
