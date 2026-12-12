"""
Events that become notifications (08 §11): each event reaches the right
people and nobody else, repeats fold or never repeat as designed, and the
work that raised the event is never broken by it.
"""
from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import select

from mcp_fixture import ops_server
from test_catalog import _install, _publish, _skill, _submit
from test_multi_user import _workspace, env  # noqa: F401  (fixture)

from app.core.config import settings
from app.services import notifications as N
from app.services import notify_events as ev

API = "/api/v1"


async def _all(env, **where):
    from app.models.notification import Notification
    async with env.sf() as db:
        q = select(Notification).order_by(Notification.id)
        for k, v in where.items():
            q = q.where(getattr(Notification, k) == v)
        return (await db.execute(q)).scalars().all()


async def _who(env, kind) -> list[int | None]:
    return [n.user_id for n in await _all(env, kind=kind)]


async def _add_member(env, ws, who, role):
    r = await env.client.post(f"{API}/workspaces/{ws}/members", json={"email": f"{who}@corp.test", "role": role},
                              headers=env.h("alice"))
    assert r.status_code in (200, 201), r.text


async def _admin(env) -> int:
    from app.models.auth import User
    async with env.sf() as db:
        return (await db.execute(select(User.id).where(User.is_admin.is_(True)))).scalar_one()


# ---------------------------------------------------------------------------
# Documents (through the real ingestion worker)
# ---------------------------------------------------------------------------

class Processor:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)

    async def __call__(self, job, db):
        from app.models.document import Document, DocumentStatus
        out = self.outcomes.pop(0) if self.outcomes else None
        if isinstance(out, BaseException):
            raise out
        doc = await db.get(Document, job.document_id)
        doc.status = DocumentStatus.INDEXED
        await db.commit()
        return None


async def _docs(env, ws, uploader, names) -> list[int]:
    from app.models.document import Document, DocumentStatus
    from app.services import ingestion_queue as iq
    ids = []
    async with env.sf() as db:
        for n in names:
            d = Document(workspace_id=ws, filename=f"{n}-{datetime.utcnow().timestamp()}", original_filename=n,
                         file_type="md", file_size=3, status=DocumentStatus.PENDING,
                         uploaded_by=env.users.get(uploader))
            db.add(d)
            await db.flush()
            await iq.enqueue(db, d, max_attempts=2)
            ids.append(d.id)
        await db.commit()
    return ids


@pytest.fixture
def fast(monkeypatch):
    from app.services import ingestion_queue as iq
    monkeypatch.setattr(iq, "retry_delay_seconds", lambda attempt: 0)
    monkeypatch.setattr(settings, "NEXUSRAG_INGESTION_POLL_SECONDS", 0.05)


async def test_documents_ready_go_to_the_uploader_folded_per_workspace(env, fast):
    from app.services import ingestion_queue as iq
    ws = await _workspace(env, "alice", "W")
    await _add_member(env, ws, "bob", "editor")
    ids = await _docs(env, ws, "bob", ["a.md", "b.md", "c.md"])
    await iq.IngestionWorker(env.sf, Processor()).run_until_idle()
    rows = await _all(env, kind="ingest.done")
    assert [(r.user_id, r.count, r.title) for r in rows] == [(env.users["bob"], 3, "3 documents are ready")]
    assert rows[0].workspace_id == ws and rows[0].level == "success" and rows[0].data["document_id"] in ids
    assert rows[0].link.startswith(f"/w/{ws}/documents?src=d:")


async def test_one_document_ready_names_it(env, fast):
    from app.services import ingestion_queue as iq
    ws = await _workspace(env, "alice", "W")
    await _docs(env, ws, "alice", ["Q3 report.pdf"])
    await iq.IngestionWorker(env.sf, Processor()).run_until_idle()
    [n] = await _all(env, kind="ingest.done")
    assert n.title == "Q3 report.pdf is ready" and n.user_id == env.users["alice"]


