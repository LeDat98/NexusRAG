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

_workspace_providers: dict[int, tuple[tuple, LLMProvider]] = {}


def clear_workspace_provider_cache(workspace_id: int | None = None) -> None:
    if workspace_id is None:
        _workspace_providers.clear()
    else:
        _workspace_providers.pop(workspace_id, None)


def get_chat_provider(kb) -> LLMProvider:
    """The chat provider for a workspace: its own provider / model / API key
    when set (the key is stored encrypted), else the server default."""
    from app.core.config import settings

    if kb is None or not getattr(kb, "chat_provider", None):
        return get_llm_provider()
    signature = (kb.chat_provider, kb.chat_model, kb.chat_api_key_enc)
    cached = _workspace_providers.get(kb.id)
    if cached and cached[0] == signature:
        return cached[1]

    key = None
    if kb.chat_api_key_enc:
        from app.core.auth import decrypt_secret
        key = decrypt_secret(kb.chat_api_key_enc)
        if key is None:
            raise ValueError("The workspace API key cannot be decrypted; an owner must set it again")
    provider = kb.chat_provider.lower()
    if provider == "anthropic":
        from app.services.llm.anthropic import AnthropicLLMProvider

        key = key or settings.ANTHROPIC_API_KEY
        if not key:
            raise ValueError("No Anthropic API key for this workspace")
        llm: LLMProvider = AnthropicLLMProvider(
            api_key=key, model=kb.chat_model or settings.ANTHROPIC_MODEL, effort=settings.ANTHROPIC_EFFORT,
            enable_fallback=settings.ANTHROPIC_ENABLE_FALLBACK, base_url=settings.ANTHROPIC_BASE_URL or None)
    elif provider == "gemini":
        from app.services.llm.gemini import GeminiLLMProvider

        key = key or settings.GOOGLE_AI_API_KEY
        if not key:
            raise ValueError("No Google AI API key for this workspace")
        llm = GeminiLLMProvider(api_key=key, model=kb.chat_model or settings.LLM_MODEL_FAST,
                                thinking_level=settings.LLM_THINKING_LEVEL)
    elif provider == "ollama":
        from app.services.llm.ollama import OllamaLLMProvider

        llm = OllamaLLMProvider(host=settings.OLLAMA_HOST, model=kb.chat_model or settings.OLLAMA_MODEL)
    else:
        raise ValueError(f"Unknown workspace chat provider {provider!r}")
    _workspace_providers[kb.id] = (signature, llm)
    return llm


__all__ = [
    "get_llm_provider",
    "get_chat_provider",
    "clear_workspace_provider_cache",
    "get_embedding_provider",
    "LLMProvider",
    "EmbeddingProvider",
]
