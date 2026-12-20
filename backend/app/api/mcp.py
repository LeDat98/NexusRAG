"""
Outside MCP servers of a workspace (F4, app.services.mcp).

* ``GET    /workspaces/{ws}/mcp/servers``: servers and their tools (any
  member; the auth value is never returned, only whether one is set).
* ``POST   /workspaces/{ws}/mcp/servers``: add one (owner). NexusRAG
  connects and reads the tool list first; nothing is saved if that fails.
  Every tool starts off.
* ``PATCH  /workspaces/{ws}/mcp/servers/{id}``: name, address, auth,
  enabled, who may use it (owner). A new address is a new server: every
  tool goes back to off.
* ``POST   /workspaces/{ws}/mcp/servers/{id}/refresh``: read the tool list
  again (owner). Tools whose definition changed since review stop working
  until reviewed again.
* ``DELETE /workspaces/{ws}/mcp/servers/{id}`` (owner).
* ``PATCH  /workspaces/{ws}/mcp/servers/{id}/tools/{tool_id}``: a tool's
  policy, ``off``, ``ask`` or ``auto`` (owner). Turning a tool on approves
  its current definition.
* ``GET    /workspaces/{ws}/mcp/calls``: recent calls (owner).
* ``POST   /workspaces/{ws}/mcp/calls/{id}/decision``: approve or deny a
  call the assistant asked to make (only the user who asked the question).

Writes go to the audit log like every other write.
"""
from __future__ import annotations

import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, encrypt_secret, get_principal
from app.core.authz import ROLE_RANK, require_workspace, workspace_role
from app.core.deps import get_db
from app.models.mcp import McpCall, McpServer, McpTool
from app.services import mcp as mc

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/workspaces", tags=["mcp"])

MAX_SERVERS = 20


class ServerIn(BaseModel):
    name: str = Field(max_length=32)
    url: str = Field(max_length=2000)
    auth_header: str | None = Field(default=None, max_length=100)
    auth_value: str | None = Field(default=None, max_length=4000)  # write-only, stored encrypted
    min_role: str = Field(default="editor", pattern="^(viewer|editor)$")


class ServerPatch(BaseModel):
    name: str | None = Field(default=None, max_length=32)
    url: str | None = Field(default=None, max_length=2000)
    auth_header: str | None = Field(default=None, max_length=100)
    auth_value: str | None = Field(default=None, max_length=4000)  # "" removes it
    enabled: bool | None = None
    min_role: str | None = Field(default=None, pattern="^(viewer|editor)$")


class PolicyIn(BaseModel):
    policy: str = Field(pattern="^(off|ask|auto)$")


class DecisionIn(BaseModel):
    approve: bool


def _off():
    raise HTTPException(status.HTTP_404_NOT_FOUND, "Outside tools are switched off on this server")


def tool_dict(server: McpServer, t: McpTool) -> dict:
    d = t.definition or {}
    ann = d.get("annotations") or {}
    return {
        "id": t.id,
        "name": t.name,
        "model_name": mc.model_name(server.name, t.name),
        "title": d.get("title"),
        "description": d.get("description") or "",
        "input_schema": d.get("input_schema"),
        "hints": {k: ann.get(k) for k in ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")
                  if k in ann},
        "policy": t.policy,
        "status": t.status,
        "reviewed": bool(t.reviewed_hash),
        "flags": t.flags or [],
        "usable": mc.usability(server, t) is None,
        "why_not": mc.usability(server, t),
        "nameable": mc.model_name(server.name, t.name) is not None,
        "updated_at": t.updated_at.isoformat() if t.updated_at else None,
    }


def server_dict(s: McpServer, tools: list[McpTool], *, owner: bool) -> dict:
    out = {
        "id": s.id,
        "name": s.name,
        "enabled": s.enabled,
        "min_role": s.min_role,
        "server_name": s.server_name,
        "server_version": s.server_version,
        "last_checked_at": s.last_checked_at.isoformat() if s.last_checked_at else None,
        "last_error": s.last_error,
        "tools": [tool_dict(s, t) for t in sorted(tools, key=lambda t: t.name)],
        "catalog_item_id": s.catalog_item_id,
    }
    if owner:  # the address and header name are configuration, shown to owners only
        out.update(url=s.url, auth_header=s.auth_header, has_auth=bool(s.auth_value_enc))
    return out


async def _tools(db: AsyncSession, server_id: int) -> list[McpTool]:
    return list((await db.execute(select(McpTool).where(McpTool.server_id == server_id))).scalars())


async def _server(db: AsyncSession, workspace_id: int, server_id: int) -> McpServer:
    s = await db.get(McpServer, server_id)
    if s is None or s.workspace_id != workspace_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Server not found")
    return s


def _check_name(name: str) -> str:
    name = (name or "").strip().lower()
    if not mc.SERVER_NAME_RE.match(name):
        raise HTTPException(422, "Use 2 to 24 lowercase letters, digits or _ for the name, starting with a "
                                 "letter (the assistant sees tools as name__tool)")
    return name


