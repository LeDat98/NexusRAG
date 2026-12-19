"""
The organization's catalog of skills (F5, docs/design/08_FEATURES.md §8).

Catalog-wide routes (any signed-in user; review routes need an admin):

* ``GET  /catalog/skills?q=&workspace_id=``: published items; with a
  workspace, whether each one is installed there and has an update.
* ``GET  /catalog/skills/{id}``: one item and its published content.
* ``POST /catalog/submissions``: send a skill of a workspace (editor or
  above) or a personal skill, frozen as it is now, for review.
* ``GET  /catalog/submissions?scope=mine|all&status=``: the caller's
  submissions; ``all`` is the admins' review queue.
* ``GET  /catalog/versions/{id}``: a version with its checks and what it
  changes from the published one.
* ``POST /catalog/versions/{id}/publish|reject|withdraw``.
* ``POST /catalog/skills/{id}/takedown|restore`` (admin).

Per workspace (editor or above to change anything):

* ``POST /workspaces/{ws}/catalog/skills/{id}/install``
* ``GET  /workspaces/{ws}/catalog/installed``
* ``GET  /workspaces/{ws}/skills/{id}/catalog-update``: what a newer
  version changes, and whether the workspace changed its copy.
* ``POST /workspaces/{ws}/skills/{id}/catalog-update``: apply the version
  the caller looked at. Nothing is ever updated without this call.

Who sees what: published items that are not taken down are seen by every
signed-in user; pending, rejected and withdrawn versions only by their
submitter, the item's owner and admins. Every write goes to the audit log.
"""
from __future__ import annotations

import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import skills as skills_api
from app.core.auth import Principal, get_principal
from app.core.authz import require_workspace
from app.core.deps import get_db
from app.services import catalog as cat

logger = logging.getLogger(__name__)

router = APIRouter(tags=["catalog"])

LIST_MAX = 500


class SubmissionIn(BaseModel):
    workspace_id: int
    skill_id: int
    note: str | None = Field(default=None, max_length=4000)


class ReviewIn(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


class ReasonIn(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)


class UpdateIn(BaseModel):
    version_id: int
    overwrite: bool = False


def _not_found(what: str = "Catalog item") -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, f"{what} not found")


def _require_admin(principal: Principal) -> None:
    if not principal.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only admins review the catalog")


def _is(principal: Principal, user_id: int | None) -> bool:
    return principal.user_id is not None and principal.user_id == user_id


def _listed(item) -> bool:
    return item.published_version_id is not None and item.taken_down_at is None


def _owns(principal: Principal, item) -> bool:
    return principal.is_admin or _is(principal, item.submitted_by)


def _can_see_version(principal: Principal, item, v) -> bool:
    if principal.is_admin or _is(principal, v.submitted_by) or _is(principal, item.submitted_by):
        return True
    return _listed(item) and v.status == "published"


def _ts(d: datetime | None) -> str | None:
    return d.isoformat() if d else None


def _version_dict(v, item, *, full: bool = False) -> dict:
    out = {
        "id": v.id, "item_id": item.id, "name": item.name, "number": v.number, "status": v.status,
        "description": (v.snapshot or {}).get("description", ""), "note": v.note,
        "submitted_by": v.submitted_by, "submitted_at": _ts(v.submitted_at),
        "reviewed_at": _ts(v.reviewed_at), "review_note": v.review_note, "content_hash": v.content_hash,
        "is_published": item.published_version_id == v.id,
    }
    if full:
        snap = cat.normalize(v.snapshot)
        out["snapshot"] = snap
        out["skill_md"] = cat.skill_md(snap)
        out["file_names"] = sorted((snap["files"] or {}).keys())
    return out


async def _item(db: AsyncSession, item_id: int):
    from app.models.catalog import CatalogItem

    item = await db.get(CatalogItem, item_id)
    if item is None or item.kind != "skill":
        raise _not_found()
    return item


async def _version(db: AsyncSession, version_id: int):
    from app.models.catalog import CatalogVersion

    v = await db.get(CatalogVersion, version_id)
    if v is None:
        raise _not_found("Version")
    return v, await _item(db, v.item_id)


