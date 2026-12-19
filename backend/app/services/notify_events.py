"""
The events that become notifications (08 §11, table "Loại sự kiện và người
nhận"): one function per event, called by the code where it happens. Each
decides who is told and how repeats are folded; none raises.

Messages name things (a document, a connector, a tool) but never quote
document content. A link starting ``/w/~/`` means "in the workspace that is
open" (Marketplace and personal budgets belong to no workspace).
"""
from __future__ import annotations

import logging
import re
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import notifications as N

logger = logging.getLogger(__name__)


def _name(doc) -> str:
    return (getattr(doc, "display_name", None) or doc.original_filename or doc.filename or "A document")[:120]


# Known failures, said the way a person would; first match wins.
_REASONS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"password|encrypt", re.I), "The file is password-protected."),
    (re.compile(r"conversion failed|could not load document|failed to load|not a valid|corrupt|"
                r"invalid (pdf|file)|no /root|eof marker|bad zip", re.I),
     "The file could not be read. It may be damaged or not the type its name says."),
    (re.compile(r"unsupported|no parser|cannot handle", re.I), "This file type is not supported."),
    (re.compile(r"name or service not known|nodename nor servname|getaddrinfo|could not resolve|"
                r"no address associated|cannot resolve", re.I), "The address could not be found."),
    (re.compile(r"connection refused|connecterror|connection reset|unreachable", re.I),
     "The site could not be reached."),
    (re.compile(r"timed? ?out|timeout", re.I), "It took too long and was stopped."),
    (re.compile(r"\b(401|403)\b|forbidden|unauthori[sz]ed", re.I), "Access was refused."),
    (re.compile(r"\b404\b|not found", re.I), "The page or file was not found."),
    (re.compile(r"budget", re.I), "The budget is used up."),
    (re.compile(r"rate.?limit|\b429\b|overloaded", re.I), "The model service was busy. Try again later."),
]
# A link is said by its site; storage keys, ids and paths mean nothing to the reader.
_URL = re.compile(r"https?://([^/\s:]+)[^\s]*", re.I)
_NOISE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(\.\w+)?|\b[0-9a-f]{24,}\b|"
                    r"(?:/[\w.-]+){2,}", re.I)


def plain_reason(error: str | None) -> str | None:
    """A short reason a person can act on, from an internal error message:
    a known cause in plain words, else the first line without storage keys,
    ids or paths. ``None`` when there is nothing to say."""
    text = (error or "").strip()
    if not text:
        return None
    for pattern, said in _REASONS:
        if pattern.search(text):
            return said
    line = _NOISE.sub("", _URL.sub(r"\1", text.splitlines()[0]))
    line = re.sub(r"\s{2,}", " ", line).strip(" :.,=")
    if not line:
        return None
    return line[:200].rstrip() + ("…" if len(line) > 200 else ".")


def _usd(x: float) -> str:
    if 0 < abs(x) < 0.01:  # a tiny budget is not "$0.00"
        return "$" + f"{x:.4f}".rstrip("0")
    return f"${x:,.2f}"


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------

async def _connector_of(db: AsyncSession, document_id: int):
    from app.models.connector import Connector, ConnectorItem
    return (await db.execute(select(Connector).join(ConnectorItem, ConnectorItem.connector_id == Connector.id)
                             .where(ConnectorItem.document_id == document_id).limit(1))).scalar_one_or_none()


