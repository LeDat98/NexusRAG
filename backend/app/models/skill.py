"""
Skills (F3): reusable instructions the chat agent follows for one kind of
request, in the open Agent Skills format (a ``SKILL.md`` with a ``name`` and
a ``description``, plus optional reference files).

* Personal skill (``workspace_id`` None): its owner's, in every workspace.
* Workspace skill: for every member of that workspace; editors and owners
  write it.
* Installed from the catalog (app.models.catalog): ``catalog_item_id``,
  ``catalog_version_id`` and ``catalog_hash`` say what was installed, so the
  workspace sees when a newer version exists and whether it changed its copy.

``files`` holds the text files that came with the skill
(``{"references/x.md": "..."}``); NexusRAG never runs code, so ``scripts/``
are not kept.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Skill(Base):
    __tablename__ = "skills"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # creator; for a personal skill also the only one who sees it (None = local single user)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True, default=None)
    workspace_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=True, index=True, default=None,
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(String(1024), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    license: Mapped[str | None] = mapped_column(String(200), nullable=True, default=None)
    compatibility: Mapped[str | None] = mapped_column(String(500), nullable=True, default=None)
    meta: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=None)
    files: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=None)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # manual, ai_chat, ai_brief, import, catalog
    source: Mapped[str] = mapped_column(String(20), nullable=False, default="manual")
    use_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, default=None)
    catalog_item_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("catalog_items.id", ondelete="SET NULL"), nullable=True, index=True, default=None,
    )
    catalog_version_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("catalog_versions.id", ondelete="SET NULL"), nullable=True, default=None,
    )
    catalog_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
