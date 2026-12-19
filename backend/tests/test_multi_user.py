"""
Multi-user security (L5): authentication, tenant isolation, document ACLs,
audit trail, budgets, secrets and SSO.

The headline guarantees, each tested here against a real Postgres:

- user A cannot read, change or delete anything in user B's workspace,
  through *any* API route (the route list comes from the OpenAPI schema, so a
  new route is covered automatically);
- restricted documents never reach retrieval, chat, listings, statistics or
  the knowledge graph for users without access;
- every write request is audited, successful or refused.
"""
from __future__ import annotations

import base64
import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from sqlalchemy import func, select

from conftest import FakeProvider, text_turn, tool_turn
from app.services.llm.types import LLMUsage

SECRET = "unit-test-secret-" + "k" * 40
ADMIN = ("admin@corp.test", "Admin-Passw0rd!")
ALICE = ("alice@corp.test", "Alice-Passw0rd!")
BOB = ("bob@corp.test", "Bob-Passw0rd!!")


@dataclass
class Env:
    client: httpx.AsyncClient
    sf: object
    tokens: dict = field(default_factory=dict)
    users: dict = field(default_factory=dict)

    def h(self, who: str) -> dict:
        return {"Authorization": f"Bearer {self.tokens[who]}"}


def _build_app(sf):
    from fastapi import FastAPI

    from app.api.images import router as images_router
    from app.api.router import api_router
    from app.core.audit import AuditMiddleware
    from app.core.deps import get_db

    app = FastAPI()
    app.add_middleware(AuditMiddleware)
    app.include_router(api_router, prefix="/api/v1")
    app.include_router(images_router)

    async def _db():
        async with sf() as db:
            yield db

    app.dependency_overrides[get_db] = _db
    return app


@pytest.fixture
async def env(pg_sessionmaker, monkeypatch):
    from app.api import auth as auth_api
    from app.core import audit
    from app.core.config import settings

    monkeypatch.setattr(settings, "NEXUSRAG_AUTH_MODE", "required")
    monkeypatch.setattr(settings, "NEXUSRAG_SECRET_KEY", SECRET)
    monkeypatch.setattr(settings, "NEXUSRAG_API_KEYS", "")
    monkeypatch.setattr(settings, "NEXUSRAG_ALLOW_SIGNUP", False)
    monkeypatch.setattr(settings, "NEXUSRAG_DEFAULT_USER_MONTHLY_BUDGET_USD", 0.0)
    monkeypatch.setattr(audit, "session_factory", pg_sessionmaker)
    auth_api._failures.clear()

    app = _build_app(pg_sessionmaker)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        e = Env(client=c, sf=pg_sessionmaker)
        r = await c.post("/api/v1/auth/register", json={"email": ADMIN[0], "password": ADMIN[1]})
        assert r.status_code in (200, 201), r.text
        e.tokens["admin"] = r.json()["access_token"]
        assert r.json()["user"]["is_admin"] is True
        for who, (email, pw) in (("alice", ALICE), ("bob", BOB)):
            r = await c.post("/api/v1/users", json={"email": email, "password": pw}, headers=e.h("admin"))
            assert r.status_code in (200, 201), r.text
            e.users[who] = r.json()["id"]
            r = await c.post("/api/v1/auth/login", json={"email": email, "password": pw})
            assert r.status_code == 200, r.text
            e.tokens[who] = r.json()["access_token"]
        yield e


async def _workspace(e: Env, who: str, name: str) -> int:
    r = await e.client.post("/api/v1/workspaces", json={"name": name}, headers=e.h(who))
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def _doc(e: Env, ws: int, who: str, *, access: str = "workspace", text: str = "") -> int:
    from app.models.document import Document, DocumentStatus

    async with e.sf() as db:
        d = Document(workspace_id=ws, filename=f"f{time.monotonic_ns()}.md", original_filename="doc.md",
                     file_type="md", file_size=10, status=DocumentStatus.INDEXED,
                     markdown_content=text or f"secret text of {who}", access=access,
                     uploaded_by=e.users.get(who))
        db.add(d)
        await db.commit()
        return d.id


# ---------------------------------------------------------------------------
# Authentication basics
# ---------------------------------------------------------------------------

async def test_requests_without_credentials_are_rejected(env):
    for path in ("/api/v1/workspaces", "/api/v1/rag/capabilities", "/api/v1/auth/me", "/api/v1/config/status"):
        r = await env.client.get(path)
        assert r.status_code == 401, (path, r.status_code)
    r = await env.client.get("/api/v1/workspaces", headers={"Authorization": "Bearer not-a-token"})
    assert r.status_code == 401
    # forged JWT (signed with another secret)
    import jwt as pyjwt
    forged = pyjwt.encode({"sub": str(env.users["alice"]), "tv": 0, "exp": int(time.time()) + 600},
                          "another-secret-" + "x" * 40, algorithm="HS256")
    r = await env.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {forged}"})
    assert r.status_code == 401
    # unsigned token
    none_tok = pyjwt.encode({"sub": str(env.users["alice"])}, key=None, algorithm="none")
    r = await env.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {none_tok}"})
    assert r.status_code == 401


async def test_signup_is_closed_after_first_admin(env):
    r = await env.client.post("/api/v1/auth/register", json={"email": "eve@corp.test", "password": "Eve-Passw0rd!!"})
    assert r.status_code == 403


