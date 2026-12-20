"""
Connectors (L4): keep a workspace in sync with outside sources
=============================================================

- **folder**: a directory on the server. Only directories under
  ``NEXUSRAG_CONNECTOR_ROOTS`` can be connected (empty = folder connectors
  disabled), so an API user cannot index ``/etc`` or another tenant's data.
  Hidden files, credential files (``.env``, keys, ...), symlinks and
  unsupported or oversized files are skipped. With ``expose_files`` the
  folder also appears in the file-search sandbox (grep / glob / read_file).
- **web**: pages from a list of URLs and/or a sitemap, optionally following
  same-site links up to ``max_pages``. SSRF guards: http(s) only, every host
  (and every redirect hop) must resolve to public addresses unless
  ``NEXUSRAG_CONNECTOR_ALLOW_PRIVATE_URLS``; robots.txt is honoured; sizes
  and timeouts are capped.

Sync is incremental: each file/page is hashed; new items become documents,
changed ones are re-indexed, vanished ones are deleted. Connectors with
``schedule_minutes > 0`` are synced by a background scheduler.
"""
from __future__ import annotations

import asyncio
import fnmatch
import hashlib
import ipaddress
import logging
import os
import re
import socket
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urldefrag, urljoin, urlparse
from urllib.robotparser import RobotFileParser

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.connector import Connector, ConnectorItem
from app.models.document import Document, DocumentStatus
from app.models.ingestion_job import JobKind
from app.services.file_search import is_sensitive_name

logger = logging.getLogger(__name__)

USER_AGENT = "NexusRAG-connector/1.0 (+https://github.com/LeDat98/NexusRAG)"
MAX_ITEM_BYTES = 50 * 1024 * 1024
MAX_PAGE_BYTES = 5 * 1024 * 1024
MAX_FOLDER_FILES = 5000
HTTP_TIMEOUT = 20.0
MAX_REDIRECTS = 5


class ConnectorError(ValueError):
    pass


def _allowed_extensions() -> set[str]:
    from app.api.documents import ALLOWED_EXTENSIONS

    return set(ALLOWED_EXTENSIONS)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def allowed_roots() -> list[Path]:
    return [Path(p).expanduser().resolve() for p in (settings.NEXUSRAG_CONNECTOR_ROOTS or "").split(",") if p.strip()]


def validate_folder(path: str) -> Path:
    roots = allowed_roots()
    if not roots:
        raise ConnectorError("folder connectors are disabled (set NEXUSRAG_CONNECTOR_ROOTS)")
    real = Path(path).expanduser().resolve()
    if not any(real == r or r in real.parents for r in roots):
        raise ConnectorError(f"{path} is outside the allowed connector roots")
    if not real.is_dir():
        raise ConnectorError(f"{path} is not a directory")
    return real


def _ip_is_public(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    return not (addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_multicast
                or addr.is_reserved or addr.is_unspecified or getattr(addr, "is_site_local", False))


def check_url(url: str) -> str:
    """Raise unless ``url`` is http(s) on a public host (SSRF guard)."""
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ConnectorError(f"only http(s) URLs are allowed: {url}")
    if p.username or p.password:
        raise ConnectorError("URLs with credentials are not allowed")
    if settings.NEXUSRAG_CONNECTOR_ALLOW_PRIVATE_URLS:
        return url
    try:
        infos = socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80),
                                   proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise ConnectorError(f"cannot resolve {p.hostname}") from None
    for info in infos:
        if not _ip_is_public(info[4][0]):
            raise ConnectorError(f"{p.hostname} resolves to a non-public address")
    return url


def validate_config(kind: str, config: dict) -> dict:
    if kind == "folder":
        real = validate_folder(str(config.get("path") or ""))
        include = [str(g) for g in (config.get("include") or [])][:20]
        return {"path": str(real), "include": include, "recursive": bool(config.get("recursive", True))}
    if kind == "web":
        urls = [str(u).strip() for u in (config.get("urls") or []) if str(u).strip()][:200]
        sitemap = str(config.get("sitemap") or "").strip() or None
        if not urls and not sitemap:
            raise ConnectorError("a web connector needs urls or a sitemap")
        for u in urls + ([sitemap] if sitemap else []):
            check_url(u)
        return {
            "urls": urls, "sitemap": sitemap,
            "follow_links": bool(config.get("follow_links", False)),
            "max_pages": max(1, min(int(config.get("max_pages") or 50), settings.NEXUSRAG_CONNECTOR_MAX_PAGES)),
            "include": [str(p) for p in (config.get("include") or [])][:20],  # URL path prefixes
        }
    raise ConnectorError(f"unknown connector kind {kind!r}")


