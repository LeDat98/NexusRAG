"""
HTTP security: API-key authentication, rate limiting and security headers.

Implemented as one pure ASGI middleware so streamed (SSE) responses pass
through untouched.

- **Auth** (``NEXUSRAG_API_KEYS``): when keys are configured, every
  ``/api/`` request must carry one (``Authorization: Bearer <key>`` or
  ``X-API-Key``). Keys are compared in constant time. CORS preflight
  (``OPTIONS``) and health probes are exempt. With no keys configured the
  API is open, which is meant for local, single-user deployments only; a
  warning is logged at start-up.
- **Rate limit** (``NEXUSRAG_RATE_LIMIT_PER_MINUTE``): a sliding one-minute
  window per client (API key, else IP) on the endpoints that spend LLM
  tokens (chat, query) and on uploads. Answers 429 with ``Retry-After``.
- **Headers**: ``nosniff``, frame denial, no referrer, a restrictive
  permissions policy, and ``Cache-Control: no-store`` on API responses.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import time
from collections import defaultdict, deque

logger = logging.getLogger(__name__)

_COSTLY = re.compile(r"^/api/v1/(rag/(chat|query)/|documents/upload/|auth/(login|register)$)")
_EXEMPT = ("/health", "/ready")

SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
    (b"cross-origin-opener-policy", b"same-origin"),
]


def parse_keys(raw: str) -> list[bytes]:
    return [k.strip().encode() for k in (raw or "").split(",") if k.strip()]


class SlidingWindowLimiter:
    def __init__(self, limit: int, window: float = 60.0):
        self.limit, self.window = limit, window
        self._hits: dict[str, deque] = defaultdict(deque)

    def check(self, client: str, now: float | None = None) -> float:
        """0 if allowed (and recorded), else seconds until a slot frees up."""
        if self.limit <= 0:
            return 0.0
        now = time.monotonic() if now is None else now
        q = self._hits[client]
        while q and now - q[0] >= self.window:
            q.popleft()
        if len(q) >= self.limit:
            return max(0.0, self.window - (now - q[0]))
        q.append(now)
        if len(self._hits) > 10_000:  # bound memory: forget idle clients
            for k in [k for k, v in self._hits.items() if not v][:5000]:
                del self._hits[k]
        return 0.0


class SecurityMiddleware:
    def __init__(self, app, *, api_keys: list[bytes] | None = None, rate_limit: int = 0,
                 per_credential_limits: bool = False):
        self.app = app
        self.keys = api_keys or []
        # Multi-user mode: sessions and tokens are checked by the auth
        # dependency; the limiter still keys on the presented credential.
        self.per_credential = per_credential_limits or bool(self.keys)
        self.limiter = SlidingWindowLimiter(rate_limit)

    @staticmethod
    def _headers(scope) -> dict[bytes, bytes]:
        return {k.lower(): v for k, v in scope.get("headers") or []}

    def _presented_key(self, headers: dict[bytes, bytes]) -> bytes | None:
        auth = headers.get(b"authorization", b"")
        if auth[:7].lower() == b"bearer ":
            return auth[7:].strip()
        return headers.get(b"x-api-key")

    def _authorised(self, key: bytes | None) -> bool:
        if not key:
            return False
        ok = False
        for k in self.keys:  # no early exit: constant time over the key list
            ok |= hmac.compare_digest(k, key)
        return ok

    async def _reject(self, send, status: int, detail: str, extra: list | None = None):
        body = json.dumps({"detail": detail}).encode()
        headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
        headers += SECURITY_HEADERS + (extra or [])
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        method = scope.get("method", "GET")
        headers = self._headers(scope)
        is_api = path.startswith("/api/")
        key = self._presented_key(headers)

        if self.keys and is_api and method != "OPTIONS" and path not in _EXEMPT:
            if not self._authorised(key):
                return await self._reject(send, 401, "Missing or invalid API key",
                                          [(b"www-authenticate", b"Bearer")])

        if method == "POST" and _COSTLY.match(path):
            if key and self.per_credential:
                client = "key:" + hashlib.sha256(key).hexdigest()[:16]
            else:
                client = "ip:" + ((scope.get("client") or ("?", 0))[0])
            wait = self.limiter.check(client)
            if wait > 0:
                return await self._reject(send, 429, "Too many requests; slow down",
                                          [(b"retry-after", str(int(wait) + 1).encode())])

        async def _send(message):
            if message["type"] == "http.response.start":
                hs = list(message.get("headers") or [])
                present = {k.lower() for k, _ in hs}
                hs += [(k, v) for k, v in SECURITY_HEADERS if k not in present]
                if is_api and b"cache-control" not in present:
                    hs.append((b"cache-control", b"no-store"))
                message = {**message, "headers": hs}
            await send(message)

        return await self.app(scope, receive, _send)


def install(app) -> None:
    from app.core.config import settings
    from app.core.auth import auth_required, check_configuration

    keys = parse_keys(settings.NEXUSRAG_API_KEYS)
    rate = max(0, settings.NEXUSRAG_RATE_LIMIT_PER_MINUTE)
    if auth_required():
        problems = check_configuration()
        if problems:
            raise RuntimeError("Invalid multi-user configuration: " + "; ".join(problems))
        logger.info("Multi-user mode: sessions, personal tokens and %d service key(s)", len(keys))
        app.add_middleware(SecurityMiddleware, api_keys=[], rate_limit=rate, per_credential_limits=True)
        return
    if not keys:
        logger.warning("NEXUSRAG_API_KEYS is empty: the API accepts unauthenticated requests "
                       "(fine for local use; set keys before exposing it to a network)")
    elif any(len(k) < 16 for k in keys):
        logger.warning("Some NEXUSRAG_API_KEYS are shorter than 16 characters; use long random keys")
    app.add_middleware(SecurityMiddleware, api_keys=keys, rate_limit=rate)