async def _installs(db: AsyncSession, item_ids: list[int]) -> dict[int, int]:
    from app.models.skill import Skill

    if not item_ids:
        return {}
    rows = await db.execute(select(Skill.catalog_item_id, func.count(func.distinct(Skill.workspace_id)))
                            .where(Skill.catalog_item_id.in_(item_ids), Skill.workspace_id.is_not(None))
                            .group_by(Skill.catalog_item_id))
    return {i: n for i, n in rows.all()}


def _install_state(skill, item) -> dict:
    modified = cat.content_hash(cat.snapshot_of(skill)) != skill.catalog_hash
    listed = _listed(item)
    return {
        "skill_id": skill.id, "skill_name": skill.name, "enabled": skill.enabled,
        "version_id": skill.catalog_version_id,
        "update_available": listed and item.published_version_id != skill.catalog_version_id,
        "modified": modified,
        "taken_down": item.taken_down_at is not None,
        "takedown_reason": item.takedown_reason if item.taken_down_at is not None else None,
    }


# ---------------------------------------------------------------------------
# Browse
# ---------------------------------------------------------------------------

@router.get("/catalog/skills")
async def list_items(q: str | None = None, workspace_id: int | None = None, db: AsyncSession = Depends(get_db),
                     principal: Principal = Depends(get_principal)):
    from app.models.catalog import CatalogItem, CatalogVersion
    from app.models.skill import Skill

    installed: dict[int, Skill] = {}
    if workspace_id is not None:
        await require_workspace(db, principal, workspace_id, "viewer")
        for s in (await db.execute(select(Skill).where(Skill.workspace_id == workspace_id,
                                                       Skill.catalog_item_id.is_not(None)))).scalars():
            installed.setdefault(s.catalog_item_id, s)
    rows = (await db.execute(
        select(CatalogItem, CatalogVersion).join(CatalogVersion, CatalogVersion.id == CatalogItem.published_version_id)
        .where(CatalogItem.kind == "skill", CatalogItem.taken_down_at.is_(None))
        .order_by(CatalogItem.name).limit(LIST_MAX))).all()
    needle = " ".join((q or "").split()).casefold()
    if needle:
        rows = [(i, v) for i, v in rows
                if needle in i.name.casefold() or needle in (v.snapshot or {}).get("description", "").casefold()]
    counts = await _installs(db, [i.id for i, _ in rows])
    items = []
    for item, v in rows:
        d = _version_dict(v, item)
        d.update({"id": item.id, "version_id": v.id, "published_at": _ts(v.reviewed_at),
                  "file_names": sorted(((v.snapshot or {}).get("files") or {}).keys()),
                  "installs": counts.get(item.id, 0), "mine": _is(principal, item.submitted_by)})
        if workspace_id is not None:
            s = installed.get(item.id)
            d["installed"] = _install_state(s, item) if s else None
        items.append(d)
    return {"items": items, "is_admin": principal.is_admin}


@router.get("/catalog/skills/{item_id}")
async def get_item(item_id: int, db: AsyncSession = Depends(get_db),
                   principal: Principal = Depends(get_principal)):
    from app.models.catalog import CatalogVersion

    item = await _item(db, item_id)
    if not (_listed(item) or _owns(principal, item)):
        raise _not_found()
    versions = (await db.execute(select(CatalogVersion).where(CatalogVersion.item_id == item.id)
                                 .order_by(CatalogVersion.number.desc()))).scalars().all()
    published = next((v for v in versions if v.id == item.published_version_id), None)
    return {
        "id": item.id, "name": item.name, "submitted_by": item.submitted_by,
        "listed": _listed(item), "mine": _is(principal, item.submitted_by),
        "taken_down": item.taken_down_at is not None,
        "takedown_reason": item.takedown_reason if _owns(principal, item) else None,
        "published": _version_dict(published, item, full=True) if published else None,
        "versions": [_version_dict(v, item) for v in versions if _can_see_version(principal, item, v)],
        "installs": (await _installs(db, [item.id])).get(item.id, 0),
    }


# ---------------------------------------------------------------------------
# Submit and review
# ---------------------------------------------------------------------------

