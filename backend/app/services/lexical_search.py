"""
Lexical search (BM25) over the ``document_chunks`` table
=========================================================

Vector search misses exact tokens: product codes ("Atlas-7"), names, numbers,
rare acronyms. This module finds candidate chunks with Postgres full-text
search (``tsvector`` + GIN index, ``simple`` configuration so it works for any
language, Vietnamese included) and scores them with Okapi BM25, using
workspace-level document frequencies so rare terms weigh more than common ones.

It also translates Chroma-style ``where`` filters to SQL so the same metadata
filter applies to both retrieval paths.
"""
from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from sqlalchemy import and_, delete, false, func, not_, or_, select, true
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document_chunk import DocumentChunk

logger = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)
_MAX_QUERY_TERMS = 16
_CANDIDATE_LIMIT = 400
_BM25_K1 = 1.2
_BM25_B = 0.75

# Very common English / Vietnamese function words. The ``simple`` text-search
# configuration has no stop list, so these would otherwise match everything.
_STOPWORDS = frozenset("""
a an and are as at be been but by can could did do does for from had has have how i if in into is it
its me my no not of on or our so than that the their them then there these they this those to was we
were what when where which who whom why will with would you your about after before between during
other over same such through under up very all any each few more most some only own just also
là và của có các những được cho với trong này đó một không thì mà để khi như về từ theo trên tại
đã sẽ đang hay hoặc nào gì bao nhiêu ai sao vì nên cũng rất nhiều lại ra vào đến bị do còn
""".split())


def tokenize(text_: str) -> list[str]:
    return [t for t in _TOKEN_RE.findall(text_.lower()) if t]


def query_terms(question: str) -> list[str]:
    """Distinct, meaningful query terms in order of appearance."""
    seen: dict[str, None] = {}
    for tok in tokenize(question):
        if tok in _STOPWORDS:
            continue
        if len(tok) < 2 and not tok.isdigit():
            continue
        seen.setdefault(tok, None)
    return list(seen)[:_MAX_QUERY_TERMS]


@dataclass
class LexicalHit:
    chunk_id: str
    document_id: int
    chunk_index: int
    content: str
    context: str | None
    metadata: dict
    score: float


# ----------------------------------------------------------------------
# Metadata filters (Chroma ``where`` syntax → SQL)
# ----------------------------------------------------------------------

def _field_condition(key: str, cond: Any):
    field = DocumentChunk.meta[key]
    if not isinstance(cond, dict):
        cond = {"$eq": cond}
    clauses = []
    for op, value in cond.items():
        if op in ("$in", "$nin"):
            values = list(value or [])
            if not values:
                clauses.append(false() if op == "$in" else true())
                continue
            expr = or_(*(_compare(field, "$eq", v) for v in values))
            clauses.append(expr if op == "$in" else not_(expr))
        else:
            clauses.append(_compare(field, op, value))
    return and_(*clauses) if clauses else true()


def _compare(field, op: str, value: Any):
    if isinstance(value, bool):
        lhs, rhs = field.as_boolean(), value
    elif isinstance(value, (int, float)):
        # Only cast when the stored value is a JSON number, so text never errors.
        number = func.jsonb_typeof(field) == "number"
        lhs, rhs = field.as_float(), float(value)
        return and_(number, _apply(lhs, op, rhs))
    else:
        lhs, rhs = field.as_string(), str(value)
    return _apply(lhs, op, rhs)


def _apply(lhs, op: str, rhs):
    if op == "$eq":
        return lhs == rhs
    if op == "$ne":
        return lhs != rhs
    if op == "$gt":
        return lhs > rhs
    if op == "$gte":
        return lhs >= rhs
    if op == "$lt":
        return lhs < rhs
    if op == "$lte":
        return lhs <= rhs
    raise ValueError(f"Unsupported metadata filter operator: {op}")


