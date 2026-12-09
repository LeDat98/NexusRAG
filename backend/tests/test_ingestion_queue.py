"""
Durable ingestion queue — runs against a real Postgres (SKIP LOCKED, partial
unique index and RETURNING are Postgres features).

Set TEST_DATABASE_URL to point elsewhere; the tests are skipped when the
database is unreachable (unless REQUIRE_TEST_DATABASE=1, as in CI). The database's tables are dropped and recreated.
"""
from __future__ import annotations

import asyncio
import os
import sys
import types
from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://postgres:postgres@localhost:5432/nexusrag_test",
)

# rag.py imports the vector store, which imports chromadb. The queue never
# touches it, so a stub keeps the suite free of the heavy dependency.
try:  # pragma: no cover - depends on environment
    import chromadb  # noqa: F401
except ImportError:  # pragma: no cover
    class _Stub(types.ModuleType):
        def __getattr__(self, name):
            if name.startswith("__"):
                raise AttributeError(name)
            return MagicMock(name=f"{self.__name__}.{name}")

    for _name in ("chromadb", "chromadb.config"):
        _mod = _Stub(_name)
        _mod.__path__ = []
        sys.modules[_name] = _mod

from sqlalchemy import select  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.database import Base  # noqa: E402
from app.models import ChatMessage, Document, KnowledgeBase  # noqa: E402, F401
from app.models.document import DocumentStatus  # noqa: E402
from app.models.ingestion_job import IngestionJob, JobKind, JobStatus  # noqa: E402
from app.services import ingestion_queue as iq  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
async def sf():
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


@pytest.fixture
def uploads(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "BASE_DIR", tmp_path)
    (tmp_path / "uploads").mkdir()
    return tmp_path / "uploads"


@pytest.fixture(autouse=True)
def fast_queue(monkeypatch):
    monkeypatch.setattr(iq, "retry_delay_seconds", lambda attempt: 0)
    monkeypatch.setattr(settings, "NEXUSRAG_INGESTION_POLL_SECONDS", 0.05)


async def make_docs(sf, n: int = 1, uploads=None) -> list[int]:
    async with sf() as db:
        kb = KnowledgeBase(name="kb")
        db.add(kb)
        await db.flush()
        docs = []
        for i in range(n):
            fname = f"doc{i}.txt"
            if uploads is not None:
                (uploads / fname).write_text("hello")
            d = Document(
                workspace_id=kb.id, filename=fname, original_filename=fname,
                file_type="txt", file_size=5, status=DocumentStatus.PENDING,
            )
            db.add(d)
            docs.append(d)
        await db.commit()
        return [d.id for d in docs]


async def enqueue_ids(sf, doc_ids, kind=JobKind.PROCESS, max_attempts=None) -> list[int]:
    job_ids = []
    async with sf() as db:
        for did in doc_ids:
            doc = await db.get(Document, did)
            job, _ = await iq.enqueue(db, doc, kind=kind, max_attempts=max_attempts)
            job_ids.append(job.id)
        await db.commit()
    return job_ids


async def get_job(sf, job_id) -> IngestionJob:
    async with sf() as db:
        return await db.get(IngestionJob, job_id)


async def get_doc(sf, doc_id) -> Document:
    async with sf() as db:
        return await db.get(Document, doc_id)


class Processor:
    """Scripted processor: ``outcomes`` is consumed per call (exception or usage)."""

    def __init__(self, *outcomes, delay: float = 0.0):
        self.outcomes = list(outcomes)
        self.delay = delay
        self.calls: list[tuple[int, int, str]] = []

    async def __call__(self, job, db):
        self.calls.append((job.document_id, job.attempts, job.kind))
        if self.delay:
            await asyncio.sleep(self.delay)
        outcome = self.outcomes.pop(0) if self.outcomes else {"input_tokens": 1}
        if isinstance(outcome, BaseException):
            raise outcome
        doc = await db.get(Document, job.document_id)
        doc.status = DocumentStatus.INDEXED
        await db.commit()
        return outcome


# ---------------------------------------------------------------------------
# Producer side
# ---------------------------------------------------------------------------

async def test_enqueue_is_idempotent_per_document(sf):
    (doc_id,) = await make_docs(sf)
    first = await enqueue_ids(sf, [doc_id])
    second = await enqueue_ids(sf, [doc_id])
    assert first == second

    doc = await get_doc(sf, doc_id)
    assert doc.status == DocumentStatus.PROCESSING
    async with sf() as db:
        jobs = (await db.execute(select(IngestionJob))).scalars().all()
    assert len(jobs) == 1 and jobs[0].status == "queued" and jobs[0].attempts == 0


