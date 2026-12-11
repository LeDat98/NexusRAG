"""
Skills (F3, app.services.skills).

All routes are under a workspace the caller may open (viewer or above):

* ``GET    /workspaces/{ws}/skills``: the caller's personal skills and the
  workspace's skills, each with whether the caller may change it.
* ``GET    /workspaces/{ws}/skills/{id}``: one skill with its files.
* ``POST   /workspaces/{ws}/skills``: create (``scope`` personal or
  workspace; a workspace skill needs editor). Refused with 422 and the list
  of problems when the skill fails the checks.
* ``PATCH``, ``DELETE /workspaces/{ws}/skills/{id}``.
* ``POST   /workspaces/{ws}/skills/check``: the checks without saving.
* ``POST   /workspaces/{ws}/skills/import``: read a SKILL.md or .zip and
  return it as a draft with its checks (nothing is saved: people read a
  skill before they use it).
* ``GET    /workspaces/{ws}/skills/{id}/export``: the skill as a .zip in
  the Agent Skills layout.
* ``POST   /workspaces/{ws}/skills/draft``: a draft written by the model
  from a chat or a short brief (app.services.skill_drafts), never saved.

Changes go to the audit log like every other write.
"""
from __future__ import annotations

import logging
from datetime import datetime

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, get_principal
from app.core.authz import ROLE_RANK, require_workspace, workspace_role
from app.core.deps import get_db
from app.services import skills as sk
from app.services.skill_drafts import DraftIn

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/workspaces", tags=["skills"])

MAX_PER_SCOPE = 100
UPLOAD_MAX_BYTES = 3 * 1024 * 1024


class SkillIn(BaseModel):
    scope: str = Field(default="personal", pattern="^(personal|workspace)$")
    name: str = Field(max_length=200)
    description: str = Field(max_length=4000)
    body: str = Field(max_length=200_000)
    license: str | None = Field(default=None, max_length=1000)
    compatibility: str | None = Field(default=None, max_length=2000)
    metadata: dict[str, str] | None = None
    files: dict[str, str] | None = None
    enabled: bool = True
    source: str = Field(default="manual", pattern="^(manual|ai_chat|ai_brief|import)$")


