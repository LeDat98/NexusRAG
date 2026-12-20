"""Many chats per workspace (D1) and short document names."""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from conftest import FakeProvider, text_turn
from test_multi_user import BOB, _doc, _workspace, env  # noqa: F401  (fixture)

from app.services.chats import title_from
from app.services.document_names import derive_display_name


def _events(body: str) -> list[tuple[str, dict]]:
    out = []
    for block in body.split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.strip().splitlines() if ": " in line)
        if "event" in lines and "data" in lines:
            out.append((lines["event"], json.loads(lines["data"])))
    return out


async def _ask(env, ws, who, message, **extra):
    r = await env.client.post(f"/api/v1/rag/chat/{ws}/stream", json={"message": message, **extra},
                              headers=env.h(who))
    assert r.status_code == 200, r.text
    evs = _events(r.text)
    return dict(evs)["chat"], evs


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("message,title", [
    ("  What was   APAC revenue\nin 2024? ", "What was APAC revenue in 2024?"),
    ("", "New chat"),
    ("Compare the warranty terms of the Atlas-7 and Atlas-9 service manuals in detail please",
     "Compare the warranty terms of the Atlas-7 and Atlas-9…"),
    ("x" * 80, "x" * 60 + "…"),
    # Markdown (08 §14): the marks go, the words stay
    ("## Compare **Q3** and _Q4_\n\n- revenue\n- `gross margin`", "Compare Q3 and Q4 revenue gross margin"),
    ("> See [the memo](https://x.test/m) and ![chart](https://x.test/c.png)", "See the memo and chart"),
    ("[wiki](https://w.test/Foo_(bar)) and [x](javascript:alert(1)) ok", "wiki and x ok"),
    ("1. ~~old~~ new\n2) [ ] check", "old new check"),
    ("- [x] done\n- [ ] open", "done open"),
    ("Explain this:\n```python\nprint(1)\n```", "Explain this:"),
    ("```\n\nSELECT * FROM t\n```", "SELECT * FROM t"),
    ("| Region | 2024 |\n|---|---:|\n| EU | 75.3 |", "Region 2024 EU 75.3"),
    ("snake_case_name and 2*3*4 stay", "snake_case_name and 2*3*4 stay"),
    ("$$x^2$$ costs $5 to $10", "x^2 costs $5 to $10"),
])
def test_title_from(message, title):
    assert title_from(message) == title


@pytest.mark.parametrize("filename,name", [
    ("helios_annual_report_2024_FINAL(1).pdf", "Helios annual report 2024"),
    ("Q3-board-deck.pptx", "Q3 board deck"),
    ("Copy of Vendor contract - Copy.docx", "Vendor contract"),
    ("APAC Sales v2.xlsx", "APAC Sales"),
    ("report.final.v3.pdf", "Report"),
    ("2024-01-15 meeting notes.md", "2024-01-15 meeting notes"),
    ("Hợp_đồng_thuê_kho.pdf", "Hợp đồng thuê kho"),
    ("orders.csv", "Orders"),
])
def test_derive_display_name(filename, name):
    assert derive_display_name(filename) == name


# ---------------------------------------------------------------------------
# Chats through the API
# ---------------------------------------------------------------------------

async def test_turns_go_to_chats_and_old_clients_keep_one_thread(env, fake_search, use_provider):
    ws = await _workspace(env, "alice", "chats")
    use_provider(FakeProvider([text_turn(f"answer {i}") for i in range(5)]))

    # no chat_id (older client): a chat is created, then continued
    first, evs = await _ask(env, ws, "alice", "What was APAC revenue in 2024?")
    assert evs[0][0] == "chat" and first["created"] is True
    assert first["title"] == "What was APAC revenue in 2024?"
    again, _ = await _ask(env, ws, "alice", "And EMEA?")
    assert again["id"] == first["id"] and again["created"] is False

    # new_chat starts another one; chat_id continues a given one
    second, _ = await _ask(env, ws, "alice", "Warranty terms?", new_chat=True)
    assert second["id"] != first["id"] and second["created"]
    back, _ = await _ask(env, ws, "alice", "Q4 margin?", chat_id=first["id"])
    assert back["id"] == first["id"]

    r = await env.client.get(f"/api/v1/rag/chat/{ws}/chats", headers=env.h("alice"))
    assert [c["id"] for c in r.json()["chats"]] == [first["id"], second["id"]]  # most recent first

    r = await env.client.get(f"/api/v1/rag/chat/{ws}/history", params={"chat_id": second["id"]},
                             headers=env.h("alice"))
    body = r.json()
    assert body["chat"]["title"] == "Warranty terms?"
    assert [m["content"] for m in body["messages"]] == ["Warranty terms?", "answer 2"]
    assert {m["chat_id"] for m in body["messages"]} == {second["id"]}
    # without chat_id: the most recent chat
    r = await env.client.get(f"/api/v1/rag/chat/{ws}/history", headers=env.h("alice"))
    assert r.json()["chat"]["id"] == first["id"] and r.json()["total"] == 6
    # the complete event names the saved answer, so the client can keep its references
    _, evs = await _ask(env, ws, "alice", "Follow-up?", chat_id=second["id"])
    done = dict(evs)["complete"]
    r = await env.client.get(f"/api/v1/rag/chat/{ws}/history", params={"chat_id": second["id"]},
                             headers=env.h("alice"))
    assert r.json()["messages"][-1]["message_id"] == done["message_id"]


