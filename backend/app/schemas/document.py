from typing import Literal

from pydantic import BaseModel, Field, model_validator
from datetime import datetime
from app.models.document import DocumentStatus


class DocumentBase(BaseModel):
    filename: str
    original_filename: str
    file_type: str
    file_size: int


class DocumentCreate(DocumentBase):
    workspace_id: int


class DocumentResponse(DocumentBase):
    id: int
    workspace_id: int
    status: DocumentStatus
    chunk_count: int
    error_message: str | None
    created_at: datetime
    updated_at: datetime
    # NexusRAG fields
    page_count: int = 0
    image_count: int = 0
    table_count: int = 0
    parser_version: str | None = None
    processing_time_ms: int = 0
    custom_metadata: dict | None = None
    access: str = "workspace"
    uploaded_by: int | None = None
    # Short name shown in the UI: the user's name for it, else derived from
    # the file name ("Helios annual report 2024")
    display_name: str | None = None  # always set after validation

    model_config = {"from_attributes": True}

    @model_validator(mode="after")
    def _derive_display_name(self):
        if not self.display_name:
            from app.services.document_names import derive_display_name
            self.display_name = derive_display_name(self.original_filename)
        return self


class DocumentUpdate(BaseModel):
    """Rename a document. An empty name goes back to the derived one."""
    display_name: str = Field(..., max_length=255)


class DocumentAccessUpdate(BaseModel):
    """``restricted`` documents are visible to workspace owners, the uploader
    and the listed users only."""
    access: Literal["workspace", "restricted"]
    user_ids: list[int] = Field(default_factory=list, max_length=500)


class DocumentAccessResponse(BaseModel):
    document_id: int
    access: str
    user_ids: list[int]


class DocumentUploadResponse(BaseModel):
    id: int
    filename: str
    status: DocumentStatus
    message: str
