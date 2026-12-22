from pydantic_settings import BaseSettings
from pydantic import Field
from functools import lru_cache
from pathlib import Path

# Find .env file - check project root first, fallback for Docker
_candidate = Path(__file__).resolve().parent.parent.parent.parent / ".env"
ENV_FILE = str(_candidate) if _candidate.exists() else ".env"


class Settings(BaseSettings):
    # App
    APP_NAME: str = "NexusRAG"
    DEBUG: bool = False
    API_V1_PREFIX: str = "/api/v1"

    # Base directory (backend folder)
    BASE_DIR: Path = Path(__file__).resolve().parent.parent.parent

    # Database
    DATABASE_URL: str = Field(default="postgresql+asyncpg://postgres:postgres@localhost:5433/nexusrag")

    # LLM Provider: "gemini" | "ollama" | "anthropic"
    LLM_PROVIDER: str = Field(default="gemini")

    # Google AI
    GOOGLE_AI_API_KEY: str = Field(default="")

    # Ollama
    OLLAMA_HOST: str = Field(default="http://localhost:11434")
    OLLAMA_MODEL: str = Field(default="gemma3:12b")
    OLLAMA_ENABLE_THINKING: bool = Field(default=False)

    # Anthropic (Claude) — used when LLM_PROVIDER=anthropic
    ANTHROPIC_API_KEY: str = Field(default="")
    # e.g. claude-haiku-5-5 (fast, cheap) | claude-sonnet-5-6 | claude-opus-5-6 | claude-sonnet-5-5
    ANTHROPIC_MODEL: str = Field(default="claude-sonnet-5-5")
    # Effort when thinking is enabled: "low" | "medium" | "high" | "xhigh" | "max"
    # (thinking off → "low"). Claude thinking is always adaptive.
    ANTHROPIC_EFFORT: str = Field(default="high")
    # Models people can pick for a chat, comma-separated, for LLM_PROVIDER.
    # Empty: a built-in list (Ollama: what is installed). A workspace owner can
    # narrow it down. The default model is always offered.
    NEXUSRAG_CHAT_MODELS: str = Field(default="")
    # Server-side refusal fallback (Sonnet and Opus 5.5 / 5.6; Haiku has none)
    ANTHROPIC_ENABLE_FALLBACK: bool = Field(default=True)
    # Optional custom endpoint (proxy / gateway)
    ANTHROPIC_BASE_URL: str = Field(default="")

    # LLM (fast model for chat + KG extraction — used when provider=gemini)
    LLM_MODEL_FAST: str = Field(default="gemini-2.5-flash")

    # Thinking level for Gemini 3.x+ models: "minimal" | "low" | "medium" | "high"
    # Gemini 2.5 uses thinking_budget_tokens instead (auto-detected)
    LLM_THINKING_LEVEL: str = Field(default="medium")

    # Max output tokens for LLM chat responses (includes thinking tokens)
    # Gemini 3.1 Flash-Lite supports up to 65536
    LLM_MAX_OUTPUT_TOKENS: int = Field(default=8192)

    # KG Embedding provider (can differ from LLM provider)
    KG_EMBEDDING_PROVIDER: str = Field(default="gemini")
    KG_EMBEDDING_MODEL: str = Field(default="gemini-embedding-001")
    KG_EMBEDDING_DIMENSION: int = Field(default=3072)
    # Seconds LightRAG waits per embedding call (local CPU models need more than 60s)
    NEXUSRAG_KG_EMBEDDING_TIMEOUT: int = Field(default=300)

    # ChromaDB
    CHROMA_HOST: str = Field(default="localhost")
    CHROMA_PORT: int = Field(default=8002)

    # NexusRAG Pipeline
    NEXUSRAG_ENABLED: bool = True
    NEXUSRAG_ENABLE_KG: bool = True
    NEXUSRAG_ENABLE_IMAGE_EXTRACTION: bool = True
    NEXUSRAG_ENABLE_IMAGE_CAPTIONING: bool = True
    NEXUSRAG_ENABLE_TABLE_CAPTIONING: bool = True
    NEXUSRAG_MAX_TABLE_MARKDOWN_CHARS: int = 8000
    NEXUSRAG_CHUNK_MAX_TOKENS: int = 512
    NEXUSRAG_KG_QUERY_TIMEOUT: float = 30.0
    NEXUSRAG_KG_CHUNK_TOKEN_SIZE: int = 1200
    NEXUSRAG_KG_LANGUAGE: str = "English"
    NEXUSRAG_KG_ENTITY_TYPES: list[str] = [
        "Organization", "Person", "Product", "Location", "Event",
        "Financial_Metric", "Technology", "Date", "Regulation",
    ]
    NEXUSRAG_DEFAULT_QUERY_MODE: str = "hybrid"
    NEXUSRAG_DOCLING_IMAGES_SCALE: float = 2.0
    NEXUSRAG_MAX_IMAGES_PER_DOC: int = 50
    NEXUSRAG_ENABLE_FORMULA_ENRICHMENT: bool = True

    # Document Parser provider: "docling" (default) or "marker" (lighter, better math)
    NEXUSRAG_DOCUMENT_PARSER: str = "docling"
    NEXUSRAG_MARKER_USE_LLM: bool = False

    # Processing timeout (minutes) — stale documents auto-recover to FAILED
    NEXUSRAG_PROCESSING_TIMEOUT_MINUTES: int = 10

    # Hybrid retrieval: BM25 over Postgres full-text + vector, fused with RRF
    NEXUSRAG_HYBRID_SEARCH: bool = True
    NEXUSRAG_LEXICAL_PREFETCH: int = 20       # lexical candidates per query
    NEXUSRAG_RRF_K: int = 60                  # reciprocal-rank-fusion constant
    NEXUSRAG_MAX_QUERY_VARIANTS: int = 4      # main query + alternative phrasings
    NEXUSRAG_QUERY_REWRITE: str = "auto"      # auto (follow-ups) | always | off — forced-search path
    NEXUSRAG_SUGGESTIONS: bool = True        # grounded follow-up and starter questions (one extra model call per answer)
    NEXUSRAG_FREQUENT_QUESTIONS: bool = True  # group asked questions by meaning (one short model call per new question)
    NEXUSRAG_SKILLS: bool = True  # F3: offer skills to the chat agent (use_skill tool, /name)
    NEXUSRAG_SKILL_SUGGESTIONS: bool = True  # F3.5: offer to make a skill from a lasting or repeated wish
    # F4: outside MCP servers (Streamable HTTP) whose tools the chat agent may call
    NEXUSRAG_MCP: bool = True
    NEXUSRAG_MCP_ALLOW_PRIVATE: bool = False  # allow http and private/loopback addresses (self-hosted, tests)
    NEXUSRAG_MCP_TIMEOUT: float = 30.0        # seconds per call
    NEXUSRAG_MCP_APPROVAL_WAIT: float = 120.0  # seconds a call waits for the user's approval
    # F5: public MCP Registry that admins may search for connectors ("" = off, e.g. installs without internet)
    NEXUSRAG_MCP_REGISTRY_URL: str = "https://registry.modelcontextprotocol.io"
    NEXUSRAG_MCP_REGISTRY_TIMEOUT: float = 5.0  # seconds per registry page

    # Contextual chunk enrichment at ingestion (one LLM call per chunk, document prompt-cached)
    NEXUSRAG_CONTEXTUAL_CHUNKS: bool = False
    NEXUSRAG_CONTEXTUAL_MODEL: str = ""       # e.g. claude-haiku-5-5; empty = chat model
    NEXUSRAG_CONTEXTUAL_MAX_DOC_CHARS: int = 120_000
    NEXUSRAG_CONTEXTUAL_CONCURRENCY: int = 4

    # Chat agent tools (L3). auto: full tool set (search, list_documents,
    # read_document, calculate) for Claude and Gemini, search only for Ollama.
    NEXUSRAG_AGENT_TOOLS: str = "auto"        # auto | all | search
    NEXUSRAG_AGENT_MAX_STEPS: int = 6         # model requests per chat turn (full tool set)
    # Default search mode of the full tool set: semantic | files | hybrid
    # (files = grep/glob/read_file over the workspace sandbox). Per request: search_mode.
    NEXUSRAG_SEARCH_MODE: str = "hybrid"
    # faster-whisper model for audio/video transcription (optional dependency)
    NEXUSRAG_WHISPER_MODEL: str = "small"

    # --- Security ---
    # Comma-separated API keys. When set, every /api request must send one as
    # "Authorization: Bearer <key>" or "X-API-Key: <key>". Empty = no auth (local use).
    NEXUSRAG_API_KEYS: str = ""
    # Chat requests per minute per client (API key or IP); 0 disables.
    NEXUSRAG_RATE_LIMIT_PER_MINUTE: int = 30
    # Also mask e-mail addresses, phone and card numbers in tool output and answers.
    NEXUSRAG_SAFETY_REDACT_PII: bool = False

    # --- Multi-user (L5) ---
    # "none": single-user, no login (every request acts as a local admin).
    # "required": every /api request needs a session (JWT), a personal API
    # token or a service key from NEXUSRAG_API_KEYS; workspace roles and
    # document access rules apply.
    NEXUSRAG_AUTH_MODE: str = "none"
    # Master secret: session signing, stored API-key encryption and OIDC state
    # are derived from it (HKDF). Required in "required" mode; 32+ random bytes.
    NEXUSRAG_SECRET_KEY: str = ""
    NEXUSRAG_SESSION_TTL_MINUTES: int = 720
    # Self-registration with e-mail + password. The first account can always
    # register and becomes admin; later accounts need this or an admin invite.
    NEXUSRAG_ALLOW_SIGNUP: bool = False
    # OpenID Connect single sign-on (Google, Microsoft Entra ID, Keycloak, ...).
    NEXUSRAG_OIDC_ISSUER: str = ""
    NEXUSRAG_OIDC_CLIENT_ID: str = ""
    NEXUSRAG_OIDC_CLIENT_SECRET: str = ""
    NEXUSRAG_OIDC_REDIRECT_URI: str = ""      # https://<api>/api/v1/auth/oidc/callback
    NEXUSRAG_OIDC_DISPLAY_NAME: str = "SSO"
    # Comma-separated e-mail domains allowed to sign in with OIDC; empty = any.
    NEXUSRAG_OIDC_ALLOWED_DOMAINS: str = ""
    # New OIDC users are created on first sign-in (otherwise an admin must add them).
    NEXUSRAG_OIDC_AUTO_CREATE_USERS: bool = True
    # Where the browser lands after an OIDC sign-in.
    NEXUSRAG_FRONTEND_URL: str = "http://localhost:5174"
    # Audit-log retention; chat-history retention is set per workspace.
    NEXUSRAG_AUDIT_RETENTION_DAYS: int = 365
    # Background purge of expired chat history / audit / usage rows
    NEXUSRAG_RETENTION_ENABLED: bool = True
    NEXUSRAG_RETENTION_INTERVAL_MINUTES: int = 60
    # Notifications (08 §11): read ones go after this many days, unread ones after three times as long
    NEXUSRAG_NOTIFICATION_RETENTION_DAYS: int = 30

    # Deep Research (L6) — Claude only. A strong orchestrator (Sonnet 5.5 or
    # above) plans the research and writes the report; cheaper workers run the
    # sub-questions in parallel.
    NEXUSRAG_RESEARCH_ENABLED: bool = True
    NEXUSRAG_RESEARCH_ORCHESTRATOR_MODEL: str = "claude-sonnet-5-5"
    NEXUSRAG_RESEARCH_WORKER_MODEL: str = "claude-haiku-5-5"
    NEXUSRAG_RESEARCH_EFFORT: str = "high"          # orchestrator effort
    NEXUSRAG_RESEARCH_MAX_PARALLEL: int = 4         # workers running at once
    NEXUSRAG_RESEARCH_REPORT_MAX_TOKENS: int = 32000
    # Server-wide switches; each workspace owner must also opt in.
    NEXUSRAG_WEB_SEARCH_ENABLED: bool = False
    NEXUSRAG_WEB_SEARCH_MAX_USES: int = 5           # searches per web worker
    NEXUSRAG_CODE_EXECUTION_ENABLED: bool = False
    NEXUSRAG_CODE_EXECUTION_MAX_FILE_MB: int = 20
    # ```chart blocks in chat answers (rendered by the web UI)
    NEXUSRAG_CHAT_CHARTS: bool = True
    # Monthly LLM spend limit per user in USD (0 = unlimited); per-user and
    # per-workspace overrides are stored in the database.
    NEXUSRAG_DEFAULT_USER_MONTHLY_BUDGET_USD: float = 0.0
    # Share of a budget at which chats carry a warning.
    NEXUSRAG_BUDGET_WARN_RATIO: float = 0.8
    # Share of a budget from which the chat shows a quiet notice.
    NEXUSRAG_BUDGET_NOTICE_RATIO: float = 0.5
    # What a used-up user budget does: "block" (402) or "warn" (answer, keep
    # warning). Workspace budgets have their own setting (budget_action).
    NEXUSRAG_BUDGET_ACTION: str = "block"
    # Extra or corrected model prices, JSON keyed by model name: USD per
    # million tokens {"input", "output", "cache_read"?, "cache_write"?,
    # "above"?: {"tokens", "input", "output"}} or "local" (no charge).
    # See app/services/llm/pricing.py.
    NEXUSRAG_MODEL_PRICES: str = ""
    # Context window of models the provider cannot report, JSON
    # {"model": tokens}. Wins over the provider's own figure.
    NEXUSRAG_MODEL_CONTEXT: str = ""

    # --- Connectors (L4) ---
    # Server directories that folder connectors may read (comma-separated).
    # Empty = folder connectors disabled.
    NEXUSRAG_CONNECTOR_ROOTS: str = ""
    # Web connectors refuse private / loopback addresses unless this is true.
    NEXUSRAG_CONNECTOR_ALLOW_PRIVATE_URLS: bool = False
    NEXUSRAG_CONNECTOR_MAX_PAGES: int = 200
    NEXUSRAG_CONNECTOR_SCHEDULER_ENABLED: bool = True

    # Durable ingestion queue (Postgres-backed; see services/ingestion_queue.py)
    NEXUSRAG_INGESTION_WORKER_ENABLED: bool = True   # run a worker inside the API process
    NEXUSRAG_INGESTION_CONCURRENCY: int = 1          # jobs processed in parallel per worker
    NEXUSRAG_INGESTION_MAX_ATTEMPTS: int = 3
    NEXUSRAG_INGESTION_RETRY_BASE_SECONDS: int = 30  # backoff: base * 2^(attempt-1)
    NEXUSRAG_INGESTION_JOB_TIMEOUT_MINUTES: int = 60
    NEXUSRAG_INGESTION_HEARTBEAT_SECONDS: int = 15
    NEXUSRAG_INGESTION_STALE_SECONDS: int = 120      # running job w/o heartbeat → requeued
    NEXUSRAG_INGESTION_POLL_SECONDS: float = 2.0

    # Pre-ingestion Deduplication
    NEXUSRAG_DEDUP_ENABLED: bool = True
    NEXUSRAG_DEDUP_MIN_CHUNK_LENGTH: int = 50       # min meaningful chars
    NEXUSRAG_DEDUP_NEAR_THRESHOLD: float = 0.85     # Jaccard similarity cutoff

    # NexusRAG Retrieval Quality
    NEXUSRAG_EMBEDDING_MODEL: str = "BAAI/bge-m3"
    NEXUSRAG_RERANKER_MODEL: str = "BAAI/bge-reranker-v2-m3"
    # Load the embedder and reranker in the background at start-up (app/services/warmup.py)
    NEXUSRAG_WARM_MODELS: bool = True
    NEXUSRAG_VECTOR_PREFETCH: int = 20
    NEXUSRAG_RERANKER_TOP_K: int = 8
    NEXUSRAG_MIN_RELEVANCE_SCORE: float = 0.15

    # CORS
    CORS_ORIGINS: list[str] = ["http://localhost:5174", "http://localhost:3000"]

    @property
    def active_llm_model(self) -> str:
        """Model name of the active LLM provider (for logs / UI)."""
        provider = self.LLM_PROVIDER.lower()
        if provider == "ollama":
            return self.OLLAMA_MODEL
        if provider == "anthropic":
            return self.ANTHROPIC_MODEL
        return self.LLM_MODEL_FAST

    model_config = {
        "env_file": str(ENV_FILE),
        "env_file_encoding": "utf-8",
        "extra": "ignore"
    }


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