def _check_header(header: str | None) -> str | None:
    header = (header or "").strip() or None
    if header is None:
        return None
    if not mc.AUTH_HEADER_RE.match(header) or header.lower() in mc.RESERVED_HEADERS:
        raise HTTPException(422, "This header name cannot be used for auth")
    return header


async def _sync(db: AsyncSession, server: McpServer, tools: list[McpTool]) -> mc.SyncSummary:
    """Connect, read the tool list and update the rows; records the outcome
    on the server. Raises ``McpError``."""
    server.last_checked_at = datetime.utcnow()
    try:
        async with mc.connect(server) as session:
            defs = await session.definitions()
            server.server_name = (session.info.name or None) and session.info.name[:200]
            server.server_version = (session.info.version or None) and session.info.version[:100]
    except mc.McpError as e:
        server.last_error = str(e)[:500]
        raise
    server.last_error = None
    summary = mc.apply_definitions(tools, defs, server.id, lambda **kw: McpTool(**kw))
    for t in tools:
        if t.id is None:
            db.add(t)
    return summary


@router.get("/{workspace_id}/mcp/servers")
async def list_servers(workspace_id: int, db: AsyncSession = Depends(get_db),
                       principal: Principal = Depends(get_principal)):
    from app.core.config import settings
    await require_workspace(db, principal, workspace_id, "viewer")
    role = await workspace_role(db, principal, workspace_id) or "viewer"
    owner = ROLE_RANK.get(role, 0) >= ROLE_RANK["owner"]
    servers = list((await db.execute(
        select(McpServer).where(McpServer.workspace_id == workspace_id).order_by(McpServer.name))).scalars())
    return {
        "enabled": settings.NEXUSRAG_MCP,
        "can_manage": owner,
        "role": role,
        "servers": [server_dict(s, await _tools(db, s.id), owner=owner) for s in servers],
    }


@router.post("/{workspace_id}/mcp/servers", status_code=201)
async def add_server(workspace_id: int, body: ServerIn, db: AsyncSession = Depends(get_db),
                     principal: Principal = Depends(get_principal)):
    return await create_server(db, principal, workspace_id, name=body.name, url=body.url,
                               auth_header=body.auth_header, auth_value=body.auth_value, min_role=body.min_role)


async def create_server(db: AsyncSession, principal: Principal, workspace_id: int, *, name: str, url: str,
                        auth_header: str | None, auth_value: str | None, min_role: str,
                        catalog_item_id: int | None = None) -> dict:
    """Add a server (owner); also used to install a connector from the catalog."""
    from app.core.config import settings
    if not settings.NEXUSRAG_MCP:
        _off()
    await require_workspace(db, principal, workspace_id, "owner")
    name = _check_name(name)
    header = _check_header(auth_header)
    value = (auth_value or "").strip() or None
    if value and not header:
        header = "Authorization"
    count = len((await db.execute(select(McpServer.id).where(McpServer.workspace_id == workspace_id))).all())
    if count >= MAX_SERVERS:
        raise HTTPException(422, f"A workspace can have at most {MAX_SERVERS} servers")
    if (await db.execute(select(McpServer.id).where(
            McpServer.workspace_id == workspace_id, McpServer.name == name))).first():
        raise HTTPException(409, f"There is already a server named {name}")
    try:
        url = await mc.check_address(url)
    except mc.AddressError as e:
        raise HTTPException(422, str(e)) from None
    server = McpServer(workspace_id=workspace_id, name=name, url=url, auth_header=header if value else None,
                       auth_value_enc=encrypt_secret(value) if value else None, min_role=min_role,
                       created_by=principal.user_id, catalog_item_id=catalog_item_id)
    tools: list[McpTool] = []
    try:
        # read the tools before saving anything: a server that does not answer is not added
        async with mc.connect(server) as session:
            defs = await session.definitions()
            info = session.info
    except mc.McpError as e:
        raise HTTPException(422, f"Could not add the server: {e}") from None
    server.server_name = info.name[:200] if info.name else None
    server.server_version = info.version[:100] if info.version else None
    server.last_checked_at = datetime.utcnow()
    db.add(server)
    await db.flush()
    mc.apply_definitions(tools, defs, server.id, lambda **kw: McpTool(**kw))
    db.add_all(tools)
    await db.commit()
    return server_dict(server, tools, owner=True)


@router.patch("/{workspace_id}/mcp/servers/{server_id}")
async def update_server(workspace_id: int, server_id: int, body: ServerPatch, db: AsyncSession = Depends(get_db),
                        principal: Principal = Depends(get_principal)):
    await require_workspace(db, principal, workspace_id, "owner")
    server = await _server(db, workspace_id, server_id)
    tools = await _tools(db, server.id)
    if body.name is not None:
        name = _check_name(body.name)
        if name != server.name and (await db.execute(select(McpServer.id).where(
                McpServer.workspace_id == workspace_id, McpServer.name == name))).first():
            raise HTTPException(409, f"There is already a server named {name}")
        server.name = name
    if body.auth_header is not None:
        server.auth_header = _check_header(body.auth_header)
    if body.auth_value is not None:
        value = body.auth_value.strip()
        server.auth_value_enc = encrypt_secret(value) if value else None
        if value and not server.auth_header:
            server.auth_header = "Authorization"
        if not value:
            server.auth_header = None
    if body.enabled is not None:
        server.enabled = body.enabled
    if body.min_role is not None:
        server.min_role = body.min_role
    if body.url is not None:
        try:
            url = await mc.check_address(body.url)
        except mc.AddressError as e:
            raise HTTPException(422, str(e)) from None
        if url != server.url:
            server.url = url
            # another address is another server: nothing it offers is approved yet
            for t in tools:
                t.policy, t.reviewed, t.reviewed_hash, t.status = "off", None, None, "ok"
            try:
                await _sync(db, server, tools)
            except mc.McpError as e:
                await db.rollback()
                raise HTTPException(422, f"Could not connect to the new address: {e}") from None
    await db.commit()
    return server_dict(server, await _tools(db, server.id), owner=True)


