"""Load the local models at start-up, before the first question needs them.

The embedder (bge-m3) and the reranker load lazily. On a CPU host the first
chat after a restart paid for both loads and for the first, slow inference of
each: measured at more than four minutes on the 4-core test host, with the
user looking at "Thinking". Warming runs in a background thread right after
start-up, so the API answers at once; a question that arrives while it runs
queues behind it on ``MODEL_LOCK`` instead of loading a second copy.

``NEXUSRAG_WARM_MODELS=false`` turns it off (tests, or a worker that never
answers chat). Failure is logged and leaves the lazy path in place.
"""
from __future__ import annotations

import asyncio
import logging
import time

from app.core.config import settings

logger = logging.getLogger(__name__)

_state: dict = {"status": "off", "seconds": None, "error": None}
_task: asyncio.Task | None = None


def status() -> dict:
    return dict(_state)


def _warm() -> None:
    from app.services.embedder import get_embedding_service
    from app.services.reranker import get_reranker_service

    get_embedding_service().embed_query("warm up")
    get_reranker_service().rerank("warm up", ["warm up"])


async def _run() -> None:
    t0 = time.monotonic()
    _state.update(status="warming", seconds=None, error=None)
    try:
        await asyncio.to_thread(_warm)
    except Exception as e:  # noqa: BLE001 - any failure leaves the lazy path
        _state.update(status="failed", error=f"{type(e).__name__}: {e}"[:300], seconds=round(time.monotonic() - t0, 1))
        logger.warning("Model warm-up failed; models load on first use: %s", e)
        return
    _state.update(status="ready", seconds=round(time.monotonic() - t0, 1))
    logger.info("Models warm in %.1f s", _state["seconds"])


def start() -> asyncio.Task | None:
    """Start warming in the background (once)."""
    global _task
    if not settings.NEXUSRAG_WARM_MODELS:
        _state.update(status="off", seconds=None, error=None)
        return None
    if _task is None or _task.done():
        _state.update(status="warming", seconds=None, error=None)
        _task = asyncio.create_task(_run(), name="warm-models")
    return _task