# ---------------------------------------------------------------------------
# Fetching items
# ---------------------------------------------------------------------------

@dataclass
class Item:
    external_id: str
    filename: str          # display name, with extension
    data: bytes


def folder_items(config: dict) -> list[Item]:
    base = validate_folder(config["path"])  # re-checked at every sync
    allowed = _allowed_extensions()
    include = config.get("include") or []
    items: list[Item] = []
    walker = os.walk(base, followlinks=False) if config.get("recursive", True) else [(str(base), [], os.listdir(base))]
    for dirpath, dirnames, filenames in walker:
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for fn in sorted(filenames):
            fp = Path(dirpath) / fn
            rel = fp.relative_to(base).as_posix()
            if fn.startswith(".") or is_sensitive_name(fn) or fp.is_symlink() or not fp.is_file():
                continue
            if fp.suffix.lower() not in allowed:
                continue
            if include and not any(fnmatch.fnmatch(rel, g) or fnmatch.fnmatch(fn, g) for g in include):
                continue
            if fp.stat().st_size > MAX_ITEM_BYTES:
                logger.info("connector: skipping large file %s", rel)
                continue
            items.append(Item(rel, fn, fp.read_bytes()))
            if len(items) >= MAX_FOLDER_FILES:
                return items
    return items


_TRANSPORT = None  # tests inject an httpx.MockTransport


class _Fetcher:
    def __init__(self):
        import httpx

        self.client = httpx.AsyncClient(timeout=HTTP_TIMEOUT, follow_redirects=False,
                                        headers={"User-Agent": USER_AGENT}, transport=_TRANSPORT)
        self.robots: dict[str, RobotFileParser | None] = {}

    async def close(self):
        await self.client.aclose()

    async def _robots_ok(self, url: str) -> bool:
        p = urlparse(url)
        origin = f"{p.scheme}://{p.netloc}"
        if origin not in self.robots:
            rp = None
            try:
                r = await self.get(origin + "/robots.txt", check_robots=False, limit=512 * 1024)
                if r is not None and r[0] == 200:
                    rp = RobotFileParser()
                    rp.parse(r[2].decode("utf-8", "replace").splitlines())
            except ConnectorError:
                rp = None
            self.robots[origin] = rp
        rp = self.robots[origin]
        return rp is None or rp.can_fetch(USER_AGENT, url)

    async def get(self, url: str, *, check_robots: bool = True, limit: int = MAX_PAGE_BYTES):
        """(status, content-type, body, final url) or None if robots forbids."""
        if check_robots and not await self._robots_ok(url):
            return None
        for _ in range(MAX_REDIRECTS + 1):
            await asyncio.to_thread(check_url, url)
            async with self.client.stream("GET", url) as r:
                if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                    url = urljoin(url, r.headers["location"])
                    continue
                body = bytearray()
                async for chunk in r.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > limit:
                        raise ConnectorError(f"{url} is larger than {limit // 1024 // 1024} MB")
                return r.status_code, r.headers.get("content-type", ""), bytes(body), url
        raise ConnectorError(f"too many redirects: {url}")


_LINK = re.compile(r"""<a\b[^>]*\bhref\s*=\s*["']([^"'#]+)""", re.I)
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)


def _page_name(url: str, html_text: str) -> str:
    m = _TITLE.search(html_text)
    title = re.sub(r"\s+", " ", m.group(1)).strip() if m else ""
    base = title or (urlparse(url).netloc + urlparse(url).path).rstrip("/")
    base = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", "_", base)[:150] or "page"
    return base + ".html"


