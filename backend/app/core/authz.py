"""Authorization (L5): what the caller may do.

Workspace roles (rank viewer < editor < owner):

- **viewer**: read documents, chat, own chat history
- **editor**: + upload, process, re-index, delete documents, connectors,
  rename / edit the workspace prompt
- **owner**: + members, document access rules, model / API key, budget,
  retention, delete the workspace

Admins (and the local principal in single-user mode) act as owner everywhere.

Document access: ``workspace`` documents are visible to every member;
``restricted`` documents only to workspace owners, the uploader and users with
a ``DocumentGrant``. Retrieval is scoped with ``visible_document_ids`` before
any search runs, so restricted text never reaches the model, the sources or
the knowledge graph.

Missing workspaces and workspaces the caller is not a member of both answer
404, so ids cannot be probed; a member without the needed role gets 403.
"""
from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal

ROLE_RANK = {"viewer": 1, "editor": 2, "owner": 3}
# Never matches a document: an empty scope must not mean "no filter".
NO_DOCUMENTS = [-1]


def _not_found(what: str = "Workspace") -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def _forbidden(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


async def workspace_role(db: AsyncSession, principal: Principal, workspace_id: int) -> str | None:
    if principal.is_admin:
        return "owner"
    if not principal.is_user:
        return None
    from app.models.auth import WorkspaceMember
    return (await db.execute(
        select(WorkspaceMember.role).where(WorkspaceMember.workspace_id == workspace_id,
                                           WorkspaceMember.user_id == principal.user_id)
    )).scalar_one_or_none()


async def require_workspace(db: AsyncSession, principal: Principal, workspace_id: int,
                            min_role: str = "viewer"):
    """The workspace, if the caller holds at least ``min_role`` in it."""
    from app.models.knowledge_base import KnowledgeBase

    kb = await db.get(KnowledgeBase, workspace_id)
    role = await workspace_role(db, principal, workspace_id) if kb is not None else None
    if kb is None or role is None:
        raise _not_found()
    if ROLE_RANK[role] < ROLE_RANK[min_role]:
        raise _forbidden(f"This action needs the {min_role} role in the workspace")
    return kb


async def accessible_workspace_ids(db: AsyncSession, principal: Principal) -> list[int] | None:
    """Workspaces the caller can see; None = all (admin)."""
    if principal.is_admin:
        return None
    if not principal.is_user:
        return []
    from app.models.auth import WorkspaceMember
    rows = await db.execute(select(WorkspaceMember.workspace_id)
                            .where(WorkspaceMember.user_id == principal.user_id))
    return [r[0] for r in rows]


async def visible_document_ids(db: AsyncSession, principal: Principal, workspace_id: int) -> list[int] | None:
    """Documents of the workspace the caller may read.

    None means "every document" (no restricted documents, or the caller is an
    owner / admin), so callers can skip filtering; otherwise an explicit list,
    ``NO_DOCUMENTS`` when it is empty.
    """
    from app.models.auth import DocumentGrant
    from app.models.document import Document

    restricted = (await db.execute(
        select(Document.id).where(Document.workspace_id == workspace_id,
                                  Document.access == "restricted").limit(1)
    )).first()
    if restricted is None:
        return None
    if await workspace_role(db, principal, workspace_id) == "owner":
        return None
    uid = principal.user_id if principal.is_user else -1
    granted = select(DocumentGrant.document_id).where(DocumentGrant.user_id == uid)
    rows = await db.execute(
        select(Document.id).where(
            Document.workspace_id == workspace_id,
            or_(Document.access != "restricted", Document.uploaded_by == uid, Document.id.in_(granted)),
        )
    )
    ids = [r[0] for r in rows]
    return ids or list(NO_DOCUMENTS)


def scope_document_ids(requested: list[int] | None, visible: list[int] | None) -> list[int] | None:
    """Intersect a request's document filter with what the caller may see.

    Never returns an empty list (that would read as "no filter")."""
    if visible is None:
        return list(requested) if requested else None
    if not requested:
        return list(visible)
    allowed = set(visible)
    scoped = [d for d in requested if d in allowed]
    return scoped or list(NO_DOCUMENTS)


async def can_read_document(db: AsyncSession, principal: Principal, document) -> bool:
    visible = await visible_document_ids(db, principal, document.workspace_id)
    return visible is None or document.id in visible


async def require_document(db: AsyncSession, principal: Principal, document_id: int,
                           min_role: str = "viewer"):
    """The document, if the caller can read it and holds ``min_role`` in its
    workspace. Invisible documents answer 404, like missing ones."""
    from app.models.document import Document

    doc = await db.get(Document, document_id)
    if doc is None:
        raise _not_found("Document")
    role = await workspace_role(db, principal, doc.workspace_id)
    if role is None or not await can_read_document(db, principal, doc):
        raise _not_found("Document")
    if ROLE_RANK[role] < ROLE_RANK[min_role]:
        raise _forbidden(f"This action needs the {min_role} role in the workspace")
    return doc


async def can_manage_document_access(db: AsyncSession, principal: Principal, document) -> bool:
    """Owners manage every document's access; editors only their own uploads."""
    role = await workspace_role(db, principal, document.workspace_id)
    if role == "owner":
        return True
    return (role == "editor" and principal.is_user and document.uploaded_by == principal.user_id)


def require_admin(principal: Principal) -> None:
    if not principal.is_admin:
        raise _forbidden("Administrator only")