@router.post("/catalog/submissions", status_code=201)
async def submit(body: SubmissionIn, db: AsyncSession = Depends(get_db),
                 principal: Principal = Depends(get_principal)):
    from app.models.catalog import CatalogItem, CatalogVersion

    await require_workspace(db, principal, body.workspace_id, "editor")
    skill = await skills_api._get(db, principal, body.workspace_id, body.skill_id)
    snap = cat.snapshot_of(skill)
    result = cat.lint(snap)
    if not result.ok:
        raise HTTPException(422, {"message": "The skill has problems to fix before it can be sent",
                                  **result.as_dict()})
    digest = cat.content_hash(snap)
    item = (await db.execute(select(CatalogItem).where(CatalogItem.kind == "skill",
                                                       CatalogItem.name == snap["name"]))).scalar_one_or_none()
    now = datetime.utcnow()
    if item is not None:
        if not _owns(principal, item):
            raise HTTPException(status.HTTP_409_CONFLICT,
                                f"'{item.name}' is already in the catalog and belongs to someone else; "
                                "rename your skill to send it")
        if item.taken_down_at is not None and not principal.is_admin:
            raise HTTPException(status.HTTP_409_CONFLICT, f"'{item.name}' was taken down; ask an admin")
        versions = (await db.execute(select(CatalogVersion).where(CatalogVersion.item_id == item.id))
                    ).scalars().all()
        for v in versions:
            if v.id == item.published_version_id and v.content_hash == digest:
                raise HTTPException(status.HTTP_409_CONFLICT,
                                    f"Nothing changed since version {v.number}, the published one")
            if v.status == "pending" and v.content_hash == digest:
                raise HTTPException(status.HTTP_409_CONFLICT,
                                    f"Version {v.number} with the same content is already waiting for review")
        for v in versions:
            if v.status == "pending":
                v.status, v.review_note, v.reviewed_at = "withdrawn", "Replaced by a newer submission", now
        number = max((v.number for v in versions), default=0) + 1
    else:
        item = CatalogItem(kind="skill", name=snap["name"], submitted_by=principal.user_id, created_at=now,
                           updated_at=now)
        db.add(item)
        await db.flush()
        number = 1
    v = CatalogVersion(item_id=item.id, number=number, status="pending", snapshot=snap, content_hash=digest,
                       note=(body.note or "").strip() or None, submitted_by=principal.user_id, submitted_at=now,
                       source_workspace_id=body.workspace_id, source_skill_id=skill.id)
    db.add(v)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Someone sent the same skill at the same time; try again"
                            ) from None
    await db.refresh(v)
    from app.services import notify_events
    await notify_events.catalog_submitted(db, item, v)
    out = _version_dict(v, item)
    out["warnings"] = result.as_dict()["warnings"]
    return out


@router.get("/catalog/submissions")
async def list_submissions(scope: str = "mine", status_: str | None = Query(default=None, alias="status"),
                           db: AsyncSession = Depends(get_db), principal: Principal = Depends(get_principal)):
    from app.models.catalog import CatalogItem, CatalogVersion

    q = (select(CatalogVersion, CatalogItem).join(CatalogItem, CatalogItem.id == CatalogVersion.item_id)
         .where(CatalogItem.kind == "skill"))     # connectors are added by admins, not reviewed here
    if scope == "all":
        _require_admin(principal)
    elif scope == "mine":
        if principal.user_id is None:
            q = q.where(CatalogVersion.submitted_by.is_(None))
        else:
            q = q.where(CatalogVersion.submitted_by == principal.user_id)
    else:
        raise HTTPException(422, "scope is mine or all")
    if status_:
        q = q.where(CatalogVersion.status == status_)
    rows = (await db.execute(q.order_by(CatalogVersion.submitted_at.desc(), CatalogVersion.id.desc())
                             .limit(LIST_MAX))).all()
    return {"submissions": [_version_dict(v, item) | {"taken_down": item.taken_down_at is not None}
                            for v, item in rows]}


