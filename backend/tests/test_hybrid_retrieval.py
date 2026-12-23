"""
Hybrid retrieval: BM25 lexical search (real Postgres), metadata filters,
reciprocal-rank fusion and the DeepRetriever pipeline with fake vector
store / embedder / reranker.
"""
from __future__ import annotations

from dataclasses import dataclass

import pytest

from app.core.config import settings
from app.models import Document, KnowledgeBase
from app.models.document import DocumentStatus
from app.services import lexical_search as lx
from app.services.deep_retriever import DeepRetriever, _merge_where, rrf_fuse
from app.services.models.parsed_document import EnrichedChunk

CHUNKS = [
    # (chunk_index, content, extra metadata)
    (0, "Helios Robotics builds autonomous warehouse robots and was founded in Oslo.", {"year": 2023, "region": "eu"}),
    (1, "The Atlas-7 picking robot launched in March 2023 and ships with lidar sensor kit LX-220.", {"year": 2023, "region": "eu"}),
    (2, "Revenue of the company grew strongly; the company expanded the company's factories.", {"year": 2024, "region": "eu"}),
    (3, "Doanh thu năm 2024 của công ty Sao Mai đạt 4.850 tỷ đồng, tăng 12% so với 2023.", {"year": 2024, "region": "vn"}),
    (4, "Nhà máy Đà Nẵng được khánh thành tháng 9/2024 với công suất 120.000 tấn.", {"year": 2024, "region": "vn"}),
]


@pytest.fixture
async def ws(pg_sessionmaker):
    """A workspace with one document whose chunks are in the lexical index."""
    async with pg_sessionmaker() as db:
        kb = KnowledgeBase(name="kb")
        db.add(kb)
        await db.flush()
        doc = Document(workspace_id=kb.id, filename="f.pdf", original_filename="report.pdf",
                       file_type="pdf", file_size=1, status=DocumentStatus.INDEXED)
        db.add(doc)
        await db.flush()
        await lx.upsert_chunks(db, kb.id, [
            {
                "id": f"doc_{doc.id}_chunk_{i}",
                "document_id": doc.id,
                "chunk_index": i,
                "content": text,
                "metadata": {"document_id": doc.id, "chunk_index": i, "source": "report.pdf",
                             "page_no": i + 1, **meta},
            }
            for i, text, meta in CHUNKS
        ])
        await db.commit()
        lx.forget_backfill()
        return pg_sessionmaker, kb.id, doc.id


# ---------------------------------------------------------------------------
# Tokenisation
# ---------------------------------------------------------------------------

def test_query_terms_drop_stopwords_keep_codes_and_numbers():
    assert lx.query_terms("What is the price of the Atlas-7 in 2024?") == ["price", "atlas", "7", "2024"]
    assert lx.query_terms("Doanh thu của công ty là bao nhiêu?") == ["doanh", "thu", "công", "ty"]
    assert lx.query_terms("the of and") == []


# ---------------------------------------------------------------------------
# BM25 search
# ---------------------------------------------------------------------------

async def test_exact_code_query_finds_the_right_chunk(ws):
    sf, kb_id, doc_id = ws
    async with sf() as db:
        hits = await lx.search(db, kb_id, "Which lidar kit is LX-220?")
    assert hits[0].chunk_id == f"doc_{doc_id}_chunk_1"
    assert hits[0].metadata["page_no"] == 2


async def test_rare_terms_outweigh_common_ones(ws):
    sf, kb_id, doc_id = ws
    async with sf() as db:
        # "2024" occurs in several chunks (low IDF); "Oslo" in one (high IDF).
        hits = await lx.search(db, kb_id, "2024 Oslo")
    assert hits[0].chunk_id == f"doc_{doc_id}_chunk_0"


async def test_vietnamese_query(ws):
    sf, kb_id, doc_id = ws
    async with sf() as db:
        hits = await lx.search(db, kb_id, "Nhà máy Đà Nẵng khánh thành khi nào?")
    assert hits[0].chunk_id == f"doc_{doc_id}_chunk_4"


