"""
RAG-related Pydantic schemas for request/response validation.
"""
from typing import Literal
from pydantic import BaseModel, Field, field_validator


class RAGQueryRequest(BaseModel):
    """Request schema for RAG query endpoint."""
    question: str = Field(..., min_length=1, max_length=1000, description="The question to query")
    top_k: int = Field(default=5, ge=1, le=20, description="Number of chunks to retrieve")
    document_ids: list[int] | None = Field(default=None, description="Filter to specific document IDs")
    metadata_filter: dict | None = Field(default=None, description="Optional metadata filter for vector search")
    extra_queries: list[str] | None = Field(
        default=None, max_length=5,
        description="Alternative phrasings searched in addition to the question and fused (multi-query)",
    )
    expand_query: bool = Field(
        default=False,
        description="Let the LLM generate alternative phrasings of the question (one extra LLM call)",
    )
    mode: str = Field(
        default="hybrid",
        description="Search mode: hybrid (default), vector_only, naive, local, global"
    )


class CitationResponse(BaseModel):
    """A source citation."""
    source_file: str
    document_id: int
    page_no: int = 0
    heading_path: list[str] = []
    formatted: str = ""


class RetrievedChunkResponse(BaseModel):
    """Response schema for a single retrieved chunk."""
    content: str
    chunk_id: str
    score: float
    metadata: dict
    citation: CitationResponse | None = None

    model_config = {"from_attributes": True}


class DocumentImageResponse(BaseModel):
    """Response schema for a document image."""
    image_id: str
    document_id: int
    page_no: int
    caption: str = ""
    width: int = 0
    height: int = 0
    url: str = ""


class RAGQueryResponse(BaseModel):
    """Response schema for RAG query."""
    query: str
    chunks: list[RetrievedChunkResponse]
    context: str
    total_chunks: int
    knowledge_graph_summary: str = ""
    citations: list[CitationResponse] = []
    image_refs: list[DocumentImageResponse] = []


class DocumentProcessRequest(BaseModel):
    """Request schema for document processing."""
    document_id: int


class DocumentProcessResponse(BaseModel):
    """Response schema for document processing."""
    document_id: int
    status: str
    chunk_count: int
    message: str


class BatchProcessRequest(BaseModel):
    """Request schema for batch document processing."""
    document_ids: list[int] = Field(..., min_length=1, description="List of document IDs to process")


class ProjectRAGStatsResponse(BaseModel):
    """Response schema for workspace RAG statistics."""
    workspace_id: int
    total_documents: int
    indexed_documents: int
    total_chunks: int
    image_count: int = 0
    nexusrag_documents: int = 0


# ---------------------------------------------------------------------------
# Knowledge Graph schemas
# ---------------------------------------------------------------------------

class KGEntityResponse(BaseModel):
    """A knowledge graph entity (node)."""
    name: str
    entity_type: str = "Unknown"
    description: str = ""
    degree: int = 0  # number of relationships


class KGRelationshipResponse(BaseModel):
    """A knowledge graph relationship (edge)."""
    source: str
    target: str
    description: str = ""
    keywords: str = ""
    weight: float = 1.0


class KGGraphNodeResponse(BaseModel):
    """Node in the graph visualization payload."""
    id: str
    label: str
    entity_type: str = "Unknown"
    degree: int = 0


class KGGraphEdgeResponse(BaseModel):
    """Edge in the graph visualization payload."""
    source: str
    target: str
    label: str = ""
    weight: float = 1.0


class KGGraphResponse(BaseModel):
    """Full graph export for frontend visualization."""
    nodes: list[KGGraphNodeResponse] = []
    edges: list[KGGraphEdgeResponse] = []
    is_truncated: bool = False


class KGAnalyticsResponse(BaseModel):
    """Knowledge Graph analytics summary."""
    entity_count: int = 0
    relationship_count: int = 0
    entity_types: dict[str, int] = {}  # type → count
    top_entities: list[KGEntityResponse] = []  # top N by degree
    avg_degree: float = 0.0


class DocumentBreakdownItem(BaseModel):
    """Per-document breakdown for analytics."""
    document_id: int
    filename: str
    chunk_count: int = 0
    image_count: int = 0
    page_count: int = 0
    file_size: int = 0
    status: str = "pending"


class ProjectAnalyticsResponse(BaseModel):
    """Extended project analytics."""
    stats: ProjectRAGStatsResponse
    kg_analytics: KGAnalyticsResponse | None = None
    document_breakdown: list[DocumentBreakdownItem] = []


# ---------------------------------------------------------------------------
# Chat schemas
# ---------------------------------------------------------------------------

class ChatMessageSchema(BaseModel):
    """A single chat message in conversation history."""
    role: str = Field(..., description="user or assistant")
    content: str