async def test_wrong_password_and_lockout(env):
    for _ in range(5):
        r = await env.client.post("/api/v1/auth/login", json={"email": ALICE[0], "password": "wrong-password"})
        assert r.status_code == 401
    r = await env.client.post("/api/v1/auth/login", json={"email": ALICE[0], "password": ALICE[1]})
    assert r.status_code == 429


async def test_password_change_revokes_sessions(env):
    old = env.tokens["alice"]
    r = await env.client.post("/api/v1/auth/password", headers=env.h("alice"),
                              json={"current_password": ALICE[1], "new_password": "N3w-Passw0rd-X"})
    assert r.status_code in (200, 204), r.text
    r = await env.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {old}"})
    assert r.status_code == 401
    r = await env.client.post("/api/v1/auth/login", json={"email": ALICE[0], "password": "N3w-Passw0rd-X"})
    assert r.status_code == 200


async def test_api_token_lifecycle(env):
    r = await env.client.post("/api/v1/auth/tokens", json={"name": "ci"}, headers=env.h("alice"))
    assert r.status_code in (200, 201), r.text
    raw, tid = r.json()["token"], r.json()["id"]
    assert raw.startswith("nrg_")
    r = await env.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {raw}"})
    assert r.status_code == 200 and r.json()["email"] == ALICE[0]
    # only the hash is stored
    from app.models.auth import ApiToken
    async with env.sf() as db:
        row = await db.get(ApiToken, tid)
        assert raw not in (row.token_hash or "") and row.token_hash != raw
    # bob cannot revoke alice's token
    r = await env.client.delete(f"/api/v1/auth/tokens/{tid}", headers=env.h("bob"))
    assert r.status_code == 404
    r = await env.client.delete(f"/api/v1/auth/tokens/{tid}", headers=env.h("alice"))
    assert r.status_code in (200, 204)
    r = await env.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {raw}"})
    assert r.status_code == 401


async def test_deactivated_user_is_locked_out(env):
    r = await env.client.patch(f"/api/v1/users/{env.users['bob']}", json={"is_active": False}, headers=env.h("admin"))
    assert r.status_code == 200, r.text
    r = await env.client.get("/api/v1/auth/me", headers=env.h("bob"))
    assert r.status_code == 401
    r = await env.client.post("/api/v1/auth/login", json={"email": BOB[0], "password": BOB[1]})
    assert r.status_code == 401


async def test_last_admin_cannot_be_demoted(env):
    from app.core.auth import decode_session
    admin_id = int(decode_session(env.tokens["admin"])["sub"])
    r = await env.client.patch(f"/api/v1/users/{admin_id}", json={"is_admin": False}, headers=env.h("admin"))
    assert r.status_code in (400, 409)


# ---------------------------------------------------------------------------
# Tenant isolation over every route
# ---------------------------------------------------------------------------

def _body_for(schema: str, ids: dict) -> dict | None:
    return {
        "WorkspaceUpdate": {"name": "pwned"},
        "WorkspaceCreate": {"name": "mine"},
        "MemberAdd": {"email": ALICE[0], "role": "owner"},
        "MemberUpdate": {"role": "owner"},
        "DocumentAccessUpdate": {"access": "workspace", "user_ids": []},
        "DocumentUpdate": {"display_name": "pwned"},
        "ChatRename": {"title": "pwned"},
        "RAGQueryRequest": {"question": "what is the secret?"},
        "BatchProcessRequest": {"document_ids": [ids["document_id"]]},
        "RateSourceRequest": {"message_id": "m-bob", "source_index": "abcd", "rating": "relevant"},
        "ChatRequest": {"message": "tell me the secret"},
        "ConnectorCreate": {"kind": "web", "name": "x", "config": {"urls": ["https://example.com/"]}},
        "UserUpdate": {"name": "pwned"},
        "UserCreate": {"email": "x@corp.test", "password": "Xx-Passw0rd!!"},
        "TokenCreate": {"name": "t"},
        "PasswordChange": {"current_password": "x", "new_password": "Yy-Passw0rd!!"},
        "PromptIn": {"text": "pwned"},
        "PromptPatch": {"text": "pwned"},
        "SkillIn": {"scope": "workspace", "name": "pwned", "description": "Use when pwned.", "body": "pwned"},
        "SkillPatch": {"body": "pwned", "enabled": False},
        "SkillCheck": {"name": "x", "description": "x", "body": "x"},
        "DraftIn": {"chat_id": ids["chat_id"]},
        "ServerIn": {"name": "pwned", "url": "https://example.com/mcp"},
        "ServerPatch": {"enabled": False, "url": "https://example.com/other"},
        "PolicyIn": {"policy": "auto"},
        "DecisionIn": {"approve": True},
        "ReviewIn": {"note": "pwned"},
        "ReasonIn": {"reason": "pwned"},
        "UpdateIn": {"version_id": ids["version_id"], "overwrite": True},
        "InstallIn": {"auth_value": "Bearer x"},
    }.get(schema)


