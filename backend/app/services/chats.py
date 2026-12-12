"""
Chats: many conversations per workspace (design decision D1, 02 §2).

A request names its chat with ``chat_id`` or asks for a new one with
``new_chat``. A request with neither (older clients, the MCP server, scripts)
continues the caller's most recent chat, so the single-thread behaviour they
rely on is unchanged.
"""
from __future__ import annotations

import re
from datetime import datetime

from fastapi import HTTPException, status
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chat import Chat

TITLE_MAX = 60
DEFAULT_TITLE = "New chat"

# Moves messages written before chats existed (chat_id IS NULL) into one chat
# per workspace and user, titled after the first question. Idempotent: runs
# from the migration and from the start-up schema upgrade.
BACKFILL_SQL = (
    """
    INSERT INTO chats (workspace_id, user_id, title, title_source, created_at, updated_at)
    SELECT g.workspace_id, g.user_id,
           CASE WHEN COALESCE(q.t, '') = '' THEN 'Earlier conversation'
                WHEN LENGTH(q.t) <= 60 THEN q.t
                WHEN POSITION(' ' IN LEFT(q.t, 61)) > 0
                    THEN RTRIM(REGEXP_REPLACE(LEFT(q.t, 61), '\\s+\\S*$', ''), ' ,.;:-') || '…'
                ELSE LEFT(q.t, 60) || '…' END,
           'auto', g.first_at, g.last_at
    FROM (
        SELECT workspace_id, user_id, MIN(created_at) AS first_at, MAX(created_at) AS last_at
        FROM chat_messages WHERE chat_id IS NULL
        GROUP BY workspace_id, user_id
    ) g
    LEFT JOIN LATERAL (
        SELECT BTRIM(REGEXP_REPLACE(f.content, '\\s+', ' ', 'g')) AS t
        FROM chat_messages f
        WHERE f.chat_id IS NULL AND f.role = 'user'
          AND f.workspace_id = g.workspace_id AND f.user_id IS NOT DISTINCT FROM g.user_id
        ORDER BY f.created_at, f.id LIMIT 1
    ) q ON TRUE
    """,
    """
    UPDATE chat_messages m SET chat_id = (
        SELECT MAX(c.id) FROM chats c
        WHERE c.workspace_id = m.workspace_id AND c.user_id IS NOT DISTINCT FROM m.user_id
    )
    WHERE m.chat_id IS NULL
    """,
)


async def backfill(conn) -> None:
    """Run :data:`BACKFILL_SQL` on an async connection."""
    for stmt in BACKFILL_SQL:
        await conn.execute(text(stmt))


def title_from(message: str) -> str:
    """A readable title from the first question: one line, cut at a word."""
    t = re.sub(r"\s+", " ", message or "").strip()
    if not t:
        return DEFAULT_TITLE
    if len(t) <= TITLE_MAX:
        return t
    head = t[:TITLE_MAX + 1]  # a word ending exactly at the limit is kept
    cut = head.rsplit(" ", 1)[0] if " " in head else t[:TITLE_MAX]
    return cut.rstrip(" ,.;:-") + "…"


def _own(principal_user_id: int | None):
    return Chat.user_id.is_(None) if principal_user_id is None else Chat.user_id == principal_user_id


async def get_chat(db: AsyncSession, workspace_id: int, user_id: int | None, chat_id: int) -> Chat:
    """The caller's chat, or 404 (another user's chat is not found, not forbidden)."""
    chat = (await db.execute(
        select(Chat).where(Chat.id == chat_id, Chat.workspace_id == workspace_id, _own(user_id))
    )).scalar_one_or_none()
    if chat is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Chat not found")
    return chat


async def latest_chat(db: AsyncSession, workspace_id: int, user_id: int | None) -> Chat | None:
    return (await db.execute(
        select(Chat).where(Chat.workspace_id == workspace_id, _own(user_id))
        .order_by(Chat.updated_at.desc(), Chat.id.desc()).limit(1)
    )).scalar_one_or_none()


async def list_chats(db: AsyncSession, workspace_id: int, user_id: int | None) -> list[Chat]:
    return list((await db.execute(
        select(Chat).where(Chat.workspace_id == workspace_id, _own(user_id))
        .order_by(Chat.updated_at.desc(), Chat.id.desc())
    )).scalars().all())


async def resolve_chat(
    db: AsyncSession, workspace_id: int, user_id: int | None,
    chat_id: int | None, new_chat: bool, message: str,
) -> tuple[Chat, bool]:
    """The chat a turn goes to, and whether it was created for this turn.

    Not committed: the caller commits with the user's message.
    """
    if chat_id is not None:
        chat = await get_chat(db, workspace_id, user_id, chat_id)
        created = False
    else:
        chat = None if new_chat else await latest_chat(db, workspace_id, user_id)
        created = chat is None
        if created:
            chat = Chat(workspace_id=workspace_id, user_id=user_id, title=title_from(message))
            db.add(chat)
            await db.flush()
    if chat.title == DEFAULT_TITLE and chat.title_source == "auto":
        chat.title = title_from(message)
    chat.updated_at = datetime.utcnow()
    return chat, created


def chat_dict(chat: Chat) -> dict:
    return {
        "id": chat.id,
        "workspace_id": chat.workspace_id,
        "title": chat.title,
        "title_source": chat.title_source,
        "created_at": chat.created_at.isoformat() if chat.created_at else "",
        "updated_at": chat.updated_at.isoformat() if chat.updated_at else "",
    }