async def test_no_match_and_stopword_only_queries_return_nothing(ws):
    sf, kb_id, _ = ws
    async with sf() as db:
        assert await lx.search(db, kb_id, "zebra quantum") == []
        assert await lx.search(db, kb_id, "what is the") == []


@pytest.mark.parametrize("where, expected", [
    ({"region": "vn"}, {3, 4}),
    ({"year": 2023}, {0, 1}),
    ({"year": {"$gte": 2024}}, {2, 3, 4}),
    ({"region": {"$in": ["eu"]}}, {0, 1, 2}),
    ({"region": {"$ne": "eu"}}, {3, 4}),
    ({"$and": [{"region": "eu"}, {"year": 2024}]}, {2}),
    ({"$or": [{"year": 2023}, {"region": "vn"}]}, {0, 1, 3, 4}),
])
async def test_metadata_filters(ws, where, expected):
    sf, kb_id, _ = ws
    async with sf() as db:
        # A query that matches every chunk, so only the filter decides.
        hits = await lx.search(
            db, kb_id,
            "robots oslo atlas revenue company doanh thu nhà máy 2024 2023", top_k=50, where=where,
        )
    assert {h.chunk_index for h in hits} == expected


async def test_upsert_replaces_and_delete_removes(ws):
    sf, kb_id, doc_id = ws
    async with sf() as db:
        await lx.upsert_chunks(db, kb_id, [{
            "id": f"doc_{doc_id}_chunk_1", "document_id": doc_id, "chunk_index": 1,
            "content": "Replaced text about solar panels", "context": "From the 2025 outlook section.",
            "metadata": {"document_id": doc_id},
        }])
        await db.commit()
        assert (await lx.search(db, kb_id, "LX-220")) == []
        hit = (await lx.search(db, kb_id, "outlook solar"))[0]
        assert hit.context == "From the 2025 outlook section."  # context is searchable too
        await lx.delete_document_chunks(db, doc_id)
        await db.commit()
        assert await lx.count_workspace_chunks(db, kb_id) == 0


async def test_backfill_from_vector_store_once(ws):
    sf, kb_id, doc_id = ws

    class FakeCollection:
        calls = 0

        def get(self, include):
            FakeCollection.calls += 1
            return {
                "ids": ["doc_%d_chunk_0" % doc_id, "doc_999_chunk_0"],
                "documents": ["Backfilled chunk about turbines", "orphan"],
                "metadatas": [{"document_id": doc_id, "chunk_index": 0}, {"document_id": 999}],
            }

    class FakeStore:
        collection = FakeCollection()

    async with sf() as db:
        await lx.delete_document_chunks(db, doc_id)
        await db.commit()
        assert await lx.ensure_backfilled(db, kb_id, FakeStore()) == 1  # orphan skipped
        assert await lx.ensure_backfilled(db, kb_id, FakeStore()) == 0  # memoised
        assert FakeCollection.calls == 1
        assert (await lx.search(db, kb_id, "turbines"))[0].chunk_id == f"doc_{doc_id}_chunk_0"


# ---------------------------------------------------------------------------
# Fusion helpers
# ---------------------------------------------------------------------------

def _c(i: int, ctx: str = "") -> EnrichedChunk:
    return EnrichedChunk(content=f"c{i}", chunk_index=i, source_file="f", document_id=1,
                         chunk_id=f"doc_1_chunk_{i}", context=ctx)


def test_rrf_rewards_agreement_between_lists():
    fused = rrf_fuse([[_c(1), _c(2), _c(3)], [_c(3), _c(4), _c(1)]], k=60)
    assert [c.chunk_index for c in fused][:2] == [1, 3]
    assert {c.chunk_index for c in fused} == {1, 2, 3, 4}


def test_rrf_keeps_context_from_any_list():
    fused = rrf_fuse([[_c(1)], [_c(1, ctx="situating context")]])
    assert fused[0].context == "situating context"