async def ingest_finished(db: AsyncSession, document_id: int, *, ok: bool, error: str | None = None) -> list[int]:
    """A document finished processing (``ok``) or failed for good.

    Done: the uploader, folded per workspace ("3 documents are ready"); not
    for documents a connector brought in (its sync is the news). Failed: the
    uploader, or the workspace owners for a connector's document (folded per
    connector)."""
    from app.models.document import Document

    try:
        doc = await db.get(Document, document_id)
        if doc is None:
            return []
        ws = doc.workspace_id
        connector = await _connector_of(db, doc.id)
        name = _name(doc)
        if ok:
            if connector is not None:
                return []
            return await N.notify(
                db, await N.person(db, doc.uploaded_by), "ingest.done", f"{name} is ready",
                workspace_id=ws, level="success", link=f"/w/{ws}/documents?src=d:{doc.id}&tab=source",
                data={"document_id": doc.id, "last": name}, key=f"ingest.done:{ws}", group=True,
                title_many=lambda n: f"{n} documents are ready", body="You can ask about it now.")
        reason = plain_reason(error)
        if connector is not None:
            return await N.notify(
                db, await N.workspace_owners(db, ws), "ingest.failed",
                f"{name} from {connector.name} could not be processed", workspace_id=ws, level="error",
                body=reason, link=f"/w/{ws}/documents?src=d:{doc.id}&tab=source",
                data={"document_id": doc.id, "connector_id": connector.id}, key=f"ingest.failed:c{connector.id}",
                group=True, title_many=lambda n: f"{n} documents from {connector.name} could not be processed")
        return await N.notify(
            db, await N.person(db, doc.uploaded_by), "ingest.failed", f"{name} could not be processed",
            workspace_id=ws, level="error", body=reason, link=f"/w/{ws}/documents?src=d:{doc.id}&tab=source",
            data={"document_id": doc.id}, key=f"ingest.failed:{ws}", group=True,
            title_many=lambda n: f"{n} documents could not be processed")
    except Exception as e:  # never break ingestion over a notification
        logger.warning("ingest notification for document %s failed: %s", document_id, e)
        return []


# ---------------------------------------------------------------------------
# Connectors
# ---------------------------------------------------------------------------

async def connector_synced(db: AsyncSession, connector, *, error: str | None) -> list[int]:
    """After a sync: an error tells the owners (folded per connector); a
    good sync marks earlier error notifications of the connector as read."""
    key = f"connector.failed:{connector.id}"
    try:
        if error is None:
            await N.resolve(db, key)
            return []
        ws = connector.workspace_id
        return await N.notify(
            db, await N.workspace_owners(db, ws), "connector.failed", f"{connector.name} could not sync",
            workspace_id=ws, level="error", body=plain_reason(error), link=f"/knowledge-bases/{ws}",
            data={"connector_id": connector.id}, key=key, group=True,
            title_many=lambda n: f"{connector.name} could not sync ({n} times)")
    except Exception as e:
        logger.warning("connector notification for %s failed: %s", connector.id, e)
        return []


# ---------------------------------------------------------------------------
# Outside tools (MCP)
# ---------------------------------------------------------------------------

async def mcp_synced(db: AsyncSession, server, tools: list, summary, *, commit: bool = False) -> list[int]:
    """After reading a server's tool list: tools in use that changed or went
    away are held until an owner reviews them, so tell the owners. Tools
    nobody switched on are not news."""
    try:
        by_name = {t.name: t for t in tools}
        changed = [n for n in summary.changed]
        gone = [n for n in summary.gone if by_name.get(n) is not None and by_name[n].policy != "off"]
        if not changed and not gone:
            return []
        ws = server.workspace_id
        parts = []
        if changed:
            parts.append(f"changed: {', '.join(changed[:5])}{'…' if len(changed) > 5 else ''}")
        if gone:
            parts.append(f"no longer offered: {', '.join(gone[:5])}{'…' if len(gone) > 5 else ''}")
        n = len(changed) + len(gone)
        return await N.notify(
            db, await N.workspace_owners(db, ws), "mcp.changed",
            f"{server.name}: {n} tool{'s' if n != 1 else ''} need{'s' if n == 1 else ''} a new review",
            workspace_id=ws, level="warning",
            body="Held until reviewed (" + "; ".join(parts) + ").", link=f"/w/{ws}/tools",
            data={"server_id": server.id, "changed": changed, "gone": gone}, key=f"mcp:{server.id}", group=True,
            title_many=lambda _n: f"{server.name}: tools need a new review", commit=commit)
    except Exception as e:
        logger.warning("MCP notification for server %s failed: %s", getattr(server, "id", "?"), e)
        return []


async def mcp_reviewed(db: AsyncSession, server_id: int) -> None:
    """After a review: once no tool of the server waits, the notice is done."""
    from app.models.mcp import McpTool
    try:
        waiting = (await db.execute(select(McpTool.id).where(McpTool.server_id == server_id,
                                                             McpTool.status == "changed").limit(1))).first()
        if waiting is None:
            await N.resolve(db, f"mcp:{server_id}")
    except Exception as e:
        logger.warning("MCP review notification for server %s failed: %s", server_id, e)


