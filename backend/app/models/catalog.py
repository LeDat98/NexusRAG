"""
The organization's catalog (F5, docs/design/08_FEATURES.md §8).

One catalog per NexusRAG install; admins review what goes in.

* ``CatalogItem``: one entry, under a fixed name. ``published_version_id``
  is the version workspaces install; ``None`` until an admin publishes one.
  A taken-down item keeps its versions (installed copies point at them) but
  is no longer offered.
* ``CatalogVersion``: what was submitted, frozen: a snapshot of the skill
  (SKILL.md fields and files) and the hash of that snapshot. Statuses:
  ``pending`` (waiting for review), ``published``, ``rejected`` (with the
  reason) and ``withdrawn`` (its submitter replaced or took it back).

An installed skill (``Skill.catalog_*``) records the item, the version and
the hash it was installed from; the catalog never changes it by itself.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class CatalogItem(Base):
    __tablename__ = "catalog_items"
    __table_args__ = (UniqueConstraint("kind", "name", name="uq_catalog_items_kind_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="skill")
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    # who may send new versions (besides admins); None = local single user
    submitted_by: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    published_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    taken_down_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, default=None)
    taken_down_by: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    takedown_reason: Mapped[str | None] = mapped_column(String(1000), nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class CatalogVersion(Base):
    __tablename__ = "catalog_versions"
    __table_args__ = (UniqueConstraint("item_id", "number", name="uq_catalog_versions_item_number"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    item_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("catalog_items.id", ondelete="CASCADE"), nullable=False, index=True)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="pending", index=True)
    snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    submitted_by: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    submitted_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    source_workspace_id: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    source_skill_id: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    reviewed_by: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, default=None)
    review_note: Mapped[str | None] = mapped_column(String(2000), nullable=True, default=None)