def test_rrf_deduplicates_within_single_ranked_list():
    fused = rrf_fuse([[_c(1), _c(1), _c(2)], [_c(2)]], k=60)
    assert [c.chunk_index for c in fused] == [2, 1]


def test_chunk_from_meta_uses_fallback_index_when_none():
    from app.services.deep_retriever import _chunk_from_meta

    chunk = _chunk_from_meta("body", {"chunk_index": None}, "c1", 7)
    assert chunk.chunk_index == 7


def test_chunk_dedup_boilerplate_matches_page_of_and_tren():
    from app.services.chunk_dedup import _is_boilerplate

    assert _is_boilerplate("Page 3 of 10") is True
    assert _is_boilerplate("Trang 3 trên 10") is True
    assert _is_boilerplate("3 / 10") is True


def test_reranker_nonpositive_top_k_returns_empty(monkeypatch):
    from app.services.reranker import RerankerService

    svc = RerankerService(model_name="fake")

    class _FakeModel:
        def predict(self, pairs, batch_size=32):
            import numpy as np

            return np.array([0.9, 0.4][: len(pairs)])

    svc._model = _FakeModel()
    assert svc.rerank("q", ["a", "b"], top_k=0) == []
    assert svc.rerank("q", ["a", "b"], top_k=-1) == []


def test_merge_where_builds_valid_chroma_filters():
    assert _merge_where(None, None) is None
    assert _merge_where({"a": 1}, None) == {"a": 1}
    assert _merge_where({"a": 1, "b": 2}, None) == {"$and": [{"a": 1}, {"b": 2}]}
    assert _merge_where({"a": 1}, [5]) == {"$and": [{"a": 1}, {"document_id": {"$in": [5]}}]}
    assert _merge_where(None, [5]) == {"document_id": {"$in": [5]}}


# ---------------------------------------------------------------------------
# DeepRetriever with fakes for the vector side
# ---------------------------------------------------------------------------

class FakeEmbedder:
    def __init__(self):
        self.batches: list[list[str]] = []

    def embed_query(self, q):
        self.batches.append([q])
        return [0.0]

    def embed_texts(self, qs):
        self.batches.append(list(qs))
        return [[0.0] for _ in qs]


class FakeVectorStore:
    """Returns a fixed ranking; records the ``where`` it was given."""

    def __init__(self, doc_id: int, order: list[int]):
        self.doc_id, self.order = doc_id, order
        self.wheres: list = []
        self.collection = None

    def query(self, query_embedding, n_results, where=None):
        self.wheres.append(where)
        ids = [f"doc_{self.doc_id}_chunk_{i}" for i in self.order][:n_results]
        return {
            "ids": ids,
            "documents": [CHUNKS[i][1] for i in self.order][:n_results],
            "metadatas": [{"document_id": self.doc_id, "chunk_index": i, "page_no": i + 1,
                           "source": "report.pdf"} for i in self.order][:n_results],
            "distances": [0.1] * len(ids),
        }


@dataclass
class _R:
    index: int
    score: float


class KeywordReranker:
    """Scores 1.0 for documents containing ``needle``, else by original order."""

    def __init__(self, needle: str):
        self.needle = needle
        self.seen: list[str] = []

    def rerank(self, query, documents, top_k, min_score):
        self.seen = list(documents)
        scored = [_R(i, 1.0 if self.needle in d else 0.5 - i * 0.01) for i, d in enumerate(documents)]
        return sorted(scored, key=lambda r: r.score, reverse=True)[:top_k]


async def test_hybrid_recovers_chunk_that_vector_search_missed(ws, monkeypatch):
    sf, kb_id, doc_id = ws
    monkeypatch.setattr(settings, "NEXUSRAG_VECTOR_PREFETCH", 3)
    store = FakeVectorStore(doc_id, order=[2, 0, 3])  # never returns chunk 1
    async with sf() as db:
        retriever = DeepRetriever(kb_id, None, store, FakeEmbedder(), db=db,
                                  reranker=KeywordReranker("LX-220"))
        result = await retriever.query("lidar kit LX-220", top_k=2, include_images=False)
        assert result.chunks[0].chunk_index == 1  # only lexical found it

        monkeypatch.setattr(settings, "NEXUSRAG_HYBRID_SEARCH", False)
        vector_only = await retriever.query("lidar kit LX-220", top_k=2, include_images=False)
        assert 1 not in [c.chunk_index for c in vector_only.chunks]