async def test_concurrent_enqueue_hits_unique_index_not_duplicates(sf):
    (doc_id,) = await make_docs(sf)

    async def one():
        async with sf() as db:
            doc = await db.get(Document, doc_id)
            job, _ = await iq.enqueue(db, doc)
            await db.commit()
            return job.id

    ids = await asyncio.gather(*(one() for _ in range(5)), return_exceptions=True)
    assert all(isinstance(i, int) for i in ids), ids  # losers reuse the winner's job
    assert len(set(ids)) == 1
    async with sf() as db:
        count = len((await db.execute(select(IngestionJob))).scalars().all())
    assert count == 1


async def test_new_job_allowed_after_previous_finished(sf):
    (doc_id,) = await make_docs(sf)
    (job_id,) = await enqueue_ids(sf, [doc_id])
    await iq.IngestionWorker(sf, Processor()).run_until_idle()
    (job2,) = await enqueue_ids(sf, [doc_id], kind=JobKind.REINDEX)
    assert job2 != job_id


async def test_cancel_only_queued_jobs(sf):
    (doc_id,) = await make_docs(sf)
    (job_id,) = await enqueue_ids(sf, [doc_id])
    async with sf() as db:
        job = await db.get(IngestionJob, job_id)
        assert await iq.cancel_job(db, job)
        await db.commit()
        assert not await iq.cancel_job(db, job)
    assert (await get_job(sf, job_id)).status == "cancelled"
    assert (await get_doc(sf, doc_id)).status == DocumentStatus.FAILED
    # Cancelled jobs are never claimed
    proc = Processor()
    await iq.IngestionWorker(sf, proc).run_until_idle()
    assert proc.calls == []


# ---------------------------------------------------------------------------
# Worker
# ---------------------------------------------------------------------------

async def test_worker_runs_job_and_records_usage(sf):
    (doc_id,) = await make_docs(sf)
    (job_id,) = await enqueue_ids(sf, [doc_id])
    proc = Processor({"input_tokens": 42, "output_tokens": 7})
    await iq.IngestionWorker(sf, proc, worker_id="w1").run_until_idle()

    job = await get_job(sf, job_id)
    assert job.status == "succeeded"
    assert job.attempts == 1 and job.worker_id == "w1"
    assert job.usage == {"input_tokens": 42, "output_tokens": 7}
    assert job.finished_at is not None
    assert (await get_doc(sf, doc_id)).status == DocumentStatus.INDEXED


async def test_failed_attempt_is_retried_then_succeeds(sf):
    (doc_id,) = await make_docs(sf)
    (job_id,) = await enqueue_ids(sf, [doc_id])
    proc = Processor(RuntimeError("embedding server down"), {"ok": True})
    await iq.IngestionWorker(sf, proc).run_until_idle()

    assert [c[1] for c in proc.calls] == [1, 2]
    job = await get_job(sf, job_id)
    assert job.status == "succeeded" and job.attempts == 2 and job.error is None


async def test_retry_waits_for_backoff(sf, monkeypatch):
    monkeypatch.setattr(iq, "retry_delay_seconds", lambda attempt: 3600)
    (doc_id,) = await make_docs(sf)
    (job_id,) = await enqueue_ids(sf, [doc_id])
    proc = Processor(RuntimeError("boom"))
    await iq.IngestionWorker(sf, proc).run_until_idle()

    assert len(proc.calls) == 1  # not due yet
    job = await get_job(sf, job_id)
    assert job.status == "queued" and job.attempts == 1
    assert job.run_after > datetime.utcnow() + timedelta(minutes=59)
    assert "RuntimeError: boom" in job.error
    doc = await get_doc(sf, doc_id)
    assert doc.status == DocumentStatus.PROCESSING
    assert "Attempt 1/3 failed" in doc.error_message


async def test_gives_up_after_max_attempts(sf):
    (doc_id,) = await make_docs(sf)
    (job_id,) = await enqueue_ids(sf, [doc_id], max_attempts=2)
    proc = Processor(RuntimeError("bad pdf"), RuntimeError("bad pdf"))
    await iq.IngestionWorker(sf, proc).run_until_idle()

    assert len(proc.calls) == 2
    job = await get_job(sf, job_id)
    assert job.status == "failed" and job.attempts == 2
    doc = await get_doc(sf, doc_id)
    assert doc.status == DocumentStatus.FAILED and doc.error_message == "bad pdf"


async def test_permanent_error_is_not_retried(sf):
    (doc_id,) = await make_docs(sf)
    (job_id,) = await enqueue_ids(sf, [doc_id])
    proc = Processor(iq.PermanentJobError("Document file not found on disk"))
    await iq.IngestionWorker(sf, proc).run_until_idle()

    assert len(proc.calls) == 1
    assert (await get_job(sf, job_id)).status == "failed"
    assert (await get_doc(sf, doc_id)).error_message == "Document file not found on disk"


