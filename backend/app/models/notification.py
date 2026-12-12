"""
In-app notifications (08 §11) and per-user preferences.

``Notification.user_id`` None is the local single-user principal
(``NEXUSRAG_AUTH_MODE=none``). A notification tied to a workspace is shown
only while the recipient can still open that workspace, and goes with it.

``group_key`` serves two purposes (app.services.notifications.notify):
a key sent with ``once`` is never sent again to the same person, and a key
sent with ``group`` folds new events into the recipient's unread row
(``count`` goes up) instead of adding rows.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        Index("ix_notifications_user_created", "user_id", "created_at"),
        Index("ix_notifications_group_key", "group_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, default=None)
    workspace_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=True, index=True, default=None)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    level: Mapped[str] = mapped_column(String(10), nullable=False, default="info")  # info | success | warning | error
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    body: Mapped[str | None] = mapped_column(String(1000), nullable=True, default=None)
    link: Mapped[str | None] = mapped_column(String(500), nullable=True, default=None)
    data: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=None)
    group_key: Mapped[str | None] = mapped_column(String(200), nullable=True, default=None)
    count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, default=None)


class UserPreference(Base):
    """Settings that follow a person across devices. ``owner`` is
    ``user:<id>``, or ``local`` for the single-user mode."""
    __tablename__ = "user_preferences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    prefs: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=None)
    # The bell counts unread notifications created after this (08 §11)
    seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, default=None)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
