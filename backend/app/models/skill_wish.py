"""
Wishes about how to answer, read from a user's chat messages, for proactive
skill suggestions (app.services.skill_suggestions).

One row per user message that was looked at:

* ``state``: ``skip`` (no cue word, no model call), ``pending`` (the model
  call failed or was put off; tried again later), ``none`` (no wish), ``wish``.
* ``group_id``: id of the first wish of its group (the same wish given again,
  in any words or language).
* ``suggestion``: set on the message that carried a suggestion: ``shown``,
  ``dismissed`` or ``drafted``. A group is suggested once.

Private to one user (``user_id`` None = the local single-user principal);
removed with its chat message.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, LargeBinary, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class SkillWish(Base):
    __tablename__ = "skill_wishes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    message_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("chat_messages.id", ondelete="CASCADE"), nullable=False, unique=True,
    )
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True, default=None)
    workspace_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    chat_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("chats.id", ondelete="CASCADE"), nullable=True, index=True, default=None,
    )
    state: Mapped[str] = mapped_column(String(10), nullable=False, default="skip")
    wish: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    lasting: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    covered_by: Mapped[str | None] = mapped_column(String(64), nullable=True, default=None)
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True, default=None)
    group_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True, default=None)
    suggestion: Mapped[str | None] = mapped_column(String(10), nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