@router.get("/catalog/versions/{version_id}")
async def get_version(version_id: int, db: AsyncSession = Depends(get_db),
                      principal: Principal = Depends(get_principal)):
    from app.models.catalog import CatalogVersion

    v, item = await _version(db, version_id)
    if not _can_see_version(principal, item, v):
        raise _not_found("Version")
    out = _version_dict(v, item, full=True)
    out["checks"] = cat.lint(v.snapshot).as_dict()
    out["hash_ok"] = cat.content_hash(v.snapshot) == v.content_hash
    out["taken_down"] = item.taken_down_at is not None
    published = (await db.get(CatalogVersion, item.published_version_id)) if item.published_version_id else None
    if published is not None and published.id != v.id:
        out["compared_to"] = published.number
        out["changes"] = cat.diff(published.snapshot, v.snapshot)
    else:
        out["compared_to"] = None
        out["changes"] = cat.diff(None, v.snapshot) if published is None else []
    return out


@router.post("/catalog/versions/{version_id}/publish")
async def publish(version_id: int, body: ReviewIn | None = None, db: AsyncSession = Depends(get_db),
                  principal: Principal = Depends(get_principal)):
    from app.models.catalog import CatalogVersion

    _require_admin(principal)
    v, item = await _version(db, version_id)
    if v.status != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, f"Only a pending version can be published (this one is "
                                                      f"{v.status})")
    if item.taken_down_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "The item was taken down; restore it first")
    if cat.content_hash(v.snapshot) != v.content_hash:
        raise HTTPException(status.HTTP_409_CONFLICT, "The stored content does not match its hash")
    result = cat.lint(v.snapshot)
    if not result.ok:
        raise HTTPException(422, {"message": "The version fails the checks and cannot be published",
                                  **result.as_dict()})
    current = (await db.get(CatalogVersion, item.published_version_id)) if item.published_version_id else None
    if current is not None and current.number > v.number:
        raise HTTPException(status.HTTP_409_CONFLICT, "A newer version is already published")
    now = datetime.utcnow()
    v.status, v.reviewed_by, v.reviewed_at = "published", principal.user_id, now
    v.review_note = ((body.note or "").strip() or None) if body else None
    item.published_version_id, item.updated_at = v.id, now
    await db.commit()
    from app.services import notify_events
    await notify_events.catalog_reviewed(db, item, v, published=True)
    await notify_events.catalog_published(db, item, v)
    return _version_dict(v, item)


@router.post("/catalog/versions/{version_id}/reject")
async def reject(version_id: int, body: ReasonIn, db: AsyncSession = Depends(get_db),
                 principal: Principal = Depends(get_principal)):
    _require_admin(principal)
    v, item = await _version(db, version_id)
    if v.status != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, f"Only a pending version can be rejected (this one is "
                                                      f"{v.status})")
    reason = body.reason.strip()
    if not reason:
        raise HTTPException(422, "Say why, so the submitter can fix it")
    v.status, v.reviewed_by, v.reviewed_at, v.review_note = "rejected", principal.user_id, datetime.utcnow(), reason
    await db.commit()
    from app.services import notify_events
    await notify_events.catalog_reviewed(db, item, v, published=False)
    return _version_dict(v, item)


@router.post("/catalog/versions/{version_id}/withdraw")
async def withdraw(version_id: int, db: AsyncSession = Depends(get_db),
                   principal: Principal = Depends(get_principal)):
    v, item = await _version(db, version_id)
    if not (principal.is_admin or _is(principal, v.submitted_by)):
        if _can_see_version(principal, item, v):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the submitter can withdraw a version")
        raise _not_found("Version")
    if v.status != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, f"Only a pending version can be withdrawn (this one is "
                                                      f"{v.status})")
    v.status, v.reviewed_at, v.review_note = "withdrawn", datetime.utcnow(), "Withdrawn by the submitter"
    await db.commit()
    from app.services import notify_events
    await notify_events.catalog_reviewed(db, item, v, published=None)
    return _version_dict(v, item)


