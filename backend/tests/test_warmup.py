"""Model warm-up at start-up (app/services/warmup.py).

No real model is loaded: the embedder and reranker are replaced by fakes that
count calls, and the cross-encoder class by one that counts constructions.
"""
import asyncio
import sys
import threading
import time
import types

import pytest

from app.core.config import settings
from app.core.inference import MODEL_LOCK
from app.services import embedder, reranker, warmup


class FakeEmbedder:
    def __init__(self, fail=False, delay=0.0):
        self.calls, self.fail, self.delay = [], fail, delay

    def embed_query(self, q):
        if self.fail:
            raise RuntimeError("no such model")
        with MODEL_LOCK:
            time.sleep(self.delay)
            self.calls.append(q)
        return [0.0]


class FakeReranker:
    def __init__(self):
        self.calls = []

    def rerank(self, q, docs, top_k=None, min_score=None):
        self.calls.append((q, list(docs)))
        return []


@pytest.fixture
def fakes(monkeypatch):
    e, r = FakeEmbedder(), FakeReranker()
    monkeypatch.setattr(embedder, "get_embedding_service", lambda: e)
    monkeypatch.setattr(reranker, "get_reranker_service", lambda: r)
    monkeypatch.setattr(settings, "NEXUSRAG_WARM_MODELS", True)
    monkeypatch.setattr(warmup, "_task", None)
    monkeypatch.setattr(warmup, "_state", {"status": "off", "seconds": None, "error": None})
    return e, r


async def test_start_warms_the_embedder_and_the_reranker_once(fakes):
    e, r = fakes
    task = warmup.start()
    assert warmup.status()["status"] == "warming"   # /ready says so at once
    assert warmup.start() is task            # a second start joins the first
    await task
    assert len(e.calls) == 1 and len(r.calls) == 1
    s = warmup.status()
    assert s["status"] == "ready" and s["seconds"] is not None and s["error"] is None


async def test_start_does_not_block_the_caller(fakes, monkeypatch):
    e, _ = fakes
    e.delay = 0.5
    t0 = time.monotonic()
    task = warmup.start()
    assert time.monotonic() - t0 < 0.1      # start-up goes on while models load
    await task


async def test_a_failure_is_reported_and_does_not_raise(fakes, monkeypatch):
    bad = FakeEmbedder(fail=True)
    monkeypatch.setattr(embedder, "get_embedding_service", lambda: bad)
    await warmup.start()
    s = warmup.status()
    assert s["status"] == "failed" and "no such model" in s["error"]


async def test_it_can_be_turned_off(fakes, monkeypatch):
    e, r = fakes
    monkeypatch.setattr(settings, "NEXUSRAG_WARM_MODELS", False)
    assert warmup.start() is None
    await asyncio.sleep(0.05)
    assert e.calls == [] and r.calls == [] and warmup.status()["status"] == "off"


async def test_a_question_during_warm_up_waits_on_the_model_lock_not_a_second_load(fakes):
    e, _ = fakes
    e.delay = 0.3
    task = warmup.start()
    await asyncio.sleep(0.05)               # warm-up holds MODEL_LOCK now
    t0 = time.monotonic()
    await asyncio.to_thread(e.embed_query, "user question")
    waited = time.monotonic() - t0
    await task
    assert e.calls == ["warm up", "user question"]
    assert waited >= 0.2


async def test_ready_reports_the_warm_up(fakes):
    from app.main import ready
    await warmup.start()
    body = await ready()
    assert body["status"] == "ready" and body["models"]["status"] == "ready"


def test_the_reranker_is_constructed_once_under_concurrent_first_use(monkeypatch):
    built = []

    class SlowCrossEncoder:
        def __init__(self, name):
            time.sleep(0.2)
            built.append(name)

    monkeypatch.setitem(sys.modules, "sentence_transformers",
                        types.SimpleNamespace(CrossEncoder=SlowCrossEncoder))
    svc = reranker.RerankerService("fake/model")
    got = []
    threads = [threading.Thread(target=lambda: got.append(svc.model)) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert built == ["fake/model"]
    assert len({id(m) for m in got}) == 1


def test_tests_never_warm_real_models():
    assert settings.NEXUSRAG_WARM_MODELS is False


async def test_the_api_start_up_starts_the_warm_up(monkeypatch):
    from app import main
    from app.services import connectors, ingestion_queue, retention
    started = []
    monkeypatch.setenv("AUTO_CREATE_TABLES", "false")
    monkeypatch.setattr(settings, "NEXUSRAG_INGESTION_WORKER_ENABLED", False)
    monkeypatch.setattr(settings, "NEXUSRAG_CONNECTOR_SCHEDULER_ENABLED", False)
    monkeypatch.setattr(settings, "NEXUSRAG_RETENTION_ENABLED", False)
    monkeypatch.setattr(warmup, "start", lambda: started.append(True))
    for mod, name in ((retention, "stop"), (connectors, "stop_scheduler"), (ingestion_queue, "stop_worker")):
        async def _noop():
            return None
        monkeypatch.setattr(mod, name, _noop)
    async with main.lifespan(main.app):
        assert started == [True]


async def test_the_event_loop_keeps_serving_while_models_load(fakes):
    e, _ = fakes
    e.delay = 0.5
    task = warmup.start()
    t0 = time.monotonic()
    await asyncio.sleep(0.02)              # another request's coroutine
    assert time.monotonic() - t0 < 0.3     # not stuck behind the model load
    await task