async def test_rename_delete_and_privacy(env, fake_search, use_provider):
    ws = await _workspace(env, "alice", "shared")
    await env.client.post(f"/api/v1/workspaces/{ws}/members", json={"email": BOB[0], "role": "viewer"},
                          headers=env.h("alice"))
    use_provider(FakeProvider([text_turn("a"), text_turn("b"), text_turn("c")]))
    a1, _ = await _ask(env, ws, "alice", "first")
    a2, _ = await _ask(env, ws, "alice", "second", new_chat=True)
    b1, _ = await _ask(env, ws, "bob", "bob's question")

    r = await env.client.patch(f"/api/v1/rag/chat/{ws}/chats/{a1['id']}", json={"title": "  APAC   review "},
                               headers=env.h("alice"))
    assert r.json()["title"] == "APAC review" and r.json()["title_source"] == "user"

    # another member's chat is not found, whatever the route
    for method, url, kw in (
        ("GET", f"/api/v1/rag/chat/{ws}/history?chat_id={a1['id']}", {}),
        ("PATCH", f"/api/v1/rag/chat/{ws}/chats/{a1['id']}", {"json": {"title": "x"}}),
        ("DELETE", f"/api/v1/rag/chat/{ws}/chats/{a1['id']}", {}),
        ("POST", f"/api/v1/rag/chat/{ws}/stream", {"json": {"message": "hi", "chat_id": a1["id"]}}),
    ):
        r = await env.client.request(method, url, headers=env.h("bob"), **kw)
        assert r.status_code == 404, (method, url, r.status_code)
    r = await env.client.get(f"/api/v1/rag/chat/{ws}/chats", headers=env.h("bob"))
    assert [c["id"] for c in r.json()["chats"]] == [b1["id"]]

    r = await env.client.delete(f"/api/v1/rag/chat/{ws}/chats/{a2['id']}", headers=env.h("alice"))
    assert r.status_code == 200
    r = await env.client.get(f"/api/v1/rag/chat/{ws}/chats", headers=env.h("alice"))
    assert [c["id"] for c in r.json()["chats"]] == [a1["id"]]

    # clearing history removes every chat of the caller only
    await env.client.delete(f"/api/v1/rag/chat/{ws}/history", headers=env.h("alice"))
    r = await env.client.get(f"/api/v1/rag/chat/{ws}/chats", headers=env.h("alice"))
    assert r.json()["chats"] == []
    r = await env.client.get(f"/api/v1/rag/chat/{ws}/history", headers=env.h("alice"))
    assert r.json() == {"workspace_id": ws, "chat": None, "messages": [], "total": 0}
    r = await env.client.get(f"/api/v1/rag/chat/{ws}/chats", headers=env.h("bob"))
    assert len(r.json()["chats"]) == 1