async def test_a_retry_is_not_a_failure_and_the_final_failure_is(env, fast):
    from app.services import ingestion_queue as iq
    ws = await _workspace(env, "alice", "W")
    await _docs(env, ws, "alice", ["x.md"])
    # first attempt fails, second succeeds: only "ready"
    await iq.IngestionWorker(env.sf, Processor(RuntimeError("flaky"))).run_until_idle()
    assert await _who(env, "ingest.failed") == []
    assert await _who(env, "ingest.done") == [env.users["alice"]]
    # both attempts fail: one failure, with the reason
    await _docs(env, ws, "alice", ["y.md"])
    await iq.IngestionWorker(env.sf, Processor(RuntimeError("bad 1"), RuntimeError("parser broke"))).run_until_idle()
    [n] = await _all(env, kind="ingest.failed")
    assert n.user_id == env.users["alice"] and n.title == "y.md could not be processed"
    assert "parser broke" in n.body and n.level == "error"


async def test_a_permanent_error_fails_at_once(env, fast):
    from app.services import ingestion_queue as iq
    ws = await _workspace(env, "alice", "W")
    await _docs(env, ws, "alice", ["z.md"])
    await iq.IngestionWorker(env.sf, Processor(iq.PermanentJobError("unsupported file"))).run_until_idle()
    [n] = await _all(env, kind="ingest.failed")
    assert n.body == "This file type is not supported."


# What the parser and the network say, and what a person reads (live check,
# 08 §11: the first message showed a docling error with storage keys).
DOCLING = ("Conversion failed for: 28b07e22-778c-4d5d-94d8-aa2205e7b39b.pdf with status: failure. Errors: "
           "docling-parse could not load document 1a8e29bc9e8221dbae00b56b36608a91c7f67eb8ca9c31eb7fff9ef6715dc8cc: "
           "Failed to load document with key key=1a8e29bc9e8221dbae00b56b36608a91c7f67eb8ca9c31eb7fff9ef6715dc8cc")


@pytest.mark.parametrize("error, said", [
    (DOCLING, "The file could not be read. It may be damaged or not the type its name says."),
    ("PdfReadError: EOF marker not found", "The file could not be read. It may be damaged or not the type its name says."),
    ("File has not been decrypted (password required)", "The file is password-protected."),
    ("Unsupported file type: .xyz", "This file type is not supported."),
    ("[Errno -2] Name or service not known", "The address could not be found."),
    ("httpx.ConnectError: [Errno 111] Connection refused", "The site could not be reached."),
    ("ReadTimeout: timed out after 30s", "It took too long and was stopped."),
    ("Client error '403 Forbidden' for url", "Access was refused."),
    ("Client error '404 Not Found' for url", "The page or file was not found."),
    ("Monthly budget exceeded for workspace", "The budget is used up."),
    ("429 rate limit reached", "The model service was busy. Try again later."),
    ("share is offline", "share is offline."),
    ("no page could be fetched: cannot resolve supplier-site.invalid", "The address could not be found."),
    ("no page could be fetched: https://s.example/a?x=1 answered HTTP 500 (and 2 more)",
     "no page could be fetched: s.example answered HTTP 500 (and 2 more)."),
    ("robots.txt does not allow https://s.example/private/x", "robots.txt does not allow s.example."),
    ("RuntimeError: parser broke\nTraceback (most recent call last):\n  File x", "RuntimeError: parser broke."),
    ("could not open /var/lib/nexusrag/uploads/abc.pdf", "could not open."),
    ("bad row in 9f8e7d6c5b4a39281706f5e4d3c2b1a0ff", "bad row in."),
    ("x" * 250, "x" * 200 + "…"),
    ("", None), ("   ", None), (None, None),
    ("28b07e22-778c-4d5d-94d8-aa2205e7b39b.pdf", None),
])
def test_errors_are_said_plainly_without_keys_or_paths(error, said):
    from app.services.notify_events import plain_reason
    assert plain_reason(error) == said