async def test_multi_query_embeds_once_and_searches_every_variant(ws):
    sf, kb_id, doc_id = ws
    embedder = FakeEmbedder()
    store = FakeVectorStore(doc_id, order=[0, 2])
    async with sf() as db:
        retriever = DeepRetriever(kb_id, None, store, embedder, db=db, reranker=KeywordReranker("Đà Nẵng"))
        result = await retriever.query(
            "When did the new plant open?",
            extra_queries=["Nhà máy Đà Nẵng khánh thành", "when did the new plant open?  "],
            top_k=3, include_images=False,
        )
    assert embedder.batches == [["When did the new plant open?", "Nhà máy Đà Nẵng khánh thành"]]
    assert len(store.wheres) == 2  # duplicates removed
    assert result.chunks[0].chunk_index == 4


async def test_filters_reach_both_paths(ws):
    sf, kb_id, doc_id = ws
    store = FakeVectorStore(doc_id, order=[0])
    reranker = KeywordReranker("zzz")
    async with sf() as db:
        retriever = DeepRetriever(kb_id, None, store, FakeEmbedder(), db=db, reranker=reranker)
        result = await retriever.query(
            "doanh thu 2024 nhà máy", top_k=5, include_images=False,
            document_ids=[doc_id], metadata_filter={"region": "vn"},
        )
    assert store.wheres[0] == {"$and": [{"region": "vn"}, {"document_id": {"$in": [doc_id]}}]}
    lexical = {c.chunk_index for c in result.chunks} - {0}  # 0 came from the fake vector store
    assert lexical and lexical <= {3, 4}


async def test_reranker_sees_chunk_context(ws):
    sf, kb_id, doc_id = ws
    async with sf() as db:
        await lx.upsert_chunks(db, kb_id, [{
            "id": f"doc_{doc_id}_chunk_2", "document_id": doc_id, "chunk_index": 2,
            "content": CHUNKS[2][1], "context": "Helios 2024 financial results section.",
            "metadata": {"document_id": doc_id, "chunk_index": 2},
        }])
        await db.commit()
        reranker = KeywordReranker("financial results")
        retriever = DeepRetriever(kb_id, None, FakeVectorStore(doc_id, order=[]), FakeEmbedder(),
                                  db=db, reranker=reranker)
        result = await retriever.query("Helios financial results revenue", top_k=1, include_images=False)
    assert result.chunks[0].chunk_index == 2
    assert result.chunks[0].context.startswith("Helios 2024")
    assert any(s.startswith("Helios 2024 financial results section.\n\n") for s in reranker.seen)


async def test_first_stage_fuses_both_paths_without_reranking(ws, monkeypatch):
    """The suggestion gate checks findability with the first stage alone."""
    sf, kb_id, doc_id = ws
    monkeypatch.setattr(settings, "NEXUSRAG_VECTOR_PREFETCH", 3)
    store = FakeVectorStore(doc_id, order=[2, 0, 3])  # never returns chunk 1

    class NoRerank:
        def rerank(self, *a, **k):
            raise AssertionError("the first stage must not rerank")

    async with sf() as db:
        retriever = DeepRetriever(kb_id, None, store, FakeEmbedder(), db=db, reranker=NoRerank())
        chunks = await retriever.first_stage("lidar kit LX-220", document_ids=[doc_id], limit=4)
    assert 1 in [c.chunk_index for c in chunks]      # found by the keyword path
    assert len(chunks) <= 4
    assert store.wheres[-1] == {"document_id": {"$in": [doc_id]}}
