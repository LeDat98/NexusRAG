"""
In-app notifications (08 §11): who gets told what, grouping, preferences,
access, and live delivery through Postgres LISTEN/NOTIFY.

Writers call ``notify`` inside their own session and commit; the row and the
``pg_notify`` go out together, so a worker process reaches the browser through
whatever API process holds the stream. Readers see a notification only while
they can still open its workspace.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Iterable

from sqlalchemy import and_, delete, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal

logger = logging.getLogger(__name__)

CHANNEL = "nexusrag_notifications"
LEVELS = ("info", "success", "warning", "error")
GROUP_WINDOW = timedelta(hours=1)
LIST_MAX = 100


@dataclass(frozen=True)
class Kind:
    label: str
    description: str
    who: str


# Order is the order of the Settings list.
KINDS: dict[str, Kind] = {
    "budget": Kind("Budgets", "A monthly budget reaches 50%, 80% or 100%. A used-up budget is always reported.",
                   "You for your own budget; workspace owners for a workspace budget; administrators when a "
                   "personal budget is used up."),
    "ingest.done": Kind("Documents ready", "Documents you uploaded finished processing (grouped per workspace).",
                        "The person who uploaded them."),
    "ingest.failed": Kind("Documents that failed", "A document could not be processed after its retries.",
                          "The person who uploaded it; workspace owners for documents from a connector."),
    "connector.failed": Kind("Connector sync errors", "A folder or website connector could not sync.",
                             "Workspace owners."),
    "mcp.changed": Kind("Connected tools changed", "An outside tool changed or disappeared and is held until "
                        "someone reviews it.", "Workspace owners."),
    "catalog.review": Kind("Marketplace submissions", "A skill was sent to the Marketplace and waits for review.",
                           "Administrators."),
    "catalog.decision": Kind("Marketplace decisions", "A skill you sent was published or rejected.",
                             "The person who sent it."),
    "research.done": Kind("Research finished", "A Deep Research you moved to the background finished or "
                          "failed.", "The person who asked."),
    "catalog.update": Kind("Updates to installed skills", "A skill installed in your workspace has a new version "
                           "or was taken down.", "Workspace owners."),
}

UI_DEFAULTS: dict = {
    "followups": True,        # follow-up questions under an answer (F1)
    "tab_complete": True,     # Tab completes the question (F1)
    "usage_line": True,       # cost line under an answer (A2)
    "skill_offers": True,     # "make this a skill" offers (F3.5)
    "toasts": True,           # a toast when a notification arrives
    "reasoning": True,        # the live reasoning timeline while an answer is written
    "default_mode": "Thorough",
}
MODES = ("Quick", "Thorough", "Research")


# ---------------------------------------------------------------------------
# Owners of preferences, recipients
# ---------------------------------------------------------------------------

def owner_key(user_id: int | None) -> str:
    return "local" if user_id is None else f"user:{user_id}"


def _is(user_id: int | None):
    from app.models.notification import Notification
    return Notification.user_id.is_(None) if user_id is None else Notification.user_id == user_id


async def admins(db: AsyncSession) -> list[int | None]:
    """Administrators; the local principal when nobody signs in."""
    from app.core.auth import auth_required
    from app.models.auth import User

    if not auth_required():
        return [None]
    return [r[0] for r in await db.execute(
        select(User.id).where(User.is_admin.is_(True), User.is_active.is_(True)).order_by(User.id))]


async def workspace_owners(db: AsyncSession, workspace_id: int) -> list[int | None]:
    """Owners of a workspace (administrators when it has none)."""
    from app.core.auth import auth_required
    from app.models.auth import User, WorkspaceMember

    if not auth_required():
        return [None]
    rows = [r[0] for r in await db.execute(
        select(WorkspaceMember.user_id).join(User, User.id == WorkspaceMember.user_id)
        .where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.role == "owner",
               User.is_active.is_(True)).order_by(WorkspaceMember.user_id))]
    return rows or await admins(db)


async def person(db: AsyncSession, user_id: int | None) -> list[int | None]:
    """One person, as a recipient list (the local principal when nobody signs in)."""
    from app.core.auth import auth_required

    if not auth_required():
        return [None]
    return [] if user_id is None else [user_id]


# ---------------------------------------------------------------------------
# Preferences
# ---------------------------------------------------------------------------

async def _pref_row(db: AsyncSession, user_id: int | None, *, create: bool = False):
    from app.models.notification import UserPreference

    key = owner_key(user_id)
    row = (await db.execute(select(UserPreference).where(UserPreference.owner == key))).scalar_one_or_none()
    if row is None and create:
        row = UserPreference(owner=key, prefs={}, updated_at=datetime.utcnow())
        db.add(row)
        await db.flush()
    return row


def merged(prefs: dict | None) -> dict:
    """Stored preferences over the defaults; unknown keys and bad values dropped."""
    prefs = prefs or {}
    notify_in = prefs.get("notify") if isinstance(prefs.get("notify"), dict) else {}
    ui_in = prefs.get("ui") if isinstance(prefs.get("ui"), dict) else {}
    notify = {k: bool(notify_in[k]) if isinstance(notify_in.get(k), bool) else True for k in KINDS}
    ui = dict(UI_DEFAULTS)
    for k, default in UI_DEFAULTS.items():
        v = ui_in.get(k)
        if k == "default_mode":
            if v in MODES:
                ui[k] = v
        elif isinstance(v, bool):
            ui[k] = v
    return {"notify": notify, "ui": ui}


async def get_preferences(db: AsyncSession, user_id: int | None) -> dict:
    row = await _pref_row(db, user_id)
    return merged(row.prefs if row else None)


class PreferenceError(ValueError):
    pass


def check_patch(patch: dict) -> None:
    """Reject unknown keys and wrong types, so a typo is not silently kept."""
    if not isinstance(patch, dict):
        raise PreferenceError("Preferences must be an object")
    for section, values in patch.items():
        if section not in ("notify", "ui"):
            raise PreferenceError(f"Unknown section: {section}")
        if not isinstance(values, dict):
            raise PreferenceError(f"{section} must be an object")
        for k, v in values.items():
            if section == "notify":
                if k not in KINDS:
                    raise PreferenceError(f"Unknown notification kind: {k}")
                if not isinstance(v, bool):
                    raise PreferenceError(f"notify.{k} must be true or false")
            else:
                if k not in UI_DEFAULTS:
                    raise PreferenceError(f"Unknown setting: {k}")
                if k == "default_mode":
                    if v not in MODES:
                        raise PreferenceError(f"default_mode must be one of {', '.join(MODES)}")
                elif not isinstance(v, bool):
                    raise PreferenceError(f"ui.{k} must be true or false")


async def update_preferences(db: AsyncSession, user_id: int | None, patch: dict) -> dict:
    check_patch(patch)
    row = await _pref_row(db, user_id, create=True)
    cur = merged(row.prefs)
    for section, values in patch.items():
        cur[section] = {**cur[section], **values}
    row.prefs = cur
    row.updated_at = datetime.utcnow()
    await db.commit()
    return cur


async def _muted(db: AsyncSession, user_ids: Iterable[int | None], kind: str) -> set[int | None]:
    from app.models.notification import UserPreference

    keys = {owner_key(u): u for u in user_ids}
    if not keys:
        return set()
    rows = await db.execute(select(UserPreference.owner, UserPreference.prefs)
                            .where(UserPreference.owner.in_(list(keys))))
    return {keys[o] for o, p in rows if not merged(p)["notify"].get(kind, True)}


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

async def notify(db: AsyncSession, recipients: Iterable[int | None], kind: str, title: str, *,
                 workspace_id: int | None = None, level: str = "info", body: str | None = None,
                 link: str | None = None, data: dict | None = None, key: str | None = None,
                 once: bool = False, group: bool = False, title_many=None, always: bool = False,
                 commit: bool = True) -> list[int]:
    """Tell ``recipients`` about one event; returns the ids written or updated.

    ``once``: skip anyone who already got ``key``. ``group``: fold into the
    recipient's unread row with ``key`` from the last hour (``count`` + 1;
    ``title_many(count)`` gives its title). ``always``: deliver even to people
    who turned the kind off. Never raises: a notification must not break the
    work it reports on."""
    from app.models.notification import Notification

    assert kind in KINDS, kind
    assert level in LEVELS, level
    assert not (once and group)
    assert key or not (once or group)
    people = list(dict.fromkeys(recipients))
    if not people:
        return []
    ids: list[int] = []
    try:
        # A savepoint: a failure here undoes the notification, not the caller's work
        async with db.begin_nested():
            await _write(db, people, kind, title, ids, workspace_id=workspace_id, level=level, body=body,
                         link=link, data=data, key=key, once=once, group=group, title_many=title_many,
                         always=always)
        if commit:
            await db.commit()
        return ids
    except Exception as e:  # logged, never raised
        logger.warning("Could not write a %s notification: %s", kind, e)
        return []


async def _write(db, people, kind, title, ids, *, workspace_id, level, body, link, data, key, once, group,
                 title_many, always) -> None:
    from app.models.notification import Notification

    muted = set() if always else await _muted(db, people, kind)
    now = datetime.utcnow()
    for uid in people:
        if uid in muted:
            continue
        if once:
            seen = (await db.execute(select(Notification.id).where(
                _is(uid), Notification.group_key == key).limit(1))).first()
            if seen:
                continue
        if group:
            row = (await db.execute(select(Notification).where(
                _is(uid), Notification.group_key == key, Notification.read_at.is_(None),
                Notification.created_at >= now - GROUP_WINDOW,
            ).order_by(Notification.id.desc()).limit(1))).scalar_one_or_none()
            if row is not None:
                row.count += 1
                row.created_at = now
                row.title = (title_many(row.count) if title_many else title)[:300]
                row.body = body[:1000] if body else row.body
                row.level = level if LEVELS.index(level) > LEVELS.index(row.level) else row.level
                if data:
                    row.data = {**(row.data or {}), **data}
                await db.flush()
                ids.append(row.id)
                await _signal(db, uid, row.id)
                continue
        n = Notification(user_id=uid, workspace_id=workspace_id, kind=kind, level=level, title=title[:300],
                         body=body[:1000] if body else None, link=link, data=data, group_key=key,
                         count=1, created_at=now)
        db.add(n)
        await db.flush()
        ids.append(n.id)
        await _signal(db, uid, n.id)


async def _signal(db: AsyncSession, user_id: int | None, notification_id: int) -> None:
    # Delivered when the transaction commits (and not at all if it rolls back)
    await db.execute(text("SELECT pg_notify(:c, :p)"),
                     {"c": CHANNEL, "p": f"{owner_key(user_id)}:{notification_id}"})


async def resolve(db: AsyncSession, key: str, *, commit: bool = True) -> int:
    """Mark everyone's unread notifications with ``key`` as read: the thing
    they asked for has been dealt with."""
    from app.models.notification import Notification

    res = await db.execute(update(Notification).where(Notification.group_key == key,
                                                      Notification.read_at.is_(None))
                           .values(read_at=datetime.utcnow()))
    if commit:
        await db.commit()
    return res.rowcount or 0


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

async def _visible(db: AsyncSession, principal: Principal):
    """Filter: the caller's own notifications, in workspaces they can open."""
    from app.core.authz import accessible_workspace_ids
    from app.models.notification import Notification

    mine = _is(principal.user_id)
    ws = await accessible_workspace_ids(db, principal)
    if ws is None:
        return mine
    return and_(mine, or_(Notification.workspace_id.is_(None), Notification.workspace_id.in_(ws or [-1])))


