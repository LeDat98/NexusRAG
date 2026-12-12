"""
ChatMessage model — persists chat history per workspace to PostgreSQL.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import ForeignKey, Text, Integer, DateTime, JSON, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    workspace_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"),
        index=True,
    )
    # Author of the conversation (L5); history is private to each user.
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True, default=None)
    # The conversation this message belongs to (D1). Nullable only for rows
    # written by an older server before start-up moved them into a chat.
    chat_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("chats.id", ondelete="CASCADE"), nullable=True, index=True, default=None,
    )
    message_id: Mapped[str] = mapped_column(String(50), index=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)

    # Rich metadata (JSON columns — nullable for user messages)
    sources: Mapped[list | None] = mapped_column(JSON, nullable=True)
    related_entities: Mapped[list | None] = mapped_column(JSON, nullable=True)
    image_refs: Mapped[list | None] = mapped_column(JSON, nullable=True)
    thinking: Mapped[str | None] = mapped_column(Text, nullable=True)
    ratings: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    agent_steps: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # Number traces, analysis blocks and the "not found" notice of an
    # assistant answer (app.services.provenance); offsets index ``content``.
    provenance: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Verified follow-up questions for an assistant answer
    # (app.services.suggestions): {"version", "items", "stats"}; None = not
    # generated yet.
    suggestions: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # LLM usage of an assistant answer (app.services.llm.usage.usage_to_dict):
    # model, tokens, billing kind and cost. None for older answers.
    usage: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