@router.post("/{workspace_id}/mcp/servers/{server_id}/refresh")
async def refresh_server(workspace_id: int, server_id: int, db: AsyncSession = Depends(get_db),
                         principal: Principal = Depends(get_principal)):
    await require_workspace(db, principal, workspace_id, "owner")
    server = await _server(db, workspace_id, server_id)
    tools = await _tools(db, server.id)
    try:
        summary = await _sync(db, server, tools)
    except mc.McpError as e:
        await db.commit()  # keep last_error
        raise HTTPException(422, f"Could not read the tools: {e}") from None
    from app.services import notify_events
    await notify_events.mcp_synced(db, server, tools, summary)
    await db.commit()
    out = server_dict(server, await _tools(db, server.id), owner=True)
    out["sync"] = {"new": summary.new, "changed": summary.changed, "gone": summary.gone}
    return out


@router.delete("/{workspace_id}/mcp/servers/{server_id}", status_code=204)
async def delete_server(workspace_id: int, server_id: int, db: AsyncSession = Depends(get_db),
                        principal: Principal = Depends(get_principal)):
    await require_workspace(db, principal, workspace_id, "owner")
    server = await _server(db, workspace_id, server_id)
    await db.delete(server)
    await db.commit()
    from app.services import notifications
    await notifications.resolve(db, f"mcp:{server_id}")


@router.patch("/{workspace_id}/mcp/servers/{server_id}/tools/{tool_id}")
async def set_policy(workspace_id: int, server_id: int, tool_id: int, body: PolicyIn,
                     db: AsyncSession = Depends(get_db), principal: Principal = Depends(get_principal)):
    await require_workspace(db, principal, workspace_id, "owner")
    server = await _server(db, workspace_id, server_id)
    tool = await db.get(McpTool, tool_id)
    if tool is None or tool.server_id != server.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tool not found")
    if body.policy != "off":
        if tool.status == "gone":
            raise HTTPException(422, "The server no longer offers this tool")
        if mc.model_name(server.name, tool.name) is None or mc.model_tool(server.name, tool.definition) is None:
            raise HTTPException(422, "This tool cannot be offered to the assistant (its name or inputs "
                                     "are not supported)")
        if body.policy == "auto" and tool.flags:
            raise HTTPException(422, "This tool's description looks like it gives orders to the assistant "
                                     f"({', '.join(tool.flags)}); it can only run with approval each time")
        mc.review(tool)
    tool.policy = body.policy
    tool.updated_at = datetime.utcnow()
    await db.commit()
    from app.services import notify_events
    await notify_events.mcp_reviewed(db, server.id)
    return tool_dict(server, tool)


@router.get("/{workspace_id}/mcp/calls")
async def list_calls(workspace_id: int, limit: int = 50, db: AsyncSession = Depends(get_db),
                     principal: Principal = Depends(get_principal)):
    await require_workspace(db, principal, workspace_id, "owner")
    rows = (await db.execute(select(McpCall).where(McpCall.workspace_id == workspace_id)
                             .order_by(McpCall.id.desc()).limit(max(1, min(limit, 200))))).scalars()
    return [call_dict(c) for c in rows]


def call_dict(c: McpCall) -> dict:
    return {
        "id": c.id, "server": c.server_name, "tool": c.tool_name, "args": c.args,
        "status": c.status, "ask_reason": c.ask_reason, "ok": c.ok, "ms": c.ms,
        "result_chars": c.result_chars, "error": c.error, "user_id": c.user_id, "chat_id": c.chat_id,
        "created_at": c.created_at.isoformat() if c.created_at else None,
    }


@router.post("/{workspace_id}/mcp/calls/{call_id}/decision")
async def decide(workspace_id: int, call_id: int, body: DecisionIn, db: AsyncSession = Depends(get_db),
                 principal: Principal = Depends(get_principal)):
    await require_workspace(db, principal, workspace_id, "viewer")
    call = await db.get(McpCall, call_id)
    if call is None or call.workspace_id != workspace_id or call.user_id != principal.user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Call not found")
    if call.status != "pending":
        raise HTTPException(409, f"This call was already {call.status}")
    call.status = "approved" if body.approve else "denied"
    call.decided_at = datetime.utcnow()
    await db.commit()
    return {"id": call.id, "status": call.status}
