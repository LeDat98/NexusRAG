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
]

INDEXES = [
    "CREATE INDEX IF NOT EXISTS ix_chat_messages_user_id ON chat_messages (user_id)",
    "CREATE INDEX IF NOT EXISTS ix_chat_messages_chat_id ON chat_messages (chat_id)",
]

# The revision a database is at once ``upgrade`` has run; a fresh database
# created from schema.sql is stamped with it (tests keep it equal to the
# Alembic head).
ALEMBIC_HEAD = "f3c9a2d1b6e4"


async def upgrade(conn) -> None:
    for table, ddl in ADDED_COLUMNS:
        await conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {ddl}"))
    for stmt in INDEXES:
        await conn.execute(text(stmt))
    # Messages from before chats existed (or written by an older server)
    from app.services.chats import backfill
    await backfill(conn)
