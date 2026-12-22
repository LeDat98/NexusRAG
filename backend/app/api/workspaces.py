"""
Knowledge Base (Workspace) CRUD, members, settings, usage and audit endpoints.

Roles (see ``app.core.authz``): viewers read, editors change content, owners
manage members and the workspace's model, key, budget and retention.
"""
import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, encrypt_secret, get_principal
from app.core.authz import (ROLE_RANK, accessible_workspace_ids, require_workspace, visible_document_ids,
                            workspace_role)
from app.core.config import settings
from app.core.deps import get_db
from app.models.auth import User, WorkspaceMember
from app.models.document import Document, DocumentStatus
from app.models.knowledge_base import KnowledgeBase
from app.schemas.workspace import (
    MemberAdd,
    MemberResponse,
    MemberUpdate,
    WorkspaceCreate,
    WorkspaceResponse,
    WorkspaceSummary,
    WorkspaceUpdate,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/workspaces", tags=["workspaces"])

CHAT_PROVIDERS = ("anthropic", "gemini", "ollama")


async def _doc_counts(db: AsyncSession, kb_id: int, visible: list[int] | None) -> tuple[int, int]:
    base = [Document.workspace_id == kb_id]
    if visible is not None:
        base.append(Document.id.in_(visible))
    total = (await db.execute(select(func.count(Document.id)).where(*base))).scalar() or 0
    indexed = (await db.execute(select(func.count(Document.id))
                                .where(*base, Document.status == DocumentStatus.INDEXED))).scalar() or 0
    return total, indexed


async def _enrich_response(db: AsyncSession, kb: KnowledgeBase, principal: Principal) -> WorkspaceResponse:
    """WorkspaceResponse with counts of the documents the caller can see."""
    role = await workspace_role(db, principal, kb.id)
    total, indexed = await _doc_counts(db, kb.id, await visible_document_ids(db, principal, kb.id))
    owner = role == "owner"
    return WorkspaceResponse(
        id=kb.id,
        name=kb.name,
        description=kb.description,
        system_prompt=kb.system_prompt,
        kg_language=kb.kg_language,
        kg_entity_types=kb.kg_entity_types,
        document_count=total,
        indexed_count=indexed,
        created_at=kb.created_at,
        updated_at=kb.updated_at,
        role=role,
        chat_provider=kb.chat_provider,
        chat_model=kb.chat_model,
        chat_effort=kb.chat_effort,
        allowed_models=kb.allowed_models or None,
        has_api_key=bool(kb.chat_api_key_enc) if owner else False,
        monthly_budget_usd=kb.monthly_budget_usd if owner else None,
        budget_action=(kb.budget_action or "block") if owner else None,
        redact_pii_at_index=bool(kb.redact_pii_at_index),
        retention_days=kb.retention_days,
        allow_web_search=bool(kb.allow_web_search),
        allow_code_execution=bool(kb.allow_code_execution),
        web_allowed_domains=kb.web_allowed_domains,
    )


async def _visible_workspaces(db: AsyncSession, principal: Principal, order) -> list[KnowledgeBase]:
    ids = await accessible_workspace_ids(db, principal)
    q = select(KnowledgeBase).order_by(order)
    if ids is not None:
        q = q.where(KnowledgeBase.id.in_(ids or [-1]))
    return list((await db.execute(q)).scalars().all())


@router.get("", response_model=list[WorkspaceResponse])
async def list_workspaces(db: AsyncSession = Depends(get_db), principal: Principal = Depends(get_principal)):
    """Workspaces the caller is a member of (all of them for admins)."""
    kbs = await _visible_workspaces(db, principal, KnowledgeBase.updated_at.desc())
    return [await _enrich_response(db, kb, principal) for kb in kbs]


@router.post("", response_model=WorkspaceResponse, status_code=status.HTTP_201_CREATED)
async def create_workspace(
    body: WorkspaceCreate,
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    """Create a workspace; the creator becomes its owner."""
    kb = KnowledgeBase(
        name=body.name,
        description=body.description,
        kg_language=body.kg_language,
        kg_entity_types=body.kg_entity_types,
        created_by=principal.user_id,
    )
    db.add(kb)
    await db.flush()
    if principal.is_user:
        db.add(WorkspaceMember(workspace_id=kb.id, user_id=principal.user_id, role="owner"))
    await db.commit()
    await db.refresh(kb)
    return await _enrich_response(db, kb, principal)


@router.get("/summary", response_model=list[WorkspaceSummary])
async def list_workspace_summaries(db: AsyncSession = Depends(get_db),
                                   principal: Principal = Depends(get_principal)):
    """Compact list for dropdown selectors."""
    summaries = []
    for kb in await _visible_workspaces(db, principal, KnowledgeBase.name):
        total, _ = await _doc_counts(db, kb.id, await visible_document_ids(db, principal, kb.id))
        summaries.append(WorkspaceSummary(id=kb.id, name=kb.name, document_count=total))
    return summaries


@router.get("/{workspace_id}", response_model=WorkspaceResponse)
async def get_workspace(
    workspace_id: int,
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    kb = await require_workspace(db, principal, workspace_id)
    return await _enrich_response(db, kb, principal)


@router.put("/{workspace_id}", response_model=WorkspaceResponse)
async def update_workspace(
    workspace_id: int,
    body: WorkspaceUpdate,
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    """Editors change name, description, prompt and KG settings; the model,
    API key, budget, PII redaction and retention need the owner role."""
    owner_change = any(getattr(body, f) is not None for f in WorkspaceUpdate.OWNER_FIELDS) or body.clear_budget
    kb = await require_workspace(db, principal, workspace_id, "owner" if owner_change else "editor")

    if body.name is not None:
        kb.name = body.name
    if body.description is not None:
        kb.description = body.description
    if body.system_prompt is not None:
        # Empty string → reset to default (None)
        kb.system_prompt = body.system_prompt or None
    if body.kg_language is not None:
        kb.kg_language = body.kg_language or None
    if body.kg_entity_types is not None:
        kb.kg_entity_types = body.kg_entity_types or None

    if body.chat_provider is not None:
        provider = body.chat_provider.strip().lower()
        if provider and provider not in CHAT_PROVIDERS:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"chat_provider must be one of {CHAT_PROVIDERS}")
        server = settings.LLM_PROVIDER.lower()
        if (provider or server) != (kb.chat_provider or server):
            kb.allowed_models = None  # they name models of the old provider
        kb.chat_provider = provider or None
        if not provider:
            kb.chat_model = None
            kb.chat_api_key_enc = None
    if body.chat_model is not None:
        kb.chat_model = body.chat_model.strip() or None
    if body.chat_effort is not None:
        kb.chat_effort = body.chat_effort or None
    if body.allowed_models is not None:
        kb.allowed_models = list(dict.fromkeys(body.allowed_models)) or None
    if body.chat_api_key is not None:
        kb.chat_api_key_enc = encrypt_secret(body.chat_api_key.strip()) if body.chat_api_key.strip() else None
    if body.clear_budget:
        kb.monthly_budget_usd = None
    elif body.monthly_budget_usd is not None:
        kb.monthly_budget_usd = body.monthly_budget_usd or None
    if body.budget_action is not None:
        kb.budget_action = body.budget_action
    if body.redact_pii_at_index is not None:
        kb.redact_pii_at_index = body.redact_pii_at_index
    if body.retention_days is not None:
        kb.retention_days = body.retention_days or None
    if body.allow_web_search is not None:
        kb.allow_web_search = body.allow_web_search
    if body.allow_code_execution is not None:
        kb.allow_code_execution = body.allow_code_execution
    if body.web_allowed_domains is not None:
        from app.services.research import normalize_domains
        try:
            kb.web_allowed_domains = normalize_domains(body.web_allowed_domains) or None
        except ValueError as e:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from None
    if kb.chat_model and not kb.chat_provider:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Set chat_provider together with chat_model")

    await db.commit()
    await db.refresh(kb)
    from app.services.llm import clear_workspace_provider_cache
    clear_workspace_provider_cache(workspace_id)
    return await _enrich_response(db, kb, principal)


@router.delete("/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_workspace(
    workspace_id: int,
    db: AsyncSession = Depends(get_db),
    principal: Principal = Depends(get_principal),
):
    """Delete a knowledge base and all its documents (owner)."""
    kb = await require_workspace(db, principal, workspace_id, "owner")

    # Clean up vector store and KG data
    try:
        from app.services.vector_store import get_vector_store
        vs = get_vector_store(workspace_id)
        vs.delete_collection()
    except Exception as e:
        logger.warning(f"Failed to delete vector collection for workspace {workspace_id}: {e}")

    try:
        from app.services.knowledge_graph_service import KnowledgeGraphService
        kg = KnowledgeGraphService(workspace_id)
        kg.delete_project_data()
    except Exception as e:
        logger.warning(f"Failed to delete KG data for workspace {workspace_id}: {e}")

    # Clean up image files. Parser output is kept by workspace id, so another
    # database's workspace with the same id may share the folder: remove this
    # workspace's images, and the folder only once nothing else is left in it.
    import shutil
    from pathlib import Path
    from app.core import instance
    from app.models.document import DocumentImage
    image_paths = (await db.execute(
        select(DocumentImage.file_path).join(Document, DocumentImage.document_id == Document.id)
        .where(Document.workspace_id == workspace_id)
    )).scalars().all()
    for p in image_paths:
        if p:
            Path(p).unlink(missing_ok=True)
    images_dir = settings.BASE_DIR / "data" / "docling" / f"kb_{workspace_id}"
    if images_dir.exists() and (
        instance.current() is None or not any(f.is_file() for f in images_dir.rglob("*"))
    ):
        shutil.rmtree(images_dir, ignore_errors=True)
    from app.services.file_search import remove_workspace_files
    remove_workspace_files(workspace_id)

    await db.delete(kb)
    await db.commit()


# ---------------------------------------------------------------------------
# Members
# ---------------------------------------------------------------------------

async def _members(db: AsyncSession, workspace_id: int) -> list[MemberResponse]:
    rows = await db.execute(
        select(WorkspaceMember, User).join(User, User.id == WorkspaceMember.user_id)
        .where(WorkspaceMember.workspace_id == workspace_id).order_by(User.email))
    return [MemberResponse(user_id=u.id, email=u.email, name=u.name or "", role=m.role, created_at=m.created_at)
            for m, u in rows]


async def _owner_count(db: AsyncSession, workspace_id: int) -> int:
    return (await db.execute(select(func.count(WorkspaceMember.id)).where(
        WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.role == "owner"))).scalar() or 0


@router.get("/{workspace_id}/members", response_model=list[MemberResponse])
async def list_members(workspace_id: int, db: AsyncSession = Depends(get_db),
                       principal: Principal = Depends(get_principal)):
    await require_workspace(db, principal, workspace_id)
    return await _members(db, workspace_id)


@router.post("/{workspace_id}/members", response_model=list[MemberResponse], status_code=201)
async def add_member(workspace_id: int, body: MemberAdd, request: Request, db: AsyncSession = Depends(get_db),
                     principal: Principal = Depends(get_principal)):
    """Add an existing account by e-mail (owner)."""
    await require_workspace(db, principal, workspace_id, "owner")
    user = (await db.execute(select(User).where(User.email == body.email.strip().lower()))).scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No active account with this e-mail")
    request.state.audit = {"resource": f"user:{user.id}", "details": {"role": body.role}}
    existing = (await db.execute(select(WorkspaceMember).where(
        WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == user.id))).scalar_one_or_none()
    if existing:
        raise HTTPException(status.HTTP_409_CONFLICT, "Already a member; change the role instead")
    db.add(WorkspaceMember(workspace_id=workspace_id, user_id=user.id, role=body.role))
    await db.commit()
    return await _members(db, workspace_id)


@router.patch("/{workspace_id}/members/{user_id}", response_model=list[MemberResponse])
async def update_member(workspace_id: int, user_id: int, body: MemberUpdate, request: Request,
                        db: AsyncSession = Depends(get_db), principal: Principal = Depends(get_principal)):
    await require_workspace(db, principal, workspace_id, "owner")
    m = (await db.execute(select(WorkspaceMember).where(
        WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == user_id))).scalar_one_or_none()
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not a member")
    if m.role == "owner" and body.role != "owner" and await _owner_count(db, workspace_id) <= 1:
        raise HTTPException(status.HTTP_409_CONFLICT, "A workspace needs at least one owner")
    request.state.audit = {"details": {"from": m.role, "to": body.role}}
    m.role = body.role
    await db.commit()
    return await _members(db, workspace_id)


@router.delete("/{workspace_id}/members/{user_id}", status_code=204)
async def remove_member(workspace_id: int, user_id: int, db: AsyncSession = Depends(get_db),
                        principal: Principal = Depends(get_principal)):
    """Owners remove anyone; any member may leave."""
    self_leave = principal.is_user and principal.user_id == user_id
    await require_workspace(db, principal, workspace_id, "viewer" if self_leave else "owner")
    m = (await db.execute(select(WorkspaceMember).where(
        WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == user_id))).scalar_one_or_none()
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not a member")
    if m.role == "owner" and await _owner_count(db, workspace_id) <= 1:
        raise HTTPException(status.HTTP_409_CONFLICT, "A workspace needs at least one owner")
    await db.delete(m)
    await db.commit()


# ---------------------------------------------------------------------------
# Usage and audit
# ---------------------------------------------------------------------------

@router.get("/{workspace_id}/usage")
async def workspace_usage(workspace_id: int, since: datetime | None = None, db: AsyncSession = Depends(get_db),
                          principal: Principal = Depends(get_principal)):
    """Month-to-date LLM spend (owners: per user; others: their own)."""
    from app.services.budget import usage_report

    await require_workspace(db, principal, workspace_id)
    role = await workspace_role(db, principal, workspace_id)
    if ROLE_RANK[role] >= ROLE_RANK["owner"]:
        report = await usage_report(db, workspace_id=workspace_id, since=since)
    else:
        report = await usage_report(db, workspace_id=workspace_id, user_id=principal.user_id, since=since)
    kb = await db.get(KnowledgeBase, workspace_id)
    report["monthly_budget_usd"] = kb.monthly_budget_usd
    return report


@router.get("/{workspace_id}/budget")
async def workspace_budget(workspace_id: int, db: AsyncSession = Depends(get_db),
                           principal: Principal = Depends(get_principal)):
    """What the chat screen shows about cost: the workspace's chat model and
    its billing kind (paid / local / unpriced), and the caller's budgets this
    month with level, action and forecast. Dollar amounts of the workspace
    budget are for owners; members see its share and level."""
    from app.services import budget as bg
    from app.services.llm import pricing

    kb = await require_workspace(db, principal, workspace_id)
    role = await workspace_role(db, principal, workspace_id)
    owner = ROLE_RANK[role] >= ROLE_RANK["owner"]
    st = await bg.budget_status(db, principal, kb)
    limits = []
    for x in st.limits:
        x = {**x, "ratio": round(x["ratio"], 4)}
        if x["scope"] == "workspace" and not owner:
            x["spent_usd"] = x["limit_usd"] = None
        limits.append(x)
    unpriced = await bg.unpriced_requests(db, workspace_id=workspace_id,
                                          user_id=None if owner else principal.user_id)
    return {
        "model": pricing.describe(*pricing.workspace_model(kb)),
        "limits": limits,
        "blocked": bool(st.exceeded),
        "resets_at": bg.month_end().isoformat() + "Z",
        "unpriced_requests": unpriced,
        "thresholds": {"notice": settings.NEXUSRAG_BUDGET_NOTICE_RATIO, "warn": settings.NEXUSRAG_BUDGET_WARN_RATIO},
    }


@router.get("/{workspace_id}/models")
async def workspace_models(workspace_id: int, db: AsyncSession = Depends(get_db),
                           principal: Principal = Depends(get_principal)):
    """The models a chat can run on here, with their prices, effort levels
    and whether this workspace allows them (any member)."""
    from app.services.llm import choice

    kb = await require_workspace(db, principal, workspace_id)
    return await choice.describe_options(kb)


@router.get("/{workspace_id}/audit")
async def workspace_audit(workspace_id: int, db: AsyncSession = Depends(get_db),
                          principal: Principal = Depends(get_principal),
                          limit: int = Query(default=100, ge=1, le=1000), offset: int = Query(default=0, ge=0)):
    """The workspace's audit trail (owner)."""
    from app.api.auth import query_audit

    await require_workspace(db, principal, workspace_id, "owner")
    return await query_audit(db, workspace_id=workspace_id, limit=limit, offset=offset)