class ChatRequest(BaseModel):
    """Request for the chat endpoint."""
    message: str = Field(..., min_length=1, max_length=5000)
    history: list[ChatMessageSchema] = []
    document_ids: list[int] | None = None
    metadata_filter: dict | None = None  # Chroma-style filter, e.g. {"year": {"$gte": 2024}}
    enable_thinking: bool = False
    force_search: bool = False  # Pre-search before LLM call; injects sources as context directly
    # semantic | files (grep/glob/read_file sandbox) | hybrid; None = server default
    search_mode: Literal["semantic", "files", "hybrid", "auto"] | None = None
    # Deep Research (L6): a planner, parallel workers and a cited report.
    mode: Literal["chat", "research"] = "chat"
    research_depth: Literal["quick", "standard", "deep"] = "standard"
    include_web: bool = False  # web workers, when the workspace allows web search
    # Model and effort for this chat, remembered from then on ("default": the
    # workspace's setting; None: what the chat already has). The models are
    # those of GET /workspaces/{id}/models. Effort applies with thinking on and
    # to research; without thinking a turn runs at low effort.
    model: str | None = Field(default=None, max_length=100)
    effort: Literal["default", "low", "medium", "high", "xhigh", "max"] | None = None
    # Many chats per workspace (D1): the chat this turn belongs to, or a new
    # one. Neither: the caller's most recent chat (older clients).
    chat_id: int | None = None
    new_chat: bool = False
    # the client can show approval requests for outside tools (F4); without
    # it, tools that need approval are refused for this turn
    can_approve: bool = False
    # Deep Research only: the client can show the prompt to retry failed
    # sub-questions before the report is written (08 §13); without it the
    # report is written at once
    can_review: bool = False


class ChatSourceChunk(BaseModel):
    """A source chunk referenced in the chat answer."""
    index: str  # 4-char alphanumeric ID, e.g. "a3x9" (was: int)
    chunk_id: str

    @field_validator("index", mode="before")
    @classmethod
    def coerce_index_to_str(cls, v):
        return str(v) if not isinstance(v, str) else v
    content: str
    document_id: int
    page_no: int = 0
    heading_path: list[str] = []
    score: float = 0.0
    source_type: str = "vector"  # "vector" | "kg" | "section" | "file" | "web" | "data"
    url: str | None = None  # web sources (Deep Research)
    title: str | None = None


class ChatImageRef(BaseModel):
    """An image referenced in the chat answer."""
    ref_id: str | None = None  # 4-char alphanumeric ID, e.g. "p4f2"
    image_id: str
    document_id: int
    page_no: int = 0
    caption: str = ""
    url: str = ""
    width: int = 0
    height: int = 0


class ChatResponse(BaseModel):
    """Response from the chat endpoint."""
    answer: str
    sources: list[ChatSourceChunk] = []
    related_entities: list[str] = []
    kg_summary: str | None = None
    image_refs: list[ChatImageRef] = []
    thinking: str | None = None


class PersistedChatMessage(BaseModel):
    """A persisted chat message from the database."""
    id: int
    message_id: str
    role: str
    content: str
    sources: list[ChatSourceChunk] | None = None
    related_entities: list[str] | None = None
    image_refs: list[ChatImageRef] | None = None
    thinking: str | None = None
    agent_steps: list | None = None
    provenance: dict | None = None
    # Verified follow-up questions (None until generated)
    suggestions: list[dict] | None = None
    # LLM usage of an assistant answer: model, tokens, billing kind
    # (paid | local | unpriced | mixed) and estimated_cost_usd (None = no price)
    usage: dict | None = None
    chat_id: int | None = None
    created_at: str  # ISO format

    model_config = {"from_attributes": True}


class ChatSummary(BaseModel):
    id: int
    workspace_id: int
    title: str
    title_source: str = "auto"
    # picked for this chat; None = the workspace's setting
    model: str | None = None
    effort: str | None = None
    created_at: str
    updated_at: str


class ChatListResponse(BaseModel):
    workspace_id: int
    chats: list[ChatSummary]


class ChatRename(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)


class ChatHistoryResponse(BaseModel):
    """Response for GET chat history."""
    workspace_id: int
    chat: ChatSummary | None = None  # the chat shown; None when there is none yet
    messages: list[PersistedChatMessage]
    total: int


class RateSourceRequest(BaseModel):
    """Request to rate a source citation."""
    message_id: str = Field(..., description="The message_id containing the source")
    source_index: str = Field(..., description="Source citation ID, e.g. 'a3x9'")
    rating: Literal["relevant", "partial", "not_relevant"] = Field(
        ..., description="Source rating"
    )


class RateSourceResponse(BaseModel):
    """Response after rating a source."""
    success: bool
    message_id: str
    ratings: dict[str, str]


class LLMCapabilitiesResponse(BaseModel):
    """Response for LLM capabilities check."""
    provider: str
    model: str
    supports_thinking: bool
    supports_vision: bool
    thinking_default: bool = True


# ---------------------------------------------------------------------------
# Debug / QA schemas
# ---------------------------------------------------------------------------

class DebugRetrievedSource(BaseModel):
    """A retrieved source for debug inspection."""
    index: str  # 4-char alphanumeric ID (was: int)
    document_id: int

    @field_validator("index", mode="before")
    @classmethod
    def coerce_index_to_str(cls, v):
        return str(v) if not isinstance(v, str) else v
    page_no: int
    heading_path: list[str] = []
    source_file: str = ""
    content_preview: str = ""  # first 500 chars
    score: float = 0.0
    source_type: str = "vector"


class DebugChatResponse(BaseModel):
    """Full debug response — retrieval + LLM answer for quality inspection."""
    # Query
    question: str
    workspace_id: int

    # Retrieval
    retrieved_sources: list[DebugRetrievedSource] = []
    kg_summary: str = ""
    total_sources: int = 0

    # LLM
    system_prompt: str = ""
    answer: str = ""
    thinking: str | None = None

    # Images
    image_count: int = 0

    # Meta
    provider: str = ""
    model: str = ""