async def web_items(config: dict) -> list[Item]:
    f = _Fetcher()
    try:
        queue: list[str] = list(config.get("urls") or [])
        if config.get("sitemap"):
            r = await f.get(config["sitemap"])
            if r and r[0] == 200:
                locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", r[2].decode("utf-8", "replace"))
                queue += locs
        seen: set[str] = set()
        items: list[Item] = []
        failed: list[str] = []  # why pages could not be fetched, for when none could
        sites = {urlparse(u).netloc for u in queue}
        include = config.get("include") or []
        while queue and len(items) < config["max_pages"]:
            url = urldefrag(queue.pop(0))[0]
            if url in seen:
                continue
            seen.add(url)
            if include and not any(urlparse(url).path.startswith(p) for p in include):
                continue
            try:
                r = await f.get(url)
            except ConnectorError as e:
                logger.info("connector: skip %s (%s)", url, e)
                failed.append(str(e))
                continue
            except Exception as e:
                logger.info("connector: fetch failed %s (%s)", url, e)
                failed.append(f"{url}: {type(e).__name__} {e}".strip())
                continue
            if r is None:
                failed.append(f"robots.txt does not allow {url}")
                continue
            if r[0] != 200:
                failed.append(f"{url} answered HTTP {r[0]}")
                continue
            status, ctype, body, final = r
            if "html" in ctype:
                text = body.decode("utf-8", "replace")
                items.append(Item(url, _page_name(url, text), body))
                if config.get("follow_links"):
                    for href in _LINK.findall(text):
                        nxt = urldefrag(urljoin(final, href))[0]
                        if urlparse(nxt).netloc in sites and nxt not in seen:
                            queue.append(nxt)
            elif "pdf" in ctype or url.lower().endswith(".pdf"):
                name = Path(urlparse(url).path).name or "document.pdf"
                items.append(Item(url, name if name.lower().endswith(".pdf") else name + ".pdf", body))
            elif ctype.startswith("text/"):
                name = Path(urlparse(url).path).name or "page"
                items.append(Item(url, name if "." in name else name + ".txt", body))
        if not items and failed:
            # Nothing came back: an outage, not an empty site. Failing here
            # keeps the documents of the last good sync instead of deleting
            # them all, and tells the owners.
            more = f" (and {len(failed) - 1} more)" if len(failed) > 1 else ""
            raise ConnectorError(f"no page could be fetched: {failed[0]}{more}")
        return items
    finally:
        await f.close()


# ---------------------------------------------------------------------------
# Sync
# ---------------------------------------------------------------------------

async def _delete_document(db: AsyncSession, doc: Document) -> None:
    from app.services.ingestion_queue import upload_path

    try:
        from app.services.rag_service import get_rag_service

        await get_rag_service(db, doc.workspace_id).delete_document(doc.id)
    except Exception as e:  # vector store unavailable: the DB row still goes
        logger.warning("connector: could not delete chunks of document %s: %s", doc.id, e)
    upload_path(doc.filename).unlink(missing_ok=True)
    await db.delete(doc)


