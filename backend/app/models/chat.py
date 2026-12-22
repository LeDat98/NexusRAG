"""
Chat — one conversation in a workspace (design decision D1).

A workspace holds many chats; each chat belongs to one user (history is
private, as before) and owns its messages. Messages written before chats
existed were moved into one chat per user and workspace by migration
e1b6c0d4a7f2.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Chat(Base):
    __tablename__ = "chats"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    workspace_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True,
    )
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True, default=None)
    title: Mapped[str] = mapped_column(String(200), nullable=False, default="New chat")
    # "auto" until the user renames the chat; an auto title may be improved later
    title_source: Mapped[str] = mapped_column(String(10), nullable=False, default="auto")
    # The model and effort picked for this chat; None = the workspace's setting
    model: Mapped[str | None] = mapped_column(String(100), nullable=True, default=None)
    effort: Mapped[str | None] = mapped_column(String(10), nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    # Last activity: the sidebar groups and orders chats by it
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
