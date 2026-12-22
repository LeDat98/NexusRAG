"""
LLM Provider Package
=====================
Factory functions to create LLM and embedding providers based on config.

Usage::

    from app.services.llm import get_llm_provider, get_embedding_provider

    llm = get_llm_provider()          # uses LLM_PROVIDER from .env
    emb = get_embedding_provider()    # uses KG_EMBEDDING_PROVIDER from .env
"""
from __future__ import annotations

from functools import lru_cache

from app.services.llm.base import EmbeddingProvider, LLMProvider


@lru_cache
def get_llm_provider() -> LLMProvider:
    """Create (and cache) the LLM provider configured via ``LLM_PROVIDER``."""
    from app.core.config import settings

    provider = settings.LLM_PROVIDER.lower()

    if provider == "gemini":
        from app.services.llm.gemini import GeminiLLMProvider

        if not settings.GOOGLE_AI_API_KEY:
            raise ValueError("GOOGLE_AI_API_KEY is required when LLM_PROVIDER=gemini")
        return GeminiLLMProvider(
            api_key=settings.GOOGLE_AI_API_KEY,
            model=settings.LLM_MODEL_FAST,
            thinking_level=settings.LLM_THINKING_LEVEL,
        )

    if provider == "ollama":
        from app.services.llm.ollama import OllamaLLMProvider

        return OllamaLLMProvider(
            host=settings.OLLAMA_HOST,
            model=settings.OLLAMA_MODEL,
        )

    if provider == "anthropic":
        from app.services.llm.anthropic import AnthropicLLMProvider

        if not settings.ANTHROPIC_API_KEY:
            raise ValueError("ANTHROPIC_API_KEY is required when LLM_PROVIDER=anthropic")
        return AnthropicLLMProvider(
            api_key=settings.ANTHROPIC_API_KEY,
            model=settings.ANTHROPIC_MODEL,
            effort=settings.ANTHROPIC_EFFORT,
            enable_fallback=settings.ANTHROPIC_ENABLE_FALLBACK,
            base_url=settings.ANTHROPIC_BASE_URL or None,
        )

    raise ValueError(
        f"Unknown LLM_PROVIDER: {provider!r}. Supported: gemini, ollama, anthropic"
    )


@lru_cache
def get_embedding_provider() -> EmbeddingProvider:
    """Create (and cache) the embedding provider for KG (LightRAG)."""
    from app.core.config import settings

    provider = settings.KG_EMBEDDING_PROVIDER.lower()

    if provider == "gemini":
        from app.services.llm.gemini import GeminiEmbeddingProvider

        if not settings.GOOGLE_AI_API_KEY:
            raise ValueError("GOOGLE_AI_API_KEY is required when KG_EMBEDDING_PROVIDER=gemini")
        return GeminiEmbeddingProvider(
            api_key=settings.GOOGLE_AI_API_KEY,
            model=settings.KG_EMBEDDING_MODEL,
        )

    if provider == "ollama":
        from app.services.llm.ollama import OllamaEmbeddingProvider

        return OllamaEmbeddingProvider(
            host=settings.OLLAMA_HOST,
            model=settings.KG_EMBEDDING_MODEL,
        )

    if provider == "sentence_transformers":
        from app.services.llm.sentence_transformer import SentenceTransformerEmbeddingProvider

        return SentenceTransformerEmbeddingProvider(
            model=settings.KG_EMBEDDING_MODEL,
        )

    raise ValueError(
        f"Unknown KG_EMBEDDING_PROVIDER: {provider!r}. "
        "Supported: gemini, ollama, sentence_transformers"
    )


# ---------------------------------------------------------------------------
# Per-workspace chat provider (L5)
# ---------------------------------------------------------------------------

# (workspace id, model, effort) -> (settings it was built from, provider)
_workspace_providers: dict[tuple[int, str | None, str | None], tuple[tuple, LLMProvider]] = {}
_MAX_WORKSPACE_PROVIDERS = 256


def clear_workspace_provider_cache(workspace_id: int | None = None) -> None:
    for key in list(_workspace_providers):
        if workspace_id is None or key[0] == workspace_id:
            _workspace_providers.pop(key, None)


def get_chat_provider(kb, model: str | None = None, effort: str | None = None) -> LLMProvider:
    """The chat provider for a workspace: its own provider / model / API key
    when set (the key is stored encrypted), else the server default.

    ``model`` / ``effort``: what a person picked for a chat (checked by
    :func:`app.services.llm.choice.resolve`); None = the workspace's."""
    from app.core.config import settings

    own_provider = getattr(kb, "chat_provider", None) if kb is not None else None
    own_effort = getattr(kb, "chat_effort", None) if kb is not None else None
    if kb is None or not (own_provider or own_effort or model or effort):
        return get_llm_provider()
    signature = (own_provider, kb.chat_model, kb.chat_api_key_enc, own_effort)
    cache_key = (kb.id, model, effort)
    cached = _workspace_providers.get(cache_key)
    if cached and cached[0] == signature:
        return cached[1]

    key = None
    if own_provider and kb.chat_api_key_enc:
        from app.core.auth import decrypt_secret
        key = decrypt_secret(kb.chat_api_key_enc)
        if key is None:
            raise ValueError("The workspace API key cannot be decrypted; an owner must set it again")
    from app.services.llm.pricing import workspace_model
    provider, name = workspace_model(kb, model)
    if provider == "anthropic":
        from app.services.llm.anthropic import AnthropicLLMProvider

        key = key or settings.ANTHROPIC_API_KEY
        if not key:
            raise ValueError("No Anthropic API key for this workspace")
        llm: LLMProvider = AnthropicLLMProvider(
            api_key=key, model=name, effort=effort or own_effort or settings.ANTHROPIC_EFFORT,
            enable_fallback=settings.ANTHROPIC_ENABLE_FALLBACK, base_url=settings.ANTHROPIC_BASE_URL or None)
    elif provider == "gemini":
        from app.services.llm.gemini import GeminiLLMProvider

        key = key or settings.GOOGLE_AI_API_KEY
        if not key:
            raise ValueError("No Google AI API key for this workspace")
        llm = GeminiLLMProvider(api_key=key, model=name, thinking_level=settings.LLM_THINKING_LEVEL)
    elif provider == "ollama":
        from app.services.llm.ollama import OllamaLLMProvider

        llm = OllamaLLMProvider(host=settings.OLLAMA_HOST, model=name)
    else:
        raise ValueError(f"Unknown workspace chat provider {provider!r}")
    if len(_workspace_providers) >= _MAX_WORKSPACE_PROVIDERS:
        _workspace_providers.pop(next(iter(_workspace_providers)))
    _workspace_providers[cache_key] = (signature, llm)
    return llm


__all__ = [
    "get_llm_provider",
    "get_chat_provider",
    "clear_workspace_provider_cache",
    "get_embedding_provider",
    "LLMProvider",
    "EmbeddingProvider",
]
