"""
The public MCP Registry as a source of suggestions for admins (F5,
docs/design/08_FEATURES.md §8).

The registry is a list of metadata that nobody reviews for safety
(https://modelcontextprotocol.io/registry/moderation-policy), so:

* only admins search it, and every entry is labelled unreviewed;
* only servers NexusRAG can connect to are shown: a remote of type
  ``streamable-http`` over ``https`` with a fixed address (no ``{variables}``),
  status ``active``, one entry per server (the latest version);
* its text is cut to size and used for display only, never in a prompt;
* each page is fetched with a time and a size limit, and kept 10 minutes.

A registry that is slow or down raises ``RegistryError``; the
organization's own catalog does not depend on it.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urlencode, urlsplit

from app.core.config import settings

OFFICIAL = "io.modelcontextprotocol.registry/official"
PAGE_LIMIT = 100
MAX_PAGES = 3
MAX_BYTES = 2 * 1024 * 1024
CACHE_TTL = 600.0
CACHE_MAX = 200
TITLE_MAX, DESCRIPTION_MAX, HEADER_TEXT_MAX = 200, 1000, 300

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f​-‏‪-‮⁦-⁩]")


class RegistryError(Exception):
    """The registry is off, did not answer, or answered with something else."""


def _text(value, limit: int) -> str:
    text = _CONTROL.sub("", value if isinstance(value, str) else "")
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _version_key(v: str) -> tuple:
    """Sorts 1.10.0 after 1.9.0; text parts sort before numbers."""
    parts = re.split(r"[.\-+]", v or "")
    return tuple((1, int(p)) if p.isdigit() else (0, p) for p in parts)


def usable_remote(remote: dict) -> bool:
    if not isinstance(remote, dict) or remote.get("type") != "streamable-http":
        return False
    url = remote.get("url")
    if not isinstance(url, str) or "{" in url or "}" in url:
        return False
    parts = urlsplit(url)
    return parts.scheme == "https" and bool(parts.hostname)


@dataclass
class Entry:
    name: str
    title: str
    description: str
    version: str
    url: str
    headers: list[dict] = field(default_factory=list)
    other_urls: list[str] = field(default_factory=list)
    repository: str | None = None
    website: str | None = None
    published_at: str | None = None

    def as_dict(self) -> dict:
        return {"name": self.name, "title": self.title, "description": self.description, "version": self.version,
                "url": self.url, "headers": self.headers, "other_urls": self.other_urls,
                "repository": self.repository, "website": self.website, "published_at": self.published_at,
                "reviewed": False,
                # NexusRAG sends one auth header per server
                "installable": sum(1 for h in self.headers if h["required"]) <= 1}


def _entry(raw: dict) -> Entry | None:
    """One registry record as an entry, or None when it is not shown."""
    if not isinstance(raw, dict):
        return None
    server, meta = raw.get("server"), (raw.get("_meta") or {}).get(OFFICIAL) or {}
    if not isinstance(server, dict) or not isinstance(meta, dict) or meta.get("status") != "active":
        return None
    name = server.get("name")
    if not isinstance(name, str) or not name:
        return None
    remotes = [r for r in (server.get("remotes") or []) if usable_remote(r)]
    if not remotes:
        return None
    first = remotes[0]
    headers = []
    for h in first.get("headers") or []:
        if isinstance(h, dict) and isinstance(h.get("name"), str):
            headers.append({"name": _text(h["name"], 100), "description": _text(h.get("description"), HEADER_TEXT_MAX),
                            "required": bool(h.get("isRequired")), "secret": bool(h.get("isSecret"))})
    repo = server.get("repository") if isinstance(server.get("repository"), dict) else {}
    website = server.get("websiteUrl")
    return Entry(
        name=_text(name, 200), title=_text(server.get("title") or "", TITLE_MAX),
        description=_text(server.get("description"), DESCRIPTION_MAX), version=_text(server.get("version"), 100),
        url=first["url"], headers=headers, other_urls=[r["url"] for r in remotes[1:]],
        repository=repo.get("url") if isinstance(repo.get("url"), str) and repo["url"].startswith("https://") else None,
        website=website if isinstance(website, str) and website.startswith("https://") else None,
        published_at=meta.get("publishedAt") if isinstance(meta.get("publishedAt"), str) else None,
    )


def _rank(raw: dict) -> tuple:
    meta = (raw.get("_meta") or {}).get(OFFICIAL) or {}
    version = (raw.get("server") or {}).get("version")
    return (meta.get("isLatest") is True, _version_key(version if isinstance(version, str) else ""))


def filter_entries(records: list) -> list[Entry]:
    """The records NexusRAG shows. Per server name, take the version the
    registry marks latest (else the highest version); show it only if that
    version is active and has a usable remote. An older version is never
    shown in place of a newer one that is deprecated or unusable."""
    newest: dict[str, dict] = {}
    for raw in records:
        if not isinstance(raw, dict) or not isinstance(raw.get("server"), dict):
            continue
        name = raw["server"].get("name")
        if not isinstance(name, str) or not name:
            continue
        if name not in newest or _rank(raw) > _rank(newest[name]):
            newest[name] = raw
    entries = [e for e in (_entry(raw) for raw in newest.values()) if e is not None]
    return sorted(entries, key=lambda e: e.name)


# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------

_cache: dict[str, tuple[float, dict]] = {}


def clear_cache() -> None:
    _cache.clear()


def base_url() -> str | None:
    url = (settings.NEXUSRAG_MCP_REGISTRY_URL or "").strip().rstrip("/")
    return url or None


async def _get_page(url: str) -> dict:
    import httpx

    timeout = settings.NEXUSRAG_MCP_REGISTRY_TIMEOUT

    async def fetch() -> dict:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False,
                                     headers={"Accept": "application/json", "User-Agent": "NexusRAG"}) as client:
            async with client.stream("GET", url) as r:
                if r.status_code != 200:
                    raise RegistryError(f"The registry answered {r.status_code}")
                body = bytearray()
                async for chunk in r.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_BYTES:
                        raise RegistryError("The registry answer is too large")
        try:
            data = json.loads(bytes(body))
        except ValueError:
            raise RegistryError("The registry answer is not JSON") from None
        if not isinstance(data, dict) or not isinstance(data.get("servers"), list):
            raise RegistryError("The registry answer has no server list")
        return data

    try:
        return await asyncio.wait_for(fetch(), timeout + 1)
    except RegistryError:
        raise
    except (asyncio.TimeoutError, TimeoutError):
        raise RegistryError("The registry did not answer in time") from None
    except Exception as e:  # network errors
        if "Timeout" in type(e).__name__:
            raise RegistryError("The registry did not answer in time") from None
        raise RegistryError(f"The registry did not answer ({type(e).__name__})") from None


async def search(query: str = "", *, pages: int = MAX_PAGES) -> dict:
    """``{"entries": [...], "cached": bool, "ms": int, "complete": bool}``."""
    base = base_url()
    if base is None:
        raise RegistryError("The registry is turned off on this install")
    q = " ".join((query or "").split())[:100]
    key = f"{base}|{q.casefold()}|{pages}"
    now = time.monotonic()
    hit = _cache.get(key)
    if hit and now - hit[0] < CACHE_TTL:
        return hit[1] | {"cached": True, "ms": 0}
    t0 = time.perf_counter()
    records: list = []
    cursor = None
    complete = False
    for _ in range(max(1, pages)):
        params = {"limit": PAGE_LIMIT, "version": "latest"}
        if q:
            params["search"] = q
        if cursor:
            params["cursor"] = cursor
        data = await _get_page(f"{base}/v0/servers?{urlencode(params)}")
        records.extend(data["servers"])
        cursor = (data.get("metadata") or {}).get("nextCursor")
        if not cursor:
            complete = True
            break
    result = {"entries": [e.as_dict() for e in filter_entries(records)], "seen": len(records),
              "complete": complete}
    if len(_cache) >= CACHE_MAX:
        _cache.pop(min(_cache, key=lambda k: _cache[k][0]))
    _cache[key] = (now, result)
    return result | {"cached": False, "ms": round((time.perf_counter() - t0) * 1000)}