async def test_a_lost_worker_that_used_its_attempts_is_a_failure(env, fast):
    from datetime import timedelta

    from app.models.ingestion_job import IngestionJob
    from app.services import ingestion_queue as iq
    ws = await _workspace(env, "alice", "W")
    [doc] = await _docs(env, ws, "alice", ["lost.md"])
    async with env.sf() as db:
        job = (await db.execute(select(IngestionJob).where(IngestionJob.document_id == doc))).scalar_one()
        job.status, job.attempts, job.max_attempts = "running", 2, 2
        job.started_at = job.heartbeat_at = datetime.utcnow() - timedelta(hours=2)
        await db.commit()
    assert await iq.IngestionWorker(env.sf, Processor()).recover_stale() == 1
    [n] = await _all(env, kind="ingest.failed")
    assert n.user_id == env.users["alice"] and "stopped responding" in n.body


async def test_a_document_without_an_uploader_tells_nobody(env):
    ws = await _workspace(env, "alice", "W")
    [doc] = await _docs(env, ws, "nobody", ["anon.md"])
    async with env.sf() as db:
        assert await ev.ingest_finished(db, doc, ok=True) == []
        assert await ev.ingest_finished(db, doc, ok=False, error="x") == []
        assert await ev.ingest_finished(db, 999_999, ok=True) == []


async def test_connector_documents_report_failures_to_owners_not_successes(env):
    from app.models.connector import Connector, ConnectorItem
    ws = await _workspace(env, "alice", "W")
    await _add_member(env, ws, "bob", "editor")
    # bob's name is on the documents: a connector's documents still report to the owners only
    [d1, d2] = await _docs(env, ws, "bob", ["s1.md", "s2.md"])
    async with env.sf() as db:
        c = Connector(workspace_id=ws, kind="folder", name="Share", config={})
        db.add(c)
        await db.flush()
        db.add_all([ConnectorItem(connector_id=c.id, external_id="s1", document_id=d1, content_hash="h"),
                    ConnectorItem(connector_id=c.id, external_id="s2", document_id=d2, content_hash="h")])
        await db.commit()
        assert await ev.ingest_finished(db, d1, ok=True) == []
        await ev.ingest_finished(db, d1, ok=False, error="bad pdf")
        await ev.ingest_finished(db, d2, ok=False, error="bad pdf")
    assert await _all(env, kind="ingest.done") == []
    [n] = await _all(env, kind="ingest.failed")
    assert n.user_id == env.users["alice"] and n.count == 2  # owner only, folded
    assert n.title == "2 documents from Share could not be processed"


# ---------------------------------------------------------------------------
# Connectors
# ---------------------------------------------------------------------------

async def test_connector_errors_go_to_owners_and_a_good_sync_clears_them(env, tmp_path, monkeypatch):
    from app.models.connector import Connector
    from app.services import connectors as svc
    from app.services.connectors import ConnectorError
    monkeypatch.setattr(settings, "BASE_DIR", tmp_path)
    (tmp_path / "uploads").mkdir()
    ws = await _workspace(env, "alice", "W")
    await _add_member(env, ws, "bob", "viewer")

    async def boom(cfg):
        raise ConnectorError("share is offline")

    async def fine(cfg):
        return []
    async with env.sf() as db:
        c = Connector(workspace_id=ws, kind="folder", name="Share", config={})
        db.add(c)
        await db.commit()
        await svc.sync_connector(db, c, fetch=boom)
        await svc.sync_connector(db, c, fetch=boom)
    [n] = await _all(env, kind="connector.failed")
    assert n.user_id == env.users["alice"] and n.count == 2 and n.body == "share is offline."
    assert n.title == "Share could not sync (2 times)" and n.read_at is None
    async with env.sf() as db:
        c = await db.get(Connector, n.data["connector_id"])
        await svc.sync_connector(db, c, fetch=fine)
    [n] = await _all(env, kind="connector.failed")
    assert n.read_at is not None


