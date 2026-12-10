"""Connector API: link a server folder or web pages to a workspace and sync them."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, get_principal
from app.core.authz import require_admin, require_workspace
from app.core.deps import get_db
from app.core.exceptions import NotFoundError
from app.models.connector import Connector
from app.services import connectors as svc

router = APIRouter(prefix="/connectors", tags=["connectors"])


class ConnectorCreate(BaseModel):
    kind: Literal["folder", "web"]
    name: str = Field(min_length=1, max_length=100)
    config: dict
    schedule_minutes: int = Field(default=0, ge=0, le=7 * 24 * 60)
    expose_files: bool = False


class ConnectorResponse(BaseModel):
    id: int
    workspace_id: int
    kind: str
    name: str
    config: dict
    schedule_minutes: int
    expose_files: bool
    last_sync_at: datetime | None
    last_status: str | None
    last_error: str | None
    last_stats: dict | None

    model_config = {"from_attributes": True}


async def _get(db: AsyncSession, connector_id: int, principal: Principal | None = None,
               min_role: str = "viewer") -> Connector:
    c = await db.get(Connector, connector_id)
    if c is None:
        raise NotFoundError("Connector", connector_id)
    if principal is not None:
        try:
            await require_workspace(db, principal, c.workspace_id, min_role)
        except HTTPException as e:
            if e.status_code == status.HTTP_404_NOT_FOUND:
                raise NotFoundError("Connector", connector_id) from None
            raise
    return c


@router.get("/workspace/{workspace_id}", response_model=list[ConnectorResponse])
async def list_connectors(workspace_id: int, db: AsyncSession = Depends(get_db),
                          principal: Principal = Depends(get_principal)):
    await require_workspace(db, principal, workspace_id, "viewer")
    rows = await db.execute(select(Connector).where(Connector.workspace_id == workspace_id).order_by(Connector.id))
    return rows.scalars().all()


@router.post("/workspace/{workspace_id}", response_model=ConnectorResponse, status_code=201)
async def create_connector(workspace_id: int, body: ConnectorCreate, db: AsyncSession = Depends(get_db),
                           principal: Principal = Depends(get_principal)):
    await require_workspace(db, principal, workspace_id, "owner")
    if body.kind == "folder":
        # A folder connector reads the server's filesystem: administrators only.
        require_admin(principal)
    if body.expose_files and body.kind != "folder":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "expose_files applies to folder connectors only")
    try:
        config = svc.validate_config(body.kind, body.config)
    except (svc.ConnectorError, TypeError, ValueError) as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from None
    c = Connector(workspace_id=workspace_id, kind=body.kind, name=body.name, config=config,
                  schedule_minutes=body.schedule_minutes, expose_files=body.expose_files)
    db.add(c)
    await db.commit()
    await db.refresh(c)
    return c


@router.post("/{connector_id}/sync")
async def sync_connector(connector_id: int, db: AsyncSession = Depends(get_db),
                         principal: Principal = Depends(get_principal)):
    c = await _get(db, connector_id, principal, "editor")
    if c.last_status == "running":
        raise HTTPException(status.HTTP_409_CONFLICT, "a sync is already running")
    stats = await svc.sync_connector(db, c)
    c = await _get(db, connector_id)
    return {"status": c.last_status, "error": c.last_error, "stats": stats}


@router.delete("/{connector_id}", status_code=204)
async def delete_connector(connector_id: int, delete_documents: bool = False, db: AsyncSession = Depends(get_db),
                           principal: Principal = Depends(get_principal)):
    from app.models.connector import ConnectorItem
    from app.models.document import Document

    c = await _get(db, connector_id, principal, "owner")
    if delete_documents:
        items = (await db.execute(select(ConnectorItem).where(ConnectorItem.connector_id == c.id))).scalars().all()
        for it in items:
            doc = await db.get(Document, it.document_id) if it.document_id else None
            if doc is not None:
                await svc._delete_document(db, doc)
    await db.delete(c)
    await db.commit()
