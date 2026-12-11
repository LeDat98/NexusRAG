"""
NexusRAG — standalone Knowledge Base + RAG application.
"""
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
import logging

from datetime import datetime, timedelta

from sqlalchemy import text, update

from app.core.config import settings
from app.core.database import engine, Base

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting NexusRAG API...")
    import os
    auto_create = os.environ.get("AUTO_CREATE_TABLES", "true").lower() == "true"
    if auto_create:
        async with engine.begin() as conn:
            # Check if tables already exist (e.g., alembic_version)
            result = await conn.execute(
                text("SELECT EXISTS (SELECT FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'alembic_version');")
            )
            is_initialized = result.scalar()

            if not is_initialized:
                schema_path = os.path.join(os.path.dirname(__file__), "schema.sql")
                if os.path.exists(schema_path):
                    with open(schema_path, "r", encoding="utf-8") as f:
                        schema_sql = f.read()
                    
                    # Split and execute each statement to avoid asyncpg multi-statement issues
                    for statement in schema_sql.split(';'):
                        stmt = statement.strip()
                        if stmt:
                            await conn.execute(text(stmt))
                    logger.info("Database tables created from schema.sql")
                    
                    # Stamp the alembic version
                    # (schema_upgrade below brings the tables to this revision)
                    from app.core.schema_upgrade import ALEMBIC_HEAD
                    await conn.execute(
                        text("INSERT INTO public.alembic_version (version_num) VALUES (:v) ON CONFLICT DO NOTHING"),
                        {"v": ALEMBIC_HEAD},
                    )
                else:
                    await conn.run_sync(Base.metadata.create_all)
                    logger.info("Database tables created/verified (Base.metadata.create_all)")
            else:
                logger.info("Database is already initialized.")

        # Tables added after the initial schema (existing databases are not
        # re-initialised from schema.sql). Idempotent.
        from app.models.ingestion_job import IngestionJob
        from app.models.document_chunk import DocumentChunk
        from app.models.connector import Connector, ConnectorItem
        from app.models.chat import Chat
        from app.models.auth import (ApiToken, AuditLog, DocumentGrant, UsageRecord, User,
                                     WorkspaceMember)
        from app.core import schema_upgrade
        async with engine.begin() as conn:
            for table in (Chat.__table__, IngestionJob.__table__, DocumentChunk.__table__,
                          Connector.__table__, ConnectorItem.__table__,
                          User.__table__, ApiToken.__table__, WorkspaceMember.__table__,
                          DocumentGrant.__table__, AuditLog.__table__, UsageRecord.__table__):
                await conn.run_sync(
                    lambda sync_conn, t=table: t.create(sync_conn, checkfirst=True)
                )
            await schema_upgrade.upgrade(conn)

        # Recover stale processing documents (stuck from previous runs) that
        # are not tracked by an active ingestion job — those are handled by the
        # queue's own heartbeat-based recovery.
        from app.models.document import Document, DocumentStatus
        from app.models.ingestion_job import ACTIVE_JOB_STATUSES
        from sqlalchemy.ext.asyncio import AsyncSession
        from sqlalchemy import select as sa_select
        async with AsyncSession(engine) as session:
            timeout = settings.NEXUSRAG_PROCESSING_TIMEOUT_MINUTES
            cutoff = datetime.utcnow() - timedelta(minutes=timeout)
            stale_statuses = [
                DocumentStatus.PROCESSING,
                DocumentStatus.PARSING,
                DocumentStatus.INDEXING,
            ]
            tracked = sa_select(IngestionJob.document_id).where(
                IngestionJob.status.in_(ACTIVE_JOB_STATUSES)
            )
            result = await session.execute(
                update(Document)
                .where(
                    Document.status.in_(stale_statuses),
                    Document.updated_at < cutoff,
                    Document.id.notin_(tracked),
                )
                .values(
                    status=DocumentStatus.FAILED,
                    error_message=f"Processing timeout ({timeout}min). Click Analyze to retry.",
                )
                .returning(Document.id)
            )
            stale_ids = [row[0] for row in result.fetchall()]
            if stale_ids:
                await session.commit()
                logger.warning(f"Recovered {len(stale_ids)} stale documents: {stale_ids}")
    else:
        logger.info("AUTO_CREATE_TABLES=false — skipping auto-migration")

    from app.services import ingestion_queue
    if settings.NEXUSRAG_INGESTION_WORKER_ENABLED:
        ingestion_queue.start_worker()
    else:
        logger.info("In-process ingestion worker disabled (run `python -m app.worker`)")

    from app.services import connectors as connector_service
    if settings.NEXUSRAG_CONNECTOR_SCHEDULER_ENABLED:
        connector_service.start_scheduler()

    from app.services import retention
    if settings.NEXUSRAG_RETENTION_ENABLED:
        retention.start()

    yield
    logger.info("Shutting down...")
    await retention.stop()
    await connector_service.stop_scheduler()
    await ingestion_queue.stop_worker()
    await engine.dispose()


app = FastAPI(
    title=settings.APP_NAME,
    description="NexusRAG — Knowledge Base with semantic search, knowledge graph, and LLM chat",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
    redirect_slashes=False,
)

# Auth, rate limiting, security headers (added first, so it runs inside CORS
# and CORS preflights/headers still apply to its 401/429 answers).
from app.core import security as _security  # noqa: E402
from app.core.audit import AuditMiddleware  # noqa: E402

# Audit trail of every write (innermost, so it sees the resolved principal).
app.add_middleware(AuditMiddleware)
_security.install(app)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error(f"Unhandled exception: {exc}", exc_info=True)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


@app.get("/health")
async def health():
    return {"status": "healthy"}


@app.get("/ready")
async def ready():
    return {"status": "ready"}


# API routes
from app.api.router import api_router  # noqa: E402

app.include_router(api_router, prefix="/api/v1")

# Static files — document images extracted by NexusRAG (Docling)
_docling_data = Path(__file__).resolve().parent.parent / "data" / "docling"
_docling_data.mkdir(parents=True, exist_ok=True)
from app.core.auth import auth_required  # noqa: E402

if auth_required():
    # Multi-user: each image is checked against its document's access rules.
    from app.api.images import router as _images_router  # noqa: E402
    app.include_router(_images_router)
else:
    app.mount("/static/doc-images", StaticFiles(directory=str(_docling_data)), name="static_doc_images")

# Import models so SQLAlchemy registers them
from app.models import knowledge_base, document, chat, chat_message, ingestion_job, document_chunk, connector, auth  # noqa: E402, F401
