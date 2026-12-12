"""
Grounded question suggestions (app.services.suggestions).

* ``GET /rag/chat/{ws}/messages/{message_id}/suggestions``: follow-up
  questions for one of the caller's answers. Generated on first request
  (after the answer has finished streaming), then stored on the message.
* ``GET /rag/chat/{ws}/suggestions/starters``: first questions for an empty
  chat, cached per set of readable documents.

Both use only documents the caller may read, count towards the workspace
budget (``kind="suggestions"``) and return an empty list when nothing passes
the gate. Never a generic filler question.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, get_principal
from app.core.authz import require_workspace, visible_document_ids
from app.core.config import settings
from app.core.deps import get_db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/rag", tags=["rag"])

STARTER_TTL = timedelta(days=30)


async def _readable_docs(db: AsyncSession, principal: Principal, workspace_id: int):
    """Indexed documents the caller may read: [(id, name, updated_at)]."""
    from app.models.document import Document, DocumentStatus
    from app.services.document_names import derive_display_name

    visible = await visible_document_ids(db, principal, workspace_id)
    q = select(Document.id, Document.display_name, Document.original_filename, Document.updated_at).where(
        Document.workspace_id == workspace_id, Document.status == DocumentStatus.INDEXED)
    if visible is not None:
        q = q.where(Document.id.in_(visible or [-1]))
    rows = (await db.execute(q.order_by(Document.updated_at.desc()))).all()
    return [(r.id, r.display_name or derive_display_name(r.original_filename), r.updated_at) for r in rows]


async def _charge(db: AsyncSession, principal: Principal, workspace_id: int, usage) -> None:
    from app.services.budget import record_usage
    from app.services.llm.usage import usage_to_dict

    try:
        await record_usage(db, principal, workspace_id, "suggestions", usage_to_dict(usage))
    except Exception as e:  # accounting never blocks the result
        logger.warning("Could not record suggestion usage: %s", e)


@router.get("/chat/{workspace_id}/messages/{message_id}/suggestions")
async def message_suggestions(
    workspace_id: int,
    message_id: str,
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    from app.api.rag import _own_messages
    from app.models.chat_message import ChatMessage
    from app.services import suggestions as sg
    from app.services.budget import enforce_budget
    from app.services.llm import get_chat_provider
    from app.services.llm.usage import track_usage

    kb = await require_workspace(db, principal, workspace_id, "viewer")

    async def load():
        return (await db.execute(select(ChatMessage).where(
            ChatMessage.workspace_id == workspace_id, ChatMessage.message_id == message_id,
            _own_messages(ChatMessage, principal)))).scalar_one_or_none()

    row = await load()
    if row is None or row.role != "assistant":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Message not found")
    if row.suggestions is not None:
        return {"message_id": message_id, "suggestions": row.suggestions.get("items", [])}
    if not settings.NEXUSRAG_SUGGESTIONS:
        return {"message_id": message_id, "suggestions": []}

    async with sg.lock_for(f"m:{workspace_id}:{message_id}"):
        await db.refresh(row)
        if row.suggestions is not None:
            return {"message_id": message_id, "suggestions": row.suggestions.get("items", [])}
        await enforce_budget(db, principal, kb)

        # the question this message answers, and what was asked before in the chat
        prior = (await db.execute(select(ChatMessage.role, ChatMessage.content).where(
            ChatMessage.workspace_id == workspace_id, ChatMessage.chat_id == row.chat_id,
            _own_messages(ChatMessage, principal), ChatMessage.id < row.id,
        ).order_by(ChatMessage.id.desc()).limit(20))).all()
        asked = [r.content for r in prior if r.role == "user"]
        question = asked[0] if asked else ""

        docs = await _readable_docs(db, principal, workspace_id)
        names = {d: n for d, n, _ in docs}
        passages = sg.passages_from_sources(row.sources or [], names, set(names))
        retrieve = sg.make_retriever(db, workspace_id, list(names))
        score, min_score = sg.make_scorer()
        with track_usage() as usage:
            result = await sg.followups(get_chat_provider(kb), retrieve, question=question,
                                        answer=row.content or "", passages=passages, asked=asked[1:],
                                        score=score, min_score=min_score)
        if not result.failed:   # a failed call is tried again on the next request
            row.suggestions = result.to_json()
            await db.commit()
        await _charge(db, principal, workspace_id, usage)
        await db.commit()
        logger.info("Suggestions for %s%s: %d/%d kept, rejected %s", message_id,
                    " (generation failed)" if result.failed else "", len(result.items),
                    result.candidates, result.rejected)
        return {"message_id": message_id, "suggestions": result.items}


@router.get("/chat/{workspace_id}/suggestions/starters")
async def starter_suggestions(
    workspace_id: int,
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    from app.models.document_chunk import DocumentChunk
    from app.models.suggestion_set import SuggestionSet
    from app.services import suggestions as sg
    from app.services.budget import enforce_budget
    from app.services.llm import get_chat_provider
    from app.services.llm.usage import track_usage

    kb = await require_workspace(db, principal, workspace_id, "viewer")
    docs = await _readable_docs(db, principal, workspace_id)
    if not docs or not settings.NEXUSRAG_SUGGESTIONS:
        return {"suggestions": []}
    key = sg.docs_fingerprint((d, ts.isoformat() if ts else "") for d, _, ts in docs)

    async def cached():
        return (await db.execute(select(SuggestionSet).where(
            SuggestionSet.workspace_id == workspace_id, SuggestionSet.kind == "starters",
            SuggestionSet.scope_key == key))).scalar_one_or_none()

    hit = await cached()
    if hit is not None:
        return {"suggestions": hit.data.get("items", [])}

    async with sg.lock_for(f"s:{workspace_id}:{key}"):
        hit = await cached()
        if hit is not None:
            return {"suggestions": hit.data.get("items", [])}
        await enforce_budget(db, principal, kb)

        names = {d: n for d, n, _ in docs}
        recent = list(names)[:6]
        rows = (await db.execute(select(DocumentChunk.document_id, DocumentChunk.chunk_index, DocumentChunk.content)
                                 .where(DocumentChunk.document_id.in_(recent))
                                 .order_by(DocumentChunk.document_id, DocumentChunk.chunk_index))).all()
        by_doc: dict[int, list[tuple[int, str]]] = {}
        for r in rows:
            by_doc.setdefault(r.document_id, []).append((r.chunk_index, r.content or ""))
        passages = sg.sample_passages({d: by_doc[d] for d in recent if d in by_doc}, names)
        retrieve = sg.make_retriever(db, workspace_id, list(names))
        score, min_score = sg.make_scorer()
        with track_usage() as usage:
            result = await sg.starters(get_chat_provider(kb), retrieve, passages=passages,
                                       score=score, min_score=min_score)

        if not result.failed:   # a failed call is tried again on the next request
            await db.execute(delete(SuggestionSet).where(
                SuggestionSet.workspace_id == workspace_id, SuggestionSet.kind == "starters",
                SuggestionSet.created_at < datetime.utcnow() - STARTER_TTL))
            db.add(SuggestionSet(workspace_id=workspace_id, kind="starters", scope_key=key,
                                 data=result.to_json()))
            await db.commit()
        await _charge(db, principal, workspace_id, usage)
        await db.commit()
        logger.info("Starters for workspace %d: %d/%d kept, rejected %s", workspace_id, len(result.items),
                    result.candidates, result.rejected)
        return {"suggestions": result.items}
