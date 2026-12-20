"""Connectors: folder and web sources, SSRF guards, incremental sync."""
import os
from pathlib import Path

import httpx
import pytest

from app.core.config import settings
from app.services import connectors as svc
from app.services.connectors import ConnectorError, Item


@pytest.fixture
def root(tmp_path, monkeypatch):
    base = tmp_path / "shared"
    (base / "sub").mkdir(parents=True)
    (base / "a.md").write_text("# A\nalpha")
    (base / "sub" / "b.csv").write_text("k,v\n1,2\n")
    (base / ".env").write_text("SECRET=1")
    (base / "id_rsa").write_text("key")
    (base / "server.key").write_text("key")
    (base / "tool.exe").write_bytes(b"MZ")
    outside = tmp_path / "outside.md"
    outside.write_text("nope")
    os.symlink(outside, base / "link.md")
    monkeypatch.setattr(settings, "NEXUSRAG_CONNECTOR_ROOTS", str(base))
    return base


def test_folder_must_be_under_allowed_roots(root, tmp_path, monkeypatch):
    assert svc.validate_folder(str(root / "sub")) == (root / "sub").resolve()
    for bad in (str(tmp_path), "/etc", str(root / ".." / "outside.md"), str(root / "missing")):
        with pytest.raises(ConnectorError):
            svc.validate_folder(bad)
    monkeypatch.setattr(settings, "NEXUSRAG_CONNECTOR_ROOTS", "")
    with pytest.raises(ConnectorError, match="disabled"):
        svc.validate_folder(str(root))


def test_folder_items_skip_unsafe_files(root):
    items = svc.folder_items({"path": str(root), "include": [], "recursive": True})
    assert sorted(i.external_id for i in items) == ["a.md", "sub/b.csv"]
    only_csv = svc.folder_items({"path": str(root), "include": ["*.csv"], "recursive": True})
    assert [i.filename for i in only_csv] == ["b.csv"]
    flat = svc.folder_items({"path": str(root), "include": [], "recursive": False})
    assert [i.external_id for i in flat] == ["a.md"]


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://localhost:8080/admin", "http://10.0.0.5/", "http://169.254.169.254/latest/meta-data",
    "http://[::1]/", "file:///etc/passwd", "ftp://example.com/x", "http://user:pw@example.com/", "gopher://x",
])
def test_ssrf_guard(url, monkeypatch):
    monkeypatch.setattr(settings, "NEXUSRAG_CONNECTOR_ALLOW_PRIVATE_URLS", False)
    with pytest.raises(ConnectorError):
        svc.check_url(url)


def test_validate_web_config(monkeypatch):
    monkeypatch.setattr(svc, "check_url", lambda u: u)
    cfg = svc.validate_config("web", {"urls": ["https://a.example/x"], "max_pages": 10_000})
    assert cfg["max_pages"] == settings.NEXUSRAG_CONNECTOR_MAX_PAGES
    with pytest.raises(ConnectorError):
        svc.validate_config("web", {})
    with pytest.raises(ConnectorError):
        svc.validate_config("ftp", {})


def _site(pages: dict[str, tuple[int, str, bytes]], hits: list[str]):
    def handler(req: httpx.Request):
        hits.append(str(req.url))
        status, ctype, body = pages.get(str(req.url), (404, "text/plain", b"nf"))
        headers = {"content-type": ctype}
        if status in (301, 302):
            headers["location"] = body.decode()
            body = b""
        return httpx.Response(status, headers=headers, content=body)
    return httpx.MockTransport(handler)