def to_dict(n) -> dict:
    return {
        "id": n.id, "kind": n.kind, "level": n.level, "title": n.title, "body": n.body, "link": n.link,
        "workspace_id": n.workspace_id, "data": n.data or {}, "count": n.count,
        "created_at": n.created_at.isoformat() + "Z", "read": n.read_at is not None,
    }


async def seen_at(db: AsyncSession, user_id: int | None) -> datetime | None:
    row = await _pref_row(db, user_id)
    return row.seen_at if row else None


async def counts(db: AsyncSession, principal: Principal) -> dict:
    """``unread``: not read yet; ``unseen``: unread and newer than the last
    time the bell was opened (the number on the bell)."""
    from app.models.notification import Notification

    where = await _visible(db, principal)
    unread = (await db.execute(select(func.count(Notification.id))
                               .where(where, Notification.read_at.is_(None)))).scalar_one()
    since = await seen_at(db, principal.user_id)
    unseen_q = select(func.count(Notification.id)).where(where, Notification.read_at.is_(None))
    if since is not None:
        unseen_q = unseen_q.where(Notification.created_at > since)
    unseen = (await db.execute(unseen_q)).scalar_one()
    return {"unread": int(unread), "unseen": int(unseen)}


async def listing(db: AsyncSession, principal: Principal, *, unread_only: bool = False,
                  before: int | None = None, limit: int = 30) -> dict:
    from app.models.notification import Notification

    limit = max(1, min(LIST_MAX, limit))
    q = select(Notification).where(await _visible(db, principal))
    if unread_only:
        q = q.where(Notification.read_at.is_(None))
    if before is not None:
        q = q.where(Notification.id < before)
    rows = (await db.execute(q.order_by(Notification.created_at.desc(), Notification.id.desc())
                             .limit(limit + 1))).scalars().all()
    items = [to_dict(n) for n in rows[:limit]]
    return {"items": items, "more": len(rows) > limit, **await counts(db, principal)}