async def test_job_timeout_counts_as_failed_attempt(sf, monkeypatch):
    monkeypatch.setattr(settings, "NEXUSRAG_INGESTION_JOB_TIMEOUT_MINUTES", 0.001)  # 60ms
    (doc_id,) = await make_docs(sf)
    (job_id,) = await enqueue_ids(sf, [doc_id], max_attempts=1)
    await iq.IngestionWorker(sf, Processor(delay=1.0)).run_until_idle()
    job = await get_job(sf, job_id)
    assert job.status == "failed" and "timed out" in job.error


async def test_parallel_workers_never_double_claim(sf):
    doc_ids = await make_docs(sf, n=8)
    await enqueue_ids(sf, doc_ids)
    proc = Processor(delay=0.05)
    workers = [iq.IngestionWorker(sf, proc, concurrency=2, worker_id=f"w{i}") for i in range(3)]
    await asyncio.gather(*(w.run_until_idle() for w in workers))

    processed = sorted(c[0] for c in proc.calls)
    assert processed == sorted(doc_ids)  # each exactly once
    async with sf() as db:
        jobs = (await db.execute(select(IngestionJob))).scalars().all()
    assert all(j.status == "succeeded" and j.attempts == 1 for j in jobs)


async def test_background_loop_picks_up_and_shutdown_requeues(sf):
    doc_ids = await make_docs(sf, n=2)
    worker = iq.IngestionWorker(sf, Processor(delay=0.0), worker_id="loop")
    worker.start()
    try:
        await enqueue_ids(sf, doc_ids[:1])
        worker.wake()
        for _ in range(100):
            if (await get_doc(sf, doc_ids[0])).status == DocumentStatus.INDEXED:
                break
            await asyncio.sleep(0.05)
        assert (await get_doc(sf, doc_ids[0])).status == DocumentStatus.INDEXED

        # A long job interrupted by shutdown goes back to the queue unharmed.
        worker._processor = Processor(delay=30)
        (job_id,) = await enqueue_ids(sf, doc_ids[1:])
        worker.wake()
        for _ in range(100):
            if (await get_job(sf, job_id)).status == "running":
                break
            await asyncio.sleep(0.05)
        assert (await get_job(sf, job_id)).status == "running"
    finally:
        await worker.stop(grace_seconds=0.1)

    job = await get_job(sf, job_id)
    assert job.status == "queued" and job.attempts == 0
    assert "shutdown" in job.error


async def test_recover_stale_requeues_or_fails(sf):
    doc_a, doc_b = await make_docs(sf, n=2)
    job_a, job_b = await enqueue_ids(sf, [doc_a, doc_b], max_attempts=2)
    old = datetime.utcnow() - timedelta(hours=1)
    async with sf() as db:
        for jid, attempts in ((job_a, 1), (job_b, 2)):
            job = await db.get(IngestionJob, jid)
            job.status, job.attempts = "running", attempts
            job.started_at = job.heartbeat_at = old
            job.worker_id = "dead-worker"
        await db.commit()

    assert await iq.IngestionWorker(sf, Processor()).recover_stale() == 2
    a, b = await get_job(sf, job_a), await get_job(sf, job_b)
    assert a.status == "queued" and "dead-worker" in a.error
    assert b.status == "failed"
    assert (await get_doc(sf, doc_b)).status == DocumentStatus.FAILED


async def test_fresh_heartbeat_is_not_recovered(sf):
    (doc_id,) = await make_docs(sf)
    (job_id,) = await enqueue_ids(sf, [doc_id])
    async with sf() as db:
        job = await db.get(IngestionJob, job_id)
        job.status, job.attempts = "running", 1
        job.started_at = job.heartbeat_at = datetime.utcnow()
        await db.commit()
    assert await iq.IngestionWorker(sf, Processor()).recover_stale() == 0


# ---------------------------------------------------------------------------
# Default processor (the real pipeline wiring, with a fake RAG service)
# ---------------------------------------------------------------------------

class FakeRAG:
    def __init__(self, db):
        self.db = db
        self.deleted: list[int] = []
        self.processed: list[tuple[int, str]] = []

    async def delete_document(self, document_id):
        self.deleted.append(document_id)

    async def process_document(self, document_id, file_path):
        self.processed.append((document_id, file_path))
        from app.services.llm.types import LLMUsage
        from app.services.llm.usage import record_usage
        record_usage(LLMUsage(model="claude-haiku-5-5", input_tokens=100, output_tokens=10))
        doc = await self.db.get(Document, document_id)
        doc.status = DocumentStatus.INDEXED
        doc.chunk_count = 3
        await self.db.commit()
        return 3


