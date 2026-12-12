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

from app.services.llm import pricing
from app.services.llm.types import LLMUsage

logger = logging.getLogger(__name__)

_current: ContextVar[list[LLMUsage] | None] = ContextVar("llm_usage_scopes", default=None)
_totals_lock = threading.Lock()
_totals: dict[str, LLMUsage] = {}

# Prices and billing kinds live in app.services.llm.pricing.
# Web search: $10 per 1,000 searches.
WEB_SEARCH_USD = 0.01


def record_usage(usage: LLMUsage) -> None:
    """Add one request's usage to every active scope and to process totals.

    The request is priced (and its billing kind set) first if the provider
    has not done so."""
    price_request(usage)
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
    """Classify one request (paid / local / unpriced) and set its
    ``cost_usd`` (tokens plus server tools). A usage already classified (a
    request priced before, or a total of priced requests) is left as is."""
    if usage.classified:
        return usage
    kind, price = pricing.classify(usage.provider, usage.model)
    if kind == pricing.PAID:
        usage.paid_requests = 1
        usage.cost_usd = round(pricing.request_cost(
            price, input_tokens=usage.input_tokens, output_tokens=usage.output_tokens,
            cache_read_tokens=usage.cache_read_tokens, cache_write_tokens=usage.cache_write_tokens,
        ) + usage.web_search_requests * WEB_SEARCH_USD, 6)
    elif kind == pricing.LOCAL:
        usage.local_requests = 1
        usage.cost_usd = 0.0
    else:
        usage.unpriced_requests = 1
        usage.cost_usd = 0.0
    return usage


def estimate_cost_usd(usage: LLMUsage, allow_summed: bool = True) -> float | None:
    """USD cost of ``usage``: 0 for local models, None when nothing in it has
    a price. For a total that is partly unpriced, the cost of the priced part.

    A usage that was never classified is priced as one request of its model
    (``allow_summed`` is kept for callers of the older signature)."""
    if not usage.classified:
        if allow_summed and usage.cost_usd:
            return round(usage.cost_usd, 6)
        usage = price_request(LLMUsage(**{f: getattr(usage, f) for f in usage.__dataclass_fields__}))
    if usage.paid_requests:
        return round(usage.cost_usd, 6)
    if usage.unpriced_requests:
        return None
    return 0.0


def usage_to_dict(usage: LLMUsage) -> dict:
    """JSON-friendly summary (used in SSE events and API responses)."""
    return {
        "model": usage.model,
        "provider": usage.provider or None,
        "billing": usage.billing if usage.classified else price_request(
            LLMUsage(**{f: getattr(usage, f) for f in usage.__dataclass_fields__})).billing,
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "cache_read_tokens": usage.cache_read_tokens,
        "cache_write_tokens": usage.cache_write_tokens,
        "latency_ms": usage.latency_ms,
        **({"web_search_requests": usage.web_search_requests} if usage.web_search_requests else {}),
        **({"generation": {"tokens": usage.gen_tokens, "ms": usage.gen_ms}} if usage.gen_ms else {}),
        **({"unpriced_requests": usage.unpriced_requests} if usage.unpriced_requests else {}),
        "estimated_cost_usd": estimate_cost_usd(usage),
    }


def get_totals() -> list[dict]:
    """Process-wide usage per model since startup."""
    with _totals_lock:
        return [usage_to_dict(u) for u in _totals.values()]


def reset_totals() -> None:
    with _totals_lock:
        _totals.clear()