async def one(db: AsyncSession, principal: Principal, notification_id: int):
    from app.models.notification import Notification

    return (await db.execute(select(Notification).where(
        Notification.id == notification_id, await _visible(db, principal)))).scalar_one_or_none()


async def mark_seen(db: AsyncSession, principal: Principal) -> None:
    row = await _pref_row(db, principal.user_id, create=True)
    row.seen_at = datetime.utcnow()
    await db.commit()


async def mark_read(db: AsyncSession, principal: Principal, ids: list[int] | None = None, *,
                    read: bool = True, workspace_id: int | None = None) -> int:
    """Mark the given notifications (all visible ones when ``ids`` is None)."""
    from app.models.notification import Notification

    q = update(Notification).where(await _visible(db, principal))
    if ids is not None:
        q = q.where(Notification.id.in_(ids or [-1]))
    if workspace_id is not None:
        q = q.where(Notification.workspace_id == workspace_id)
    if read:
        q = q.where(Notification.read_at.is_(None)).values(read_at=datetime.utcnow())
    else:
        q = q.where(Notification.read_at.is_not(None)).values(read_at=None)
    res = await db.execute(q.execution_options(synchronize_session=False))
    await db.commit()
    return res.rowcount or 0


async def remove(db: AsyncSession, principal: Principal, notification_id: int) -> bool:
    from app.models.notification import Notification

    res = await db.execute(delete(Notification).where(Notification.id == notification_id,
                                                      await _visible(db, principal))
                           .execution_options(synchronize_session=False))
    await db.commit()
    return bool(res.rowcount)