@router.post("/catalog/skills/{item_id}/takedown")
async def takedown(item_id: int, body: ReasonIn, db: AsyncSession = Depends(get_db),
                   principal: Principal = Depends(get_principal)):
    _require_admin(principal)
    item = await _item(db, item_id)
    reason = body.reason.strip()
    if not reason:
        raise HTTPException(422, "Say why: workspaces that installed it will see the reason")
    now = datetime.utcnow()
    item.taken_down_at, item.taken_down_by, item.takedown_reason, item.updated_at = now, principal.user_id, reason, now
    await db.commit()
    from app.services import notify_events
    await notify_events.catalog_taken_down(db, item, reason)
    return {"id": item.id, "taken_down": True, "takedown_reason": reason}


@router.post("/catalog/skills/{item_id}/restore")
async def restore(item_id: int, db: AsyncSession = Depends(get_db),
                  principal: Principal = Depends(get_principal)):
    _require_admin(principal)
    item = await _item(db, item_id)
    item.taken_down_at = item.taken_down_by = item.takedown_reason = None
    item.updated_at = datetime.utcnow()
    await db.commit()
    return {"id": item.id, "taken_down": False}


# ---------------------------------------------------------------------------
# Install and update
# ---------------------------------------------------------------------------

def _apply(skill, snap: dict) -> None:
    s = cat.normalize(snap)
    skill.name, skill.description, skill.body = s["name"], s["description"], s["body"]
    skill.license, skill.compatibility, skill.meta, skill.files = (s["license"], s["compatibility"], s["metadata"],
                                                                    s["files"])


async def _published(db: AsyncSession, item):
    from app.models.catalog import CatalogVersion

    v = await db.get(CatalogVersion, item.published_version_id) if item.published_version_id else None
    if v is None:
        raise _not_found()
    if cat.content_hash(v.snapshot) != v.content_hash:
        raise HTTPException(status.HTTP_409_CONFLICT, "The stored content does not match its hash")
    return v


@router.post("/workspaces/{workspace_id}/catalog/skills/{item_id}/install", status_code=201)
async def install(workspace_id: int, item_id: int, db: AsyncSession = Depends(get_db),
                  principal: Principal = Depends(get_principal)):
    from app.models.skill import Skill

    await require_workspace(db, principal, workspace_id, "editor")
    item = await _item(db, item_id)
    if not _listed(item):
        if _owns(principal, item):
            raise HTTPException(status.HTTP_409_CONFLICT, "Only a published item that is not taken down can be "
                                                          "installed")
        raise _not_found()
    v = await _published(db, item)
    existing = (await db.execute(select(Skill).where(Skill.workspace_id == workspace_id,
                                                     Skill.catalog_item_id == item.id))).scalars().first()
    if existing is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, {"message": f"'{item.name}' is already installed here",
                                                       "skill_id": existing.id})
    snap = cat.normalize(v.snapshot)
    if await skills_api._name_taken(db, principal, workspace_id, snap["name"]):
        raise HTTPException(status.HTTP_409_CONFLICT, f"This workspace already has a skill named '{snap['name']}'")
    n = await db.scalar(select(func.count()).select_from(Skill).where(Skill.workspace_id == workspace_id)) or 0
    if n >= skills_api.MAX_PER_SCOPE:
        raise HTTPException(status.HTTP_409_CONFLICT, f"At most {skills_api.MAX_PER_SCOPE} workspace skills")
    now = datetime.utcnow()
    s = Skill(user_id=principal.user_id, workspace_id=workspace_id, enabled=True, source="catalog",
              catalog_item_id=item.id, catalog_version_id=v.id, catalog_hash=v.content_hash,
              created_at=now, updated_at=now)
    _apply(s, snap)
    db.add(s)
    await db.commit()
    await db.refresh(s)
    out = skills_api._dict(s, True)
    out["catalog"] = _install_state(s, item) | {"version": v.number}
    return out