async def test_backfill_moves_old_messages_into_one_chat_per_user(env):
    from app.models.chat import Chat
    from app.models.chat_message import ChatMessage
    from app.services.chats import backfill

    ws = await _workspace(env, "alice", "legacy")
    t0 = datetime(2026, 11, 1, 9, 0)
    rows = [
        ("alice", "user", "  What   changed in Q3?  ", 0),
        ("alice", "assistant", "Revenue rose.", 1),
        ("alice", "user", "And Q4?", 2),
        ("bob", "assistant", "orphan answer", 3),   # no question: generic title
        (None, "user", "local question", 4),        # single-user mode (no user id)
    ]
    async with env.sf() as db:
        for i, (who, role, content, minutes) in enumerate(rows):
            db.add(ChatMessage(workspace_id=ws, message_id=f"m{i}", role=role, content=content,
                               user_id=env.users.get(who) if who else None,
                               created_at=t0 + timedelta(minutes=minutes)))
        await db.commit()
    async with env.sf() as db:
        await backfill(await db.connection())
        await backfill(await db.connection())  # idempotent
        await db.commit()
        chats = {c.user_id: c for c in (await db.execute(select(Chat).where(Chat.workspace_id == ws))).scalars()}
        msgs = (await db.execute(select(ChatMessage).where(ChatMessage.workspace_id == ws))).scalars().all()
    assert len(chats) == 3
    assert chats[env.users["alice"]].title == "What changed in Q3?"
    assert chats[env.users["alice"]].updated_at == t0 + timedelta(minutes=2)
    assert chats[env.users["bob"]].title == "Earlier conversation"
    assert chats[None].title == "local question"
    assert all(m.chat_id == chats[m.user_id].id for m in msgs)


async def test_documents_have_short_names_and_can_be_renamed(env):
    from app.models.document import Document

    ws = await _workspace(env, "alice", "docs")
    doc = await _doc(env, ws, "alice")
    async with env.sf() as db:
        d = await db.get(Document, doc)
        d.original_filename = "helios_annual_report_2024_FINAL(1).pdf"
        await db.commit()
    r = await env.client.get(f"/api/v1/documents/{doc}", headers=env.h("alice"))
    assert r.json()["display_name"] == "Helios annual report 2024"
    r = await env.client.patch(f"/api/v1/documents/{doc}", json={"display_name": " Annual  report "},
                               headers=env.h("alice"))
    assert r.status_code == 200 and r.json()["display_name"] == "Annual report"
    assert r.json()["original_filename"] == "helios_annual_report_2024_FINAL(1).pdf"
    r = await env.client.patch(f"/api/v1/documents/{doc}", json={"display_name": ""}, headers=env.h("alice"))
    assert r.json()["display_name"] == "Helios annual report 2024"  # back to the derived name

    # viewers cannot rename
    await env.client.post(f"/api/v1/workspaces/{ws}/members", json={"email": BOB[0], "role": "viewer"},
                          headers=env.h("alice"))
    r = await env.client.patch(f"/api/v1/documents/{doc}", json={"display_name": "x"}, headers=env.h("bob"))
    assert r.status_code == 403


async def test_backfill_titles_match_title_from(env):
    """The SQL backfill cuts long questions like ``title_from``."""
    from app.models.chat import Chat
    from app.models.chat_message import ChatMessage
    from app.services.chats import backfill

    ws = await _workspace(env, "alice", "long")
    questions = ["What disrupted shipments in Q3 2024 and what did it cost? Check the logistics report",
                 "y" * 75, "exactly sixty characters long question, ending on a word!!!x"]
    async with env.sf() as db:
        for i, q in enumerate(questions):
            db.add(ChatMessage(workspace_id=ws, message_id=f"q{i}", role="user", content=q,
                               user_id=env.users["alice"] if i == 0 else (env.users["bob"] if i == 1 else None)))
        await db.commit()
    async with env.sf() as db:
        await backfill(await db.connection())
        await db.commit()
        titles = {c.user_id: c.title for c in (await db.execute(select(Chat).where(Chat.workspace_id == ws))).scalars()}
    assert titles[env.users["alice"]] == title_from(questions[0])
    assert titles[env.users["bob"]] == title_from(questions[1])
    assert titles[None] == title_from(questions[2])


def test_migration_backfill_matches_startup_backfill():
    """The migration keeps its own copy of the SQL; it must match the one the
    start-up upgrade runs, so both paths give the same chats."""
    from pathlib import Path

    from app.services.chats import BACKFILL_SQL

    src = (Path(__file__).resolve().parent.parent / "alembic/versions/e1b6c0d4a7f2_add_chats.py").read_text()
    ns: dict = {}
    exec(src[src.index("BACKFILL_SQL"):src.index("def upgrade")], ns)
    assert ns["BACKFILL_SQL"] == BACKFILL_SQL