async def purge(db: AsyncSession, now: datetime | None = None, days: int | None = None) -> int:
    """Read notifications older than ``days``, unread ones older than three
    times that. Called by the retention loop (which commits)."""
    from app.core.config import settings
    from app.models.notification import Notification

    days = settings.NEXUSRAG_NOTIFICATION_RETENTION_DAYS if days is None else days
    if not days or days <= 0:
        return 0
    now = now or datetime.utcnow()
    res = await db.execute(delete(Notification).where(or_(
        and_(Notification.read_at.is_not(None), Notification.created_at < now - timedelta(days=days)),
        Notification.created_at < now - timedelta(days=3 * days),
    )))
    return res.rowcount or 0


# ---------------------------------------------------------------------------
# Live delivery: one LISTEN connection per process, fanned out to streams
# ---------------------------------------------------------------------------

class Hub:
    """Subscribers are asyncio queues keyed by preference owner
    (``user:<id>`` / ``local``); each gets the ids of new notifications."""

    def __init__(self) -> None:
        self.subs: dict[str, set[asyncio.Queue]] = {}
        self._conn = None
        self._task: asyncio.Task | None = None
        self.listening = False

    def subscribe(self, key: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        self.subs.setdefault(key, set()).add(q)
        self._ensure()
        return q

    def unsubscribe(self, key: str, q: asyncio.Queue) -> None:
        s = self.subs.get(key)
        if s is not None:
            s.discard(q)
            if not s:
                self.subs.pop(key, None)

    def dispatch(self, payload: str) -> None:
        key, _, nid = payload.rpartition(":")
        try:
            n = int(nid)
        except ValueError:
            return
        for q in list(self.subs.get(key, ())):
            try:
                q.put_nowait(n)
            except asyncio.QueueFull:  # a stalled reader: it catches up from the counts
                pass

    def _ensure(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        import asyncpg
        from app.core.config import settings

        dsn = settings.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")
        delay = 1.0
        while self.subs:
            lost = asyncio.Event()
            try:
                self._conn = await asyncpg.connect(dsn)
                self._conn.add_termination_listener(lambda _c: lost.set())
                await self._conn.add_listener(CHANNEL, lambda _c, _pid, _ch, payload: self.dispatch(payload))
                self.listening = True
                delay = 1.0
                while self.subs and not lost.is_set():
                    try:
                        await asyncio.wait_for(lost.wait(), timeout=5.0)
                    except asyncio.TimeoutError:
                        pass
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.warning("Notification listener lost (%s); retrying in %.0fs", e, delay)
            finally:
                self.listening = False
                conn, self._conn = self._conn, None
                if conn is not None and not conn.is_closed():
                    try:
                        await conn.close()
                    except Exception:
                        pass
            if self.subs and not lost.is_set():
                await asyncio.sleep(delay)
                delay = min(30.0, delay * 2)

    async def stop(self) -> None:
        self.subs.clear()
        t, self._task = self._task, None
        if t is not None:
            t.cancel()
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass


hub = Hub()