# ---------------------------------------------------------------------------
# Marketplace
# ---------------------------------------------------------------------------

async def catalog_submitted(db: AsyncSession, item, version) -> list[int]:
    try:
        return await N.notify(
            db, await N.admins(db), "catalog.review", f"{item.name} v{version.number} waits for review",
            level="info", body=(version.note or None), link="/w/~/marketplace?tab=review",
            data={"item_id": item.id, "version_id": version.id}, key=f"catalog.review:{version.id}", once=True)
    except Exception as e:
        logger.warning("catalog submission notification failed: %s", e)
        return []


async def catalog_reviewed(db: AsyncSession, item, version, *, published: bool) -> list[int]:
    """The submitter hears the decision; the reviewers' "waits for review"
    notice is done (also when the submitter withdrew it)."""
    try:
        await N.resolve(db, f"catalog.review:{version.id}", commit=False)
        if published is None:  # withdrawn: nobody else to tell
            await db.commit()
            return []
        if published:
            title, level = f"{item.name} v{version.number} is published", "success"
        else:
            title, level = f"{item.name} v{version.number} was not accepted", "warning"
        return await N.notify(
            db, await N.person(db, version.submitted_by), "catalog.decision", title, level=level,
            body=version.review_note, link="/w/~/marketplace?tab=mine",
            data={"item_id": item.id, "version_id": version.id, "published": published},
            key=f"catalog.decision:{version.id}", once=True)
    except Exception as e:
        logger.warning("catalog decision notification failed: %s", e)
        return []


async def _installs(db: AsyncSession, item_id: int, *, older_than: int | None = None) -> list[tuple[int, int]]:
    """(workspace, skill) pairs where the item is installed (on an older
    version than ``older_than`` when given)."""
    from app.models.catalog import CatalogVersion
    from app.models.skill import Skill
    q = select(Skill.workspace_id, Skill.id, Skill.catalog_version_id).where(
        Skill.catalog_item_id == item_id, Skill.workspace_id.is_not(None))
    rows = (await db.execute(q)).all()
    if older_than is None:
        return [(w, s) for w, s, _ in rows]
    numbers = dict((await db.execute(select(CatalogVersion.id, CatalogVersion.number)
                                     .where(CatalogVersion.item_id == item_id))).all())
    return [(w, s) for w, s, v in rows if numbers.get(v, 0) < older_than]


async def catalog_published(db: AsyncSession, item, version) -> list[int]:
    """A new version: owners of workspaces on an older one may update."""
    ids: list[int] = []
    try:
        for ws, skill_id in await _installs(db, item.id, older_than=version.number):
            ids += await N.notify(
                db, await N.workspace_owners(db, ws), "catalog.update",
                f"{item.name} v{version.number} is available", workspace_id=ws, level="info",
                body="Your workspace has an older version. Review the changes before updating.",
                link=f"/w/{ws}/skills?edit={skill_id}", data={"item_id": item.id, "skill_id": skill_id},
                key=f"catalog.update:{item.id}:{version.id}:{ws}", once=True)
    except Exception as e:
        logger.warning("catalog update notification failed: %s", e)
    return ids


async def catalog_taken_down(db: AsyncSession, item, reason: str) -> list[int]:
    ids: list[int] = []
    try:
        stamp = datetime.utcnow().strftime("%Y%m%d%H%M%S")
        for ws, skill_id in await _installs(db, item.id):
            ids += await N.notify(
                db, await N.workspace_owners(db, ws), "catalog.update",
                f"{item.name} was taken down from the Marketplace", workspace_id=ws, level="warning",
                body=f"Reason: {reason}. Your installed copy still works; consider switching it off.",
                link=f"/w/{ws}/skills?edit={skill_id}", data={"item_id": item.id, "skill_id": skill_id},
                key=f"catalog.takedown:{item.id}:{stamp}:{ws}", once=True)
    except Exception as e:
        logger.warning("catalog takedown notification failed: %s", e)
    return ids


# ---------------------------------------------------------------------------
# Budgets
# ---------------------------------------------------------------------------

_LEVEL_TEXT = {"notice": "half", "warn": "most", "exceeded": "all"}