def where_to_sql(where: dict | None):
    """Translate a Chroma ``where`` dict into a SQLAlchemy condition."""
    if not where:
        return true()
    clauses = []
    for key, cond in where.items():
        if key == "$and":
            clauses.append(and_(*(where_to_sql(c) for c in cond)))
        elif key == "$or":
            clauses.append(or_(*(where_to_sql(c) for c in cond)))
        else:
            clauses.append(_field_condition(key, cond))
    return and_(*clauses)


# ----------------------------------------------------------------------
# Writes
# ----------------------------------------------------------------------

async def upsert_chunks(
    db: AsyncSession,
    workspace_id: int,
    rows: Sequence[dict],
) -> None:
    """Insert or replace chunks. Each row: id, document_id, chunk_index, content, context, metadata."""
    if not rows:
        return
    values = [
        {
            "id": r["id"],
            "document_id": r["document_id"],
            "workspace_id": workspace_id,
            "chunk_index": r["chunk_index"],
            "content": r["content"],
            "context": r.get("context") or None,
            "meta": r.get("metadata") or {},
        }
        for r in rows
    ]
    for start in range(0, len(values), 500):
        batch = values[start:start + 500]
        stmt = pg_insert(DocumentChunk).values(batch)
        stmt = stmt.on_conflict_do_update(
            index_elements=[DocumentChunk.id],
            set_={
                "content": stmt.excluded.content,
                "context": stmt.excluded.context,
                "metadata": stmt.excluded.metadata,
                "chunk_index": stmt.excluded.chunk_index,
            },
        )
        await db.execute(stmt)


async def delete_document_chunks(db: AsyncSession, document_id: int) -> None:
    await db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document_id))


async def count_workspace_chunks(db: AsyncSession, workspace_id: int) -> int:
    return (
        await db.execute(
            select(func.count()).select_from(DocumentChunk).where(DocumentChunk.workspace_id == workspace_id)
        )
    ).scalar_one()


# ----------------------------------------------------------------------
# Search
# ----------------------------------------------------------------------

def _bm25(
    terms: list[str],
    doc_tokens: list[str],
    df: dict[str, int],
    n_docs: int,
    avgdl: float,
) -> float:
    """Okapi BM25. Document length is measured in distinct terms, the unit of
    Postgres' ``length(tsvector)`` used for ``avgdl``."""
    if not doc_tokens:
        return 0.0
    tf: dict[str, int] = {}
    wanted = set(terms)
    for tok in doc_tokens:
        if tok in wanted:
            tf[tok] = tf.get(tok, 0) + 1
    dl = len(set(doc_tokens))
    score = 0.0
    for t in terms:
        f = tf.get(t)
        if not f:
            continue
        n_t = max(df.get(t, 0), 1)
        idf = math.log(1 + (n_docs - n_t + 0.5) / (n_t + 0.5))
        score += idf * f * (_BM25_K1 + 1) / (f + _BM25_K1 * (1 - _BM25_B + _BM25_B * dl / max(avgdl, 1.0)))
    return score


