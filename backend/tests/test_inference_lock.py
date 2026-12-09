"""Local model inference runs under the shared lock (no CPU oversubscription)."""
import numpy as np

from app.core.inference import MODEL_LOCK
from app.services.embedder import EmbeddingService
from app.services.reranker import RerankerService


class _Model:
    def __init__(self):
        self.calls = 0

    def _check(self, n):
        assert MODEL_LOCK.locked(), "inference must hold MODEL_LOCK"
        self.calls += 1
        return np.zeros((n, 4), dtype=np.float32)

    def predict(self, pairs, batch_size=32):
        return self._check(len(pairs))[:, 0]

    def encode(self, texts, **kw):
        if isinstance(texts, str):
            return self._check(1)[0]
        return self._check(len(texts))


def test_reranker_holds_lock():
    svc = RerankerService("dummy")
    svc._model = _Model()
    assert len(svc.rerank("q", ["a", "b", "c"], top_k=3)) == 3
    assert not MODEL_LOCK.locked()


def test_embedder_holds_lock_per_batch():
    svc = EmbeddingService("dummy")
    svc._model = model = _Model()
    assert len(svc.embed_texts([f"t{i}" for i in range(70)])) == 70
    assert model.calls == 3  # batches of 32: lock released between batches
    assert len(svc.embed_query("q")) == 4
    assert not MODEL_LOCK.locked()