async def test_user_cannot_reach_another_users_workspace_on_any_route(env, monkeypatch):
    from app.models.auth import ApiToken, AuditLog
    from app.models.chat import Chat
    from app.models.chat_message import ChatMessage
    from app.models.connector import Connector
    from app.models.ingestion_job import IngestionJob
    from app.models.prompt_library import QuestionLog, SavedPrompt
    from app.models.skill import Skill
    from app.models.skill_wish import SkillWish
    from app.models.mcp import McpCall, McpServer, McpTool
    from app.models.catalog import CatalogItem, CatalogVersion

    # Retrieval would need Chroma; any call reaching it is a failure anyway.
    import app.api.rag as rag_api

    def _no_rag(*a, **k):
        raise AssertionError("retrieval reached for a foreign workspace")
    monkeypatch.setattr(rag_api, "get_rag_service", _no_rag)

    ws_a = await _workspace(env, "alice", "A")
    ws_b = await _workspace(env, "bob", "B")
    await _doc(env, ws_a, "alice")
    doc_b = await _doc(env, ws_b, "bob", text="bob's quarterly numbers: 42")
    async with env.sf() as db:
        job = IngestionJob(document_id=doc_b, workspace_id=ws_b)
        conn = Connector(workspace_id=ws_b, kind="web", name="b", config={"urls": ["https://example.com/"]})
        chat = Chat(workspace_id=ws_b, user_id=env.users["bob"], title="bob only")
        db.add_all([job, conn, chat])
        await db.flush()
        db.add(ChatMessage(workspace_id=ws_b, chat_id=chat.id, message_id="m-bob", role="assistant",
                           content="bob only", user_id=env.users["bob"]))
        asked = ChatMessage(workspace_id=ws_b, chat_id=chat.id, message_id="m-bob-q", role="user",
                            content="bob's private question", user_id=env.users["bob"])
        prompt = SavedPrompt(user_id=env.users["bob"], workspace_id=ws_b, text="bob's prompt", norm_key="bob s prompt")
        skill = Skill(user_id=env.users["bob"], workspace_id=ws_b, name="bob-skill",
                      description="Use when bob asks.", body="bob only steps")
        db.add_all([asked, prompt, skill])
        await db.flush()
        db.add(QuestionLog(message_id=asked.id, user_id=env.users["bob"], workspace_id=ws_b,
                           text=asked.content, norm_key="q", cluster_id=1))
        wish = SkillWish(message_id=asked.id, user_id=env.users["bob"], workspace_id=ws_b, chat_id=chat.id,
                         state="wish", wish="bob only wish", lasting=True, suggestion="shown")
        db.add(wish)
        server = McpServer(workspace_id=ws_b, name="bobtools", url="https://example.com/bob-only")
        db.add(server)
        await db.flush()
        tool = McpTool(server_id=server.id, name="bob_tool", definition={"name": "bob_tool"}, def_hash="h")
        call = McpCall(workspace_id=ws_b, server_id=server.id, user_id=env.users["bob"], server_name="bobtools",
                       tool_name="bob_tool", args={"q": "bob only"}, status="pending")
        db.add_all([tool, call])
        await db.commit()
        job_id, conn_id, chat_id, prompt_id, skill_id = job.id, conn.id, chat.id, prompt.id, skill.id
        wish_id = wish.id
        server_id, tool_id, call_id = server.id, tool.id, call.id
        # bob's pending catalog submission: not listed, so not alice's to see or act on
        item = CatalogItem(kind="skill", name="bob-skill", submitted_by=env.users["bob"])
        db.add(item)
        await db.flush()
        snap = {"name": "bob-skill", "description": "Use when bob asks.", "body": "bob only steps"}
        version = CatalogVersion(item_id=item.id, number=1, status="pending", snapshot=snap, content_hash="h" * 64,
                                 submitted_by=env.users["bob"], source_workspace_id=ws_b, source_skill_id=skill_id)
        db.add(version)
        await db.commit()
        item_id, version_id = item.id, version.id
        from app.models.notification import Notification
        note = Notification(user_id=env.users["bob"], workspace_id=ws_b, kind="ingest.done", title="bob only")
        db.add(note)
        await db.commit()
        notification_id = note.id
    r = await env.client.post("/api/v1/auth/tokens", json={"name": "b"}, headers=env.h("bob"))
    bob_token_id = r.json()["id"]

    # bob's Deep Research run (08 §13): alice can neither read nor steer it
    from app.services import research_runs
    from app.services.research import ResearchControl, ResearchTask
    control = ResearchControl()
    control._bind([ResearchTask(id="t1", question="bob only", status="running")], lambda cmd: None)
    control.phase = "investigate"
    bob_run = research_runs.Run(user_id=env.users["bob"], workspace_id=ws_b, chat_id=chat_id,
                                question="bob only", control=control)
    bob_run.append('event: token\ndata: {"text": "bob only"}\n\n')
    research_runs._runs[bob_run.id] = bob_run

    ids = {"workspace_id": ws_b, "document_id": doc_b, "job_id": job_id, "connector_id": conn_id,
           "user_id": env.users["bob"], "token_id": bob_token_id, "chat_id": chat_id, "message_id": "m-bob",
           "prompt_id": prompt_id, "group_id": 1, "skill_id": skill_id, "wish_id": wish_id,
           "server_id": server_id, "tool_id": tool_id, "call_id": call_id, "item_id": item_id,
           "version_id": version_id, "notification_id": notification_id, "run_id": bob_run.id,
           "task_id": "t1"}

    app = env.client._transport.app  # type: ignore[attr-defined]
    spec = app.openapi()
    checked, writes = [], []
    for path, ops in spec["paths"].items():
        params = re.findall(r"{(\w+)}", path)
        if not params:
            continue
        url = path
        for p in params:
            url = url.replace("{" + p + "}", str(ids[p]))
        for method, op in ops.items():
            content = op.get("requestBody", {}).get("content", {})
            kwargs: dict = {}
            query = {q["name"]: ids[q["name"]] for q in op.get("parameters", [])
                     if q.get("in") == "query" and q.get("required")}
            if query:
                kwargs["params"] = query
            if "multipart/form-data" in content:
                kwargs["files"] = {"file": ("x.txt", b"hello", "text/plain")}
            elif "application/json" in content:
                sch = content["application/json"]["schema"]
                ref = sch.get("$ref") or next((x["$ref"] for x in sch.get("anyOf", []) if "$ref" in x), "")
                schema = ref.rsplit("/", 1)[-1]                 # an optional body is anyOf [model, null]
                body = _body_for(schema, ids)
                assert body is not None, f"add a body for {schema} ({method} {path})"
                kwargs["json"] = body
            r = await env.client.request(method.upper(), url, headers=env.h("alice"), **kwargs)
            assert r.status_code in (403, 404), (method, path, r.status_code, r.text[:200])
            assert "42" not in r.text and "bob only" not in r.text
            checked.append((method, path))
            if method.upper() in ("POST", "PUT", "PATCH", "DELETE"):
                writes.append((method.upper(), url, r.status_code))
    assert len(checked) >= 40
    # bob's run was not touched by any of alice's requests
    assert not control.background and control.tasks["t1"].status == "running" and not bob_run.finished
    research_runs._runs.pop(bob_run.id, None)

    # Collection routes never show B's data either.
    r = await env.client.get("/api/v1/workspaces", headers=env.h("alice"))
    assert [w["id"] for w in r.json()] == [ws_a]
    r = await env.client.get("/api/v1/workspaces/summary", headers=env.h("alice"))
    assert ws_b not in [w.get("id") for w in r.json()] and "B" not in json.dumps(r.json())
    r = await env.client.get("/api/v1/rag/jobs", headers=env.h("alice"))
    assert r.status_code in (400, 422) or all(j["workspace_id"] != ws_b for j in r.json()["jobs"])
    r = await env.client.get("/api/v1/rag/jobs", params={"workspace_id": ws_b}, headers=env.h("alice"))
    assert r.status_code == 404
    for admin_only in ("/api/v1/users", "/api/v1/audit", "/api/v1/config/usage"):
        r = await env.client.get(admin_only, headers=env.h("alice"))
        assert r.status_code == 403, admin_only

    # B's data is intact.
    async with env.sf() as db:
        from app.models.document import Document
        from app.models.knowledge_base import KnowledgeBase
        kb = await db.get(KnowledgeBase, ws_b)
        assert kb is not None and kb.name == "B"
        assert await db.get(Document, doc_b) is not None
        assert await db.get(Connector, conn_id) is not None
        assert (await db.get(IngestionJob, job_id)).status == "queued"
        assert (await db.get(SkillWish, wish_id)).suggestion == "shown"
        assert (await db.execute(select(func.count()).select_from(ChatMessage)
                                 .where(ChatMessage.workspace_id == ws_b))).scalar() == 2
        assert (await db.get(ApiToken, bob_token_id)).revoked is False
        p = await db.get(SavedPrompt, prompt_id)
        assert p is not None and p.text == "bob's prompt" and p.use_count == 0
        assert (await db.execute(select(QuestionLog.excluded))).scalars().all() == [False]
        v_row = await db.get(CatalogVersion, version_id)
        assert v_row.status == "pending" and (await db.get(CatalogItem, item_id)).taken_down_at is None
        sk_row = await db.get(Skill, skill_id)
        assert sk_row is not None and sk_row.body == "bob only steps" and sk_row.enabled
        assert (await db.execute(select(func.count()).select_from(Skill))).scalar() == 1
        srv = await db.get(McpServer, server_id)
        assert srv is not None and srv.enabled and srv.url == "https://example.com/bob-only"
        assert (await db.get(McpTool, tool_id)).policy == "off"
        assert (await db.get(McpCall, call_id)).status == "pending"

        # Every refused write left an audit row with alice as the actor.
        rows = (await db.execute(select(AuditLog).where(AuditLog.user_id == env.users["alice"]))).scalars().all()
        seen = {(a.method, a.path, a.status_code) for a in rows}
        missing = [w for w in writes if w not in seen]
        assert not missing, missing
        assert all(a.actor == ALICE[0] for a in rows)


