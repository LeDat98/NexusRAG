"""
SuggestionSet — cached starter questions for an empty chat.

Starters depend only on which documents a caller can read and their versions,
so callers who see the same documents share one set (``scope_key``, see
``app.services.suggestions.docs_fingerprint``). Adding, changing or removing a
document changes the key, and a new set is generated on the next request.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class SuggestionSet(Base):
    __tablename__ = "suggestion_sets"
    __table_args__ = (UniqueConstraint("workspace_id", "kind", "scope_key", name="uq_suggestion_sets_scope"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True,
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="starters")
    scope_key: Mapped[str] = mapped_column(String(64), nullable=False)
    data: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
