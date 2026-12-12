"""
Data retention
==============
Deletes data that has outlived its retention period:

- chat messages older than the workspace's ``retention_days`` (workspaces
  without a value keep their history);
- audit log rows older than ``NEXUSRAG_AUDIT_RETENTION_DAYS`` (0 keeps them);
- usage records older than the audit retention period (same rule).

:func:`purge_once` runs one pass and returns what it deleted; the background
loop started from the app lifespan calls it every
``NEXUSRAG_RETENTION_INTERVAL_MINUTES``.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select

from app.core.config import settings

logger = logging.getLogger(__name__)

_task: asyncio.Task | None = None


def _cutoff(days: int, now: datetime) -> datetime:
    return now - timedelta(days=days)


async def purge_once(db, now: datetime | None = None) -> dict:
    """Run one retention pass. Returns the number of rows deleted per kind."""
    from app.models.auth import AuditLog, UsageRecord
    from app.models.chat import Chat
    from app.models.chat_message import ChatMessage
    from app.models.knowledge_base import KnowledgeBase

    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    stats = {"chat_messages": 0, "audit_logs": 0, "usage_records": 0, "notifications": 0}

    rows = (await db.execute(
        select(KnowledgeBase.id, KnowledgeBase.retention_days)
        .where(KnowledgeBase.retention_days.is_not(None), KnowledgeBase.retention_days > 0)
    )).all()
    for ws_id, days in rows:
        res = await db.execute(delete(ChatMessage).where(
            ChatMessage.workspace_id == ws_id, ChatMessage.created_at < _cutoff(days, now)))
        stats["chat_messages"] += res.rowcount or 0
        # Chats left empty go too: their titles quote the deleted questions
        await db.execute(delete(Chat).where(
            Chat.workspace_id == ws_id,
            ~select(ChatMessage.id).where(ChatMessage.chat_id == Chat.id).exists()))

    audit_days = settings.NEXUSRAG_AUDIT_RETENTION_DAYS
    if audit_days and audit_days > 0:
        cut = _cutoff(audit_days, now)
        res = await db.execute(delete(AuditLog).where(AuditLog.ts < cut))
        stats["audit_logs"] = res.rowcount or 0
        res = await db.execute(delete(UsageRecord).where(UsageRecord.ts < cut))
        stats["usage_records"] = res.rowcount or 0

    from app.services import notifications
    stats["notifications"] = await notifications.purge(db, now)

    await db.commit()
    if any(stats.values()):
        logger.info("Retention purge: %s", stats)
    return stats


async def _loop(interval_s: float) -> None:
    from app.core.database import AsyncSessionLocal

    while True:
        try:
            async with AsyncSessionLocal() as db:
                await purge_once(db)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # keep the loop alive
            logger.warning("Retention purge failed: %s", e)
        await asyncio.sleep(interval_s)


def start() -> None:
    global _task
    if _task is None or _task.done():
        _task = asyncio.create_task(_loop(max(60.0, settings.NEXUSRAG_RETENTION_INTERVAL_MINUTES * 60.0)))


async def stop() -> None:
    global _task
    if _task is not None:
        _task.cancel()
        try:
            await _task
        except (asyncio.CancelledError, Exception):
            pass
        _task = None