# ---------------------------------------------------------------------------
# Outside tools (MCP), against a real MCP server
# ---------------------------------------------------------------------------

@pytest.fixture
def mcp_srv(monkeypatch):
    monkeypatch.setattr(settings, "NEXUSRAG_MCP_ALLOW_PRIVATE", True)
    srv = ops_server(token="good-token").start()
    yield srv
    srv.stop()


async def _connect(env, ws, srv, policies):
    r = await env.client.post(f"{API}/workspaces/{ws}/mcp/servers",
                              json={"name": "ops", "url": srv.url, "auth_value": "Bearer good-token"},
                              headers=env.h("alice"))
    assert r.status_code == 201, r.text
    server = r.json()
    for tool, policy in policies.items():
        tid = next(t["id"] for t in server["tools"] if t["name"] == tool)
        r = await env.client.patch(f"{API}/workspaces/{ws}/mcp/servers/{server['id']}/tools/{tid}",
                                   json={"policy": policy}, headers=env.h("alice"))
        assert r.status_code == 200, r.text
    return server


async def test_a_changed_tool_in_use_tells_owners_and_review_clears_it(env, mcp_srv):
    ws = await _workspace(env, "alice", "W")
    await _add_member(env, ws, "bob", "editor")
    server = await _connect(env, ws, mcp_srv, {"ticket_status": "auto"})

    def ticket_status(key: str) -> str:
        """Status of a ticket, now with more words."""
        return "x"
    mcp_srv.replace(ticket_status, read_only=True)
    r = await env.client.post(f"{API}/workspaces/{ws}/mcp/servers/{server['id']}/refresh", headers=env.h("alice"))
    assert r.status_code == 200 and r.json()["sync"]["changed"] == ["ticket_status"]
    [n] = await _all(env, kind="mcp.changed")
    assert n.user_id == env.users["alice"] and n.workspace_id == ws and n.level == "warning"
    assert n.title == "ops: 1 tool needs a new review" and "ticket_status" in n.body
    assert n.link == f"/w/{ws}/tools"
    # refreshing again does not add a second notice
    await env.client.post(f"{API}/workspaces/{ws}/mcp/servers/{server['id']}/refresh", headers=env.h("alice"))
    assert len(await _all(env, kind="mcp.changed")) == 1
    # review the new definition: the notice is done
    tid = next(t["id"] for t in r.json()["tools"] if t["name"] == "ticket_status")
    r = await env.client.patch(f"{API}/workspaces/{ws}/mcp/servers/{server['id']}/tools/{tid}",
                               json={"policy": "auto"}, headers=env.h("alice"))
    assert r.status_code == 200
    [n] = await _all(env, kind="mcp.changed")
    assert n.read_at is not None


async def test_changes_to_tools_nobody_uses_are_not_news(env, mcp_srv):
    ws = await _workspace(env, "alice", "W")
    server = await _connect(env, ws, mcp_srv, {})
    mcp_srv.remove("post_note")
    r = await env.client.post(f"{API}/workspaces/{ws}/mcp/servers/{server['id']}/refresh", headers=env.h("alice"))
    assert r.json()["sync"]["gone"] == ["post_note"]
    assert await _all(env, kind="mcp.changed") == []


async def test_a_tool_in_use_that_disappears_is_news(env, mcp_srv):
    ws = await _workspace(env, "alice", "W")
    server = await _connect(env, ws, mcp_srv, {"post_note": "ask"})
    mcp_srv.remove("post_note")
    await env.client.post(f"{API}/workspaces/{ws}/mcp/servers/{server['id']}/refresh", headers=env.h("alice"))
    [n] = await _all(env, kind="mcp.changed")
    assert "no longer offered: post_note" in n.body