async def test_viewer_and_editor_roles(env):
    ws = await _workspace(env, "alice", "team")
    r = await env.client.post(f"/api/v1/workspaces/{ws}/members", json={"email": BOB[0], "role": "viewer"},
                              headers=env.h("alice"))
    assert r.status_code in (200, 201), r.text
    doc = await _doc(env, ws, "alice")
    # viewer: read yes, write no
    assert (await env.client.get(f"/api/v1/workspaces/{ws}", headers=env.h("bob"))).status_code == 200
    assert (await env.client.get(f"/api/v1/documents/{doc}", headers=env.h("bob"))).status_code == 200
    assert (await env.client.put(f"/api/v1/workspaces/{ws}", json={"name": "x"},
                                 headers=env.h("bob"))).status_code == 403
    assert (await env.client.delete(f"/api/v1/documents/{doc}", headers=env.h("bob"))).status_code == 403
    assert (await env.client.post(f"/api/v1/documents/upload/{ws}", files={"file": ("a.txt", b"x", "text/plain")},
                                  headers=env.h("bob"))).status_code == 403
    # editor: content yes, owner settings / members no
    r = await env.client.patch(f"/api/v1/workspaces/{ws}/members/{env.users['bob']}", json={"role": "editor"},
                               headers=env.h("alice"))
    assert r.status_code == 200, r.text
    assert (await env.client.put(f"/api/v1/workspaces/{ws}", json={"name": "renamed"},
                                 headers=env.h("bob"))).status_code == 200
    assert (await env.client.put(f"/api/v1/workspaces/{ws}", json={"monthly_budget_usd": 1000},
                                 headers=env.h("bob"))).status_code == 403
    assert (await env.client.post(f"/api/v1/workspaces/{ws}/members", json={"email": ADMIN[0]},
                                  headers=env.h("bob"))).status_code == 403
    assert (await env.client.delete(f"/api/v1/workspaces/{ws}", headers=env.h("bob"))).status_code == 403
    # the last owner cannot leave
    r = await env.client.delete(f"/api/v1/workspaces/{ws}/members/{env.users['alice']}", headers=env.h("alice"))
    assert r.status_code in (400, 409)