@pytest.fixture
def fake_rag(monkeypatch):
    created: list[FakeRAG] = []

    def factory(db, workspace_id, kg_language=None, kg_entity_types=None):
        rag = FakeRAG(db)
        created.append(rag)
        return rag

    import app.services.rag_service as rs
    monkeypatch.setattr(rs, "get_rag_service", factory)
    return created


async def test_default_processor_process_and_reindex(sf, uploads, fake_rag):
    (doc_id,) = await make_docs(sf, uploads=uploads)
    (job_id,) = await enqueue_ids(sf, [doc_id])
    worker = iq.IngestionWorker(sf)  # real process_ingestion_job
    await worker.run_until_idle()

    job = await get_job(sf, job_id)
    assert job.status == "succeeded", job.error
    assert job.usage["input_tokens"] == 100 and job.usage["model"] == "claude-haiku-5-5"
    assert fake_rag[0].deleted == []  # first attempt: nothing to clean
    assert fake_rag[0].processed == [(doc_id, str(uploads / "doc0.txt"))]

    (job2,) = await enqueue_ids(sf, [doc_id], kind=JobKind.REINDEX)
    await worker.run_until_idle()
    assert (await get_job(sf, job2)).status == "succeeded"
    assert fake_rag[1].deleted == [doc_id]  # reindex wipes old chunks first


async def test_default_processor_missing_file_fails_permanently(sf, uploads, fake_rag):
    (doc_id,) = await make_docs(sf)  # no file written
    (job_id,) = await enqueue_ids(sf, [doc_id])
    await iq.IngestionWorker(sf).run_until_idle()
    job = await get_job(sf, job_id)
    assert job.status == "failed" and job.attempts == 1
    assert fake_rag == []


# ---------------------------------------------------------------------------
# HTTP endpoints
# ---------------------------------------------------------------------------

@pytest.fixture
async def client(sf, uploads):
    import httpx
    from fastapi import FastAPI

    from app.api.rag import router
    from app.core.deps import get_db

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")

    async def _db():
        async with sf() as db:
            yield db

    app.dependency_overrides[get_db] = _db
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def test_process_endpoint_queues_job(client, sf, uploads):
    (doc_id,) = await make_docs(sf, uploads=uploads)
    r = await client.post(f"/api/v1/rag/process/{doc_id}")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "processing"

    r = await client.post(f"/api/v1/rag/process/{doc_id}")
    assert r.status_code == 409

    r = await client.get("/api/v1/rag/jobs", params={"document_id": doc_id})
    jobs = r.json()["jobs"]
    assert len(jobs) == 1 and jobs[0]["status"] == "queued" and jobs[0]["kind"] == "process"

    r = await client.post(f"/api/v1/rag/jobs/{jobs[0]['id']}/cancel")
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    r = await client.post(f"/api/v1/rag/jobs/{jobs[0]['id']}/cancel")
    assert r.status_code == 409


async def test_process_endpoint_missing_file(client, sf, uploads):
    (doc_id,) = await make_docs(sf)
    r = await client.post(f"/api/v1/rag/process/{doc_id}")
    assert r.status_code == 404


async def test_process_batch_endpoint(client, sf, uploads):
    a, b = await make_docs(sf, n=2, uploads=uploads)
    (uploads / "doc1.txt").unlink()
    r = await client.post("/api/v1/rag/process-batch", json={"document_ids": [a, b, 999]})
    body = r.json()
    assert r.status_code == 200, r.text
    assert body["accepted"] == [a] and sorted(body["skipped"]) == [b, 999]
    assert len(body["job_ids"]) == 1

    r = await client.post("/api/v1/rag/process-batch", json={"document_ids": [a]})
    assert r.json()["accepted"] == [] and r.json()["skipped"] == [a]


async def test_reindex_workspace_endpoint_queues_reindex_jobs(client, sf, uploads, monkeypatch):
    import app.services.vector_store as vs
    monkeypatch.setattr(vs, "get_vector_store", lambda ws: MagicMock())
    doc_ids = await make_docs(sf, n=2, uploads=uploads)
    ws_id = (await get_doc(sf, doc_ids[0])).workspace_id

    r = await client.post(f"/api/v1/rag/reindex-workspace/{ws_id}")
    assert r.status_code == 200, r.text
    assert sorted(r.json()["document_ids"]) == sorted(doc_ids)

    r = await client.get("/api/v1/rag/jobs", params={"workspace_id": ws_id, "status": "queued"})
    assert {j["kind"] for j in r.json()["jobs"]} == {"reindex"}

    r = await client.get("/api/v1/rag/jobs/999999")
    assert r.status_code == 404