async def test_a_change_found_during_a_chat_is_reported_too(env, mcp_srv):
    from app.services.mcp_agent import McpRunner
    ws = await _workspace(env, "alice", "W")
    server = await _connect(env, ws, mcp_srv, {"ticket_status": "auto"})

    def ticket_status(key: str) -> str:
        """Changed behind our back."""
        return "x"
    mcp_srv.replace(ticket_status, read_only=True)
    async with env.sf() as db:
        r = McpRunner(db, [], workspace_id=ws, user_id=env.users["alice"], chat_id=None, can_approve=True)
        tools = await r._read_list(server["id"])
    assert tools["ticket_status"][0] == "changed"
    assert await _who(env, "mcp.changed") == [env.users["alice"]]


async def test_deleting_the_server_clears_its_notice(env, mcp_srv):
    ws = await _workspace(env, "alice", "W")
    server = await _connect(env, ws, mcp_srv, {"ticket_status": "auto"})
    mcp_srv.remove("ticket_status")
    await env.client.post(f"{API}/workspaces/{ws}/mcp/servers/{server['id']}/refresh", headers=env.h("alice"))
    assert (await _all(env, kind="mcp.changed"))[0].read_at is None
    r = await env.client.delete(f"{API}/workspaces/{ws}/mcp/servers/{server['id']}", headers=env.h("alice"))
    assert r.status_code == 204
    assert (await _all(env, kind="mcp.changed"))[0].read_at is not None


# ---------------------------------------------------------------------------
# Marketplace
# ---------------------------------------------------------------------------

async def test_submission_goes_to_administrators_and_review_closes_it(env):
    ws = await _workspace(env, "alice", "W")
    s = await _skill(env, ws)
    v = await _submit(env, ws, s["id"])
    [n] = await _all(env, kind="catalog.review")
    assert n.user_id == await _admin(env) and n.title == "board-brief v1 waits for review"
    assert n.body == "For the finance team" and n.link == "/w/~/marketplace?tab=review" and n.workspace_id is None
    await _publish(env, v["id"])
    assert (await _all(env, kind="catalog.review"))[0].read_at is not None
    [d] = await _all(env, kind="catalog.decision")
    assert d.user_id == env.users["alice"] and d.title == "board-brief v1 is published" and d.level == "success"


async def test_rejection_tells_the_submitter_why(env):
    ws = await _workspace(env, "alice", "W")
    s = await _skill(env, ws)
    v = await _submit(env, ws, s["id"])
    r = await env.client.post(f"{API}/catalog/versions/{v['id']}/reject", json={"reason": "Too vague"},
                              headers=env.h("admin"))
    assert r.status_code == 200
    [d] = await _all(env, kind="catalog.decision")
    assert d.user_id == env.users["alice"] and d.title == "board-brief v1 was not accepted"
    assert d.body == "Too vague" and d.level == "warning"
    assert (await _all(env, kind="catalog.review"))[0].read_at is not None


async def test_withdrawing_closes_the_review_notice_and_tells_nobody(env):
    ws = await _workspace(env, "alice", "W")
    s = await _skill(env, ws)
    v = await _submit(env, ws, s["id"])
    r = await env.client.post(f"{API}/catalog/versions/{v['id']}/withdraw", headers=env.h("alice"))
    assert r.status_code == 200
    assert (await _all(env, kind="catalog.review"))[0].read_at is not None
    assert await _all(env, kind="catalog.decision") == []


async def test_a_new_version_tells_owners_of_workspaces_on_an_older_one(env):
    src = await _workspace(env, "alice", "src")
    s = await _skill(env, src)
    v1 = await _submit(env, src, s["id"])
    await _publish(env, v1["id"])
    bob_ws = await _workspace(env, "bob", "B")
    await _install(env, bob_ws, v1["item_id"], who="bob")
    other = await _workspace(env, "bob", "not installed")
    r = await env.client.patch(f"{API}/workspaces/{src}/skills/{s['id']}",
                               json={"body": s["body"] + "\n4. Add a summary table."}, headers=env.h("alice"))
    assert r.status_code == 200, r.text
    v2 = await _submit(env, src, s["id"])
    await _publish(env, v2["id"])
    [n] = await _all(env, kind="catalog.update")
    assert n.user_id == env.users["bob"] and n.workspace_id == bob_ws and n.title == "board-brief v2 is available"
    assert n.link.startswith(f"/w/{bob_ws}/skills?edit=") and other not in [n.workspace_id]