# ---------------------------------------------------------------------------
# Restricted documents at retrieval time
# ---------------------------------------------------------------------------

class _CaptureRAG:
    """Stands in for NexusRAGService.query_deep and records the filter."""

    def __init__(self):
        self.calls: list = []

    def install(self, monkeypatch):
        import app.api.rag as rag_api
        from app.services.nexus_rag_service import NexusRAGService

        capture = self

        class Fake(NexusRAGService):
            def __init__(self):
                pass

            async def query_deep(self, question, top_k=5, document_ids=None, **kw):
                from types import SimpleNamespace
                capture.calls.append(document_ids)
                return SimpleNamespace(query=question, chunks=[], citations=[], context="",
                                       knowledge_graph_summary="", image_refs=[])

        monkeypatch.setattr(rag_api, "get_rag_service", lambda db, ws: Fake())


async def test_restricted_documents_never_reach_unauthorised_users(env, monkeypatch, fake_search, use_provider):
    ws = await _workspace(env, "alice", "shared")
    await env.client.post(f"/api/v1/workspaces/{ws}/members", json={"email": BOB[0], "role": "viewer"},
                          headers=env.h("alice"))
    open_doc = await _doc(env, ws, "alice", text="public handbook")
    secret_doc = await _doc(env, ws, "alice", access="restricted", text="salary table: CEO 999")

    # listing, direct reads, markdown, chunks
    r = await env.client.get(f"/api/v1/documents/workspace/{ws}", headers=env.h("bob"))
    assert [d["id"] for d in r.json()] == [open_doc]
    for url in (f"/api/v1/documents/{secret_doc}", f"/api/v1/documents/{secret_doc}/markdown",
                f"/api/v1/rag/chunks/{secret_doc}", f"/api/v1/documents/{secret_doc}/images"):
        r = await env.client.get(url, headers=env.h("bob"))
        assert r.status_code == 404, url
        assert "999" not in r.text
    # stats count only visible documents; the KG is closed to partial viewers
    r = await env.client.get(f"/api/v1/rag/stats/{ws}", headers=env.h("bob"))
    assert r.status_code == 200 and r.json()["total_documents"] == 1
    for kg in ("entities", "relationships", "graph"):
        assert (await env.client.get(f"/api/v1/rag/{kg}/{ws}", headers=env.h("bob"))).status_code == 403

    # semantic query: scoped to the open document, even when asking for the secret one
    rag = _CaptureRAG()
    rag.install(monkeypatch)
    for body in ({"question": "salaries?"}, {"question": "salaries?", "document_ids": [secret_doc]}):
        r = await env.client.post(f"/api/v1/rag/query/{ws}", json=body, headers=env.h("bob"))
        assert r.status_code == 200, r.text
    assert rag.calls[0] == [open_doc]
    assert secret_doc not in rag.calls[1] and rag.calls[1]
    # the owner is not filtered
    await env.client.post(f"/api/v1/rag/query/{ws}", json={"question": "q"}, headers=env.h("alice"))
    assert rag.calls[-1] is None

    # streaming agent chat: every search of the turn carries the scope
    use_provider(FakeProvider([tool_turn("salary"), text_turn("answer")]))
    r = await env.client.post(f"/api/v1/rag/chat/{ws}/stream", json={"message": "salary?"}, headers=env.h("bob"))
    assert r.status_code == 200
    assert fake_search.opts and all(o.get("document_ids") == [open_doc] for o in fake_search.opts)

    # granting access opens it up
    r = await env.client.put(f"/api/v1/documents/{secret_doc}/access",
                             json={"access": "restricted", "user_ids": [env.users["bob"]]}, headers=env.h("alice"))
    assert r.status_code == 200, r.text
    r = await env.client.get(f"/api/v1/documents/{secret_doc}", headers=env.h("bob"))
    assert r.status_code == 200
    # but a viewer cannot change access rules
    r = await env.client.put(f"/api/v1/documents/{open_doc}/access", json={"access": "restricted", "user_ids": []},
                             headers=env.h("bob"))
    assert r.status_code == 403


async def test_chat_history_is_private_per_user(env, fake_search, use_provider):
    ws = await _workspace(env, "alice", "shared")
    await env.client.post(f"/api/v1/workspaces/{ws}/members", json={"email": BOB[0], "role": "viewer"},
                          headers=env.h("alice"))
    use_provider(FakeProvider([text_turn("hi alice"), text_turn("hi bob")]))
    for who in ("alice", "bob"):
        r = await env.client.post(f"/api/v1/rag/chat/{ws}/stream", json={"message": f"I am {who}"},
                                  headers=env.h(who))
        assert r.status_code == 200
    r = await env.client.get(f"/api/v1/rag/chat/{ws}/history", headers=env.h("bob"))
    contents = [m["content"] for m in r.json()["messages"]]
    assert "I am bob" in contents and "I am alice" not in contents and "hi alice" not in contents
    # bob clearing his history leaves alice's alone
    assert (await env.client.delete(f"/api/v1/rag/chat/{ws}/history", headers=env.h("bob"))).status_code == 200
    r = await env.client.get(f"/api/v1/rag/chat/{ws}/history", headers=env.h("alice"))
    assert "I am alice" in [m["content"] for m in r.json()["messages"]]