@router.get("/workspaces/{workspace_id}/catalog/installed")
async def installed(workspace_id: int, db: AsyncSession = Depends(get_db),
                    principal: Principal = Depends(get_principal)):
    from app.models.catalog import CatalogItem, CatalogVersion
    from app.models.skill import Skill

    await require_workspace(db, principal, workspace_id, "viewer")
    rows = (await db.execute(select(Skill, CatalogItem).join(CatalogItem, CatalogItem.id == Skill.catalog_item_id)
                             .where(Skill.workspace_id == workspace_id).order_by(Skill.name))).all()
    ids = {s.catalog_version_id for s, _ in rows} | {i.published_version_id for _, i in rows}
    ids.discard(None)
    numbers = {v.id: v.number for v in (await db.execute(
        select(CatalogVersion).where(CatalogVersion.id.in_(ids)))).scalars()} if ids else {}
    out = []
    for s, item in rows:
        d = _install_state(s, item)
        d.update({"item_id": item.id, "name": item.name, "version": numbers.get(s.catalog_version_id),
                  "latest_version": numbers.get(item.published_version_id) if _listed(item) else None})
        out.append(d)
    return {"installed": out}


async def _installed_skill(db: AsyncSession, principal: Principal, workspace_id: int, skill_id: int):
    s = await skills_api._get(db, principal, workspace_id, skill_id)
    if s.workspace_id != workspace_id or s.catalog_item_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This skill was not installed from the catalog")
    return s, await _item(db, s.catalog_item_id)


@router.get("/workspaces/{workspace_id}/skills/{skill_id}/catalog-update")
async def update_preview(workspace_id: int, skill_id: int, db: AsyncSession = Depends(get_db),
                         principal: Principal = Depends(get_principal)):
    from app.models.catalog import CatalogVersion

    await require_workspace(db, principal, workspace_id, "viewer")
    s, item = await _installed_skill(db, principal, workspace_id, skill_id)
    mine = await db.get(CatalogVersion, s.catalog_version_id) if s.catalog_version_id else None
    state = _install_state(s, item)
    out = state | {"item_id": item.id, "version": mine.number if mine else None, "latest": None,
                   "changes": [], "local_changes": []}
    if mine is not None and state["modified"]:
        out["local_changes"] = cat.diff(mine.snapshot, cat.snapshot_of(s))
    if _listed(item):
        latest = await _published(db, item)
        out["latest"] = {"version_id": latest.id, "number": latest.number, "note": latest.note,
                         "published_at": _ts(latest.reviewed_at)}
        if latest.id != s.catalog_version_id:
            out["changes"] = cat.diff(mine.snapshot if mine else None, latest.snapshot)
    return out


@router.post("/workspaces/{workspace_id}/skills/{skill_id}/catalog-update")
async def apply_update(workspace_id: int, skill_id: int, body: UpdateIn, db: AsyncSession = Depends(get_db),
                       principal: Principal = Depends(get_principal)):
    await require_workspace(db, principal, workspace_id, "editor")
    s, item = await _installed_skill(db, principal, workspace_id, skill_id)
    if not _listed(item):
        raise HTTPException(status.HTTP_409_CONFLICT, "The item is no longer in the catalog"
                            + (f": {item.takedown_reason}" if item.takedown_reason else ""))
    latest = await _published(db, item)
    if body.version_id != latest.id:
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "stale", "message": "A newer version was "
                                                       "published since you looked; review it first",
                                                       "latest_version_id": latest.id})
    modified = cat.content_hash(cat.snapshot_of(s)) != s.catalog_hash
    if latest.id == s.catalog_version_id and not modified:
        raise HTTPException(status.HTTP_409_CONFLICT, "Already at this version")
    if modified and not body.overwrite:
        raise HTTPException(status.HTTP_409_CONFLICT, {"code": "modified", "message": "This workspace changed "
                                                       "its copy; updating replaces those changes"})
    snap = cat.normalize(latest.snapshot)
    result = cat.lint(snap)
    if not result.ok:
        raise HTTPException(422, {"message": "The version fails the current checks", **result.as_dict()})
    if snap["name"] != s.name and await skills_api._name_taken(db, principal, workspace_id, snap["name"],
                                                               skip_id=s.id):
        raise HTTPException(status.HTTP_409_CONFLICT, f"This workspace already has a skill named '{snap['name']}'")
    _apply(s, snap)
    s.catalog_version_id, s.catalog_hash, s.updated_at = latest.id, latest.content_hash, datetime.utcnow()
    await db.commit()
    await db.refresh(s)
    out = skills_api._dict(s, True)
    out["catalog"] = _install_state(s, item) | {"version": latest.number}
    return out