async def test_web_crawl_sitemap_links_robots_redirects(monkeypatch):
    monkeypatch.setattr(svc, "check_url", lambda u: u if "evil.internal" not in u else (_ for _ in ()).throw(ConnectorError("private")))
    pages = {
        "https://s.example/robots.txt": (200, "text/plain", b"User-agent: *\nDisallow: /private"),
        "https://s.example/sitemap.xml": (200, "application/xml",
                                          b"<urlset><url><loc>https://s.example/a</loc></url></urlset>"),
        "https://s.example/a": (200, "text/html", b"<title>Page A</title><a href='/b'>b</a><a href='/private/x'>p</a>"
                                                  b"<a href='https://other.example/z'>o</a><a href='/r'>r</a>"),
        "https://s.example/b": (200, "text/html; charset=utf-8", b"<h1>B</h1>"),
        "https://s.example/r": (302, "", b"http://evil.internal/steal"),
        "https://s.example/private/x": (200, "text/html", b"secret"),
    }
    hits: list[str] = []
    monkeypatch.setattr(svc, "_TRANSPORT", _site(pages, hits))
    items = await svc.web_items({"urls": [], "sitemap": "https://s.example/sitemap.xml", "follow_links": True,
                                 "max_pages": 10, "include": []})
    assert [i.external_id for i in items] == ["https://s.example/a", "https://s.example/b"]
    assert items[0].filename == "Page A.html"
    assert "https://s.example/private/x" not in hits      # robots.txt honoured
    assert not any("other.example" in h for h in hits)    # stays on site
    assert not any("evil.internal" in h for h in hits)    # redirect target re-checked


async def test_web_crawl_that_fetches_nothing_is_an_error(monkeypatch):
    """An outage must not look like an empty site: the sync would delete every
    document of the last good run (live check, 08 §11)."""
    def check(u):
        if "gone.invalid" in u:
            raise ConnectorError("cannot resolve gone.invalid")
        return u
    monkeypatch.setattr(svc, "check_url", check)
    pages = {"https://s.example/robots.txt": (200, "text/plain", b"User-agent: *\nDisallow: /private"),
             "https://s.example/ok": (200, "text/html", b"<h1>ok</h1>")}
    monkeypatch.setattr(svc, "_TRANSPORT", _site(pages, []))
    cfg = {"sitemap": None, "follow_links": False, "max_pages": 10, "include": []}

    with pytest.raises(ConnectorError, match="no page could be fetched: cannot resolve gone.invalid$"):
        await svc.web_items({**cfg, "urls": ["https://gone.invalid/"]})
    with pytest.raises(ConnectorError, match=r"HTTP 404 \(and 2 more\)$"):
        await svc.web_items({**cfg, "urls": ["https://s.example/missing", "https://gone.invalid/",
                                             "https://s.example/private/x"]})
    with pytest.raises(ConnectorError, match="robots.txt does not allow"):
        await svc.web_items({**cfg, "urls": ["https://s.example/private/x"]})
    # one good page is a good sync; the failures are only logged
    items = await svc.web_items({**cfg, "urls": ["https://gone.invalid/", "https://s.example/ok"]})
    assert [i.external_id for i in items] == ["https://s.example/ok"]
    # nothing to fetch by choice (no page matches the filter) is not an outage
    assert await svc.web_items({**cfg, "urls": ["https://s.example/ok"], "include": ["/docs"]}) == []