async def budget_spent(db: AsyncSession, user_id: int | None, workspace_id: int | None,
                       now: datetime | None = None) -> list[int]:
    """After paid usage is recorded: tell people the first time a budget
    reaches each level this month. A used-up budget always gets through and
    also goes to administrators (for a personal budget)."""
    from app.core.config import settings
    from app.models.auth import User
    from app.models.knowledge_base import KnowledgeBase
    from app.services import budget as B

    ids: list[int] = []
    now = now or datetime.utcnow()
    month = now.strftime("%Y-%m")
    end = B.month_end(now)
    resets = f"{end:%B} {end.day}"
    try:
        scopes = []
        if user_id is not None:
            user = await db.get(User, user_id)
            limit = user.monthly_budget_usd if user and user.monthly_budget_usd is not None \
                else settings.NEXUSRAG_DEFAULT_USER_MONTHLY_BUDGET_USD
            if limit and limit > 0:
                scopes.append(("user", user_id, limit, B._action(settings.NEXUSRAG_BUDGET_ACTION),
                               await B.spend(db, user_id=user_id)))
        kb = await db.get(KnowledgeBase, workspace_id) if workspace_id is not None else None
        if kb is not None and kb.monthly_budget_usd:
            scopes.append(("workspace", kb.id, kb.monthly_budget_usd, B._action(kb.budget_action),
                           await B.spend(db, workspace_id=kb.id)))
        for scope, sid, limit, action, spent in scopes:
            lvl = B.level(spent / limit)
            if lvl is None:
                continue
            pct = min(999, round(100 * spent / limit))
            whose = "Your monthly budget" if scope == "user" else f"The monthly budget of {kb.name}"
            if lvl == "exceeded":
                title = f"{whose} is used up"
                body = (f"{_usd(spent)} of {_usd(limit)}. " + (
                    f"Questions on paid models are refused until {resets}; local models still answer."
                    if action == "block" else f"Questions still go through (set to warn only). It resets on {resets}."))
            else:
                title = f"{whose} is {pct}% used"
                body = f"{_usd(spent)} of {_usd(limit)} so far this month. It resets on {resets}."
            if scope == "user":
                people = await N.person(db, sid)
                if lvl == "exceeded":
                    people += [a for a in await N.admins(db) if a not in people]
                ws_link = workspace_id
            else:
                people = await N.workspace_owners(db, sid)
                ws_link = sid
            ids += await N.notify(
                db, people, "budget", title, workspace_id=None if scope == "user" else sid,
                level={"notice": "info", "warn": "warning", "exceeded": "error"}[lvl], body=body,
                link=f"/w/{ws_link or '~'}/settings?s={'usage' if scope == 'user' else 'workspace'}",
                data={"scope": scope, "id": sid, "level": lvl, "spent_usd": round(spent, 4), "limit_usd": limit},
                key=f"budget:{scope}:{sid}:{month}:{lvl}", once=True, always=lvl == "exceeded")
    except Exception as e:
        logger.warning("budget notification failed: %s", e)
    return ids


# ---------------------------------------------------------------------------
# Deep Research (08 §13)
# ---------------------------------------------------------------------------

async def research_finished(db: AsyncSession, *, user_id: int | None, workspace_id: int, chat_id: int,
                            question: str, ok: bool, detail: str | None = None) -> list[int]:
    """A research the person moved to the background ended."""
    try:
        q = " ".join(question.split())
        q = q if len(q) <= 80 else q[:79].rstrip() + "…"
        if ok:
            return await N.notify(
                db, await N.person(db, user_id), "research.done", "Research finished", workspace_id=workspace_id,
                level="success", body=f"“{q}”" + (f" · {detail}" if detail else ""),
                link=f"/w/{workspace_id}/c/{chat_id}", data={"chat_id": chat_id})
        return await N.notify(
            db, await N.person(db, user_id), "research.done", "Research could not finish",
            workspace_id=workspace_id, level="error", body=f"“{q}”" + (f" · {detail}" if detail else ""),
            link=f"/w/{workspace_id}/c/{chat_id}", data={"chat_id": chat_id})
    except Exception as e:  # never raise over a notification
        logger.warning("research notification failed: %s", e)
        return []

