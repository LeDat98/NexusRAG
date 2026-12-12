"""
Connectors in the organization's catalog (F5, docs/design/08_FEATURES.md §8).

A connector is a template for an outside MCP server (F4): its address, the
auth header a workspace must fill in, and the tools an admin saw when they
added it. Installing one adds an ordinary F4 server, so every F4 defence
still applies: the address check, every tool off until the owner reviews
it, definitions pinned, the argument guard.

Admin routes:

* ``GET  /catalog/registry?q=``: search the public MCP Registry (unreviewed
  suggestions; app.services.mcp_registry).
* ``POST /catalog/connectors/probe``: connect to an address and list its
  tools with the F4 description scan, without saving anything. A test key
  may be given; it is used for this call only.
* ``POST /catalog/connectors``: add a connector (or a new version of one).
  NexusRAG probes it again in the same call: what is saved is what was
  seen.
* ``POST /catalog/connectors/{id}/takedown|restore``.

For everyone signed in:

* ``GET  /catalog/connectors?workspace_id=``: the connectors, and with a
  workspace, which ones it already has.
* ``GET  /catalog/connectors/{id}``.
* ``POST /workspaces/{ws}/catalog/connectors/{id}/install`` (owner): add
  the server with the workspace's own key.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime
from types import SimpleNamespace
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import mcp as mcp_api
from app.api.catalog import ReasonIn
from app.core.auth import Principal, get_principal
from app.core.authz import require_workspace
from app.core.deps import get_db
from app.services import mcp as mc
from app.services import mcp_registry as reg

logger = logging.getLogger(__name__)

router = APIRouter(tags=["catalog"])

DESCRIPTION_MAX = 1000
TOOL_TEXT_MAX = 500


class ProbeIn(BaseModel):
    url: str = Field(max_length=2000)
    auth_header: str | None = Field(default=None, max_length=100)
    auth_value: str | None = Field(default=None, max_length=4000)   # used once, never stored


class ConnectorIn(ProbeIn):
    name: str = Field(max_length=32)
    title: str = Field(default="", max_length=200)
    description: str = Field(default="", max_length=DESCRIPTION_MAX)
    auth_required: bool = False
    auth_description: str | None = Field(default=None, max_length=300)
    note: str | None = Field(default=None, max_length=2000)
    registry_name: str | None = Field(default=None, max_length=200)
    registry_version: str | None = Field(default=None, max_length=100)


class InstallIn(BaseModel):
    name: str | None = Field(default=None, max_length=32)
    auth_value: str | None = Field(default=None, max_length=4000)
    min_role: str = Field(default="editor", pattern="^(viewer|editor)$")


def _require_admin(principal: Principal) -> None:
    if not principal.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only admins manage connectors in the catalog")


def _listed(item) -> bool:
    return item.published_version_id is not None and item.taken_down_at is None


def snapshot_hash(snap: dict) -> str:
    data = json.dumps(snap, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _short(text: str | None, limit: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


async def probe_tools(url: str, auth_header: str | None, auth_value: str | None) -> dict:
    """Connect, list the tools and scan their definitions (F4); 422 on failure."""
    header = mcp_api._check_header(auth_header)
    value = (auth_value or "").strip() or None
    if value and not header:
        header = "Authorization"
    try:
        checked = await mc.check_address(url)
    except mc.AddressError as e:
        raise HTTPException(422, str(e)) from None
    server = SimpleNamespace(name="probe", url=checked, auth_header=header if value else None, auth_value_enc=None)
    if value:
        from app.core.auth import encrypt_secret
        server.auth_value_enc = encrypt_secret(value)
    try:
        async with mc.connect(server) as session:
            defs = await session.definitions()
            info = session.info
    except mc.McpError as e:
        raise HTTPException(422, f"Could not connect: {e}") from None
    tools = []
    for d in sorted(defs, key=lambda d: d.get("name") or ""):
        tools.append({"name": d.get("name"), "title": _short(d.get("title"), 200) or None,
                      "description": _short(d.get("description"), TOOL_TEXT_MAX),
                      "flags": mc.poisoning_flags(d)})
    return {"url": checked, "server_name": _short(info.name, 200) or None,
            "server_version": _short(info.version, 100) or None, "tools": tools}


def _connector_dict(item, v, *, installs: int | None = None) -> dict:
    snap = v.snapshot or {}
    out = {
        "id": item.id, "name": item.name, "version": v.number, "version_id": v.id,
        "title": snap.get("title") or item.name, "description": snap.get("description") or "",
        "url": snap.get("url"), "host": urlsplit(snap.get("url") or "").hostname,
        "auth_header": snap.get("auth_header"), "auth_required": bool(snap.get("auth_required")),
        "auth_description": snap.get("auth_description"), "note": snap.get("note"),
        "source": snap.get("source"), "registry_name": snap.get("registry_name"),
        "registry_version": snap.get("registry_version"), "tools": snap.get("tools") or [],
        "checked_at": snap.get("checked_at"), "server_name": snap.get("server_name"),
        "taken_down": item.taken_down_at is not None, "takedown_reason": item.takedown_reason,
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
    }
    if installs is not None:
        out["installs"] = installs
    return out


async def _connector(db: AsyncSession, item_id: int):
    from app.models.catalog import CatalogItem, CatalogVersion

    item = await db.get(CatalogItem, item_id)
    if item is None or item.kind != "connector":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Connector not found")
    v = await db.get(CatalogVersion, item.published_version_id) if item.published_version_id else None
    return item, v


async def _installs(db: AsyncSession, item_ids: list[int]) -> dict[int, int]:
    from app.models.mcp import McpServer

    if not item_ids:
        return {}
    rows = await db.execute(select(McpServer.catalog_item_id, func.count(func.distinct(McpServer.workspace_id)))
                            .where(McpServer.catalog_item_id.in_(item_ids)).group_by(McpServer.catalog_item_id))
    return dict(rows.all())


# ---------------------------------------------------------------------------
# Admin: registry, probe, add
# ---------------------------------------------------------------------------

@router.get("/catalog/registry")
async def search_registry(q: str = "", principal: Principal = Depends(get_principal)):
    _require_admin(principal)
    if reg.base_url() is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "The public registry is turned off on this install")
    try:
        result = await reg.search(q)
    except reg.RegistryError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, f"The registry is not answering: {e}") from None
    return result


@router.post("/catalog/connectors/probe")
async def probe(body: ProbeIn, principal: Principal = Depends(get_principal)):
    _require_admin(principal)
    return await probe_tools(body.url, body.auth_header, body.auth_value)


@router.post("/catalog/connectors", status_code=201)
async def add_connector(body: ConnectorIn, db: AsyncSession = Depends(get_db),
                        principal: Principal = Depends(get_principal)):
    from app.models.catalog import CatalogItem, CatalogVersion

    _require_admin(principal)
    name = mcp_api._check_name(body.name)
    header = mcp_api._check_header(body.auth_header)
    if body.auth_required and not header:
        header = "Authorization"
    seen = await probe_tools(body.url, header, body.auth_value)
    now = datetime.utcnow()
    snap = {
        "title": _short(body.title, 200) or name, "description": _short(body.description, DESCRIPTION_MAX),
        "url": seen["url"], "auth_header": header, "auth_required": bool(body.auth_required),
        "auth_description": _short(body.auth_description, 300) or None, "note": (body.note or "").strip() or None,
        "source": "registry" if body.registry_name else "manual",
        "registry_name": body.registry_name or None, "registry_version": body.registry_version or None,
        "server_name": seen["server_name"], "tools": seen["tools"],
    }
    digest = snapshot_hash(snap)
    item = (await db.execute(select(CatalogItem).where(CatalogItem.kind == "connector",
                                                       CatalogItem.name == name))).scalar_one_or_none()
    if item is None:
        item = CatalogItem(kind="connector", name=name, submitted_by=principal.user_id, created_at=now,
                           updated_at=now)
        db.add(item)
        await db.flush()
        number = 1
    else:
        versions = (await db.execute(select(CatalogVersion).where(CatalogVersion.item_id == item.id))
                    ).scalars().all()
        if any(v.id == item.published_version_id and v.content_hash == digest for v in versions):
            raise HTTPException(status.HTTP_409_CONFLICT, f"The connector '{name}' is already in the catalog "
                                                          "with this content")
        number = max((v.number for v in versions), default=0) + 1
    snap["checked_at"] = now.isoformat()
    v = CatalogVersion(item_id=item.id, number=number, status="published", snapshot=snap, content_hash=digest,
                       submitted_by=principal.user_id, submitted_at=now, reviewed_by=principal.user_id,
                       reviewed_at=now, note=snap["note"])
    db.add(v)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Someone added the same connector at the same time") from None
    item.published_version_id, item.updated_at = v.id, now
    await db.commit()
    return _connector_dict(item, v, installs=0)


@router.post("/catalog/connectors/{item_id}/takedown")
async def takedown_connector(item_id: int, body: ReasonIn, db: AsyncSession = Depends(get_db),
                             principal: Principal = Depends(get_principal)):
    _require_admin(principal)
    item, _ = await _connector(db, item_id)
    reason = body.reason.strip()
    if not reason:
        raise HTTPException(422, "Say why: workspaces that installed it will see the reason")
    now = datetime.utcnow()
    item.taken_down_at, item.taken_down_by, item.takedown_reason, item.updated_at = now, principal.user_id, reason, now
    await db.commit()
    return {"id": item.id, "taken_down": True, "takedown_reason": reason}


@router.post("/catalog/connectors/{item_id}/restore")
async def restore_connector(item_id: int, db: AsyncSession = Depends(get_db),
                            principal: Principal = Depends(get_principal)):
    _require_admin(principal)
    item, _ = await _connector(db, item_id)
    item.taken_down_at = item.taken_down_by = item.takedown_reason = None
    item.updated_at = datetime.utcnow()
    await db.commit()
    return {"id": item.id, "taken_down": False}


# ---------------------------------------------------------------------------
# Browse and install
# ---------------------------------------------------------------------------

@router.get("/catalog/connectors")
async def list_connectors(workspace_id: int | None = None, db: AsyncSession = Depends(get_db),
                          principal: Principal = Depends(get_principal)):
    from app.models.catalog import CatalogItem, CatalogVersion
    from app.models.mcp import McpServer

    have: dict[int, dict] = {}
    if workspace_id is not None:
        await require_workspace(db, principal, workspace_id, "viewer")
        for s in (await db.execute(select(McpServer).where(McpServer.workspace_id == workspace_id,
                                                           McpServer.catalog_item_id.is_not(None)))).scalars():
            have.setdefault(s.catalog_item_id, {"server_id": s.id, "server_name": s.name, "enabled": s.enabled})
    q = (select(CatalogItem, CatalogVersion)
         .join(CatalogVersion, CatalogVersion.id == CatalogItem.published_version_id)
         .where(CatalogItem.kind == "connector"))
    if not principal.is_admin:
        q = q.where(CatalogItem.taken_down_at.is_(None))
    rows = (await db.execute(q.order_by(CatalogItem.name).limit(500))).all()
    counts = await _installs(db, [i.id for i, _ in rows])
    out = []
    for item, v in rows:
        d = _connector_dict(item, v, installs=counts.get(item.id, 0))
        if workspace_id is not None:
            d["installed"] = have.get(item.id)
        out.append(d)
    return {"connectors": out, "is_admin": principal.is_admin, "registry": reg.base_url() is not None}


@router.get("/catalog/connectors/{item_id}")
async def get_connector(item_id: int, db: AsyncSession = Depends(get_db),
                        principal: Principal = Depends(get_principal)):
    item, v = await _connector(db, item_id)
    if v is None or not (_listed(item) or principal.is_admin):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Connector not found")
    return _connector_dict(item, v, installs=(await _installs(db, [item.id])).get(item.id, 0))


@router.post("/workspaces/{workspace_id}/catalog/connectors/{item_id}/install", status_code=201)
async def install_connector(workspace_id: int, item_id: int, body: InstallIn, db: AsyncSession = Depends(get_db),
                            principal: Principal = Depends(get_principal)):
    await require_workspace(db, principal, workspace_id, "owner")
    item, v = await _connector(db, item_id)
    if v is None or not _listed(item):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Connector not found")
    if snapshot_hash({k: x for k, x in v.snapshot.items() if k != "checked_at"}) != v.content_hash:
        raise HTTPException(status.HTTP_409_CONFLICT, "The stored connector does not match its hash")
    snap = v.snapshot
    value = (body.auth_value or "").strip() or None
    if snap.get("auth_required") and not value:
        raise HTTPException(422, f"This connector needs a value for {snap.get('auth_header') or 'Authorization'}")
    out = await mcp_api.create_server(
        db, principal, workspace_id, name=body.name or item.name, url=snap["url"],
        auth_header=snap.get("auth_header") if value else None, auth_value=value, min_role=body.min_role,
        catalog_item_id=item.id)
    seen = {t["name"] for t in snap.get("tools") or []}
    now_names = {t["name"] for t in out["tools"]}
    out["catalog"] = {"item_id": item.id, "version": v.number,
                      "tools_added_since_check": sorted(now_names - seen),
                      "tools_gone_since_check": sorted(seen - now_names)}
    return out
