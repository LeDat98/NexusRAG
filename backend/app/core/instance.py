"""Which database this process serves, for data kept outside it.

Some per-workspace data lives outside the database: the file-tools mirror
(``data/files``), the knowledge graph (``data/lightrag``) and the Chroma
collections. They were keyed by workspace id alone, so two databases sharing
one ``backend/data/`` folder or one Chroma server (say a demo database and an
eval database, each with a workspace 1) read and wrote each other's data.

Each database now carries a random id in ``instance_meta``. The API and the
standalone worker load it at start-up (:func:`load`); the path helpers below
use it to keep each database's data apart:

* rebuildable data (the mirror) always lives under ``db_<id>/``;
* other data stays where it was when this database owns it: a directory
  holds a ``.nexusrag-db`` marker (a Chroma collection a ``nexusrag_db``
  metadata key), an unmarked one is claimed by the first database that uses
  it, and a database that finds another one's marker gets its own
  ``db_<id>/`` copy. Existing single-database installs keep their data in
  place, with no migration.

A process that never called :func:`load` (unit tests, one-off scripts) keeps
the old paths.
"""
from __future__ import annotations

import logging
import secrets
from pathlib import Path

logger = logging.getLogger(__name__)

MARKER = ".nexusrag-db"
_instance_id: str | None = None


def current() -> str | None:
    """This database's id, or None when :func:`load` has not run."""
    return _instance_id


def set_current(value: str | None) -> None:
    global _instance_id
    _instance_id = value


def namespace(iid: str) -> str:
    return f"db_{iid}"


async def load(engine) -> str | None:
    """Read this database's id, creating it on first start. Safe when several
    processes start at once (the first insert wins). Leaves the old paths in
    use, with a warning, when the table is missing or the database is down."""
    from sqlalchemy import select
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.models.instance_meta import InstanceMeta

    try:
        async with AsyncSession(engine) as session:
            row = await session.get(InstanceMeta, "instance_id")
            if row is None:
                session.add(InstanceMeta(key="instance_id", value=secrets.token_hex(6)))
                try:
                    await session.commit()
                except IntegrityError:
                    await session.rollback()
                row = (await session.execute(
                    select(InstanceMeta).where(InstanceMeta.key == "instance_id")
                )).scalar_one()
            set_current(row.value)
    except Exception as e:  # table missing (migrations not run) or database unreachable
        logger.warning("Database id unavailable (%s: %s); per-workspace data outside the database "
                       "is keyed by workspace id only", type(e).__name__, e)
        set_current(None)
    return current()


def workspace_dir(kind_root: Path, workspace_id: int, *, rebuildable: bool = False) -> Path:
    """``kind_root/kb_<id>`` for the database that owns it, else
    ``kind_root/db_<instance>/kb_<id>``. See the module docstring."""
    legacy = kind_root / f"kb_{workspace_id}"
    iid = current()
    if iid is None:
        return legacy
    own = kind_root / namespace(iid) / f"kb_{workspace_id}"
    if rebuildable or own.exists():
        return own
    marker = legacy / MARKER
    if legacy.is_dir():
        try:
            owner = marker.read_text().strip()
        except FileNotFoundError:
            owner = ""
        if not owner:
            marker.write_text(iid)  # claim data left by an earlier version
            return legacy
        return legacy if owner == iid else own
    return own
