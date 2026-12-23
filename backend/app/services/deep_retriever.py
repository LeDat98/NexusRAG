"""
Deep Retriever
===============

Hybrid retrieval combining Knowledge Graph (LightRAG) + Vector Search (ChromaDB)
+ Cross-encoder Reranking (bge-reranker-v2-m3).

Pipeline:
  1. KG query  (parallel) → entity/relationship summary
  2. For the question and each alternative phrasing (multi-query):
       vector search (NEXUSRAG_VECTOR_PREFETCH) + BM25 lexical search
       (NEXUSRAG_LEXICAL_PREFETCH, Postgres full-text)
  3. Reciprocal-rank fusion of all ranked lists
  4. Cross-encoder rerank against the original question → top-K
  5. Merge with citations + optional image references
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.document import Document, DocumentImage, DocumentTable
from app.services.embedder import EmbeddingService
from app.services.vector_store import VectorStore
from app.services.knowledge_graph_service import KnowledgeGraphService
from app.services.reranker import RerankerService, get_reranker_service
from app.services.models.parsed_document import (
    Citation,
    DeepRetrievalResult,
    EnrichedChunk,
    ExtractedImage,
    ExtractedTable,
)

logger = logging.getLogger(__name__)


class DeepRetriever:
    """
    Hybrid retriever: KG traversal + vector similarity + cross-encoder reranking.
    """

    def __init__(
        self,
        workspace_id: int,
        kg_service: Optional[KnowledgeGraphService],
        vector_store: VectorStore,
        embedder: EmbeddingService,
        db: Optional[AsyncSession] = None,
        reranker: Optional[RerankerService] = None,
    ):
        self.workspace_id = workspace_id
        self.kg_service = kg_service
        self.vector_store = vector_store
        self.embedder = embedder
        self.db = db
        self.reranker = reranker or get_reranker_service()

    async def query(
        self,
        question: str,
        mode: str = "hybrid",
        top_k: int = 5,
        document_ids: Optional[list[int]] = None,
        include_images: bool = True,
        metadata_filter: dict | None = None,
        extra_queries: Optional[list[str]] = None,
    ) -> DeepRetrievalResult:
        """
        Execute hybrid retrieval with reranking.

        Flow:
          1. [parallel] KG query + vector over-fetch for every query variant
          2. BM25 lexical search for every query variant (hybrid mode)
          3. Reciprocal-rank fusion → cross-encoder rerank → final top_k
          4. Optionally find related images from chunk pages
          5. Assemble structured context for LLM

        Args:
            question: Natural language query (reranking is done against it)
            mode: "hybrid" (default), "naive", "local", "global", "vector_only"
            top_k: Number of final chunks to return (after reranking)
            document_ids: Optional filter to specific documents
            include_images: Whether to find related images
            metadata_filter: Chroma-style ``where`` filter (applied to both paths)
            extra_queries: Alternative phrasings searched in addition to ``question``

        Returns:
            DeepRetrievalResult with chunks, citations, context, and optional images
        """
        queries = _dedupe_queries([question, *(extra_queries or [])])
        where = _merge_where(metadata_filter, document_ids)

        # Run KG and vector search in parallel
        kg_task = None
        # The knowledge graph merges entities across every document of the
        # workspace and cannot be filtered per document, so a document-scoped
        # query (a user's selection or an access-control scope) skips it.
        if self.kg_service and mode != "vector_only" and not document_ids:
            kg_task = asyncio.create_task(
                self._kg_query(question, mode)
            )

        # Over-fetch from vector DB for reranking
        prefetch_k = max(settings.NEXUSRAG_VECTOR_PREFETCH, top_k * 3)
        vector_task = asyncio.create_task(
            asyncio.to_thread(self._vector_queries, queries, prefetch_k, where)
        )

        ranked_lists: list[list[EnrichedChunk]] = []
        use_lexical = settings.NEXUSRAG_HYBRID_SEARCH and self.db is not None and mode != "vector_only"
        if use_lexical:
            try:
                ranked_lists.extend(await self._lexical_queries(queries, where))
            except Exception as e:
                logger.warning(f"Lexical search failed, continuing with vector only: {e}")

        ranked_lists = (await vector_task) + ranked_lists

        # Await KG
        kg_summary = ""
        if kg_task:
            try:
                kg_summary = await kg_task
            except Exception as e:
                logger.warning(f"KG query failed, continuing with vector only: {e}")

        fused = rrf_fuse(ranked_lists, k=settings.NEXUSRAG_RRF_K)
        candidates = fused[: max(prefetch_k, settings.NEXUSRAG_LEXICAL_PREFETCH)]
        raw_citations = [_citation_for(c) for c in candidates]
        if len(ranked_lists) > 1:
            logger.info(
                f"Fused {len(ranked_lists)} ranked lists ({len(queries)} queries) "
                f"→ {len(fused)} unique chunks"
            )

        # Rerank: cross-encoder scoring for precision
        chunks, citations = await asyncio.to_thread(
            self._rerank_chunks, question, candidates, raw_citations, top_k
        )

        # Find related images and tables (sequential: one AsyncSession)
        image_refs = []
        table_refs = []
        if include_images and self.db and chunks:
            page_nos = {(c.document_id, c.page_no) for c in chunks if c.page_no > 0}
            if page_nos:
                image_refs = await self._find_related_images(page_nos)
                table_refs = await self._find_related_tables(page_nos)

        # Assemble context
        context = self._assemble_context(chunks, citations, kg_summary, image_refs, table_refs)

        return DeepRetrievalResult(
            chunks=chunks,
            citations=citations,
            context=context,
            query=question,
            mode=mode,
            knowledge_graph_summary=kg_summary,
            image_refs=image_refs,
            table_refs=table_refs,
        )

    def _vector_queries(
        self,
        queries: list[str],
        top_k: int,
        where: dict | None,
    ) -> list[list[EnrichedChunk]]:
        """One ranked vector-search list per query (queries embedded in one batch)."""
        embeddings = (
            self.embedder.embed_texts(queries) if len(queries) > 1
            else [self.embedder.embed_query(queries[0])]
        )
        lists = []
        for emb in embeddings:
            results = self.vector_store.query(query_embedding=emb, n_results=top_k, where=where)
            ids = results.get("ids") or []
            metas = results.get("metadatas") or []
            lists.append([
                _chunk_from_meta(
                    doc_text,
                    metas[i] if i < len(metas) else {},
                    ids[i] if i < len(ids) else "",
                    i,
                )
                for i, doc_text in enumerate(results.get("documents", []))
            ])
        return lists

    async def _lexical_queries(
        self,
        queries: list[str],
        where: dict | None,
    ) -> list[list[EnrichedChunk]]:
        from app.services import lexical_search

        await lexical_search.ensure_backfilled(self.db, self.workspace_id, self.vector_store)
        lists = []
        for q in queries:
            hits = await lexical_search.search(
                self.db, self.workspace_id, q,
                top_k=settings.NEXUSRAG_LEXICAL_PREFETCH, where=where,
            )
            lists.append([
                _chunk_from_meta(
                    h.content,
                    {**h.metadata, "chunk_context": h.context or h.metadata.get("chunk_context", "")},
                    h.chunk_id,
                    h.chunk_index,
                )
                for h in hits
            ])
        return lists

    async def _kg_query(self, question: str, mode: str) -> str:
        """Get raw KG context (entities + relationships) relevant to the question.

        Uses factual graph data instead of LLM-generated narrative to avoid
        hallucination from LightRAG's aquery().
        """
        if not self.kg_service:
            return ""
        try:
            return await asyncio.wait_for(
                self.kg_service.get_relevant_context(question),
                timeout=settings.NEXUSRAG_KG_QUERY_TIMEOUT,
            )
        except asyncio.TimeoutError:
            logger.warning("KG raw context retrieval timed out")
            return ""
        except Exception as e:
            logger.warning(f"KG raw context failed: {e}")
            return ""

    def _vector_query(
        self,
        question: str,
        top_k: int,
        document_ids: Optional[list[int]],
        metadata_filter: dict | None = None,
    ) -> tuple[list[EnrichedChunk], list[Citation]]:
        """Synchronous single-query vector search (kept for callers of the old API)."""
        chunks = self._vector_queries(
            [question], top_k, _merge_where(metadata_filter, document_ids)
        )[0]
        return chunks, [_citation_for(c) for c in chunks]

    async def first_stage(
        self,
        question: str,
        document_ids: Optional[list[int]] = None,
        limit: int = 10,
    ) -> list[EnrichedChunk]:
        """Fused vector + keyword candidates for ``question``, before reranking
        and without the knowledge graph: the chunks the reranker would see.

        Used to check cheaply whether a question can be found at all
        (``app.services.suggestions``)."""
        where = _merge_where(None, document_ids)
        prefetch_k = max(settings.NEXUSRAG_VECTOR_PREFETCH, limit)
        ranked_lists = await asyncio.to_thread(self._vector_queries, [question], prefetch_k, where)
        if settings.NEXUSRAG_HYBRID_SEARCH and self.db is not None:
            try:
                ranked_lists = ranked_lists + await self._lexical_queries([question], where)
            except Exception as e:
                logger.warning(f"Lexical search failed, continuing with vector only: {e}")
        return rrf_fuse(ranked_lists, k=settings.NEXUSRAG_RRF_K)[:limit]

    def _rerank_chunks(
        self,
        question: str,
        chunks: list[EnrichedChunk],
        citations: list[Citation],
        top_k: int,
    ) -> tuple[list[EnrichedChunk], list[Citation]]:
        """
        Cross-encoder reranking: score each (query, chunk) pair jointly,
        then filter by relevance threshold and return top_k.
        """
        if not chunks:
            return [], []

        # Extract texts for reranking (with the chunk's situating context, if any)
        doc_texts = [f"{c.context}\n\n{c.content}" if c.context else c.content for c in chunks]

        reranked = self.reranker.rerank(
            query=question,
            documents=doc_texts,
            top_k=top_k,
            min_score=settings.NEXUSRAG_MIN_RELEVANCE_SCORE,
        )

        if not reranked:
            # Fallback: if reranker filtered everything, keep top 3 by original order
            logger.warning(
                f"Reranker filtered all {len(chunks)} chunks below threshold "
                f"{settings.NEXUSRAG_MIN_RELEVANCE_SCORE}, falling back to top 3"
            )
            return chunks[:min(3, len(chunks))], citations[:min(3, len(citations))]

        # Map reranked results back to original chunks/citations
        reranked_chunks = [chunks[r.index] for r in reranked]
        reranked_citations = [citations[r.index] for r in reranked]

        logger.info(
            f"Reranked {len(chunks)} → {len(reranked)} chunks "
            f"(scores: {reranked[0].score:.3f} → {reranked[-1].score:.3f})"
        )

        return reranked_chunks, reranked_citations

    async def _find_related_images(
        self,
        page_refs: set[tuple[int, int]],  # (document_id, page_no)
    ) -> list[ExtractedImage]:
        """Find images on the exact same pages as retrieved chunks."""
        if not self.db:
            return []

        images = []
        for doc_id, page_no in page_refs:
            result = await self.db.execute(
                select(DocumentImage).where(
                    DocumentImage.document_id == doc_id,
                    DocumentImage.page_no == page_no,
                )
            )
            for img in result.scalars().all():
                images.append(ExtractedImage(
                    image_id=img.image_id,
                    document_id=img.document_id,
                    page_no=img.page_no,
                    file_path=img.file_path,
                    caption=img.caption,
                    width=img.width,
                    height=img.height,
                    mime_type=img.mime_type,
                ))

        # Deduplicate by image_id
        seen = set()
        unique = []
        for img in images:
            if img.image_id not in seen:
                seen.add(img.image_id)
                unique.append(img)

        return unique

    async def _find_related_tables(
        self,
        page_refs: set[tuple[int, int]],
    ) -> list[ExtractedTable]:
        """Find tables on the exact same pages as retrieved chunks."""
        if not self.db:
            return []

        tables = []
        for doc_id, page_no in page_refs:
            result = await self.db.execute(
                select(DocumentTable).where(
                    DocumentTable.document_id == doc_id,
                    DocumentTable.page_no == page_no,
                )
            )
            for tbl in result.scalars().all():
                tables.append(ExtractedTable(
                    table_id=tbl.table_id,
                    document_id=tbl.document_id,
                    page_no=tbl.page_no,
                    content_markdown=tbl.content_markdown,
                    caption=tbl.caption,
                    num_rows=tbl.num_rows,
                    num_cols=tbl.num_cols,
                ))

        # Deduplicate by table_id
        seen = set()
        unique = []
        for tbl in tables:
            if tbl.table_id not in seen:
                seen.add(tbl.table_id)
                unique.append(tbl)

        return unique

    @staticmethod
    def _assemble_context(
        chunks: list[EnrichedChunk],
        citations: list[Citation],
        kg_summary: str,
        image_refs: list[ExtractedImage],
        table_refs: list[ExtractedTable] | None = None,
    ) -> str:
        """Assemble a structured context string for the LLM."""
        parts = []

        # KG insights
        if kg_summary:
            parts.append("## Knowledge Graph Insights")
            parts.append(kg_summary)
            parts.append("")

        # Retrieved chunks with citations
        if chunks:
            parts.append("## Retrieved Document Sections")
            for i, (chunk, citation) in enumerate(zip(chunks, citations)):
                parts.append(f"### [{i + 1}] {citation.format()}")
                parts.append(chunk.content)
                parts.append("")

        # Available images
        if image_refs:
            parts.append("## Available Document Images")
            for img in image_refs:
                caption_str = f': "{img.caption}"' if img.caption else ""
                parts.append(
                    f"- Image p.{img.page_no}{caption_str} (id: {img.image_id})"
                )
            parts.append("")

        # Available tables
        if table_refs:
            parts.append("## Available Document Tables")
            for tbl in table_refs:
                caption_str = f': "{tbl.caption}"' if tbl.caption else ""
                parts.append(
                    f"- Table p.{tbl.page_no} ({tbl.num_rows}x{tbl.num_cols}){caption_str}"
                )
            parts.append("")

        if not parts:
            return "No relevant documents found for this query."

        return "\n".join(parts)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def rrf_fuse(ranked_lists: list[list[EnrichedChunk]], k: int = 60) -> list[EnrichedChunk]:
    """Reciprocal-rank fusion: score(chunk) = sum over lists of 1 / (k + rank)."""
    scores: dict[str, float] = {}
    first_seen: dict[str, EnrichedChunk] = {}
    for ranked in ranked_lists:
        seen_in_list: set[str] = set()
        for rank, chunk in enumerate(ranked, start=1):
            key = chunk.chunk_id or f"doc_{chunk.document_id}_chunk_{chunk.chunk_index}"
            if key in seen_in_list:
                continue
            seen_in_list.add(key)
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank)
            existing = first_seen.get(key)
            if existing is None:
                first_seen[key] = chunk
            elif not existing.context and chunk.context:
                existing.context = chunk.context
    order = sorted(scores, key=lambda key: scores[key], reverse=True)
    return [first_seen[key] for key in order]


def _dedupe_queries(queries: list[str]) -> list[str]:
    seen: dict[str, str] = {}
    for q in queries:
        q = (q or "").strip()
        if q and q.lower() not in seen:
            seen[q.lower()] = q
    out = list(seen.values()) or [""]
    return out[: max(1, settings.NEXUSRAG_MAX_QUERY_VARIANTS)]


def _normalize_where(where: dict | None) -> dict:
    """Chroma rejects several top-level conditions without an explicit ``$and``."""
    if not where:
        return {}
    if len(where) > 1:
        return {"$and": [{k: v} for k, v in where.items()]}
    return dict(where)


def _merge_where(metadata_filter: dict | None, document_ids: Optional[list[int]]) -> dict | None:
    where = _normalize_where(metadata_filter)
    if document_ids:
        doc_clause = {"document_id": {"$in": list(document_ids)}}
        where = {"$and": [where, doc_clause]} if where else doc_clause
    return where or None


def _split(value, sep: str) -> list[str]:
    if not value or not isinstance(value, str):
        return []
    return [v for v in value.split(sep) if v]


def _chunk_from_meta(text: str, meta: dict, chunk_id: str, fallback_index: int) -> EnrichedChunk:
    raw_doc_id = meta.get("document_id")
    document_id = int(raw_doc_id) if raw_doc_id is not None else 0
    raw_chunk_idx = meta.get("chunk_index")
    chunk_index = int(raw_chunk_idx) if raw_chunk_idx is not None else fallback_index
    raw_page_no = meta.get("page_no")
    page_no = int(raw_page_no) if raw_page_no is not None else 0
    return EnrichedChunk(
        content=text,
        chunk_index=chunk_index,
        source_file=meta.get("source", ""),
        document_id=document_id,
        page_no=page_no,
        heading_path=_split(meta.get("heading_path", ""), " > "),
        image_refs=_split(meta.get("image_ids", ""), "|"),
        table_refs=_split(meta.get("table_ids", ""), "|"),
        has_table=bool(meta.get("has_table", False)),
        has_code=bool(meta.get("has_code", False)),
        context=meta.get("chunk_context") or "",
        chunk_id=chunk_id or f"doc_{document_id}_chunk_{chunk_index}",
    )


def _citation_for(chunk: EnrichedChunk) -> Citation:
    return Citation(
        source_file=chunk.source_file or "Unknown",
        document_id=chunk.document_id,
        page_no=chunk.page_no,
        heading_path=chunk.heading_path,
    )