async def sync_connector(db: AsyncSession, connector: Connector, *, fetch=None) -> dict:
    """Run one incremental sync. ``fetch`` overrides item fetching (tests)."""
    from app.services.ingestion_queue import enqueue, get_active_job, upload_path, wake_workers

    connector.last_status = "running"
    await db.commit()
    stats = {"added": 0, "updated": 0, "deleted": 0, "unchanged": 0, "skipped": 0}
    try:
        if fetch is not None:
            items = await fetch(connector.config)
        elif connector.kind == "folder":
            items = await asyncio.to_thread(folder_items, connector.config)
        elif connector.kind == "web":
            items = await web_items(connector.config)
        else:
            raise ConnectorError(f"unknown kind {connector.kind}")

        existing = {it.external_id: it for it in (await db.execute(
            select(ConnectorItem).where(ConnectorItem.connector_id == connector.id))).scalars()}
        allowed = _allowed_extensions()
        from app.api.documents import content_mismatch, safe_filename

        seen: set[str] = set()
        for item in items:
            seen.add(item.external_id)
            name = safe_filename(item.filename)
            ext = Path(name).suffix.lower()
            if ext not in allowed or content_mismatch(ext, item.data):
                stats["skipped"] += 1
                continue
            digest = hashlib.sha256(item.data).hexdigest()
            rec = existing.get(item.external_id)
            doc = await db.get(Document, rec.document_id) if rec and rec.document_id else None
            if rec and doc and rec.content_hash == digest:
                stats["unchanged"] += 1
                continue
            if doc is None:
                stored = f"{uuid.uuid4()}{ext}"
                upload_path(stored).write_bytes(item.data)
                doc = Document(workspace_id=connector.workspace_id, filename=stored, original_filename=name,
                               file_type=ext[1:], file_size=len(item.data), status=DocumentStatus.PENDING,
                               custom_metadata={"source": item.external_id, "connector": connector.name})
                db.add(doc)
                await db.flush()
                await enqueue(db, doc)
                stats["added"] += 1
            else:
                if await get_active_job(db, doc.id) is not None:
                    stats["skipped"] += 1  # still processing the previous version
                    continue
                upload_path(doc.filename).write_bytes(item.data)
                doc.file_size = len(item.data)
                await enqueue(db, doc, kind=JobKind.REINDEX)
                stats["updated"] += 1
            if rec is None:
                rec = ConnectorItem(connector_id=connector.id, external_id=item.external_id,
                                    document_id=doc.id, content_hash=digest)
                db.add(rec)
            else:
                rec.document_id, rec.content_hash, rec.synced_at = doc.id, digest, datetime.utcnow()

        for ext_id, rec in existing.items():
            if ext_id in seen:
                continue
            if rec.document_id:
                doc = await db.get(Document, rec.document_id)
                if doc is not None:
                    await _delete_document(db, doc)
            await db.delete(rec)
            stats["deleted"] += 1

        connector.last_status, connector.last_error = "ok", None
    except Exception as e:
        logger.warning("connector %s sync failed: %s", connector.id, e, exc_info=not isinstance(e, ConnectorError))
        await db.rollback()
        connector = await db.get(Connector, connector.id)
        connector.last_status, connector.last_error = "error", str(e)[:1000]
    connector.last_sync_at = datetime.utcnow()
    connector.last_stats = stats
    await db.commit()
    from app.services import notify_events
    await notify_events.connector_synced(
        db, connector, error=(connector.last_error or "The sync failed") if connector.last_status == "error" else None)
    if stats["added"] or stats["updated"]:
        wake_workers()
    return stats


async def exposed_folders(db: AsyncSession, workspace_id: int) -> dict[str, Path]:
    """Folder connectors shown in the file-search sandbox: ``{root: path}``."""
    rows = (await db.execute(select(Connector).where(
        Connector.workspace_id == workspace_id, Connector.kind == "folder",
        Connector.expose_files.is_(True)))).scalars()
    out: dict[str, Path] = {}
    for c in rows:
        try:
            path = validate_folder(c.config.get("path", ""))
        except ConnectorError:
            continue
        root = re.sub(r"[^A-Za-z0-9_.\-]+", "-", c.name).strip("-.") or f"folder-{c.id}"
        if root == "docs" or root in out:
            root = f"{root}-{c.id}"
        out[root] = path
    return out


# ---------------------------------------------------------------------------
# Scheduler
# ---------------------------------------------------------------------------

_scheduler: asyncio.Task | None = None


async def run_due(now: datetime | None = None) -> int:
    """Sync every scheduled connector whose interval has passed."""
    from app.core.database import async_session_maker

    now = now or datetime.utcnow()
    done = 0
    async with async_session_maker() as db:
        rows = (await db.execute(select(Connector).where(Connector.schedule_minutes > 0))).scalars().all()
        due = [c for c in rows if c.last_status != "running"
               and (c.last_sync_at is None or now - c.last_sync_at >= timedelta(minutes=c.schedule_minutes))]
        for c in due:
            await sync_connector(db, c)
            done += 1
    return done


async def _loop(interval: float):
    while True:
        try:
            await run_due()
        except Exception as e:  # pragma: no cover - keep the scheduler alive
            logger.warning("connector scheduler: %s", e)
        await asyncio.sleep(interval)


def start_scheduler(interval: float = 60.0) -> None:
    global _scheduler
    if _scheduler is None or _scheduler.done():
        _scheduler = asyncio.create_task(_loop(interval))


async def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.cancel()
        try:
            await _scheduler
        except (asyncio.CancelledError, Exception):
            pass
        _scheduler = None
