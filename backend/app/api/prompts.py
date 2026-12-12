"""
Prompt library (F2, app.services.prompt_library).

* ``GET    /rag/chat/{ws}/prompts``: the caller's saved prompts for this
  workspace (and those saved for all workspaces), and their most frequent
  questions here. Reading also logs and groups the questions asked since
  the last read (``frequent=false`` skips that).
* ``POST   /rag/chat/{ws}/prompts``: save a prompt (the same text saved
  twice returns the first one).
* ``PATCH  /rag/chat/{ws}/prompts/{id}``, ``DELETE ...``: edit, delete.
* ``POST   /rag/chat/{ws}/prompts/{id}/use``: count a use (orders the list).
* ``POST   /rag/chat/{ws}/prompts/frequent/{group}/forget``: drop a
  question from the frequent list.

Everything is private to the caller. Grouping questions costs one short
model call per new question that has look-alikes; it counts towards the
workspace budget (``kind="prompt_library"``) and is skipped, never guessed,
when the budget is used up or the call fails.
"""
from __future__ import annotations

import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, get_principal
from app.core.authz import require_workspace
from app.core.config import settings
from app.core.deps import get_db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/rag", tags=["prompts"])

MAX_SAVED = 500


class PromptIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    title: str | None = Field(default=None, max_length=120)
    all_workspaces: bool = False


class PromptPatch(BaseModel):
    text: str | None = Field(default=None, min_length=1, max_length=4000)
    title: str | None = Field(default=None, max_length=120)
    all_workspaces: bool | None = None


def _prompt_dict(p) -> dict:
    return {"id": p.id, "text": p.text, "title": p.title, "all_workspaces": p.workspace_id is None,
            "use_count": p.use_count, "last_used_at": p.last_used_at.isoformat() if p.last_used_at else None,
            "created_at": p.created_at.isoformat() if p.created_at else None}


def _visible(workspace_id: int, principal: Principal):
    from app.models.prompt_library import SavedPrompt
    from app.services.prompt_library import own

    return (own(SavedPrompt, principal.user_id),
            or_(SavedPrompt.workspace_id == workspace_id, SavedPrompt.workspace_id.is_(None)))


async def _get_prompt(db: AsyncSession, principal: Principal, workspace_id: int, prompt_id: int):
    from app.models.prompt_library import SavedPrompt

    p = (await db.execute(select(SavedPrompt).where(
        SavedPrompt.id == prompt_id, *_visible(workspace_id, principal)))).scalar_one_or_none()
    if p is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Prompt not found")
    return p


async def _group_new_questions(db: AsyncSession, principal: Principal, kb, workspace_id: int):
    """Log and group the questions asked since the last read."""
    from app.services import prompt_library as pl
    from app.services import suggestions as sg
    from app.services.budget import budget_status, record_usage
    from app.services.llm import get_chat_provider
    from app.services.llm.usage import track_usage, usage_to_dict

    async with sg.lock_for(f"q:{principal.user_id}:{workspace_id}"):
        verify = None
        try:
            st = await budget_status(db, principal, kb)
            if not st.exceeded:
                verify = pl.model_verifier(get_chat_provider(kb))
        except Exception as e:   # no provider: only exact repeats are grouped
            logger.warning("Question grouping without a model: %s", e)
        with track_usage() as usage:
            res = await pl.log_questions(db, principal.user_id, workspace_id, verify,
                                         time_budget=pl.GROUP_TIME_BUDGET_S)
        if res.grouped_by_model:
            try:
                await record_usage(db, principal, workspace_id, "prompt_library", usage_to_dict(usage))
                await db.commit()
            except Exception as e:  # accounting never blocks the result
                logger.warning("Could not record prompt library usage: %s", e)
        return res


