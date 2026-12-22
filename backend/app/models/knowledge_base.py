from sqlalchemy import Boolean, Float, String, DateTime, Text, Integer, JSON
from sqlalchemy.orm import Mapped, mapped_column, relationship
from datetime import datetime
from typing import TYPE_CHECKING

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.document import Document


class KnowledgeBase(Base):
    __tablename__ = "knowledge_bases"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    system_prompt: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    kg_language: Mapped[str | None] = mapped_column(String(50), nullable=True, default=None)
    kg_entity_types: Mapped[list | None] = mapped_column(JSON, nullable=True, default=None)
    # Per-workspace chat model (L5). None = the server default provider/model.
    chat_provider: Mapped[str | None] = mapped_column(String(20), nullable=True, default=None)
    chat_model: Mapped[str | None] = mapped_column(String(100), nullable=True, default=None)
    # Default effort of the chat model (None = ANTHROPIC_EFFORT), and the models
    # people may pick for a chat (None = every model the server offers).
    chat_effort: Mapped[str | None] = mapped_column(String(10), nullable=True, default=None)
    allowed_models: Mapped[list | None] = mapped_column(JSON, nullable=True, default=None)
    # Provider API key, Fernet-encrypted with a key derived from NEXUSRAG_SECRET_KEY.
    chat_api_key_enc: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    monthly_budget_usd: Mapped[float | None] = mapped_column(Float, nullable=True, default=None)
    # What a used-up workspace budget does: "block" (default) or "warn".
    budget_action: Mapped[str | None] = mapped_column(String(10), nullable=True, default=None)
    # Mask secrets and PII (e-mail, phone, card, national id) before indexing.
    redact_pii_at_index: Mapped[bool] = mapped_column(Boolean, default=False)
    # Delete chat messages older than this many days (None = keep).
    retention_days: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    # Deep Research tools (L6), off by default: web search sends queries to the
    # web; code execution uploads the workspace's raw spreadsheets to Anthropic.
    allow_web_search: Mapped[bool] = mapped_column(Boolean, default=False)
    allow_code_execution: Mapped[bool] = mapped_column(Boolean, default=False)
    web_allowed_domains: Mapped[list | None] = mapped_column(JSON, nullable=True, default=None)
    created_by: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow
    )

    # Relationships
    documents: Mapped[list["Document"]] = relationship(
        back_populates="workspace", cascade="all, delete-orphan"
    )
