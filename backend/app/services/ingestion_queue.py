"""
Durable ingestion queue
=======================
Postgres-backed job queue for document parsing + indexing.

Before this, ``/rag/process`` fired ``asyncio.create_task(...)`` and forgot it:
a restart or crash lost the work and left documents stuck in PROCESSING until a
timeout flipped them to FAILED, and nothing was ever retried.

Now every request creates an :class:`~app.models.ingestion_job.IngestionJob`
row. An :class:`IngestionWorker` (started in the API lifespan, or standalone via
``python -m app.worker``) claims due jobs with ``FOR UPDATE SKIP LOCKED`` so any
number of workers can share the table safely. While a job runs the worker
writes a heartbeat; jobs whose heartbeat goes stale (the worker died) are
requeued. Failures are retried with exponential backoff up to ``max_attempts``.
Every attempt after the first, and every reindex, wipes the document's previous
chunks first, so retries are idempotent.
"""
from __future__ import annotations

import asyncio
import logging
import os
import socket
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Awaitable, Callable

from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.models.document import Document, DocumentStatus
from app.models.ingestion_job import (
    ACTIVE_JOB_STATUSES,
    IngestionJob,
    JobKind,
    JobStatus,
)

logger = logging.getLogger(__name__)

Processor = Callable[[IngestionJob, AsyncSession], Awaitable[dict | None]]


class PermanentJobError(Exception):
    """A failure that retrying cannot fix (missing document or file)."""


def _utcnow() -> datetime:
    # The schema uses naive UTC timestamps (``datetime.utcnow``) throughout.
    return datetime.utcnow()


def upload_path(filename: str) -> Path:
    return settings.BASE_DIR / "uploads" / filename


def retry_delay_seconds(attempt: int) -> int:
    """Backoff before the next attempt, after ``attempt`` attempts have failed."""
    base = max(1, settings.NEXUSRAG_INGESTION_RETRY_BASE_SECONDS)
    return int(min(base * (2 ** max(0, attempt - 1)), 3600))


# ----------------------------------------------------------------------
# Producer side
# ----------------------------------------------------------------------

async def get_active_job(db: AsyncSession, document_id: int) -> IngestionJob | None:
    result = await db.execute(
        select(IngestionJob).where(
            IngestionJob.document_id == document_id,
            IngestionJob.status.in_(ACTIVE_JOB_STATUSES),
        )
    )
    return result.scalar_one_or_none()


async def enqueue(
    db: AsyncSession,
    document: Document,
    kind: JobKind = JobKind.PROCESS,
    max_attempts: int | None = None,
) -> tuple[IngestionJob, bool]:
    """
    Queue ``document`` for processing and mark it PROCESSING.

    Idempotent: if the document already has a queued/running job, that job is
    returned and ``created`` is False. The caller commits, then should call
    :func:`wake_workers` so an in-process worker picks the job up at once.
    """
    existing = await get_active_job(db, document.id)
    if existing is not None:
        return existing, False

    now = _utcnow()
    job = IngestionJob(
        document_id=document.id,
        workspace_id=document.workspace_id,
        kind=JobKind(kind).value,
        status=JobStatus.QUEUED.value,
        attempts=0,
        max_attempts=max_attempts or settings.NEXUSRAG_INGESTION_MAX_ATTEMPTS,
        created_at=now,
        run_after=now,
    )
    try:
        # Savepoint: a concurrent enqueue for the same document trips the
        # partial unique index; roll back only the insert, not the caller's work.
        async with db.begin_nested():
            db.add(job)
            await db.flush()
    except IntegrityError:
        existing = await get_active_job(db, document.id)
        if existing is not None:
            return existing, False
        raise

    document.status = DocumentStatus.PROCESSING
    document.error_message = None
    return job, True


