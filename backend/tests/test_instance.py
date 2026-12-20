"""Per-workspace data outside the database is kept apart per database
(app.core.instance): the file-tools mirror, the knowledge graph folder and the
Chroma collection."""
from __future__ import annotations

import pytest

from app.core import instance
from app.services import file_search
from tests.conftest import TEST_DATABASE_URL


@pytest.fixture(autouse=True)
def _no_instance():
    instance.set_current(None)
    yield
    instance.set_current(None)


@pytest.fixture
def data_root(tmp_path, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "BASE_DIR", tmp_path)
    return tmp_path / "data"


# -- paths ----------------------------------------------------------------------

def test_without_an_instance_id_paths_stay_as_before(tmp_path):
    assert instance.workspace_dir(tmp_path, 1) == tmp_path / "kb_1"
    assert instance.workspace_dir(tmp_path, 1, rebuildable=True) == tmp_path / "kb_1"


def test_rebuildable_data_always_lives_under_the_database(tmp_path):
    (tmp_path / "kb_1").mkdir()
    instance.set_current("aaa")
    assert instance.workspace_dir(tmp_path, 1, rebuildable=True) == tmp_path / "db_aaa" / "kb_1"


def test_old_folder_is_claimed_once_then_kept_by_its_database(tmp_path):
    legacy = tmp_path / "kb_1"
    legacy.mkdir()
    instance.set_current("aaa")
    assert instance.workspace_dir(tmp_path, 1) == legacy  # unmarked: claimed
    assert (legacy / instance.MARKER).read_text() == "aaa"
    assert instance.workspace_dir(tmp_path, 1) == legacy

    instance.set_current("bbb")  # another database, same workspace id
    assert instance.workspace_dir(tmp_path, 1) == tmp_path / "db_bbb" / "kb_1"
    assert instance.workspace_dir(tmp_path, 2) == tmp_path / "db_bbb" / "kb_2"  # new: namespaced


def test_knowledge_graph_folder_follows_the_database(data_root):
    from app.services.knowledge_graph_service import KnowledgeGraphService

    instance.set_current("aaa")
    assert KnowledgeGraphService(1).working_dir == str(data_root / "lightrag" / "db_aaa" / "kb_1")


def test_migration_matches_the_model():
    import re
    from pathlib import Path

    from app.core.schema_upgrade import ALEMBIC_HEAD, startup_tables
    from app.models.instance_meta import InstanceMeta

    src = (Path(__file__).resolve().parent.parent / "alembic/versions"
           / f"{ALEMBIC_HEAD}_add_instance_meta.py").read_text()
    assert re.findall(r"sa\.Column\('(\w+)'", src) == [c.name for c in InstanceMeta.__table__.columns]
    assert InstanceMeta.__table__ in startup_tables()


# -- two databases, workspace 1 in each ---------------------------------------------

async def _second_database():
    """A second, empty NexusRAG schema on the test server, standing in for
    another database (each has its own instance_meta)."""
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.core.database import Base

    admin = create_async_engine(TEST_DATABASE_URL)
    async with admin.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS other_db CASCADE"))
        await conn.execute(text("CREATE SCHEMA other_db"))
    await admin.dispose()
    engine = create_async_engine(TEST_DATABASE_URL, connect_args={"server_settings": {"search_path": "other_db"}})
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _workspace_with(sessionmaker, text_: str) -> int:
    from app.models.document import Document, DocumentStatus
    from app.models.knowledge_base import KnowledgeBase

    async with sessionmaker() as db:
        kb = KnowledgeBase(name="kb")
        db.add(kb)
        await db.flush()
        db.add(Document(workspace_id=kb.id, filename="f", original_filename="notes.md", file_type="md",
                        file_size=1, status=DocumentStatus.INDEXED, markdown_content=text_))
        await db.commit()
        return kb.id


async def test_two_databases_with_workspace_1_get_separate_mirrors(pg_sessionmaker, data_root):
    from sqlalchemy import text

    engine_b, sessionmaker_b = await _second_database()
    try:
        assert await _workspace_with(pg_sessionmaker, "alpha revenue") == 1
        assert await _workspace_with(sessionmaker_b, "beta revenue") == 1

        async def sandbox(sessionmaker, engine):
            iid = await instance.load(engine)
            async with sessionmaker() as db:
                sb, _ = await file_search.workspace_sandbox(db, 1)
            return iid, sb, file_search.workspace_files_dir(1)

        iid_a, sb_a, dir_a = await sandbox(pg_sessionmaker, pg_sessionmaker.kw["bind"])
        iid_b, sb_b, dir_b = await sandbox(sessionmaker_b, engine_b)

        assert iid_a and iid_b and iid_a != iid_b
        assert dir_a != dir_b
        assert sb_a.grep("alpha").total == 1 and sb_a.grep("beta").total == 0
        assert sb_b.grep("beta").total == 1 and sb_b.grep("alpha").total == 0

        # The id is stable across restarts of the same database
        assert await instance.load(engine_b) == iid_b
        file_search.remove_workspace_files(1)
        assert not dir_b.exists() and dir_a.exists()
    finally:
        await engine_b.dispose()
        from sqlalchemy.ext.asyncio import create_async_engine

        admin = create_async_engine(TEST_DATABASE_URL)
        async with admin.begin() as conn:
            await conn.execute(text("DROP SCHEMA IF EXISTS other_db CASCADE"))
        await admin.dispose()


async def test_missing_table_keeps_the_old_paths():
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(TEST_DATABASE_URL, connect_args={"server_settings": {"search_path": "no_such_schema"}})
    try:
        assert await instance.load(engine) is None
    except OSError:  # pragma: no cover - no Postgres here
        pytest.skip("Postgres not available")
    finally:
        await engine.dispose()


# -- Chroma ----------------------------------------------------------------------------

class NotFoundError(Exception):
    pass


class FakeCollection:
    def __init__(self, metadata):
        self.metadata = metadata

    def modify(self, metadata):
        assert not any(k.startswith("hnsw:") for k in metadata)  # Chroma refuses those
        self.metadata = metadata


class FakeChroma:
    def __init__(self, **cols):
        self.cols = {name: FakeCollection(md) for name, md in cols.items()}

    def get_collection(self, name):
        if name not in self.cols:
            raise NotFoundError(name)
        return self.cols[name]

    def get_or_create_collection(self, name, metadata):
        return self.cols.setdefault(name, FakeCollection(metadata))


@pytest.fixture
def chroma(monkeypatch):
    from app.services import vector_store

    def install(**cols):
        client = FakeChroma(**cols)
        monkeypatch.setattr(vector_store, "get_chroma_client", lambda: client)
        return client
    return install


def test_collection_name_per_database(chroma):
    from app.services.vector_store import VectorStore

    client = chroma(kb_1={"hnsw:space": "cosine"})  # left by an earlier version
    assert VectorStore(1).collection_name == "kb_1"  # no instance id: as before

    instance.set_current("aaa")
    assert VectorStore(1).collection_name == "kb_1"  # claimed
    assert client.cols["kb_1"].metadata == {"nexusrag_db": "aaa"}
    assert VectorStore(1).collection_name == "kb_1"

    instance.set_current("bbb")
    store = VectorStore(1)
    assert store.collection_name == "kb_bbb_1"
    store.collection  # created with its owner
    assert client.cols["kb_bbb_1"].metadata == {"hnsw:space": "cosine", "nexusrag_db": "bbb"}
    assert VectorStore(2).collection_name == "kb_bbb_2"
