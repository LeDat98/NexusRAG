"""
Notifications and personal settings (08 §11).

    GET    /notifications                 list (?unread=true&before=<id>&limit=)
    GET    /notifications/counts          {unread, unseen}
    GET    /notifications/stream          live: hello, notification, counts (SSE)
    POST   /notifications/seen            the bell was opened: unseen goes to 0
    POST   /notifications/read            {ids?: [...], workspace_id?, read?: bool}
    DELETE /notifications/{id}
    GET    /me/preferences                preferences with the kinds of notification
    PATCH  /me/preferences                {notify?: {...}, ui?: {...}}
    PATCH  /me/profile                    {name}
    GET    /me/usage                      this month's spend and personal budget
"""
from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, get_principal
from app.core.database import AsyncSessionLocal
from app.core.deps import get_db
from app.services import notifications as svc

router = APIRouter(prefix="/notifications", tags=["notifications"])
me_router = APIRouter(prefix="/me", tags=["me"])

# Sessions for the live stream (the request's own session is released at once,
# so an open stream does not hold a pooled connection). Tests replace it.
session_factory = AsyncSessionLocal
# Seconds between keep-alive count updates on the stream.
KEEPALIVE_S = 20.0


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.get("")
async def list_notifications(unread: bool = False, before: int | None = None,
                             limit: int = Query(default=30, ge=1, le=svc.LIST_MAX),
                             db: AsyncSession = Depends(get_db), principal: Principal = Depends(get_principal)):
    return await svc.listing(db, principal, unread_only=unread, before=before, limit=limit)


@router.get("/counts")
async def counts(db: AsyncSession = Depends(get_db), principal: Principal = Depends(get_principal)):
    return await svc.counts(db, principal)


@router.post("/seen")
async def seen(db: AsyncSession = Depends(get_db), principal: Principal = Depends(get_principal)):
    await svc.mark_seen(db, principal)
    return await svc.counts(db, principal)


class ReadIn(BaseModel):
    ids: list[int] | None = Field(default=None, max_length=500)
    workspace_id: int | None = None
    read: bool = True


@router.post("/read")
async def mark_read(body: ReadIn, db: AsyncSession = Depends(get_db),
                    principal: Principal = Depends(get_principal)):
    changed = await svc.mark_read(db, principal, body.ids, read=body.read, workspace_id=body.workspace_id)
    return {"changed": changed, **await svc.counts(db, principal)}


@router.delete("/{notification_id}", status_code=204)
async def delete_notification(notification_id: int, db: AsyncSession = Depends(get_db),
                              principal: Principal = Depends(get_principal)):
    if not await svc.remove(db, principal, notification_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Notification not found")


@router.get("/stream")
async def stream(request: Request, db: AsyncSession = Depends(get_db),
                 principal: Principal = Depends(get_principal)):
    """Server-sent events: ``hello`` with the counts, then ``notification``
    for each new or regrouped notification the caller may see, and
    ``counts`` after each and every ``KEEPALIVE_S`` (so the bell stays right
    even when live delivery is down)."""
    await db.close()
    key = svc.owner_key(principal.user_id)
    queue = svc.hub.subscribe(key)

    async def counts_now() -> dict:
        async with session_factory() as s:
            return await svc.counts(s, principal)

    async def events():
        try:
            yield _sse("hello", {**await counts_now(), "live": svc.hub.listening})
            while True:
                if await request.is_disconnected():
                    break
                try:
                    first = await asyncio.wait_for(queue.get(), timeout=KEEPALIVE_S)
                except asyncio.TimeoutError:
                    yield _sse("counts", {**await counts_now(), "live": svc.hub.listening})
                    continue
                ids = [first]
                while not queue.empty():
                    ids.append(queue.get_nowait())
                async with session_factory() as s:
                    for nid in dict.fromkeys(ids):
                        n = await svc.one(s, principal, nid)
                        if n is not None:
                            yield _sse("notification", svc.to_dict(n))
                    c = await svc.counts(s, principal)
                yield _sse("counts", {**c, "live": svc.hub.listening})
        finally:
            svc.hub.unsubscribe(key, queue)

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------------------
# Personal settings
# ---------------------------------------------------------------------------

def _kinds() -> list[dict]:
    return [{"kind": k, "label": v.label, "description": v.description, "who": v.who}
            for k, v in svc.KINDS.items()]


@me_router.get("/preferences")
async def get_preferences(db: AsyncSession = Depends(get_db), principal: Principal = Depends(get_principal)):
    return {**await svc.get_preferences(db, principal.user_id), "kinds": _kinds()}


@me_router.patch("/preferences")
async def patch_preferences(body: dict, db: AsyncSession = Depends(get_db),
                            principal: Principal = Depends(get_principal)):
    try:
        prefs = await svc.update_preferences(db, principal.user_id, body)
    except svc.PreferenceError as e:
        raise HTTPException(422, str(e))
    return {**prefs, "kinds": _kinds()}


class ProfileIn(BaseModel):
    name: str = Field(max_length=200)


@me_router.patch("/profile")
async def patch_profile(body: ProfileIn, db: AsyncSession = Depends(get_db),
                        principal: Principal = Depends(get_principal)):
    from app.models.auth import User

    if not principal.is_user:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No account: nobody signs in on this server")
    user = await db.get(User, principal.user_id)
    user.name = body.name.strip()
    await db.commit()
    return {"id": user.id, "email": user.email, "name": user.name}


@me_router.get("/usage")
async def my_usage(db: AsyncSession = Depends(get_db), principal: Principal = Depends(get_principal)):
    """This month's spend of the caller (everything, on a server nobody signs
    in to), with the personal budget and the warning levels."""
    from datetime import datetime

    from app.core.config import settings
    from app.models.auth import User
    from app.services import budget as bud

    report = await bud.usage_report(db, user_id=principal.user_id)
    limit = None
    if principal.is_user:
        user = await db.get(User, principal.user_id)
        limit = user.monthly_budget_usd if user and user.monthly_budget_usd is not None \
            else settings.NEXUSRAG_DEFAULT_USER_MONTHLY_BUDGET_USD
    budget = None
    if limit and limit > 0:
        spent = await bud.spend(db, user_id=principal.user_id)
        budget = bud._limit("user", spent, limit, bud._action(settings.NEXUSRAG_BUDGET_ACTION), datetime.utcnow())
    return {**report, "budget": budget, "resets_at": bud.month_end().isoformat() + "Z",
            "levels": {"notice": settings.NEXUSRAG_BUDGET_NOTICE_RATIO, "warn": settings.NEXUSRAG_BUDGET_WARN_RATIO,
                       "exceeded": 1.0}}