async def cancel_job(db: AsyncSession, job: IngestionJob) -> bool:
    """Cancel a job that has not started yet. Running jobs cannot be cancelled."""
    if job.status != JobStatus.QUEUED.value:
        return False
    job.status = JobStatus.CANCELLED.value
    job.finished_at = _utcnow()
    job.error = "Cancelled by user"
    await db.execute(
        update(Document)
        .where(Document.id == job.document_id)
        .values(status=DocumentStatus.FAILED, error_message="Processing cancelled. Click Analyze to retry.")
    )
    return True


def job_to_dict(job: IngestionJob) -> dict:
    def _iso(dt: datetime | None) -> str | None:
        return dt.isoformat() + "Z" if dt else None

    return {
        "id": job.id,
        "document_id": job.document_id,
        "workspace_id": job.workspace_id,
        "kind": job.kind,
        "status": job.status,
        "attempts": job.attempts,
        "max_attempts": job.max_attempts,
        "error": job.error,
        "usage": job.usage,
        "worker_id": job.worker_id,
        "created_at": _iso(job.created_at),
        "run_after": _iso(job.run_after),
        "started_at": _iso(job.started_at),
        "heartbeat_at": _iso(job.heartbeat_at),
        "finished_at": _iso(job.finished_at),
    }


# ----------------------------------------------------------------------
# Default processor: the real NexusRAG pipeline
# ----------------------------------------------------------------------

async def process_ingestion_job(job: IngestionJob, db: AsyncSession) -> dict | None:
    """Parse + index one document. Returns the LLM usage of the run."""
    from app.models.knowledge_base import KnowledgeBase
    from app.services.llm.usage import track_usage, usage_to_dict
    from app.services.rag_service import get_rag_service

    document = await db.get(Document, job.document_id)
    if document is None:
        raise PermanentJobError(f"Document {job.document_id} no longer exists")
    # Who pays for the run, read now: the pipeline commits, which expires the row.
    payer = (document.id, document.workspace_id, document.uploaded_by)

    file_path = upload_path(document.filename)
    if not file_path.exists():
        raise PermanentJobError("Document file not found on disk")

    ws = (
        await db.execute(
            select(KnowledgeBase.kg_language, KnowledgeBase.kg_entity_types)
            .where(KnowledgeBase.id == document.workspace_id)
        )
    ).one_or_none()
    rag_service = get_rag_service(
        db,
        document.workspace_id,
        kg_language=ws.kg_language if ws else None,
        kg_entity_types=ws.kg_entity_types if ws else None,
    )

    # Retries and reindexes start from a clean slate so chunks never duplicate.
    if job.kind == JobKind.REINDEX.value or job.attempts > 1:
        try:
            await rag_service.delete_document(document.id)
        except Exception as e:  # vector store may simply have nothing yet
            logger.warning("Ingestion job %s: cleanup of old data failed: %s", job.id, e)
        document.chunk_count = 0
        document.markdown_content = None
        document.image_count = 0
        document.table_count = 0
        document.parser_version = None
        await db.commit()

    # Model calls of a run are charged even when it fails (a retry starts
    # over and is charged again): to the uploader and the workspace.
    with track_usage() as usage:
        try:
            await rag_service.process_document(document.id, str(file_path))
        except BaseException:
            await charge_ingestion(db, payer, job, usage_to_dict(usage), failed=True)
            raise
    await charge_ingestion(db, payer, job, usage_to_dict(usage))
    return usage_to_dict(usage)


async def charge_ingestion(db: AsyncSession, payer: tuple[int, int, int | None], job: IngestionJob, usage: dict,
                           *, failed: bool = False) -> None:
    """Record a run's model usage; ``payer`` is (document id, workspace id,
    uploader id)."""
    from app.services.budget import record_usage

    if not (usage.get("input_tokens") or usage.get("output_tokens")):
        return
    document_id, workspace_id, user_id = payer
    job_id, job_kind, attempt = job.id, job.kind, job.attempts
    try:
        if failed:
            await db.rollback()  # a failed run may leave the session unusable
        await record_usage(db, None, workspace_id, "ingest", usage, user_id=user_id,
                           note=f"document {document_id}, {job_kind} attempt {attempt}"
                                + (", failed" if failed else ""))
    except Exception as e:  # never turn a charge failure into a job failure
        logger.warning("Ingestion job %s: recording usage failed: %s", job_id, e)