class SkillPatch(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    body: str | None = Field(default=None, max_length=200_000)
    license: str | None = Field(default=None, max_length=1000)
    compatibility: str | None = Field(default=None, max_length=2000)
    metadata: dict[str, str] | None = None
    files: dict[str, str] | None = None
    enabled: bool | None = None


class SkillCheck(BaseModel):
    name: str = Field(default="", max_length=200)
    description: str = Field(default="", max_length=4000)
    body: str = Field(default="", max_length=200_000)
    files: dict[str, str] | None = None
    license: str | None = Field(default=None, max_length=1000)
    compatibility: str | None = Field(default=None, max_length=2000)


def _dict(s, can_edit: bool, *, with_files: bool = False) -> dict:
    out = {
        "id": s.id, "name": s.name, "description": s.description, "body": s.body,
        "scope": "workspace" if s.workspace_id else "personal",
        "license": s.license, "compatibility": s.compatibility, "metadata": s.meta or None,
        "file_names": sorted((s.files or {}).keys()), "enabled": s.enabled, "source": s.source,
        "use_count": s.use_count, "last_used_at": s.last_used_at.isoformat() if s.last_used_at else None,
        "created_at": s.created_at.isoformat() if s.created_at else None,
        "updated_at": s.updated_at.isoformat() if s.updated_at else None,
        "can_edit": can_edit,
    }
    if with_files:
        out["files"] = dict(s.files or {})
    return out


async def _can_share(db: AsyncSession, principal: Principal, workspace_id: int) -> bool:
    role = await workspace_role(db, principal, workspace_id)
    return role is not None and ROLE_RANK[role] >= ROLE_RANK["editor"]


def _visible(workspace_id: int, principal: Principal):
    from app.models.skill import Skill

    return or_(and_(*sk.personal_filter(Skill, principal.user_id)), Skill.workspace_id == workspace_id)


async def _get(db: AsyncSession, principal: Principal, workspace_id: int, skill_id: int):
    from app.models.skill import Skill

    s = (await db.execute(select(Skill).where(Skill.id == skill_id, _visible(workspace_id, principal))
                          )).scalar_one_or_none()
    if s is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Skill not found")
    return s


def _can_edit(s, share: bool) -> bool:
    return share if s.workspace_id else True


def _refuse(result: sk.Lint):
    raise HTTPException(422, {"message": "The skill has problems to fix", **result.as_dict()})


async def _name_taken(db: AsyncSession, principal: Principal, workspace_id: int | None, name: str,
                      skip_id: int | None = None) -> bool:
    from app.models.skill import Skill

    scope = (Skill.workspace_id == workspace_id,) if workspace_id else sk.personal_filter(Skill, principal.user_id)
    q = select(func.count()).select_from(Skill).where(Skill.name == name, *scope)
    if skip_id:
        q = q.where(Skill.id != skip_id)
    return bool(await db.scalar(q))


@router.get("/{workspace_id}/skills")
async def list_skills(workspace_id: int, db: AsyncSession = Depends(get_db),
                      principal: Principal = Depends(get_principal)):
    from app.models.skill import Skill

    await require_workspace(db, principal, workspace_id, "viewer")
    share = await _can_share(db, principal, workspace_id)
    rows = (await db.execute(select(Skill).where(_visible(workspace_id, principal)).order_by(
        Skill.workspace_id.is_not(None), Skill.name))).scalars().all()
    return {"skills": [_dict(s, _can_edit(s, share)) for s in rows], "can_share": share}


@router.post("/{workspace_id}/skills/check")
async def check_skill(workspace_id: int, body: SkillCheck, db: AsyncSession = Depends(get_db),
                      principal: Principal = Depends(get_principal)):
    await require_workspace(db, principal, workspace_id, "viewer")
    return sk.lint(body.name, body.description, body.body, files=body.files, license=body.license,
                   compatibility=body.compatibility).as_dict()


@router.post("/{workspace_id}/skills/import")
async def import_skill(workspace_id: int, file: UploadFile = File(...), db: AsyncSession = Depends(get_db),
                       principal: Principal = Depends(get_principal)):
    await require_workspace(db, principal, workspace_id, "viewer")
    data = await file.read(UPLOAD_MAX_BYTES + 1)
    if len(data) > UPLOAD_MAX_BYTES:
        raise HTTPException(413, "The file is larger than 3 MB")
    try:
        u = sk.unpack(data, file.filename or "")
    except sk.SkillFormatError as e:
        raise HTTPException(422, {"message": str(e), "errors": [], "warnings": []}) from None
    p = u.skill
    result = sk.lint(p.name, p.description, p.body, files=u.files, license=p.license,
                     compatibility=p.compatibility)
    for d in u.dropped:
        result.warnings.append(sk.Issue("files", "dropped", f"Not imported: {d}"))
    if p.allowed_tools:
        result.warnings.append(sk.Issue("allowed-tools", "ignored",
                                        "allowed-tools is not used: NexusRAG gives skills no tools of their own."))
    return {"draft": {"name": p.name, "description": p.description, "body": p.body, "license": p.license,
                      "compatibility": p.compatibility, "metadata": p.metadata, "files": u.files,
                      "source": "import"},
            **result.as_dict()}


@router.post("/{workspace_id}/skills/draft")
async def draft_skill(workspace_id: int, body: DraftIn, db: AsyncSession = Depends(get_db),
                      principal: Principal = Depends(get_principal)):
    from app.services.skill_drafts import draft_endpoint

    return await draft_endpoint(db, principal, workspace_id, body)


@router.get("/{workspace_id}/skills/{skill_id}")
async def get_skill(workspace_id: int, skill_id: int, db: AsyncSession = Depends(get_db),
                    principal: Principal = Depends(get_principal)):
    await require_workspace(db, principal, workspace_id, "viewer")
    s = await _get(db, principal, workspace_id, skill_id)
    return _dict(s, _can_edit(s, await _can_share(db, principal, workspace_id)), with_files=True)


@router.get("/{workspace_id}/skills/{skill_id}/export")
async def export_skill(workspace_id: int, skill_id: int, db: AsyncSession = Depends(get_db),
                       principal: Principal = Depends(get_principal)):
    await require_workspace(db, principal, workspace_id, "viewer")
    s = await _get(db, principal, workspace_id, skill_id)
    md = sk.render_skill_md(s.name, s.description, s.body, license=s.license, compatibility=s.compatibility,
                            metadata=s.meta)
    data = sk.pack(s.name, md, s.files)
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{s.name}.zip"'})


@router.post("/{workspace_id}/skills", status_code=201)
async def create_skill(workspace_id: int, body: SkillIn, db: AsyncSession = Depends(get_db),
                       principal: Principal = Depends(get_principal)):
    from app.models.skill import Skill

    await require_workspace(db, principal, workspace_id, "viewer")
    share = await _can_share(db, principal, workspace_id)
    if body.scope == "workspace" and not share:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only editors and owners can add workspace skills")
    name, description = body.name.strip(), " ".join(body.description.split())
    result = sk.lint(name, description, body.body, files=body.files, license=body.license,
                     compatibility=body.compatibility)
    if not result.ok:
        _refuse(result)
    target_ws = workspace_id if body.scope == "workspace" else None
    if await _name_taken(db, principal, target_ws, name):
        raise HTTPException(status.HTTP_409_CONFLICT, f"A {body.scope} skill named '{name}' already exists")
    scope_filter = (Skill.workspace_id == workspace_id,) if target_ws else sk.personal_filter(Skill, principal.user_id)
    if (await db.scalar(select(func.count()).select_from(Skill).where(*scope_filter)) or 0) >= MAX_PER_SCOPE:
        raise HTTPException(status.HTTP_409_CONFLICT, f"At most {MAX_PER_SCOPE} {body.scope} skills")
    now = datetime.utcnow()
    s = Skill(user_id=principal.user_id, workspace_id=target_ws, name=name, description=description,
              body=body.body.strip(), license=body.license or None, compatibility=body.compatibility or None,
              meta=body.metadata or None, files=body.files or None, enabled=body.enabled, source=body.source,
              created_at=now, updated_at=now)
    db.add(s)
    await db.commit()
    await db.refresh(s)
    out = _dict(s, True)
    out["warnings"] = result.as_dict()["warnings"]
    return out


@router.patch("/{workspace_id}/skills/{skill_id}")
async def update_skill(workspace_id: int, skill_id: int, body: SkillPatch, db: AsyncSession = Depends(get_db),
                       principal: Principal = Depends(get_principal)):
    await require_workspace(db, principal, workspace_id, "viewer")
    s = await _get(db, principal, workspace_id, skill_id)
    if not _can_edit(s, await _can_share(db, principal, workspace_id)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only editors and owners can change workspace skills")
    fields = body.model_dump(exclude_unset=True)
    name = fields.get("name", s.name).strip()
    description = " ".join(fields.get("description", s.description).split())
    text = fields.get("body", s.body)
    files = fields["files"] if "files" in fields else (s.files or None)
    lic = fields["license"] if "license" in fields else s.license
    comp = fields["compatibility"] if "compatibility" in fields else s.compatibility
    result = sk.lint(name, description, text, files=files, license=lic, compatibility=comp)
    if not result.ok:
        _refuse(result)
    if name != s.name and await _name_taken(db, principal, s.workspace_id, name, skip_id=s.id):
        raise HTTPException(status.HTTP_409_CONFLICT, f"A skill named '{name}' already exists")
    s.name, s.description, s.body = name, description, text.strip()
    s.license, s.compatibility = lic or None, comp or None
    if "metadata" in fields:
        s.meta = fields["metadata"] or None
    s.files = files or None
    if fields.get("enabled") is not None:
        s.enabled = fields["enabled"]
    s.updated_at = datetime.utcnow()
    await db.commit()
    await db.refresh(s)
    out = _dict(s, True)
    out["warnings"] = result.as_dict()["warnings"]
    return out


@router.delete("/{workspace_id}/skills/{skill_id}")
async def delete_skill(workspace_id: int, skill_id: int, db: AsyncSession = Depends(get_db),
                       principal: Principal = Depends(get_principal)):
    await require_workspace(db, principal, workspace_id, "viewer")
    s = await _get(db, principal, workspace_id, skill_id)
    if not _can_edit(s, await _can_share(db, principal, workspace_id)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only editors and owners can delete workspace skills")
    await db.delete(s)
    await db.commit()
    return JSONResponse({"deleted": skill_id})