async def test_a_takedown_tells_owners_of_every_installing_workspace(env):
    src = await _workspace(env, "alice", "src")
    s = await _skill(env, src)
    v1 = await _submit(env, src, s["id"])
    await _publish(env, v1["id"])
    bob_ws = await _workspace(env, "bob", "B")
    await _install(env, bob_ws, v1["item_id"], who="bob")
    r = await env.client.post(f"{API}/catalog/skills/{v1['item_id']}/takedown", json={"reason": "Leaks names"},
                              headers=env.h("admin"))
    assert r.status_code == 200
    [n] = await _all(env, kind="catalog.update")
    assert n.user_id == env.users["bob"] and "taken down" in n.title and "Leaks names" in n.body


# ---------------------------------------------------------------------------
# Budgets
# ---------------------------------------------------------------------------

async def _spend(env, who, ws, usd):
    from app.core.auth import Principal
    from app.services import budget as B
    p = Principal(user_id=env.users[who], email=who, is_admin=False, via="session")
    async with env.sf() as db:
        await B.record_usage(db, p, ws, "chat", {"model": "claude-sonnet-5-5", "input_tokens": 10,
                                                 "estimated_cost_usd": usd, "billing": "paid"})


async def _set_user_budget(env, who, usd):
    from app.models.auth import User
    async with env.sf() as db:
        (await db.get(User, env.users[who])).monthly_budget_usd = usd
        await db.commit()


async def test_personal_budget_levels_once_each_and_used_up_reaches_admins(env, monkeypatch):
    monkeypatch.setattr(settings, "NEXUSRAG_BUDGET_NOTICE_RATIO", 0.5)
    monkeypatch.setattr(settings, "NEXUSRAG_BUDGET_WARN_RATIO", 0.8)
    ws = await _workspace(env, "alice", "W")
    await _set_user_budget(env, "alice", 10.0)
    await _spend(env, "alice", ws, 2.0)     # 20%: nothing
    assert await _all(env, kind="budget") == []
    await _spend(env, "alice", ws, 4.0)     # 60%: notice
    await _spend(env, "alice", ws, 0.5)     # 65%: still notice, not again
    await _spend(env, "alice", ws, 2.0)     # 85%: warn
    await _spend(env, "alice", ws, 2.0)     # 105%: used up, also to the admin
    rows = await _all(env, kind="budget")
    assert [(r.user_id, r.data["level"]) for r in rows] == [
        (env.users["alice"], "notice"), (env.users["alice"], "warn"),
        (env.users["alice"], "exceeded"), (await _admin(env), "exceeded")]
    assert rows[0].title == "Your monthly budget is 60% used" and rows[0].level == "info"
    assert rows[1].level == "warning" and "$8.50 of $10.00" in rows[1].body
    assert rows[2].title == "Your monthly budget is used up" and rows[2].level == "error"
    assert "refused until" in rows[2].body and "local models still answer" in rows[2].body
    assert rows[0].workspace_id is None and rows[0].link == f"/w/{ws}/settings?s=usage"
    assert all(r.data["scope"] == "user" for r in rows)


async def test_jumping_straight_past_the_limit_sends_only_used_up(env):
    ws = await _workspace(env, "alice", "W")
    await _set_user_budget(env, "alice", 1.0)
    await _spend(env, "alice", ws, 3.0)
    assert [r.data["level"] for r in await _all(env, kind="budget", user_id=env.users["alice"])] == ["exceeded"]