# ----------------------------------------------------------------------
# Worker
# ----------------------------------------------------------------------

class IngestionWorker:
    """Claims and runs ingestion jobs; safe to run several in parallel."""

    def __init__(
        self,
        session_factory: async_sessionmaker | None = None,
        processor: Processor | None = None,
        concurrency: int | None = None,
        worker_id: str | None = None,
    ):
        if session_factory is None:
            from app.core.database import AsyncSessionLocal
            session_factory = AsyncSessionLocal
        self._sf = session_factory
        self._processor = processor or process_ingestion_job
        self.concurrency = max(1, concurrency or settings.NEXUSRAG_INGESTION_CONCURRENCY)
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
        self._wake = asyncio.Event()
        self._stopping = False
        self._main: asyncio.Task | None = None
        self._running: set[asyncio.Task] = set()

    # -- lifecycle -----------------------------------------------------

    def start(self) -> None:
        if self._main is None:
            self._stopping = False
            self._main = asyncio.create_task(self._run(), name="ingestion-worker")
            logger.info("Ingestion worker %s started (concurrency=%d)", self.worker_id, self.concurrency)

    async def stop(self, grace_seconds: float = 5.0) -> None:
        """Stop claiming; give running jobs a moment, then interrupt and requeue them."""
        self._stopping = True
        self._wake.set()
        if self._main is not None:
            await asyncio.gather(self._main, return_exceptions=True)
            self._main = None
        if self._running:
            _, pending = await asyncio.wait(set(self._running), timeout=grace_seconds)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        logger.info("Ingestion worker %s stopped", self.worker_id)

    def wake(self) -> None:
        self._wake.set()

    async def run_until_idle(self, timeout: float = 30.0) -> None:
        """Process every due job, then return (tests / one-shot CLI runs)."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            job = await self.claim_one()
            if job is None:
                if not self._running:
                    return
                await asyncio.wait(set(self._running), return_when=asyncio.FIRST_COMPLETED)
                continue
            self._spawn(job)
            while len(self._running) >= self.concurrency:
                await asyncio.wait(set(self._running), return_when=asyncio.FIRST_COMPLETED)
        raise TimeoutError("ingestion queue did not drain in time")

    # -- main loop -----------------------------------------------------

    async def _run(self) -> None:
        last_recovery = 0.0
        while not self._stopping:
            self._wake.clear()
            try:
                if time.monotonic() - last_recovery > max(10, settings.NEXUSRAG_INGESTION_STALE_SECONDS / 2):
                    await self.recover_stale()
                    last_recovery = time.monotonic()
                if len(self._running) < self.concurrency:
                    job = await self.claim_one()
                    if job is not None:
                        self._spawn(job)
                        continue
            except Exception as e:  # DB hiccup: log, back off, keep going
                logger.error("Ingestion worker loop error: %s", e)
            try:
                await asyncio.wait_for(self._wake.wait(), settings.NEXUSRAG_INGESTION_POLL_SECONDS)
            except asyncio.TimeoutError:
                pass

    def _spawn(self, job: IngestionJob) -> None:
        task = asyncio.create_task(self._execute(job), name=f"ingestion-job-{job.id}")
        self._running.add(task)

        def _done(t: asyncio.Task) -> None:
            self._running.discard(t)
            self._wake.set()

        task.add_done_callback(_done)

    async def claim_one(self) -> IngestionJob | None:
        now = _utcnow()
        next_due = (
            select(IngestionJob.id)
            .where(IngestionJob.status == JobStatus.QUEUED.value, IngestionJob.run_after <= now)
            .order_by(IngestionJob.run_after, IngestionJob.id)
            .limit(1)
            .with_for_update(skip_locked=True)
            .scalar_subquery()
        )
        async with self._sf() as db:
            result = await db.execute(
                update(IngestionJob)
                .where(IngestionJob.id == next_due)
                .values(
                    status=JobStatus.RUNNING.value,
                    attempts=IngestionJob.attempts + 1,
                    started_at=now,
                    heartbeat_at=now,
                    worker_id=self.worker_id,
                )
                .returning(IngestionJob)
                .execution_options(synchronize_session=False)
            )
            job = result.scalar_one_or_none()
            await db.commit()
        if job is not None:
            logger.info(
                "Claimed ingestion job %s (%s doc %s, attempt %d/%d)",
                job.id, job.kind, job.document_id, job.attempts, job.max_attempts,
            )
        return job

    async def _execute(self, job: IngestionJob) -> None:
        heartbeat = asyncio.create_task(self._heartbeat(job.id))
        started = time.monotonic()
        try:
            async with self._sf() as db:
                usage = await asyncio.wait_for(
                    self._processor(job, db),
                    settings.NEXUSRAG_INGESTION_JOB_TIMEOUT_MINUTES * 60,
                )
            await self._succeed(job, usage)
            logger.info(
                "Ingestion job %s done in %.1fs | usage=%s",
                job.id, time.monotonic() - started, usage,
            )
        except asyncio.CancelledError:
            await asyncio.shield(self._requeue_interrupted(job))
            raise
        except PermanentJobError as e:
            await self._fail(job, e, retryable=False)
        except asyncio.TimeoutError:
            await self._fail(
                job,
                TimeoutError(f"timed out after {settings.NEXUSRAG_INGESTION_JOB_TIMEOUT_MINUTES} min"),
                retryable=True,
            )
        except Exception as e:
            await self._fail(job, e, retryable=True)
        finally:
            heartbeat.cancel()

    async def _heartbeat(self, job_id: int) -> None:
        interval = max(1, settings.NEXUSRAG_INGESTION_HEARTBEAT_SECONDS)
        while True:
            await asyncio.sleep(interval)
            try:
                async with self._sf() as db:
                    await db.execute(
                        update(IngestionJob)
                        .where(IngestionJob.id == job_id, IngestionJob.status == JobStatus.RUNNING.value)
                        .values(heartbeat_at=_utcnow())
                    )
                    await db.commit()
            except Exception as e:
                logger.warning("Heartbeat for job %s failed: %s", job_id, e)

    # -- state transitions --------------------------------------------

    async def _succeed(self, job: IngestionJob, usage: dict | None) -> None:
        async with self._sf() as db:
            await db.execute(
                update(IngestionJob)
                .where(IngestionJob.id == job.id)
                .values(
                    status=JobStatus.SUCCEEDED.value,
                    finished_at=_utcnow(),
                    usage=usage,
                    error=None,
                )
            )
            await db.commit()
            from app.services import notify_events
            await notify_events.ingest_finished(db, job.document_id, ok=True)

    async def _fail(self, job: IngestionJob, err: BaseException, *, retryable: bool) -> None:
        message = f"{type(err).__name__}: {err}" if str(err) else type(err).__name__
        async with self._sf() as db:
            if retryable and job.attempts < job.max_attempts:
                delay = retry_delay_seconds(job.attempts)
                logger.warning(
                    "Ingestion job %s attempt %d/%d failed (%s); retrying in %ds",
                    job.id, job.attempts, job.max_attempts, message, delay,
                )
                await db.execute(
                    update(IngestionJob)
                    .where(IngestionJob.id == job.id)
                    .values(
                        status=JobStatus.QUEUED.value,
                        run_after=_utcnow() + timedelta(seconds=delay),
                        error=message[:2000],
                        worker_id=None,
                        heartbeat_at=None,
                    )
                )
                doc_status = DocumentStatus.PROCESSING
                doc_error = (
                    f"Attempt {job.attempts}/{job.max_attempts} failed: {message}. "
                    f"Retrying in {delay}s."
                )
            else:
                logger.error("Ingestion job %s failed permanently: %s", job.id, message)
                await db.execute(
                    update(IngestionJob)
                    .where(IngestionJob.id == job.id)
                    .values(
                        status=JobStatus.FAILED.value,
                        finished_at=_utcnow(),
                        error=message[:2000],
                    )
                )
                doc_status = DocumentStatus.FAILED
                doc_error = str(err) or message
            await db.execute(
                update(Document)
                .where(Document.id == job.document_id)
                .values(status=doc_status, error_message=doc_error[:500])
            )
            await db.commit()
            if doc_status == DocumentStatus.FAILED:
                from app.services import notify_events
                await notify_events.ingest_finished(db, job.document_id, ok=False, error=doc_error)

    async def _requeue_interrupted(self, job: IngestionJob) -> None:
        """Shutdown interrupted a job: put it back without spending an attempt."""
        try:
            async with self._sf() as db:
                await db.execute(
                    update(IngestionJob)
                    .where(IngestionJob.id == job.id, IngestionJob.status == JobStatus.RUNNING.value)
                    .values(
                        status=JobStatus.QUEUED.value,
                        attempts=IngestionJob.attempts - 1,
                        run_after=_utcnow(),
                        worker_id=None,
                        heartbeat_at=None,
                        error="Interrupted by worker shutdown; requeued",
                    )
                )
                await db.execute(
                    update(Document)
                    .where(Document.id == job.document_id)
                    .values(status=DocumentStatus.PROCESSING, error_message=None)
                )
                await db.commit()
            logger.info("Ingestion job %s interrupted; requeued", job.id)
        except Exception as e:
            logger.error("Could not requeue interrupted job %s: %s", job.id, e)

    async def recover_stale(self) -> int:
        """Requeue (or fail) running jobs whose worker stopped heart-beating."""
        cutoff = _utcnow() - timedelta(seconds=settings.NEXUSRAG_INGESTION_STALE_SECONDS)
        async with self._sf() as db:
            result = await db.execute(
                select(IngestionJob)
                .where(
                    IngestionJob.status == JobStatus.RUNNING.value,
                    or_(
                        IngestionJob.heartbeat_at < cutoff,
                        and_(IngestionJob.heartbeat_at.is_(None), IngestionJob.started_at < cutoff),
                    ),
                )
                .with_for_update(skip_locked=True)
            )
            stale = list(result.scalars().all())
            for job in stale:
                lost = f"Worker {job.worker_id} stopped responding"
                if job.attempts < job.max_attempts:
                    job.status = JobStatus.QUEUED.value
                    job.run_after = _utcnow()
                    job.error = f"{lost}; requeued"
                    job.worker_id = None
                    job.heartbeat_at = None
                    doc_status, doc_error = DocumentStatus.PROCESSING, None
                else:
                    job.status = JobStatus.FAILED.value
                    job.finished_at = _utcnow()
                    job.error = lost
                    doc_status, doc_error = DocumentStatus.FAILED, f"{lost}. Click Analyze to retry."
                await db.execute(
                    update(Document)
                    .where(Document.id == job.document_id)
                    .values(status=doc_status, error_message=doc_error)
                )
            if stale:
                failed = [j.document_id for j in stale if j.status == JobStatus.FAILED.value]
                await db.commit()
                logger.warning("Recovered %d stale ingestion job(s): %s", len(stale), [j.id for j in stale])
                if failed:
                    from app.services import notify_events
                    for document_id in failed:
                        await notify_events.ingest_finished(
                            db, document_id, ok=False, error="Processing stopped responding. Click Analyze to retry.")
            return len(stale)


# ----------------------------------------------------------------------
# Process-wide worker (started from the FastAPI lifespan)
# ----------------------------------------------------------------------

_worker: IngestionWorker | None = None


def start_worker() -> IngestionWorker:
    global _worker
    if _worker is None:
        _worker = IngestionWorker()
        _worker.start()
    return _worker


async def stop_worker() -> None:
    global _worker
    if _worker is not None:
        await _worker.stop()
        _worker = None


def wake_workers() -> None:
    """Nudge the in-process worker after committing new jobs (no-op if none)."""
    if _worker is not None:
        _worker.wake()