async def test_document_images_require_access(env, tmp_path, monkeypatch):
    from app.models.document import DocumentImage

    ws = await _workspace(env, "alice", "img")
    doc = await _doc(env, ws, "alice", access="restricted")
    import app.api.images as images_api
    monkeypatch.setattr(images_api, "IMAGES_DIR", tmp_path)
    img_dir = tmp_path / f"kb_{ws}" / "images"
    img_dir.mkdir(parents=True, exist_ok=True)
    image_id = "a1b2c3d4e5f6"
    path = img_dir / f"{image_id}.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    async with env.sf() as db:
        db.add(DocumentImage(document_id=doc, image_id=image_id, file_path=str(path)))
        await db.commit()
    url = f"/static/doc-images/kb_{ws}/images/{image_id}.png"
    env.client.cookies.clear()  # login left a path-scoped session cookie behind
    assert (await env.client.get(url)).status_code == 401
    assert (await env.client.get(url, headers=env.h("bob"))).status_code == 404
    r = await env.client.get(url, headers=env.h("alice"))
    assert r.status_code == 200 and r.content.startswith(b"\x89PNG")
    # path tricks are refused
    for bad in (f"/static/doc-images/kb_{ws}/images/..%2F..%2Fsecret.png", "/static/doc-images/kb_1/../../etc/passwd"):
        assert (await env.client.get(bad, headers=env.h("alice"))).status_code in (400, 404)


# ---------------------------------------------------------------------------
# Audit trail
# ---------------------------------------------------------------------------

async def test_writes_are_audited_and_reads_are_not(env):
    from app.models.auth import AuditLog

    ws = await _workspace(env, "alice", "audited")
    await env.client.put(f"/api/v1/workspaces/{ws}", json={"name": "renamed"}, headers=env.h("alice"))
    await env.client.get(f"/api/v1/workspaces/{ws}", headers=env.h("alice"))
    await env.client.post("/api/v1/auth/login", json={"email": BOB[0], "password": "bad-password"})
    await env.client.delete(f"/api/v1/workspaces/{ws}", headers=env.h("bob"))  # refused
    async with env.sf() as db:
        rows = (await db.execute(select(AuditLog).order_by(AuditLog.id))).scalars().all()
    by = [(a.method, a.path, a.status_code, a.actor) for a in rows]
    assert ("POST", "/api/v1/workspaces", 201, ALICE[0]) in by or ("POST", "/api/v1/workspaces", 200, ALICE[0]) in by
    assert ("PUT", f"/api/v1/workspaces/{ws}", 200, ALICE[0]) in by
    assert not any(m == "GET" and p == f"/api/v1/workspaces/{ws}" for m, p, *_ in by)
    failed = [a for a in rows if a.path == "/api/v1/auth/login" and a.status_code == 401]
    assert failed and failed[-1].actor == BOB[0]
    # bob is not a member: the refusal is a 404 (no existence probing), still audited
    assert any(a.path == f"/api/v1/workspaces/{ws}" and a.method == "DELETE" and a.status_code == 404
               and a.actor == BOB[0] for a in rows)
    # bodies (passwords) are never stored
    assert not any("bad-password" in json.dumps(a.details or {}) for a in rows)
    # admins can read the trail, workspace owners their workspace's part
    r = await env.client.get("/api/v1/audit", headers=env.h("admin"))
    assert r.status_code == 200 and r.json()["total"] >= len(rows) - 1
    r = await env.client.get(f"/api/v1/workspaces/{ws}/audit", headers=env.h("alice"))
    assert r.status_code == 200 and all(e.get("workspace_id") == ws for e in r.json()["entries"])


async def test_retention_purges_expired_rows(env, monkeypatch):
    from app.core.config import settings
    from app.models.auth import AuditLog
    from app.models.chat_message import ChatMessage
    from app.services import retention

    ws = await _workspace(env, "alice", "short-lived")
    keep = await _workspace(env, "alice", "forever")
    await env.client.put(f"/api/v1/workspaces/{ws}", json={"retention_days": 7}, headers=env.h("alice"))
    old = datetime.utcnow() - timedelta(days=30)
    async with env.sf() as db:
        db.add_all([
            ChatMessage(workspace_id=ws, message_id="old", role="user", content="x", created_at=old),
            ChatMessage(workspace_id=ws, message_id="new", role="user", content="x"),
            ChatMessage(workspace_id=keep, message_id="old2", role="user", content="x", created_at=old),
            AuditLog(ts=datetime.utcnow() - timedelta(days=400), actor="x", action="x", method="POST", path="/old",
                     status_code=200),
        ])
        await db.commit()
    monkeypatch.setattr(settings, "NEXUSRAG_AUDIT_RETENTION_DAYS", 365)
    async with env.sf() as db:
        stats = await retention.purge_once(db)
    assert stats["chat_messages"] == 1 and stats["audit_logs"] == 1
    async with env.sf() as db:
        left = {m.message_id for m in (await db.execute(select(ChatMessage))).scalars()}
    assert left == {"new", "old2"}


