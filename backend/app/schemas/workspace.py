"""
Knowledge Base (Workspace) schemas for request/response validation.
"""
from typing import Annotated, ClassVar, Literal

from pydantic import BaseModel, Field
from datetime import datetime


class WorkspaceCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: str | None = None
    kg_language: str | None = None
    kg_entity_types: list[str] | None = None


class WorkspaceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    system_prompt: str | None = None
    kg_language: str | None = None
    kg_entity_types: list[str] | None = None
    # Owner-only settings (L5). "" resets provider / model / key to the server default.
    chat_provider: str | None = Field(default=None, max_length=20)
    chat_model: str | None = Field(default=None, max_length=100)
    chat_effort: Literal["", "low", "medium", "high", "xhigh", "max"] | None = None  # "" = server default
    # Models people may pick for a chat; [] = every model the server offers
    allowed_models: list[Annotated[str, Field(min_length=1, max_length=100)]] | None = Field(default=None, max_length=100)
    chat_api_key: str | None = Field(default=None, max_length=500)  # write-only, stored encrypted
    monthly_budget_usd: float | None = Field(default=None, ge=0)
    clear_budget: bool = False
    # What a used-up workspace budget does: "block" or "warn"
    budget_action: Literal["block", "warn"] | None = None
    redact_pii_at_index: bool | None = None
    retention_days: int | None = Field(default=None, ge=0, le=36500)  # 0 = keep forever
    # Deep Research tools (L6)
    allow_web_search: bool | None = None
    allow_code_execution: bool | None = None
    web_allowed_domains: list[str] | None = Field(default=None, max_length=64)  # [] = any domain

    OWNER_FIELDS: ClassVar[tuple[str, ...]] = (
        "chat_provider", "chat_model", "chat_effort", "allowed_models", "chat_api_key", "monthly_budget_usd",
        "budget_action", "redact_pii_at_index",
        "retention_days", "allow_web_search", "allow_code_execution", "web_allowed_domains")


class WorkspaceResponse(BaseModel):
    id: int
    name: str
    description: str | None
    system_prompt: str | None = None
    kg_language: str | None = None
    kg_entity_types: list[str] | None = None
    document_count: int = 0
    indexed_count: int = 0
    created_at: datetime
    updated_at: datetime
    # The caller's role and the owner-visible settings (L5)
    role: str | None = None
    chat_provider: str | None = None
    chat_model: str | None = None
    chat_effort: str | None = None
    allowed_models: list[str] | None = None
    has_api_key: bool = False
    monthly_budget_usd: float | None = None
    budget_action: str | None = None
    redact_pii_at_index: bool = False
    retention_days: int | None = None
    allow_web_search: bool = False
    allow_code_execution: bool = False
    web_allowed_domains: list[str] | None = None

    model_config = {"from_attributes": True}


class MemberAdd(BaseModel):
    email: str = Field(..., min_length=3, max_length=320)
    role: Literal["viewer", "editor", "owner"] = "viewer"


class MemberUpdate(BaseModel):
    role: Literal["viewer", "editor", "owner"]


class MemberResponse(BaseModel):
    user_id: int
    email: str
    name: str = ""
    role: str
    created_at: datetime


class WorkspaceSummary(BaseModel):
    """Compact summary for dropdown selectors."""
    id: int
    name: str
    document_count: int = 0

    model_config = {"from_attributes": True}