async def search(
    db: AsyncSession,
    workspace_id: int,
    question: str,
    top_k: int = 20,
    where: dict | None = None,
) -> list[LexicalHit]:
    """Top ``top_k`` chunks of the workspace by BM25 for ``question``."""
    terms = query_terms(question)
    if not terms:
        return []

    # Workspace statistics: chunk count, average length, document frequency per term.
    df_cols = [
        func.count().filter(DocumentChunk.tsv.op("@@")(func.to_tsquery("simple", t))).label(f"df{i}")
        for i, t in enumerate(terms)
    ]
    stats = (
        await db.execute(
            select(
                func.count().label("n"),
                func.coalesce(func.avg(func.length(DocumentChunk.tsv)), 0).label("avgdl"),
                *df_cols,
            ).where(DocumentChunk.workspace_id == workspace_id)
        )
    ).one()
    n_docs = stats.n
    if not n_docs:
        return []
    df = {t: getattr(stats, f"df{i}") for i, t in enumerate(terms)}
    if not any(df.values()):
        return []

    or_query = " | ".join(t for t in terms if df[t])
    rows = (
        await db.execute(
            select(
                DocumentChunk.id,
                DocumentChunk.document_id,
                DocumentChunk.chunk_index,
                DocumentChunk.content,
                DocumentChunk.context,
                DocumentChunk.meta,
            )
            .where(
                DocumentChunk.workspace_id == workspace_id,
                DocumentChunk.tsv.op("@@")(func.to_tsquery("simple", or_query)),
                where_to_sql(where),
            )
            .order_by(func.ts_rank_cd(DocumentChunk.tsv, func.to_tsquery("simple", or_query)).desc())
            .limit(_CANDIDATE_LIMIT)
        )
    ).all()

    avgdl = float(stats.avgdl) or 1.0
    hits = []
    for r in rows:
        score = _bm25(terms, tokenize(f"{r.context or ''} {r.content}"), df, n_docs, avgdl)
        hits.append(LexicalHit(
            chunk_id=r.id,
            document_id=r.document_id,
            chunk_index=r.chunk_index,
            content=r.content,
            context=r.context,
            metadata=dict(r.meta or {}),
            score=score,
        ))
    hits.sort(key=lambda h: h.score, reverse=True)
    return hits[:top_k]


# ----------------------------------------------------------------------
# Backfill (documents indexed before this table existed)
# ----------------------------------------------------------------------

_backfilled: set[int] = set()


async def ensure_backfilled(db: AsyncSession, workspace_id: int, vector_store) -> int:
    """Copy a workspace's chunks from the vector store once if the table has none."""
    if workspace_id in _backfilled:
        return 0
    if await count_workspace_chunks(db, workspace_id):
        _backfilled.add(workspace_id)
        return 0
    try:
        import asyncio
        data = await asyncio.to_thread(
            lambda: vector_store.collection.get(include=["documents", "metadatas"])
        )
    except Exception as e:
        logger.warning("Lexical backfill for workspace %s skipped: %s", workspace_id, e)
        return 0
    rows = _rows_from_vector_store(data)
    if rows:
        from app.models.document import Document
        existing = set(
            (await db.execute(
                select(Document.id).where(Document.workspace_id == workspace_id)
            )).scalars()
        )
        rows = [r for r in rows if r["document_id"] in existing]
        await upsert_chunks(db, workspace_id, rows)
        await db.commit()
        logger.info("Backfilled %d chunks into lexical index for workspace %s", len(rows), workspace_id)
    _backfilled.add(workspace_id)
    return len(rows)


def _rows_from_vector_store(data: dict) -> list[dict]:
    rows = []
    ids: Iterable[str] = data.get("ids") or []
    docs = data.get("documents") or []
    metas = data.get("metadatas") or []
    for i, cid in enumerate(ids):
        meta = dict(metas[i] or {}) if i < len(metas) else {}
        try:
            document_id = int(meta.get("document_id", 0))
        except (TypeError, ValueError):
            continue
        if not document_id:
            continue
        rows.append({
            "id": cid,
            "document_id": document_id,
            "chunk_index": int(meta.get("chunk_index", i) or 0),
            "content": docs[i] if i < len(docs) else "",
            "context": meta.get("chunk_context") or None,
            "metadata": meta,
        })
    return rows


def forget_backfill(workspace_id: int | None = None) -> None:
    if workspace_id is None:
        _backfilled.clear()
    else:
        _backfilled.discard(workspace_id)


__all__ = [
    "LexicalHit",
    "count_workspace_chunks",
    "delete_document_chunks",
    "ensure_backfilled",
    "forget_backfill",
    "query_terms",
    "search",
    "tokenize",
    "upsert_chunks",
    "where_to_sql",
]