async def test_used_up_gets_through_even_when_turned_off(env):
    ws = await _workspace(env, "alice", "W")
    async with env.sf() as db:
        await N.update_preferences(db, env.users["alice"], {"notify": {"budget": False}})
    await _set_user_budget(env, "alice", 10.0)
    await _spend(env, "alice", ws, 6.0)   # notice: turned off
    assert await _all(env, kind="budget", user_id=env.users["alice"]) == []
    await _spend(env, "alice", ws, 5.0)   # used up: always
    assert [r.data["level"] for r in await _all(env, kind="budget", user_id=env.users["alice"])] == ["exceeded"]


async def test_warn_only_budget_says_questions_still_go_through(env, monkeypatch):
    monkeypatch.setattr(settings, "NEXUSRAG_BUDGET_ACTION", "warn")
    ws = await _workspace(env, "alice", "W")
    await _set_user_budget(env, "alice", 1.0)
    await _spend(env, "alice", ws, 2.0)
    n = (await _all(env, kind="budget", user_id=env.users["alice"]))[0]
    assert "still go through" in n.body


async def test_workspace_budget_goes_to_its_owners_only(env):
    from app.models.knowledge_base import KnowledgeBase
    ws = await _workspace(env, "alice", "W")
    await _add_member(env, ws, "bob", "editor")
    async with env.sf() as db:
        (await db.get(KnowledgeBase, ws)).monthly_budget_usd = 10.0
        await db.commit()
    await _spend(env, "bob", ws, 9.0)
    [n] = await _all(env, kind="budget")
    assert n.user_id == env.users["alice"] and n.workspace_id == ws and n.data["scope"] == "workspace"
    assert n.title == "The monthly budget of W is 90% used" and n.link == f"/w/{ws}/settings?s=workspace"


async def test_free_and_local_usage_never_notifies(env):
    ws = await _workspace(env, "alice", "W")
    await _set_user_budget(env, "alice", 0.0001)
    await _spend(env, "alice", ws, 0.0)
    assert await _all(env, kind="budget") == []


async def test_no_budget_no_notification(env):
    ws = await _workspace(env, "alice", "W")
    await _spend(env, "alice", ws, 50.0)
    assert await _all(env, kind="budget") == []


async def test_next_month_starts_over(env):
    ws = await _workspace(env, "alice", "W")
    await _set_user_budget(env, "alice", 1.0)
    await _spend(env, "alice", ws, 2.0)
    async with env.sf() as db:
        later = datetime(2099, 1, 15)
        # the same spending seen in another month is another key
        from app.services import budget as B
        orig = B.spend

        async def spend(db, **kw):
            return 2.0
        B.spend = spend
        try:
            await ev.budget_spent(db, env.users["alice"], ws, now=later)
        finally:
            B.spend = orig
    keys = [r.group_key for r in await _all(env, kind="budget", user_id=env.users["alice"])]
    assert len(keys) == 2 and keys[1].endswith("2099-01:exceeded")


# ---------------------------------------------------------------------------
# Never in the way
# ---------------------------------------------------------------------------

async def test_a_broken_notification_never_breaks_the_event(env, monkeypatch, fast):
    from app.services import ingestion_queue as iq

    async def broken(*a, **k):
        raise RuntimeError("notifications down")
    monkeypatch.setattr(N, "person", broken)
    monkeypatch.setattr(N, "workspace_owners", broken)
    ws = await _workspace(env, "alice", "W")
    [doc] = await _docs(env, ws, "alice", ["ok.md"])
    await iq.IngestionWorker(env.sf, Processor()).run_until_idle()
    from app.models.document import Document
    async with env.sf() as db:
        assert (await db.get(Document, doc)).status == "indexed"
    await _set_user_budget(env, "alice", 1.0)
    await _spend(env, "alice", ws, 2.0)  # does not raise


@pytest.mark.parametrize("x, said", [(0.001, "$0.001"), (0.0042, "$0.0042"), (0.009, "$0.009"), (0.01, "$0.01"),
                                     (0, "$0.00"), (9.29, "$9.29"), (1234.5, "$1,234.50")])
def test_amounts_below_a_cent_are_not_shown_as_zero(x, said):
    from app.services.notify_events import _usd
    assert _usd(x) == said