@router.get("/chat/{workspace_id}/prompts")
async def list_prompts(
    workspace_id: int,
    frequent: bool = Query(True, description="also return (and update) the frequent questions"),
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    from app.models.prompt_library import SavedPrompt
    from app.services import prompt_library as pl

    kb = await require_workspace(db, principal, workspace_id, "viewer")
    saved = (await db.execute(select(SavedPrompt).where(*_visible(workspace_id, principal)).order_by(
        func.coalesce(SavedPrompt.last_used_at, SavedPrompt.created_at).desc(), SavedPrompt.id.desc()))).scalars().all()
    out = {"saved": [_prompt_dict(p) for p in saved], "frequent": [], "pending": 0}
    if frequent and settings.NEXUSRAG_FREQUENT_QUESTIONS:
        res = await _group_new_questions(db, principal, kb, workspace_id)
        keys = {p.norm_key for p in saved}
        out["frequent"] = [{"id": f.cluster_id, "text": f.text, "count": f.count, "variants": f.variants,
                            "last_asked": f.last_asked.isoformat(), "saved": pl.norm_key(f.text) in keys}
                           for f in await pl.frequent(db, principal.user_id, workspace_id)]
        out["pending"] = res.pending
    return out


@router.post("/chat/{workspace_id}/prompts")
async def save_prompt(
    workspace_id: int,
    body: PromptIn,
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    from fastapi.responses import JSONResponse

    from app.models.prompt_library import SavedPrompt
    from app.services import prompt_library as pl

    await require_workspace(db, principal, workspace_id, "viewer")
    text = body.text.strip()
    if not text:
        raise HTTPException(422, "The prompt is empty")
    key = pl.norm_key(text) or text[:500]
    scope = None if body.all_workspaces else workspace_id
    existing = (await db.execute(select(SavedPrompt).where(
        pl.own(SavedPrompt, principal.user_id), SavedPrompt.norm_key == key,
        SavedPrompt.workspace_id.is_(None) if scope is None else SavedPrompt.workspace_id == scope,
    ))).scalars().first()
    if existing is not None:
        return _prompt_dict(existing)
    n = (await db.execute(select(func.count()).select_from(SavedPrompt).where(
        pl.own(SavedPrompt, principal.user_id)))).scalar_one()
    if n >= MAX_SAVED:
        raise HTTPException(status.HTTP_409_CONFLICT, f"You can save up to {MAX_SAVED} prompts; delete some first")
    p = SavedPrompt(user_id=principal.user_id, workspace_id=scope, title=(body.title or "").strip() or None,
                    text=text, norm_key=key)
    db.add(p)
    await db.commit()
    await db.refresh(p)
    return JSONResponse(_prompt_dict(p), status_code=status.HTTP_201_CREATED)


@router.patch("/chat/{workspace_id}/prompts/{prompt_id}")
async def edit_prompt(
    workspace_id: int,
    prompt_id: int,
    body: PromptPatch,
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    from app.services import prompt_library as pl

    await require_workspace(db, principal, workspace_id, "viewer")
    p = await _get_prompt(db, principal, workspace_id, prompt_id)
    if body.text is not None:
        text = body.text.strip()
        if not text:
            raise HTTPException(422, "The prompt is empty")
        p.text, p.norm_key = text, pl.norm_key(text) or text[:500]
    if body.title is not None:
        p.title = body.title.strip() or None
    if body.all_workspaces is not None:
        p.workspace_id = None if body.all_workspaces else workspace_id
    await db.commit()
    await db.refresh(p)
    return _prompt_dict(p)


@router.delete("/chat/{workspace_id}/prompts/{prompt_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_prompt(
    workspace_id: int,
    prompt_id: int,
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    await require_workspace(db, principal, workspace_id, "viewer")
    p = await _get_prompt(db, principal, workspace_id, prompt_id)
    await db.delete(p)
    await db.commit()


@router.post("/chat/{workspace_id}/prompts/{prompt_id}/use")
async def use_prompt(
    workspace_id: int,
    prompt_id: int,
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    await require_workspace(db, principal, workspace_id, "viewer")
    p = await _get_prompt(db, principal, workspace_id, prompt_id)
    p.use_count = (p.use_count or 0) + 1
    p.last_used_at = datetime.utcnow()
    await db.commit()
    await db.refresh(p)
    return _prompt_dict(p)


@router.post("/chat/{workspace_id}/prompts/frequent/{group_id}/forget")
async def forget_frequent(
    workspace_id: int,
    group_id: int,
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    from app.services import prompt_library as pl

    await require_workspace(db, principal, workspace_id, "viewer")
    n = await pl.forget(db, principal.user_id, workspace_id, group_id)
    if n == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Question not found")
    return {"id": group_id, "forgotten": n}