# ---------------------------------------------------------------------------
# Per-workspace model, encrypted key, budgets
# ---------------------------------------------------------------------------

def test_secret_encryption_round_trip(monkeypatch):
    from app.core import auth as A
    from app.core.config import settings

    monkeypatch.setattr(settings, "NEXUSRAG_SECRET_KEY", SECRET)
    enc = A.encrypt_secret("sk-ant-very-secret")
    assert "very-secret" not in enc
    assert A.decrypt_secret(enc) == "sk-ant-very-secret"
    monkeypatch.setattr(settings, "NEXUSRAG_SECRET_KEY", "a-different-secret-" + "z" * 40)
    assert A.decrypt_secret(enc) is None


async def test_workspace_model_and_key_are_owner_only_and_never_returned(env):
    from app.models.knowledge_base import KnowledgeBase

    ws = await _workspace(env, "alice", "model")
    r = await env.client.put(f"/api/v1/workspaces/{ws}", headers=env.h("alice"), json={
        "chat_provider": "anthropic", "chat_model": "claude-haiku-5-5", "chat_api_key": "sk-ant-test-123456"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["chat_provider"] == "anthropic" and body["has_api_key"] is True
    assert "sk-ant-test-123456" not in r.text
    async with env.sf() as db:
        kb = await db.get(KnowledgeBase, ws)
        assert kb.chat_api_key_enc and "sk-ant-test-123456" not in kb.chat_api_key_enc
    from app.services.llm import get_chat_provider
    p = get_chat_provider(kb)
    assert p._model == "claude-haiku-5-5"
    r = await env.client.put(f"/api/v1/workspaces/{ws}", headers=env.h("alice"), json={"chat_provider": "openai-x"})
    assert r.status_code in (400, 422)


async def test_budget_blocks_chat_and_warns(env, fake_search, use_provider):
    from app.models.auth import UsageRecord

    ws = await _workspace(env, "alice", "budget")
    await env.client.post(f"/api/v1/workspaces/{ws}/members", json={"email": BOB[0], "role": "viewer"},
                          headers=env.h("alice"))
    r = await env.client.patch(f"/api/v1/users/{env.users['bob']}", json={"monthly_budget_usd": 1.0},
                               headers=env.h("admin"))
    assert r.status_code == 200
    async with env.sf() as db:
        db.add(UsageRecord(user_id=env.users["bob"], workspace_id=ws, kind="chat", model="m", cost_usd=1.2))
        await db.commit()
    r = await env.client.post(f"/api/v1/rag/chat/{ws}/stream", json={"message": "hi"}, headers=env.h("bob"))
    assert r.status_code == 402

    # alice is near the workspace limit: warned, still served, usage recorded
    await env.client.put(f"/api/v1/workspaces/{ws}", json={"monthly_budget_usd": 1.4}, headers=env.h("alice"))
    usage = LLMUsage(model="claude-haiku-5-5", input_tokens=1000, output_tokens=100)
    use_provider(FakeProvider([text_turn("fine", usage=usage)]))
    r = await env.client.post(f"/api/v1/rag/chat/{ws}/stream", json={"message": "hi"}, headers=env.h("alice"))
    assert r.status_code == 200
    assert "event: budget" in r.text
    async with env.sf() as db:
        rows = (await db.execute(select(UsageRecord).where(UsageRecord.user_id == env.users["alice"]))).scalars().all()
    assert len(rows) == 1 and rows[0].workspace_id == ws and rows[0].cost_usd > 0
    r = await env.client.get(f"/api/v1/workspaces/{ws}/usage", headers=env.h("alice"))
    assert r.status_code == 200 and {u["email"] for u in r.json()["by_user"]} == {ALICE[0], BOB[0]}
    # a viewer sees only their own spend
    r = await env.client.get(f"/api/v1/workspaces/{ws}/usage", headers=env.h("bob"))
    assert r.status_code == 200 and "by_user" not in r.json() and r.json()["total_cost_usd"] == 1.2


# ---------------------------------------------------------------------------
# PII masking at index time
# ---------------------------------------------------------------------------

async def test_index_time_pii_redaction(env):
    from types import SimpleNamespace

    from app.models.knowledge_base import KnowledgeBase
    from app.services.nexus_rag_service import NexusRAGService

    ws = await _workspace(env, "alice", "pii")
    doc_id = await _doc(env, ws, "alice")
    text = "Contact jane.doe@example.com or +1 415 555 0134. key sk-ant-api03-" + "A" * 40
    parsed = SimpleNamespace(markdown=text, chunks=[SimpleNamespace(content=text)], tables=[], images=[])
    async with env.sf() as db:
        svc = NexusRAGService.__new__(NexusRAGService)
        svc.db = db
        from app.models.document import Document
        doc = await db.get(Document, doc_id)
        await svc._apply_index_redaction(doc, parsed)
        assert parsed.markdown == text  # policy off: untouched
        (await db.get(KnowledgeBase, ws)).redact_pii_at_index = True
        await db.commit()
        await svc._apply_index_redaction(doc, parsed)
    for out in (parsed.markdown, parsed.chunks[0].content):
        assert "jane.doe@example.com" not in out and "sk-ant-api03" not in out and "REDACTED" in out


# ---------------------------------------------------------------------------
# OIDC single sign-on against a fake identity provider
# ---------------------------------------------------------------------------

ISSUER = "https://idp.test"


def _idp(private_key, kid="k1", *, email="carol@corp.test", verified=True, aud="nexus-client",
         nonce_override=None, alg="RS256"):
    import jwt as pyjwt
    from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: F401

    pub = private_key.public_key().public_numbers()

    def b64(n: int) -> str:
        raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    jwks = {"keys": [{"kty": "RSA", "kid": kid, "use": "sig", "alg": "RS256", "n": b64(pub.n), "e": b64(pub.e)}]}
    state = {"nonce": None}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/.well-known/openid-configuration":
            return httpx.Response(200, json={
                "issuer": ISSUER, "authorization_endpoint": f"{ISSUER}/authorize",
                "token_endpoint": f"{ISSUER}/token", "jwks_uri": f"{ISSUER}/jwks"})
        if request.url.path == "/jwks":
            return httpx.Response(200, json=jwks)
        if request.url.path == "/token":
            form = parse_qs(request.content.decode())
            assert form["code_verifier"][0] and form["grant_type"] == ["authorization_code"]
            now = int(time.time())
            claims = {"iss": ISSUER, "sub": "carol-1", "aud": aud, "iat": now, "exp": now + 300,
                      "email": email, "email_verified": verified, "name": "Carol",
                      "nonce": nonce_override or state["nonce"]}
            tok = pyjwt.encode(claims, private_key, algorithm=alg, headers={"kid": kid})
            return httpx.Response(200, json={"id_token": tok, "access_token": "x"})
        return httpx.Response(404)

    return httpx.MockTransport(handler), state


@pytest.fixture
def rsa_key():
    from cryptography.hazmat.primitives.asymmetric import rsa
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def oidc_on(monkeypatch):
    from app.core.config import settings
    from app.services import oidc

    monkeypatch.setattr(settings, "NEXUSRAG_OIDC_ISSUER", ISSUER)
    monkeypatch.setattr(settings, "NEXUSRAG_OIDC_CLIENT_ID", "nexus-client")
    monkeypatch.setattr(settings, "NEXUSRAG_OIDC_REDIRECT_URI", "http://t/api/v1/auth/oidc/callback")
    monkeypatch.setattr(settings, "NEXUSRAG_FRONTEND_URL", "http://front")
    monkeypatch.setattr(settings, "NEXUSRAG_OIDC_ALLOWED_DOMAINS", "corp.test")
    oidc._discovery_cache.clear()
    oidc._jwks_cache.clear()

    def install(transport):
        monkeypatch.setattr(oidc, "_TRANSPORT", transport)
    return install


async def _sso(env, state) -> httpx.Response:
    from app.services import oidc

    r = await env.client.get("/api/v1/auth/oidc/login")
    assert r.status_code in (302, 307), r.text
    q = parse_qs(urlparse(r.headers["location"]).query)
    assert q["code_challenge_method"] == ["S256"]
    state["nonce"] = q["nonce"][0]
    cookie = r.cookies.get(oidc.STATE_COOKIE) or env.client.cookies.get(oidc.STATE_COOKIE)
    env.client.cookies.clear()
    return await env.client.get("/api/v1/auth/oidc/callback", params={"code": "abc", "state": q["state"][0]},
                                cookies={oidc.STATE_COOKIE: cookie})


async def test_oidc_login_creates_user_and_session(env, oidc_on, rsa_key):
    transport, state = _idp(rsa_key)
    oidc_on(transport)
    r = await _sso(env, state)
    assert r.status_code == 302
    loc = r.headers["location"]
    assert loc.startswith("http://front/#auth_token="), loc
    token = loc.split("auth_token=", 1)[1].split("&", 1)[0]
    me = await env.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200 and me.json()["email"] == "carol@corp.test"
    assert me.json()["is_admin"] is False


@pytest.mark.parametrize("variant", ["wrong_domain", "bad_nonce", "wrong_audience", "unverified_link", "bad_state"])
async def test_oidc_rejections(env, oidc_on, rsa_key, variant):
    kwargs = {
        "wrong_domain": {"email": "mallory@evil.test"},
        "bad_nonce": {"nonce_override": "replayed"},
        "wrong_audience": {"aud": "someone-else"},
        "unverified_link": {"email": ALICE[0], "verified": False},
        "bad_state": {},
    }[variant]
    transport, state = _idp(rsa_key, **kwargs)
    oidc_on(transport)
    if variant == "bad_state":
        from app.services import oidc
        r = await env.client.get("/api/v1/auth/oidc/login")
        cookie = r.cookies.get(oidc.STATE_COOKIE)
        env.client.cookies.clear()
        r = await env.client.get("/api/v1/auth/oidc/callback", params={"code": "abc", "state": "forged"},
                                 cookies={oidc.STATE_COOKIE: cookie})
    else:
        r = await _sso(env, state)
    assert r.status_code == 302
    assert "#auth_error=" in r.headers["location"] and "auth_token" not in r.headers["location"]


async def test_oidc_rejects_token_signed_by_unknown_key(env, oidc_on, rsa_key):
    from cryptography.hazmat.primitives.asymmetric import rsa

    transport, state = _idp(rsa_key)
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    forged_transport, _ = _idp(other)

    def handler(request):
        if request.url.path == "/token":
            return forged_transport.handle_request(request)
        return transport.handle_request(request)
    oidc_on(httpx.MockTransport(handler))
    # nonce must match for the forged token, so share state
    r = await env.client.get("/api/v1/auth/oidc/login")
    assert r.status_code in (302, 307)
    r2 = await _sso(env, state)
    assert "#auth_error=" in r2.headers["location"]
