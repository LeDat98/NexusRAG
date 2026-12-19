"""Audit trail (L5): one row per state-changing API request.

A pure ASGI middleware records every POST / PUT / PATCH / DELETE under
``/api/`` (and the OIDC callback, a sign-in that arrives as a GET) after the
response has been produced, whatever the outcome: successes, validation
errors, 401 and 403 included. Being generic, a new write endpoint is audited
without any code of its own.

Each row has the actor (from the principal the auth dependency put on the
request state), the endpoint name as the action, the path, status code,
workspace, resource, client IP and user agent. Endpoints can add detail via
``request.state.audit`` (for example the e-mail address of a failed login).
Request bodies are never stored.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime

logger = logging.getLogger(__name__)

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
ALWAYS_AUDITED = ("/api/v1/auth/oidc/callback",)

# Replaced in tests with the test database's session factory.
session_factory = None


def _factory():
    if session_factory is not None:
        return session_factory
    from app.core.database import AsyncSessionLocal
    return AsyncSessionLocal


def should_audit(method: str, path: str) -> bool:
    if not path.startswith("/api/"):
        return False
    return method in WRITE_METHODS or path in ALWAYS_AUDITED


class AuditMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not should_audit(scope["method"], scope["path"]):
            return await self.app(scope, receive, send)
        status_holder = {"code": 500}

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status_holder["code"] = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            # Shielded so a client disconnect mid-stream cannot drop the row.
            await asyncio.shield(_record(scope, status_holder["code"]))


def _client_ip(scope) -> str | None:
    client = scope.get("client")
    return client[0] if client else None


def _header(scope, name: bytes) -> str | None:
    for k, v in scope.get("headers") or []:
        if k == name:
            return v.decode("latin-1")
    return None


async def _record(scope, status_code: int) -> None:
    from app.models.auth import AuditLog
    from app.models.document import Document

    try:
        state = scope.get("state") or {}
        principal = state.get("principal")
        extra = dict(state.get("audit") or {})
        route = scope.get("route")
        params = {k: v for k, v in (scope.get("path_params") or {}).items()}
        action = getattr(route, "name", None) or f"{scope['method']} {scope['path']}"
        status_code = int(extra.pop("status_override", status_code))
        actor = (principal.email if principal is not None else None) or extra.pop("actor", None) or "anonymous"
        extra.pop("actor", None)
        workspace_id = _int(params.get("workspace_id"))
        resource = extra.pop("resource", None)
        for key in ("document_id", "connector_id", "user_id", "token_id", "job_id", "member_id"):
            if key in params and not resource:
                resource = f"{key[:-3]}:{params[key]}"
        async with _factory()() as db:
            if workspace_id is None and "document_id" in params:
                doc = await db.get(Document, _int(params["document_id"]) or -1)
                workspace_id = doc.workspace_id if doc else None
            details = {"route": getattr(route, "path", None), **({"params": params} if params else {})}
            details.update(extra.pop("details", {}) or {})
            details.update(extra)
            db.add(AuditLog(
                ts=datetime.utcnow(),
                user_id=principal.user_id if principal is not None else None,
                actor=str(actor)[:320], action=str(action)[:200], method=scope["method"],
                path=scope["path"][:500], status_code=status_code, workspace_id=workspace_id,
                resource=resource, ip=_client_ip(scope), user_agent=(_header(scope, b"user-agent") or "")[:300],
                details=details,
            ))
            await db.commit()
    except Exception:  # never fail the request because of the trail; but say so
        logger.exception("Audit record failed for %s %s", scope.get("method"), scope.get("path"))


def _int(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None
