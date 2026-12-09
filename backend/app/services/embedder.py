"""
Embedding Service
=================
Generates vector embeddings using sentence-transformers.

Default model: BAAI/bge-m3 (1024-dim, multilingual, 100+ languages).
Configurable via NEXUSRAG_EMBEDDING_MODEL in settings.
"""
from __future__ import annotations

import logging
import threading
from typing import Sequence, Optional

from app.core.config import settings
from app.core.inference import MODEL_LOCK

logger = logging.getLogger(__name__)


_model_cache: dict[str, object] = {}
_model_lock = threading.Lock()


def load_sentence_transformer(model_name: str):
    """Load a sentence-transformers model once per process.

    The vector-store embedder and the KG (LightRAG) embedder usually use the
    same model (bge-m3, ~2.2 GB); sharing one instance halves memory and
    avoids a slow second load inside LightRAG's embedding timeout.
    """
    model = _model_cache.get(model_name)
    if model is None:
        with _model_lock:
            model = _model_cache.get(model_name)
            if model is None:
                from sentence_transformers import SentenceTransformer
                logger.info(f"Loading sentence-transformers model: {model_name}")
                model = SentenceTransformer(model_name)
                _model_cache[model_name] = model
                logger.info(
                    f"Model loaded: {model_name} "
                    f"(dim={model.get_sentence_embedding_dimension()})"
                )
    return model


class EmbeddingService:
    """
    Service for generating text embeddings.
    Uses sentence-transformers for local embedding generation.
    """

    # Dimension lookup for common models (used before model is loaded)
    _KNOWN_DIMS = {
        "BAAI/bge-m3": 1024,
        "all-MiniLM-L6-v2": 384,
        "all-mpnet-base-v2": 768,
        "paraphrase-multilingual-MiniLM-L12-v2": 384,
        "intfloat/multilingual-e5-large-instruct": 1024,
    }

    def __init__(self, model_name: Optional[str] = None):
        self.model_name = model_name or settings.NEXUSRAG_EMBEDDING_MODEL
        self._model = None

    @property
    def model(self):
        """Lazy load the model."""
        if self._model is None:
            self._model = load_sentence_transformer(self.model_name)
        return self._model

    @property
    def dimension(self) -> int:
        """Return the embedding dimension size."""
        if self._model is not None:
            return self._model.get_sentence_embedding_dimension()
        return self._KNOWN_DIMS.get(self.model_name, 1024)

    def embed_text(self, text: str) -> list[float]:
        """Generate embedding for a single text."""
        if not text.strip():
            raise ValueError("Cannot embed empty text")
        model = self.model
        with MODEL_LOCK:
            embedding = model.encode(
                text,
                convert_to_numpy=True,
                normalize_embeddings=True,
            )
        return embedding.tolist()

    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        """Generate embeddings for multiple texts in batch."""
        if not texts:
            return []
        valid_texts = [t for t in texts if t.strip()]
        if not valid_texts:
            raise ValueError("All texts are empty")
        model = self.model
        out: list[list[float]] = []
        # Lock per batch so a long ingestion does not starve chat queries.
        for i in range(0, len(valid_texts), 32):
            with MODEL_LOCK:
                emb = model.encode(
                    valid_texts[i : i + 32],
                    convert_to_numpy=True,
                    normalize_embeddings=True,
                    batch_size=32,
                )
            out.extend(emb.tolist())
        return out

    def embed_query(self, query: str) -> list[float]:
        """Generate embedding for a search query."""
        return self.embed_text(query)


# Default service instance (singleton)
_default_service: Optional[EmbeddingService] = None


def get_embedding_service() -> EmbeddingService:
    """Get or create the default embedding service."""
    global _default_service
    if _default_service is None:
        _default_service = EmbeddingService()
    return _default_service


def embed_text(text: str) -> list[float]:
    """Convenience function to embed a single text."""
    return get_embedding_service().embed_text(text)


def embed_texts(texts: Sequence[str]) -> list[list[float]]:
    """Convenience function to embed multiple texts."""
    return get_embedding_service().embed_texts(texts)
