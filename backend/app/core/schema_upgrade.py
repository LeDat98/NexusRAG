"""Idempotent start-up DDL for databases created before a migration.

Deployments that run Alembic get the same result from the migrations; this
covers the default ``AUTO_CREATE_TABLES`` start-up path, which only creates
missing tables.
"""
from __future__ import annotations

from sqlalchemy import text

# (table, column DDL) — Postgres ADD COLUMN IF NOT EXISTS keeps it idempotent.
ADDED_COLUMNS: list[tuple[str, str]] = [
    ("documents", "access VARCHAR(20) NOT NULL DEFAULT 'workspace'"),
    ("documents", "uploaded_by INTEGER"),
    ("chat_messages", "user_id INTEGER"),
    ("knowledge_bases", "chat_provider VARCHAR(20)"),
    ("knowledge_bases", "chat_model VARCHAR(100)"),
    ("knowledge_bases", "chat_api_key_enc TEXT"),
    ("knowledge_bases", "monthly_budget_usd DOUBLE PRECISION"),
    ("knowledge_bases", "redact_pii_at_index BOOLEAN NOT NULL DEFAULT FALSE"),
    ("knowledge_bases", "retention_days INTEGER"),
    ("knowledge_bases", "created_by INTEGER"),
    ("knowledge_bases", "allow_web_search BOOLEAN NOT NULL DEFAULT FALSE"),
    ("knowledge_bases", "allow_code_execution BOOLEAN NOT NULL DEFAULT FALSE"),
    ("knowledge_bases", "web_allowed_domains JSON"),
    ("chat_messages", "provenance JSON"),
    ("chat_messages", "chat_id INTEGER REFERENCES chats(id) ON DELETE CASCADE"),
    ("documents", "display_name VARCHAR(255)"),
    ("chat_messages", "suggestions JSON"),
    # F5: where an installed skill or connector came from (catalog tables are created first)
    ("skills", "catalog_item_id INTEGER REFERENCES catalog_items(id) ON DELETE SET NULL"),
    ("skills", "catalog_version_id INTEGER REFERENCES catalog_versions(id) ON DELETE SET NULL"),
    ("skills", "catalog_hash VARCHAR(64)"),
    ("mcp_servers", "catalog_item_id INTEGER REFERENCES catalog_items(id) ON DELETE SET NULL"),
    # U1: billing kind of a usage record, usage of an answer, workspace budget action
    ("usage_records", "billing VARCHAR(10)"),
    ("chat_messages", "usage JSON"),
    ("knowledge_bases", "budget_action VARCHAR(10)"),
    # Model and effort per chat; workspace default effort and allowed models
    ("chats", "model VARCHAR(100)"),
    ("chats", "effort VARCHAR(10)"),
    ("knowledge_bases", "chat_effort VARCHAR(10)"),
    ("knowledge_bases", "allowed_models JSON"),
]

INDEXES = [
    "CREATE INDEX IF NOT EXISTS ix_chat_messages_user_id ON chat_messages (user_id)",
    "CREATE INDEX IF NOT EXISTS ix_chat_messages_chat_id ON chat_messages (chat_id)",
    "CREATE INDEX IF NOT EXISTS ix_skills_catalog_item_id ON skills (catalog_item_id)",
]

# The revision a database is at once ``upgrade`` has run; a fresh database
# created from schema.sql is stamped with it (tests keep it equal to the
# Alembic head).
ALEMBIC_HEAD = "a6e3b9d1f748"


def startup_tables() -> list:
    """Tables created on start-up when missing: everything added after the
    initial ``schema.sql`` (existing databases are not re-initialised from it).
    Created one by one in this order, so a table comes after those it refers to."""
    from app.models.auth import ApiToken, AuditLog, DocumentGrant, UsageRecord, User, WorkspaceMember
    from app.models.catalog import CatalogItem, CatalogVersion
    from app.models.chat import Chat
    from app.models.connector import Connector, ConnectorItem
    from app.models.document_chunk import DocumentChunk
    from app.models.ingestion_job import IngestionJob
    from app.models.prompt_library import QuestionLog, SavedPrompt
    from app.models.skill import Skill
    from app.models.skill_wish import SkillWish
    from app.models.mcp import McpCall, McpServer, McpTool
    from app.models.suggestion_set import SuggestionSet
    from app.models.notification import Notification, UserPreference
    from app.models.instance_meta import InstanceMeta

    return [m.__table__ for m in (
        Chat, IngestionJob, DocumentChunk, Connector, ConnectorItem,
        User, ApiToken, WorkspaceMember, DocumentGrant, AuditLog, UsageRecord,
        SuggestionSet, SavedPrompt, QuestionLog, CatalogItem, CatalogVersion, Skill, SkillWish,
        McpServer, McpTool, McpCall, Notification, UserPreference, InstanceMeta,
    )]


async def upgrade(conn) -> None:
    for table, ddl in ADDED_COLUMNS:
        await conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {ddl}"))
    for stmt in INDEXES:
        await conn.execute(text(stmt))
    # Messages from before chats existed (or written by an older server)
    from app.services.chats import backfill
    await backfill(conn)
    await stamp_head(conn)


async def stamp_head(conn) -> None:
    """Record that the tables now match ``ALEMBIC_HEAD``.

    Without this an existing database keeps the revision it had when it was
    created, while the DDL above moves it ahead: a later ``alembic upgrade``
    then replays migrations whose columns already exist (and fails), and
    ``alembic downgrade -1`` undoes the wrong migration."""
    exists = (await conn.execute(text("SELECT to_regclass('public.alembic_version')"))).scalar()
    if exists is None:
        return
    current = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalars().all()
    if current == [ALEMBIC_HEAD]:
        return
    await conn.execute(text("DELETE FROM alembic_version"))
    await conn.execute(text("INSERT INTO alembic_version (version_num) VALUES (:v)"), {"v": ALEMBIC_HEAD})
