"""Chunk text mirrored into Postgres for lexical (BM25) search.

ChromaDB holds the embeddings; this table holds the same chunks with a
``tsvector`` so keyword-heavy queries (product codes, names, numbers) can be
answered by full-text search and fused with vector results.
"""
from __future__ import annotations

from sqlalchemy import Computed, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    __table_args__ = (
        Index("ix_document_chunks_tsv", "tsv", postgresql_using="gin"),
    )

    # Same id as the vector store: doc_{document_id}_chunk_{i}
    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    workspace_id: Mapped[int] = mapped_column(
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True
    )
    chunk_index: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    # Optional LLM-written context situating the chunk in its document
    context: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Vector-store metadata (document_id, page_no, heading_path, custom metadata, ...)
    meta: Mapped[dict] = mapped_column("metadata", JSONB, default=dict)
    tsv = mapped_column(
        TSVECTOR,
        Computed(
            "to_tsvector('simple', coalesce(context, '') || ' ' || content)",
            persisted=True,
        ),
    )
