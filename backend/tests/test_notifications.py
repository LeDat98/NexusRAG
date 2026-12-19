"""
Notifications core (08 §11): writing (mute, once, grouping, savepoint),
who sees what, counts, read state, retention, preferences, the live stream
and Postgres NOTIFY.

Each rule has a test that fails when the rule is removed (mutation list in
08 §11).
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from conftest import TEST_DATABASE_URL
from test_multi_user import _workspace, env  # noqa: F401  (fixture)

from app.core.auth import Principal
from app.services import notifications as svc

API = "/api/v1"


def P(env, who) -> Principal:
    return Principal(user_id=env.users.get(who), email=who, is_admin=who == "admin", via="session")


async def _admin_id(env) -> int:
    from app.models.auth import User
    async with env.sf() as db:
        return (await db.execute(select(User.id).where(User.is_admin.is_(True)))).scalar_one()


async def _note(env, who_id, title="Hello", **kw) -> list[int]:
    async with env.sf() as db:
        return await svc.notify(db, [who_id], kw.pop("kind", "ingest.done"), title, **kw)


async def _rows(env, **where):
    from app.models.notification import Notification
    async with env.sf() as db:
        q = select(Notification).order_by(Notification.id)
        for k, v in where.items():
            q = q.where(getattr(Notification, k) == v)
        return (await db.execute(q)).scalars().all()


# ---------------------------------------------------------------------------
# Preferences
# ---------------------------------------------------------------------------

def test_merged_defaults_every_kind_on_and_ui_defaults():
    m = svc.merged(None)
    assert m["notify"] == {k: True for k in svc.KINDS}
    assert m["ui"] == svc.UI_DEFAULTS


def test_merged_drops_unknown_keys_and_wrong_types():
    m = svc.merged({"notify": {"budget": False, "nope": False, "ingest.done": "no"},
                    "ui": {"followups": False, "default_mode": "Fast", "toasts": 0, "x": True}, "other": 1})
    assert m["notify"]["budget"] is False and m["notify"]["ingest.done"] is True and "nope" not in m["notify"]
    assert m["ui"]["followups"] is False and m["ui"]["default_mode"] == "Thorough" and m["ui"]["toasts"] is True
    assert "x" not in m["ui"] and set(m) == {"notify", "ui"}


@pytest.mark.parametrize("patch, msg", [
    ({"notify": {"nope": True}}, "Unknown notification kind"),
    ({"notify": {"budget": "off"}}, "true or false"),
    ({"ui": {"colour": "red"}}, "Unknown setting"),
    ({"ui": {"followups": 1}}, "true or false"),
    ({"ui": {"default_mode": "Fast"}}, "default_mode"),
    ({"theme": {}}, "Unknown section"),
    ({"ui": []}, "must be an object"),
    ([], "must be an object"),
])
def test_check_patch_rejects(patch, msg):
    with pytest.raises(svc.PreferenceError, match=msg):
        svc.check_patch(patch)


async def test_preferences_api_defaults_patch_merge_and_per_person(env):
    r = await env.client.get(f"{API}/me/preferences", headers=env.h("alice"))
    assert r.status_code == 200
    assert r.json()["notify"]["budget"] is True and r.json()["ui"]["default_mode"] == "Thorough"
    assert [k["kind"] for k in r.json()["kinds"]] == list(svc.KINDS)
    assert all(k["label"] and k["description"] and k["who"] for k in r.json()["kinds"])

    r = await env.client.patch(f"{API}/me/preferences", json={"notify": {"ingest.done": False}},
                               headers=env.h("alice"))
    assert r.status_code == 200 and r.json()["notify"]["ingest.done"] is False
    r = await env.client.patch(f"{API}/me/preferences", json={"ui": {"default_mode": "Quick", "followups": False}},
                               headers=env.h("alice"))
    body = r.json()
    assert body["notify"]["ingest.done"] is False  # earlier change kept
    assert body["ui"]["default_mode"] == "Quick" and body["ui"]["followups"] is False and body["ui"]["toasts"]
    # Bob is untouched
    r = await env.client.get(f"{API}/me/preferences", headers=env.h("bob"))
    assert r.json()["notify"]["ingest.done"] is True and r.json()["ui"]["default_mode"] == "Thorough"


async def test_preferences_api_rejects_bad_values_without_saving(env):
    r = await env.client.patch(f"{API}/me/preferences", json={"notify": {"budget": False, "nope": True}},
                               headers=env.h("alice"))
    assert r.status_code == 422 and "nope" in r.text
    r = await env.client.get(f"{API}/me/preferences", headers=env.h("alice"))
    assert r.json()["notify"]["budget"] is True


async def test_preferences_need_a_session(env):
    assert (await env.client.get(f"{API}/me/preferences")).status_code == 401
    assert (await env.client.get(f"{API}/notifications")).status_code == 401


def test_owner_keys():
    assert svc.owner_key(None) == "local" and svc.owner_key(7) == "user:7"


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

async def test_notify_writes_one_row_per_recipient_with_fields(env):
    ws = await _workspace(env, "alice", "W")
    async with env.sf() as db:
        ids = await svc.notify(db, [env.users["alice"], env.users["bob"], env.users["alice"]], "ingest.failed",
                               "Report.pdf could not be processed", workspace_id=ws, level="error",
                               body="Unsupported file", link=f"/w/{ws}/documents", data={"document_id": 3})
    assert len(ids) == 2  # alice once, bob once
    rows = await _rows(env)
    assert [(r.user_id, r.kind, r.level, r.workspace_id) for r in rows] == [
        (env.users["alice"], "ingest.failed", "error", ws), (env.users["bob"], "ingest.failed", "error", ws)]
    assert rows[0].body == "Unsupported file" and rows[0].link == f"/w/{ws}/documents"
    assert rows[0].data == {"document_id": 3} and rows[0].count == 1 and rows[0].read_at is None


async def test_notify_skips_people_who_turned_the_kind_off(env):
    async with env.sf() as db:
        await svc.update_preferences(db, env.users["bob"], {"notify": {"connector.failed": False}})
    async with env.sf() as db:
        ids = await svc.notify(db, [env.users["alice"], env.users["bob"]], "connector.failed", "Sync failed")
    assert len(ids) == 1
    assert [r.user_id for r in await _rows(env)] == [env.users["alice"]]


async def test_notify_turning_one_kind_off_leaves_the_others(env):
    async with env.sf() as db:
        await svc.update_preferences(db, env.users["bob"], {"notify": {"connector.failed": False}})
    await _note(env, env.users["bob"], kind="ingest.done")
    assert len(await _rows(env, user_id=env.users["bob"])) == 1


async def test_always_reaches_people_who_turned_the_kind_off(env):
    async with env.sf() as db:
        await svc.update_preferences(db, env.users["bob"], {"notify": {"budget": False}})
    async with env.sf() as db:
        assert await svc.notify(db, [env.users["bob"]], "budget", "Notice") == []
        assert len(await svc.notify(db, [env.users["bob"]], "budget", "Used up", always=True)) == 1


async def test_once_is_never_sent_twice_even_after_reading(env):
    a = env.users["alice"]
    assert len(await _note(env, a, kind="budget", key="budget:user:1:2026-12:warn", once=True)) == 1
    async with env.sf() as db:
        await svc.mark_read(db, P(env, "alice"))
    assert await _note(env, a, kind="budget", key="budget:user:1:2026-12:warn", once=True) == []
    # another key is another notification; another person with the same key too
    assert len(await _note(env, a, kind="budget", key="budget:user:1:2026-12:exceeded", once=True)) == 1
    assert len(await _note(env, env.users["bob"], kind="budget", key="budget:user:1:2026-12:warn", once=True)) == 1


async def test_group_folds_into_the_unread_row_and_moves_it_up(env):
    a = env.users["alice"]
    first = await _note(env, a, "a.pdf is ready", key="g", group=True, data={"last": "a.pdf"})
    await _note(env, a, "Other")
    again = await _note(env, a, "b.pdf is ready", key="g", group=True, data={"last": "b.pdf"},
                        title_many=lambda n: f"{n} documents are ready")
    assert again == first
    rows = await _rows(env, group_key="g")
    assert len(rows) == 1 and rows[0].count == 2 and rows[0].title == "2 documents are ready"
    assert rows[0].data == {"last": "b.pdf"}
    listing = [n["title"] for n in (await env.client.get(f"{API}/notifications", headers=env.h("alice"))).json()["items"]]
    assert listing == ["2 documents are ready", "Other"]


async def test_group_keeps_the_worst_level(env):
    a = env.users["alice"]
    await _note(env, a, "x", key="g", group=True, level="error")
    await _note(env, a, "y", key="g", group=True, level="info")
    assert (await _rows(env, group_key="g"))[0].level == "error"
    await _note(env, env.users["bob"], "x", key="h", group=True, level="info")
    await _note(env, env.users["bob"], "y", key="h", group=True, level="warning")
    assert (await _rows(env, group_key="h"))[0].level == "warning"


async def test_group_starts_a_new_row_once_read(env):
    a = env.users["alice"]
    await _note(env, a, "one", key="g", group=True)
    async with env.sf() as db:
        await svc.mark_read(db, P(env, "alice"))
    await _note(env, a, "two", key="g", group=True)
    assert [r.count for r in await _rows(env, group_key="g")] == [1, 1]


async def test_group_starts_a_new_row_after_the_window(env):
    from app.models.notification import Notification
    a = env.users["alice"]
    [nid] = await _note(env, a, "one", key="g", group=True)
    async with env.sf() as db:
        (await db.get(Notification, nid)).created_at = datetime.utcnow() - svc.GROUP_WINDOW - timedelta(minutes=1)
        await db.commit()
    await _note(env, a, "two", key="g", group=True)
    assert len(await _rows(env, group_key="g")) == 2


async def test_group_is_per_person(env):
    await _note(env, env.users["alice"], "one", key="g", group=True)
    await _note(env, env.users["bob"], "one", key="g", group=True)
    assert [r.count for r in await _rows(env, group_key="g")] == [1, 1]


async def test_a_failing_notification_does_not_undo_the_callers_work(env):
    from app.models.prompt_library import SavedPrompt
    ws = await _workspace(env, "alice", "W")
    async with env.sf() as db:
        db.add(SavedPrompt(workspace_id=ws, user_id=env.users["alice"], title="keep me", text="t", norm_key="t"))
        await db.flush()
        # a workspace that does not exist breaks the foreign key of the notification
        ids = await svc.notify(db, [env.users["alice"]], "ingest.done", "x", workspace_id=999_999, commit=False)
        assert ids == []
        await db.commit()
    async with env.sf() as db:
        assert (await db.execute(select(SavedPrompt.title))).scalars().all() == ["keep me"]
    assert await _rows(env) == []


async def test_notify_with_nobody_writes_nothing(env):
    async with env.sf() as db:
        assert await svc.notify(db, [], "ingest.done", "x") == []
    assert await _rows(env) == []


async def test_long_text_is_cut_to_the_column(env):
    await _note(env, env.users["alice"], "T" * 500, body="B" * 3000)
    r = (await _rows(env))[0]
    assert len(r.title) == 300 and len(r.body) == 1000


async def test_resolve_marks_everyones_unread_rows_read(env):
    await _note(env, env.users["alice"], "x", kind="mcp.changed", key="mcp:1", group=True)
    await _note(env, env.users["bob"], "x", kind="mcp.changed", key="mcp:1", group=True)
    await _note(env, env.users["bob"], "other", kind="mcp.changed", key="mcp:2", group=True)
    async with env.sf() as db:
        assert await svc.resolve(db, "mcp:1") == 2
    rows = await _rows(env)
    assert [(r.group_key, r.read_at is not None) for r in rows] == [("mcp:1", True), ("mcp:1", True), ("mcp:2", False)]


# ---------------------------------------------------------------------------
# Recipients
# ---------------------------------------------------------------------------

async def test_workspace_owners_are_its_owner_members_only(env):
    ws = await _workspace(env, "alice", "W")
    r = await env.client.post(f"{API}/workspaces/{ws}/members", json={"email": "bob@corp.test", "role": "editor"},
                              headers=env.h("alice"))
    assert r.status_code in (200, 201)
    async with env.sf() as db:
        assert await svc.workspace_owners(db, ws) == [env.users["alice"]]
    await env.client.patch(f"{API}/workspaces/{ws}/members/{env.users['bob']}", json={"role": "owner"},
                           headers=env.h("alice"))
    async with env.sf() as db:
        assert await svc.workspace_owners(db, ws) == sorted([env.users["alice"], env.users["bob"]])


async def test_a_workspace_without_owners_goes_to_administrators(env):
    from app.models.auth import WorkspaceMember
    from app.models.knowledge_base import KnowledgeBase
    async with env.sf() as db:
        kb = KnowledgeBase(name="orphan")
        db.add(kb)
        await db.commit()
        assert await svc.workspace_owners(db, kb.id) == [await _admin_id(env)]
        assert (await db.execute(select(WorkspaceMember).where(WorkspaceMember.workspace_id == kb.id))).first() is None


async def test_deactivated_people_get_nothing(env):
    from app.models.auth import User
    ws = await _workspace(env, "alice", "W")
    async with env.sf() as db:
        (await db.get(User, env.users["alice"])).is_active = False
        await db.commit()
        assert env.users["alice"] not in await svc.workspace_owners(db, ws)


async def test_without_sign_in_everything_goes_to_the_local_user(env, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "NEXUSRAG_AUTH_MODE", "none")
    async with env.sf() as db:
        assert await svc.admins(db) == [None]
        assert await svc.workspace_owners(db, 1) == [None]
        assert await svc.person(db, 5) == [None]
        ids = await svc.notify(db, [None], "ingest.done", "local")
    assert len(ids) == 1
    local = Principal(user_id=None, email="local", is_admin=True, via="local")
    async with env.sf() as db:
        out = await svc.listing(db, local)
        assert [n["title"] for n in out["items"]] == ["local"] and out["unread"] == 1
        await svc.update_preferences(db, None, {"ui": {"toasts": False}})
        assert (await svc.get_preferences(db, None))["ui"]["toasts"] is False


async def test_person_without_an_account_is_nobody(env):
    async with env.sf() as db:
        assert await svc.person(db, None) == []
        assert await svc.person(db, 4) == [4]


# ---------------------------------------------------------------------------
# Who sees what
# ---------------------------------------------------------------------------

async def test_nobody_sees_anyone_elses_notifications(env):
    [nid] = await _note(env, env.users["alice"], "Alice only")
    r = await env.client.get(f"{API}/notifications", headers=env.h("bob"))
    assert r.json()["items"] == [] and r.json()["unread"] == 0
    r = await env.client.post(f"{API}/notifications/read", json={"ids": [nid]}, headers=env.h("bob"))
    assert r.json()["changed"] == 0
    assert (await env.client.delete(f"{API}/notifications/{nid}", headers=env.h("bob"))).status_code == 404
    # not even the administrator sees someone else's
    r = await env.client.get(f"{API}/notifications", headers=env.h("admin"))
    assert r.json()["items"] == []
    assert (await _rows(env))[0].read_at is None


async def test_leaving_a_workspace_hides_its_notifications(env):
    ws = await _workspace(env, "alice", "W")
    await env.client.post(f"{API}/workspaces/{ws}/members", json={"email": "bob@corp.test", "role": "viewer"},
                          headers=env.h("alice"))
    await _note(env, env.users["bob"], "In W", workspace_id=ws)
    await _note(env, env.users["bob"], "Personal")
    r = await env.client.get(f"{API}/notifications", headers=env.h("bob"))
    assert {n["title"] for n in r.json()["items"]} == {"In W", "Personal"} and r.json()["unread"] == 2
    r = await env.client.delete(f"{API}/workspaces/{ws}/members/{env.users['bob']}", headers=env.h("alice"))
    assert r.status_code == 204
    r = await env.client.get(f"{API}/notifications", headers=env.h("bob"))
    assert [n["title"] for n in r.json()["items"]] == ["Personal"] and r.json()["unread"] == 1
    assert (await env.client.get(f"{API}/notifications/counts", headers=env.h("bob"))).json()["unread"] == 1
    hidden = [n.id for n in await _rows(env, workspace_id=ws)]
    assert (await env.client.delete(f"{API}/notifications/{hidden[0]}", headers=env.h("bob"))).status_code == 404
    r = await env.client.post(f"{API}/notifications/read", json={}, headers=env.h("bob"))
    assert r.json()["changed"] == 1
    assert (await _rows(env, workspace_id=ws))[0].read_at is None


async def test_administrators_see_their_own_in_every_workspace(env):
    ws = await _workspace(env, "alice", "W")
    await _note(env, await _admin_id(env), "For admin", workspace_id=ws)
    r = await env.client.get(f"{API}/notifications", headers=env.h("admin"))
    assert [n["title"] for n in r.json()["items"]] == ["For admin"]


async def test_deleting_a_workspace_deletes_its_notifications(env):
    ws = await _workspace(env, "alice", "W")
    await _note(env, env.users["alice"], "In W", workspace_id=ws)
    await _note(env, env.users["alice"], "Personal")
    r = await env.client.delete(f"{API}/workspaces/{ws}", headers=env.h("alice"))
    assert r.status_code == 204
    assert [n.title for n in await _rows(env)] == ["Personal"]


# ---------------------------------------------------------------------------
# Listing, counts, read state
# ---------------------------------------------------------------------------

async def test_listing_newest_first_with_pages_and_unread_filter(env):
    a = env.users["alice"]
    for i in range(5):
        await _note(env, a, f"n{i}")
    r = (await env.client.get(f"{API}/notifications?limit=2", headers=env.h("alice"))).json()
    assert [n["title"] for n in r["items"]] == ["n4", "n3"] and r["more"] is True
    r2 = (await env.client.get(f"{API}/notifications?limit=2&before={r['items'][-1]['id']}",
                               headers=env.h("alice"))).json()
    assert [n["title"] for n in r2["items"]] == ["n2", "n1"] and r2["more"] is True
    r3 = (await env.client.get(f"{API}/notifications?limit=2&before={r2['items'][-1]['id']}",
                               headers=env.h("alice"))).json()
    assert [n["title"] for n in r3["items"]] == ["n0"] and r3["more"] is False
    await env.client.post(f"{API}/notifications/read", json={"ids": [r["items"][0]["id"]]}, headers=env.h("alice"))
    r = (await env.client.get(f"{API}/notifications?unread=true", headers=env.h("alice"))).json()
    assert [n["title"] for n in r["items"]] == ["n3", "n2", "n1", "n0"] and r["unread"] == 4
    one = r["items"][0]
    assert set(one) == {"id", "kind", "level", "title", "body", "link", "workspace_id", "data", "count",
                        "created_at", "read"}
    assert one["created_at"].endswith("Z") and one["read"] is False


async def test_listing_limit_is_bounded(env):
    assert (await env.client.get(f"{API}/notifications?limit=0", headers=env.h("alice"))).status_code == 422
    assert (await env.client.get(f"{API}/notifications?limit={svc.LIST_MAX + 1}",
                                 headers=env.h("alice"))).status_code == 422


async def test_unseen_counts_what_came_after_the_bell_was_opened(env):
    a = env.users["alice"]
    await _note(env, a, "one")
    await _note(env, a, "two")
    c = (await env.client.get(f"{API}/notifications/counts", headers=env.h("alice"))).json()
    assert c == {"unread": 2, "unseen": 2}
    c = (await env.client.post(f"{API}/notifications/seen", headers=env.h("alice"))).json()
    assert c == {"unread": 2, "unseen": 0}
    await asyncio.sleep(0.01)
    await _note(env, a, "three")
    c = (await env.client.get(f"{API}/notifications/counts", headers=env.h("alice"))).json()
    assert c == {"unread": 3, "unseen": 1}
    # Bob's bell is his own
    assert (await env.client.get(f"{API}/notifications/counts", headers=env.h("bob"))).json() == \
        {"unread": 0, "unseen": 0}


async def test_a_regrouped_notification_counts_as_unseen_again(env):
    a = env.users["alice"]
    await _note(env, a, "one", key="g", group=True)
    await env.client.post(f"{API}/notifications/seen", headers=env.h("alice"))
    await asyncio.sleep(0.01)
    await _note(env, a, "two", key="g", group=True)
    c = (await env.client.get(f"{API}/notifications/counts", headers=env.h("alice"))).json()
    assert c == {"unread": 1, "unseen": 1}


async def test_read_unread_all_and_by_workspace(env):
    a = env.users["alice"]
    ws = await _workspace(env, "alice", "W")
    [x] = await _note(env, a, "x", workspace_id=ws)
    [y] = await _note(env, a, "y")
    await _note(env, a, "z")
    r = (await env.client.post(f"{API}/notifications/read", json={"ids": [x]}, headers=env.h("alice"))).json()
    assert r["changed"] == 1 and r["unread"] == 2
    r = (await env.client.post(f"{API}/notifications/read", json={"ids": [x]}, headers=env.h("alice"))).json()
    assert r["changed"] == 0  # already read
    r = (await env.client.post(f"{API}/notifications/read", json={"ids": [x], "read": False},
                               headers=env.h("alice"))).json()
    assert r["changed"] == 1 and r["unread"] == 3
    r = (await env.client.post(f"{API}/notifications/read", json={"workspace_id": ws},
                               headers=env.h("alice"))).json()
    assert r["changed"] == 1 and r["unread"] == 2
    r = (await env.client.post(f"{API}/notifications/read", json={}, headers=env.h("alice"))).json()
    assert r["changed"] == 2 and r["unread"] == 0
    r = (await env.client.post(f"{API}/notifications/read", json={"ids": []}, headers=env.h("alice"))).json()
    assert r["changed"] == 0
    assert y


async def test_delete_own_notification(env):
    [nid] = await _note(env, env.users["alice"], "bye")
    assert (await env.client.delete(f"{API}/notifications/{nid}", headers=env.h("alice"))).status_code == 204
    assert await _rows(env) == []
    assert (await env.client.delete(f"{API}/notifications/{nid}", headers=env.h("alice"))).status_code == 404


# ---------------------------------------------------------------------------
# Retention
# ---------------------------------------------------------------------------

async def test_purge_keeps_recent_and_unread_until_three_times_as_long(env):
    from app.models.notification import Notification
    now = datetime.utcnow()
    a = env.users["alice"]
    cases = {  # title: (age in days, read)
        "read-10": (10, True), "read-31": (31, True), "unread-31": (31, False),
        "unread-89": (89, False), "unread-91": (91, False), "read-91": (91, True),
    }
    async with env.sf() as db:
        for title, (age, read) in cases.items():
            t = now - timedelta(days=age)
            db.add(Notification(user_id=a, kind="ingest.done", title=title, created_at=t,
                                read_at=t if read else None))
        await db.commit()
        assert await svc.purge(db, now, days=30) == 3
        await db.commit()
    assert sorted(n.title for n in await _rows(env)) == ["read-10", "unread-31", "unread-89"]


async def test_purge_off_when_days_is_zero(env):
    from app.models.notification import Notification
    async with env.sf() as db:
        db.add(Notification(user_id=env.users["alice"], kind="ingest.done", title="old",
                            created_at=datetime.utcnow() - timedelta(days=900), read_at=datetime.utcnow()))
        await db.commit()
        assert await svc.purge(db, days=0) == 0
    assert len(await _rows(env)) == 1


async def test_retention_pass_purges_notifications(env, monkeypatch):
    from app.core.config import settings
    from app.models.notification import Notification
    from app.services import retention
    monkeypatch.setattr(settings, "NEXUSRAG_NOTIFICATION_RETENTION_DAYS", 30)
    async with env.sf() as db:
        db.add(Notification(user_id=env.users["alice"], kind="ingest.done", title="old",
                            created_at=datetime.utcnow() - timedelta(days=40), read_at=datetime.utcnow()))
        await db.commit()
        stats = await retention.purge_once(db)
    assert stats["notifications"] == 1 and await _rows(env) == []


# ---------------------------------------------------------------------------
# Live delivery
# ---------------------------------------------------------------------------

async def _listen(channel: str):
    import asyncpg
    got: asyncio.Queue = asyncio.Queue()
    conn = await asyncpg.connect(TEST_DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://"))
    await conn.add_listener(channel, lambda _c, _p, _ch, payload: got.put_nowait(payload))
    return conn, got


async def test_postgres_notify_goes_out_on_commit_only(env):
    conn, got = await _listen(svc.CHANNEL)
    try:
        a = env.users["alice"]
        async with env.sf() as db:
            [nid] = await svc.notify(db, [a], "ingest.done", "x", commit=False)
            await asyncio.sleep(0.2)
            assert got.empty()  # not before the commit
            await db.commit()
        assert await asyncio.wait_for(got.get(), 5) == f"user:{a}:{nid}"
        async with env.sf() as db:
            await svc.notify(db, [a], "ingest.done", "rolled back", commit=False)
            await db.rollback()
        await asyncio.sleep(0.3)
        assert got.empty()
        assert [n.title for n in await _rows(env)] == ["x"]
    finally:
        await conn.close()


async def test_a_regrouped_notification_is_signalled_again(env):
    conn, got = await _listen(svc.CHANNEL)
    try:
        a = env.users["alice"]
        [nid] = await _note(env, a, "one", key="g", group=True)
        await _note(env, a, "two", key="g", group=True)
        assert [await asyncio.wait_for(got.get(), 5) for _ in range(2)] == [f"user:{a}:{nid}"] * 2
    finally:
        await conn.close()


def test_hub_dispatch_reaches_only_that_person():
    hub = svc.Hub()
    hub._ensure = lambda: None
    qa, qb = hub.subscribe("user:1"), hub.subscribe("user:2")
    qa2 = hub.subscribe("user:1")
    hub.dispatch("user:1:41")
    hub.dispatch("local:7")
    hub.dispatch("user:1:not-a-number")
    hub.dispatch("garbage")
    assert qa.get_nowait() == 41 and qa2.get_nowait() == 41 and qb.empty()
    assert qa.empty()
    hub.unsubscribe("user:1", qa)
    hub.unsubscribe("user:1", qa2)
    assert "user:1" not in hub.subs and "user:2" in hub.subs


def test_hub_a_full_queue_does_not_stop_the_others():
    hub = svc.Hub()
    hub._ensure = lambda: None
    slow, fast = hub.subscribe("user:1"), hub.subscribe("user:1")
    for i in range(slow.maxsize):
        slow.put_nowait(i)
    hub.dispatch("user:1:9")
    assert fast.get_nowait() == 9


class _Req:
    """Enough of a Request for the stream: disconnects after ``n`` checks."""

    def __init__(self, n: int):
        self.n = n

    async def is_disconnected(self) -> bool:
        self.n -= 1
        return self.n < 0


def _events(chunks: list[str]) -> list[tuple[str, dict]]:
    out = []
    for c in chunks:
        ev = c.split("\n")[0].removeprefix("event: ")
        out.append((ev, json.loads(c.split("\n")[1].removeprefix("data: "))))
    return out


@pytest.fixture
async def live(env, monkeypatch):
    from app.api import notifications as api
    from app.core.config import settings
    monkeypatch.setattr(settings, "DATABASE_URL", TEST_DATABASE_URL)
    monkeypatch.setattr(api, "session_factory", env.sf)
    yield api
    await svc.hub.stop()


async def _wait_listening(timeout=5.0):
    for _ in range(int(timeout / 0.05)):
        if svc.hub.listening:
            return
        await asyncio.sleep(0.05)
    raise AssertionError("listener never started")


async def test_stream_delivers_a_notification_written_elsewhere(env, live):
    live_api = live
    monkey_keep = live_api.KEEPALIVE_S
    live_api.KEEPALIVE_S = 5.0
    try:
        async with env.sf() as db:
            resp = await live_api.stream(_Req(3), db=db, principal=P(env, "alice"))
        it = resp.body_iterator
        hello = _events([await it.__anext__()])[0]
        assert hello[0] == "hello" and hello[1]["unread"] == 0 and hello[1]["unseen"] == 0
        await _wait_listening()
        await _note(env, env.users["bob"], "Not for Alice")
        [nid] = await _note(env, env.users["alice"], "For Alice")
        got = _events([await asyncio.wait_for(it.__anext__(), 5), await asyncio.wait_for(it.__anext__(), 5)])
        assert got[0][0] == "notification" and got[0][1]["id"] == nid and got[0][1]["title"] == "For Alice"
        assert got[1][0] == "counts" and got[1][1]["unread"] == 1 and got[1][1]["live"] is True
        await it.aclose()
    finally:
        live_api.KEEPALIVE_S = monkey_keep
    assert "user:%d" % env.users["alice"] not in svc.hub.subs


async def test_stream_skips_notifications_the_caller_may_no_longer_see(env, live):
    ws = await _workspace(env, "alice", "W")
    live.KEEPALIVE_S = 5.0
    try:
        async with env.sf() as db:
            resp = await live.stream(_Req(3), db=db, principal=P(env, "bob"))
        it = resp.body_iterator
        await it.__anext__()
        await _wait_listening()
        # bob is not a member of W: a notification there must not reach him
        await _note(env, env.users["bob"], "Hidden", workspace_id=ws)
        ev = _events([await asyncio.wait_for(it.__anext__(), 5)])
        assert ev[0][0] == "counts" and ev[0][1]["unread"] == 0
        await it.aclose()
    finally:
        live.KEEPALIVE_S = 20.0


async def test_stream_sends_counts_as_a_keepalive(env, live):
    live.KEEPALIVE_S = 0.1
    try:
        async with env.sf() as db:
            resp = await live.stream(_Req(5), db=db, principal=P(env, "alice"))
        it = resp.body_iterator
        await it.__anext__()
        # written while nothing is listening for it on this stream: the keepalive still counts it
        svc.hub.subs.clear()
        await _note(env, env.users["alice"], "x")
        ev = _events([await asyncio.wait_for(it.__anext__(), 5)])
        assert ev == [("counts", {"unread": 1, "unseen": 1, "live": ev[0][1]["live"]})]
        await it.aclose()
    finally:
        live.KEEPALIVE_S = 20.0


async def test_stream_ends_when_the_client_leaves(env, live):
    live.KEEPALIVE_S = 0.05
    try:
        async with env.sf() as db:
            resp = await live.stream(_Req(1), db=db, principal=P(env, "alice"))
        chunks = [c async for c in resp.body_iterator]
        assert [e for e, _ in _events(chunks)] == ["hello", "counts"]
    finally:
        live.KEEPALIVE_S = 20.0
    assert not svc.hub.subs.get("user:%d" % env.users["alice"])


async def test_listener_reconnects_after_the_connection_drops(env, live):
    q = svc.hub.subscribe("user:%d" % env.users["alice"])
    try:
        await _wait_listening()
        await svc.hub._conn.close()
        for _ in range(100):
            await asyncio.sleep(0.05)
            if svc.hub.listening and svc.hub._conn is not None and not svc.hub._conn.is_closed():
                break
        await _wait_listening()
        [nid] = await _note(env, env.users["alice"], "after reconnect")
        assert await asyncio.wait_for(q.get(), 5) == nid
    finally:
        svc.hub.unsubscribe("user:%d" % env.users["alice"], q)


# ---------------------------------------------------------------------------
# Profile and usage
# ---------------------------------------------------------------------------

async def test_profile_name_change(env):
    r = await env.client.patch(f"{API}/me/profile", json={"name": "  Alice Nguyen "}, headers=env.h("alice"))
    assert r.status_code == 200 and r.json()["name"] == "Alice Nguyen"
    assert (await env.client.get(f"{API}/auth/me", headers=env.h("alice"))).json()["name"] == "Alice Nguyen"
    r = await env.client.patch(f"{API}/me/profile", json={"name": "x" * 201}, headers=env.h("alice"))
    assert r.status_code == 422


async def test_my_usage_with_and_without_a_budget(env):
    from app.models.auth import UsageRecord, User
    async with env.sf() as db:
        db.add(UsageRecord(user_id=env.users["alice"], kind="chat", model="claude-sonnet-5-5", cost_usd=4.0,
                           billing="paid"))
        db.add(UsageRecord(user_id=env.users["bob"], kind="chat", model="claude-sonnet-5-5", cost_usd=9.0,
                           billing="paid"))
        await db.commit()
    r = (await env.client.get(f"{API}/me/usage", headers=env.h("alice"))).json()
    assert r["total_cost_usd"] == 4.0 and r["budget"] is None and r["resets_at"].endswith("Z")
    assert r["levels"]["exceeded"] == 1.0
    async with env.sf() as db:
        (await db.get(User, env.users["alice"])).monthly_budget_usd = 5.0
        await db.commit()
    r = (await env.client.get(f"{API}/me/usage", headers=env.h("alice"))).json()
    assert r["budget"]["limit_usd"] == 5.0 and r["budget"]["spent_usd"] == 4.0 and r["budget"]["level"] == "warn"


async def test_usage_has_one_row_per_model_and_kind(env):
    """Rows recorded before the billing kind existed (billing NULL) join the
    model's row instead of showing it twice; calls that used nothing are not
    "no price"; the costliest model comes first (live check, 08 §11)."""
    from app.models.auth import UsageRecord
    a = env.users["alice"]
    async with env.sf() as db:
        db.add_all([
            UsageRecord(user_id=a, kind="chat", model="claude-sonnet-5-5", cost_usd=1.0, input_tokens=10,
                        output_tokens=5, billing="paid"),
            UsageRecord(user_id=a, kind="chat", model="claude-sonnet-5-5", cost_usd=2.0, input_tokens=20,
                        output_tokens=7, billing=None),
            UsageRecord(user_id=a, kind="chat", model="claude-haiku-5-5", cost_usd=0.0, input_tokens=4,
                        output_tokens=1, billing=None),
            UsageRecord(user_id=a, kind="chat", model="qwen2.5:1.5b", cost_usd=0.0, input_tokens=50,
                        output_tokens=9, billing="local"),
            UsageRecord(user_id=a, kind="chat", model="mystery-1", cost_usd=0.0, input_tokens=3,
                        output_tokens=3, billing="unpriced"),
            UsageRecord(user_id=a, kind="chat", model=None, billing="unpriced"),
            UsageRecord(user_id=a, kind="chat", model=None, billing=None),
        ])
        await db.commit()
    r = (await env.client.get(f"{API}/me/usage", headers=env.h("alice"))).json()
    rows = [(m["model"], m["billing"], m["requests"], m["cost_usd"], m["input_tokens"]) for m in r["by_model"]]
    assert rows == [
        ("claude-sonnet-5-5", "paid", 2, 3.0, 30),
        ("unknown", None, 2, 0.0, 0),
        ("claude-haiku-5-5", "paid", 1, 0.0, 4),
        ("mystery-1", "unpriced", 1, 0.0, 3),
        ("qwen2.5:1.5b", "local", 1, 0.0, 50),
    ]
    assert r["requests"] == 7 and r["total_cost_usd"] == 3.0 and r["unpriced_requests"] == 1


async def test_usage_counts_tokens_read_from_the_cache_as_input(env):
    """With prompt caching most of a prompt is read from the cache: the report
    counts it as input, as the answer's usage line does, so a long chat does
    not show "24 tokens in" (live check, README demo)."""
    from app.models.auth import UsageRecord
    a = env.users["alice"]
    async with env.sf() as db:
        db.add_all([
            UsageRecord(user_id=a, kind="chat", model="claude-sonnet-5-5", cost_usd=0.05, input_tokens=10,
                        output_tokens=1700, cache_read_tokens=35850, cache_write_tokens=14693, billing="paid"),
            UsageRecord(user_id=a, kind="suggestions", model="claude-sonnet-5-5", cost_usd=0.01, input_tokens=4,
                        output_tokens=200, cache_read_tokens=None, cache_write_tokens=4068, billing="paid"),
            # only cached tokens: still a priced call with tokens, not "nothing used"
            UsageRecord(user_id=a, kind="chat", model="claude-haiku-5-5", cost_usd=0.0, input_tokens=0,
                        output_tokens=0, cache_read_tokens=500, billing=None),
        ])
        await db.commit()
    r = (await env.client.get(f"{API}/me/usage", headers=env.h("alice"))).json()
    rows = {m["model"]: (m["billing"], m["input_tokens"], m["output_tokens"]) for m in r["by_model"]}
    assert rows["claude-sonnet-5-5"] == ("paid", 10 + 35850 + 14693 + 4 + 4068, 1900)
    assert rows["claude-haiku-5-5"] == ("paid", 500, 0)
    assert r["by_kind"]["chat"]["input_tokens"] == 10 + 35850 + 14693 + 500
    assert r["by_kind"]["suggestions"]["input_tokens"] == 4 + 4068


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

def test_migration_is_the_alembic_head_and_matches_the_models():
    import re

    from app.core.schema_upgrade import ALEMBIC_HEAD
    from app.models.notification import Notification, UserPreference

    versions = Path(__file__).resolve().parent.parent / "alembic/versions"
    revs, downs = set(), set()
    for f in versions.glob("*.py"):
        src = f.read_text()
        revs.add(re.search(r"^revision: str = '(\w+)'", src, re.M).group(1))
        d = re.search(r"^down_revision: .*= '?(\w+)'?$", src, re.M).group(1)
        downs.add(d)
    heads = revs - downs
    assert heads == {ALEMBIC_HEAD}
    src = (versions / f"{ALEMBIC_HEAD}_add_notifications.py").read_text()
    for table in (Notification.__table__, UserPreference.__table__):
        cols = re.findall(r"sa\.Column\('(\w+)'", src.split(f"'{table.name}'", 1)[1].split("op.create", 1)[0])
        assert cols == [c.name for c in table.columns], table.name
