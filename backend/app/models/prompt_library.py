"""
Prompt library (F2): prompts a user saved, and the questions they asked,
grouped by meaning to find the ones they ask most often.

Both are private to one user (``user_id`` None = the local single-user
principal, as for chat history).

* ``SavedPrompt``: a prompt the user chose to keep, for one workspace or for
  all of them (``workspace_id`` None).
* ``QuestionLog``: one row per question the user asked in a chat, with its
  embedding and the group of questions that mean the same thing
  (``cluster_id``, app.services.prompt_library). It is removed with its chat
  message, so deleting a chat also removes it from the frequent questions.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, LargeBinary, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class SavedPrompt(Base):
    __tablename__ = "saved_prompts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True, default=None)
    # None: offered in every workspace the user opens
    workspace_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=True, index=True, default=None,
    )
    title: Mapped[str | None] = mapped_column(String(120), nullable=True, default=None)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    # normalised text, to find a prompt that is already saved
    norm_key: Mapped[str] = mapped_column(String(512), nullable=False)
    use_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class QuestionLog(Base):
    __tablename__ = "question_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    message_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("chat_messages.id", ondelete="CASCADE"), nullable=False, unique=True,
    )
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True, default=None)
    workspace_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    text: Mapped[str] = mapped_column(Text, nullable=False)
    norm_key: Mapped[str] = mapped_column(String(512), nullable=False)
    # float32 vectors of the question and of its text without diacritics;
    # None for a question that is not counted (too short or too long)
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, default=None)
    embedding_folded: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, default=None)
    # id of the first question of its group; None = not counted
    cluster_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True, default=None)
    # set when the user removes the group from their frequent questions
    excluded: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