async def test_incremental_sync(pg_sessionmaker, tmp_path, monkeypatch):
    from sqlalchemy import select

    from app.models.connector import Connector, ConnectorItem
    from app.models.document import Document
    from app.models.ingestion_job import IngestionJob
    from app.models.knowledge_base import KnowledgeBase
    from app.services import ingestion_queue

    uploads = tmp_path / "uploads"
    uploads.mkdir()
    monkeypatch.setattr(ingestion_queue, "upload_path", lambda name: uploads / name)
    monkeypatch.setattr(ingestion_queue, "wake_workers", lambda: None)

    class FakeRag:
        async def delete_document(self, doc_id):
            pass

    import app.services.rag_service as rs
    monkeypatch.setattr(rs, "get_rag_service", lambda db, ws: FakeRag())

    state = {"items": [Item("a.md", "a.md", b"# A v1"), Item("b.md", "b.md", b"# B"),
                       Item("bad.pdf", "bad.pdf", b"not a pdf")]}

    async def fetch(cfg):
        return state["items"]

    async with pg_sessionmaker() as db:
        kb = KnowledgeBase(name="kb")
        db.add(kb)
        await db.flush()
        c = Connector(workspace_id=kb.id, kind="folder", name="share", config={"path": "/x"},
                      schedule_minutes=0, expose_files=False)
        db.add(c)
        await db.commit()

        stats = await svc.sync_connector(db, c, fetch=fetch)
        assert stats == {"added": 2, "updated": 0, "deleted": 0, "unchanged": 0, "skipped": 1}
        docs = (await db.execute(select(Document))).scalars().all()
        assert {d.original_filename for d in docs} == {"a.md", "b.md"}
        assert docs[0].custom_metadata["connector"] == "share"
        assert len((await db.execute(select(IngestionJob))).scalars().all()) == 2

        # second run: nothing changed (jobs finished)
        for j in (await db.execute(select(IngestionJob))).scalars():
            j.status = "succeeded"
        await db.commit()
        stats = await svc.sync_connector(db, c, fetch=fetch)
        assert stats["unchanged"] == 2 and stats["added"] == 0

        # a changes, b disappears
        state["items"] = [Item("a.md", "a.md", b"# A v2")]
        stats = await svc.sync_connector(db, c, fetch=fetch)
        assert stats["updated"] == 1 and stats["deleted"] == 1
        docs = (await db.execute(select(Document))).scalars().all()
        assert [d.original_filename for d in docs] == ["a.md"]
        assert (uploads / docs[0].filename).read_bytes() == b"# A v2"
        kinds = sorted(j.kind for j in (await db.execute(select(IngestionJob))).scalars())
        assert "reindex" in kinds
        assert len((await db.execute(select(ConnectorItem))).scalars().all()) == 1
        await db.refresh(c)
        assert c.last_status == "ok" and c.last_stats["updated"] == 1

        # a failing source is recorded, not raised
        async def boom(cfg):
            raise ConnectorError("source gone")
        await svc.sync_connector(db, c, fetch=boom)
        await db.refresh(c)
        assert c.last_status == "error" and "source gone" in c.last_error
        # ...and the documents of the last good sync stay
        assert [d.original_filename for d in (await db.execute(select(Document))).scalars()] == ["a.md"]
        assert len((await db.execute(select(ConnectorItem))).scalars().all()) == 1


async def test_exposed_folders(pg_sessionmaker, root):
    from app.models.connector import Connector
    from app.models.knowledge_base import KnowledgeBase

    async with pg_sessionmaker() as db:
        kb = KnowledgeBase(name="kb")
        db.add(kb)
        await db.flush()
        db.add_all([
            Connector(workspace_id=kb.id, kind="folder", name="Team Share", config={"path": str(root)},
                      schedule_minutes=0, expose_files=True),
            Connector(workspace_id=kb.id, kind="folder", name="docs", config={"path": str(root / "sub")},
                      schedule_minutes=0, expose_files=True),
            Connector(workspace_id=kb.id, kind="folder", name="hidden", config={"path": str(root)},
                      schedule_minutes=0, expose_files=False),
            Connector(workspace_id=kb.id, kind="folder", name="gone", config={"path": "/etc"},
                      schedule_minutes=0, expose_files=True),
        ])
        await db.commit()
        out = await svc.exposed_folders(db, kb.id)
    assert out["Team-Share"] == root.resolve()
    assert any(k.startswith("docs-") for k in out) and "docs" not in out
    assert len(out) == 2


async def test_run_due_schedules(monkeypatch):
    from datetime import datetime, timedelta

    from app.models.connector import Connector

    synced = []

    class Res:
        def __init__(self, rows):
            self.rows = rows

        def scalars(self):
            return self

        def all(self):
            return self.rows

    now = datetime(2026, 12, 9, 12)
    rows = [Connector(id=1, schedule_minutes=60, last_sync_at=now - timedelta(minutes=61), last_status="ok"),
            Connector(id=2, schedule_minutes=60, last_sync_at=now - timedelta(minutes=10), last_status="ok"),
            Connector(id=3, schedule_minutes=60, last_sync_at=None, last_status=None),
            Connector(id=4, schedule_minutes=5, last_sync_at=None, last_status="running")]

    class DB:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def execute(self, q):
            return Res(rows)

    import app.core.database as database
    monkeypatch.setattr(database, "async_session_maker", lambda: DB())

    async def fake_sync(db, c):
        synced.append(c.id)

    monkeypatch.setattr(svc, "sync_connector", fake_sync)
    assert await svc.run_due(now) == 2
    assert synced == [1, 3]


def test_page_name():
    assert svc._page_name("https://x.example/a/b", "<title> Hello  World </title>") == "Hello World.html"
    assert svc._page_name("https://x.example/a/b/", "") == "x.example_a_b.html"
    assert Path(svc._page_name("https://x.example/", "<title>../../etc</title>")).name.endswith(".html")
