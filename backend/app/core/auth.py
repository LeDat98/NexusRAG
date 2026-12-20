"""Authentication (L5): who is calling.

Credentials accepted on ``/api`` when ``NEXUSRAG_AUTH_MODE=required``:

- **Session JWT** (``Authorization: Bearer <jwt>``): HS256, issued by
  ``/auth/login`` or the OIDC callback; carries the user's ``token_version``
  so a password change or "sign out everywhere" revokes older sessions.
- **Personal API token** (``Bearer nrg_...``): for the MCP server and
  scripts; only its SHA-256 hash is stored.
- **Service key** from ``NEXUSRAG_API_KEYS``: a deployment-level admin key.

The document-image route also accepts the session in the ``nexusrag_session``
cookie, which is scoped to that path only, because ``<img>`` cannot send
headers. No other route reads cookies, so state-changing requests cannot be
forged cross-site.

With ``NEXUSRAG_AUTH_MODE=none`` every request acts as a local administrator,
which keeps the single-user setup working unchanged.

Secrets are derived from ``NEXUSRAG_SECRET_KEY`` with HKDF, one key per
purpose (session signing, API-key encryption, OIDC state).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
import time
from dataclasses import dataclass
from datetime import datetime

import jwt
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import get_db

logger = logging.getLogger(__name__)

SESSION_COOKIE = "nexusrag_session"
IMAGE_PATH_PREFIX = "/static/doc-images"
TOKEN_PREFIX = "nrg_"
_ISSUER = "nexusrag"


def auth_required() -> bool:
    return (settings.NEXUSRAG_AUTH_MODE or "none").strip().lower() == "required"


# ---------------------------------------------------------------------------
# Key derivation
# ---------------------------------------------------------------------------

_ephemeral_secret: bytes | None = None


def _master_secret() -> bytes:
    global _ephemeral_secret
    raw = settings.NEXUSRAG_SECRET_KEY
    if raw:
        return raw.encode()
    if auth_required():
        raise RuntimeError("NEXUSRAG_SECRET_KEY must be set when NEXUSRAG_AUTH_MODE=required")
    if _ephemeral_secret is None:
        # Single-user mode: nothing that outlives the process is signed, but
        # encrypted workspace API keys would not survive a restart.
        logger.warning("NEXUSRAG_SECRET_KEY is not set; using a per-process secret")
        _ephemeral_secret = secrets.token_bytes(32)
    return _ephemeral_secret


def derive_key(purpose: str, length: int = 32) -> bytes:
    """HKDF-SHA256 (RFC 5869) of the master secret for one purpose."""
    prk = hmac.new(b"nexusrag-hkdf-salt-v1", _master_secret(), hashlib.sha256).digest()
    out, block, counter = b"", b"", 1
    while len(out) < length:
        block = hmac.new(prk, block + purpose.encode() + bytes([counter]), hashlib.sha256).digest()
        out += block
        counter += 1
    return out[:length]


def check_configuration() -> list[str]:
    """Start-up problems in required mode (empty list = fine)."""
    if not auth_required():
        return []
    problems = []
    if len(settings.NEXUSRAG_SECRET_KEY or "") < 32:
        problems.append("NEXUSRAG_SECRET_KEY must be at least 32 characters")
    if settings.NEXUSRAG_OIDC_ISSUER and not (settings.NEXUSRAG_OIDC_CLIENT_ID
                                              and settings.NEXUSRAG_OIDC_REDIRECT_URI):
        problems.append("OIDC needs NEXUSRAG_OIDC_CLIENT_ID and NEXUSRAG_OIDC_REDIRECT_URI")
    return problems


# ---------------------------------------------------------------------------
# Passwords (scrypt, stdlib)
# ---------------------------------------------------------------------------

_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2 ** 14, 8, 1
MIN_PASSWORD_LENGTH = 10


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
    b64 = base64.b64encode
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${b64(salt).decode()}${b64(digest).decode()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        # Same cost as a real check, so response time does not reveal accounts.
        hashlib.scrypt(password.encode(), salt=b"0" * 16, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
        return False
    try:
        algo, n, r, p, salt, digest = stored.split("$")
        if algo != "scrypt":
            return False
        calc = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r),
                              p=int(p), dklen=len(base64.b64decode(digest)))
        return hmac.compare_digest(calc, base64.b64decode(digest))
    except (ValueError, TypeError):
        return False


def password_problem(password: str) -> str | None:
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters"
    if len(password) > 256:
        return "Password is too long"
    if password.isdigit() or password.isalpha():
        return "Password must mix letters with digits or symbols"
    return None


# ---------------------------------------------------------------------------
# Sessions (JWT) and personal API tokens
# ---------------------------------------------------------------------------

def issue_session(user) -> tuple[str, int]:
    """Session JWT for ``user`` and its lifetime in seconds."""
    ttl = max(5, settings.NEXUSRAG_SESSION_TTL_MINUTES) * 60
    now = int(time.time())
    claims = {"iss": _ISSUER, "sub": str(user.id), "email": user.email, "iat": now, "nbf": now,
              "exp": now + ttl, "jti": secrets.token_hex(8), "tv": user.token_version, "typ": "session"}
    return jwt.encode(claims, derive_key("session-jwt"), algorithm="HS256"), ttl


def decode_session(token: str) -> dict | None:
    try:
        claims = jwt.decode(token, derive_key("session-jwt"), algorithms=["HS256"], issuer=_ISSUER,
                            options={"require": ["exp", "sub", "iat"]})
    except jwt.PyJWTError:
        return None
    return claims if claims.get("typ") == "session" else None


def new_api_token() -> tuple[str, str, str]:
    """(plaintext shown once, sha256 hash stored, display prefix)."""
    raw = TOKEN_PREFIX + secrets.token_urlsafe(32)
    return raw, hash_token(raw), raw[:12]


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


# ---------------------------------------------------------------------------
# Secret encryption (workspace provider API keys)
# ---------------------------------------------------------------------------

def _fernet():
    from cryptography.fernet import Fernet
    return Fernet(base64.urlsafe_b64encode(derive_key("secret-encryption")))


def encrypt_secret(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt_secret(token: str) -> str | None:
    from cryptography.fernet import InvalidToken
    try:
        return _fernet().decrypt(token.encode()).decode()
    except (InvalidToken, ValueError):
        logger.error("Stored secret could not be decrypted (NEXUSRAG_SECRET_KEY changed?)")
        return None


# ---------------------------------------------------------------------------
# Principal
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Principal:
    user_id: int | None
    email: str
    is_admin: bool
    via: str  # local | session | token | service-key

    @property
    def is_user(self) -> bool:
        return self.user_id is not None


LOCAL_ADMIN = Principal(user_id=None, email="local", is_admin=True, via="local")
SERVICE = Principal(user_id=None, email="service-key", is_admin=True, via="service-key")


def _unauthorized(detail: str = "Not authenticated") -> HTTPException:
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail,
                         headers={"WWW-Authenticate": "Bearer"})


def _bearer(request: Request) -> str | None:
    header = request.headers.get("authorization") or ""
    if header[:7].lower() == "bearer ":
        return header[7:].strip() or None
    return request.headers.get("x-api-key") or None


async def principal_from_credential(db: AsyncSession, credential: str) -> Principal | None:
    from app.models.auth import ApiToken, User

    if credential.startswith(TOKEN_PREFIX):
        row = (await db.execute(
            select(ApiToken, User).join(User, User.id == ApiToken.user_id)
            .where(ApiToken.token_hash == hash_token(credential))
        )).first()
        if not row:
            return None
        tok, user = row
        if tok.revoked or not user.is_active or (tok.expires_at and tok.expires_at < datetime.utcnow()):
            return None
        tok.last_used_at = datetime.utcnow()
        await db.commit()
        return Principal(user.id, user.email, bool(user.is_admin), "token")

    if credential.count(".") == 2:
        claims = decode_session(credential)
        if not claims:
            return None
        try:
            uid = int(claims["sub"])
        except (TypeError, ValueError):
            return None
        user = await db.get(User, uid)
        if not user or not user.is_active or user.token_version != claims.get("tv"):
            return None
        return Principal(user.id, user.email, bool(user.is_admin), "session")

    from app.core.security import parse_keys
    for key in parse_keys(settings.NEXUSRAG_API_KEYS):
        if hmac.compare_digest(credential.encode(), key):
            return SERVICE
    return None


async def resolve_principal(request: Request, db: AsyncSession, *, allow_cookie: bool = False) -> Principal:
    if not auth_required():
        return LOCAL_ADMIN
    credential = _bearer(request)
    if not credential and allow_cookie:
        credential = request.cookies.get(SESSION_COOKIE)
    if not credential:
        raise _unauthorized()
    principal = await principal_from_credential(db, credential)
    if principal is None:
        raise _unauthorized("Invalid or expired credentials")
    return principal


async def get_principal(request: Request, db: AsyncSession = Depends(get_db)) -> Principal:
    """FastAPI dependency: the authenticated caller (401 otherwise).

    Shares the request's database session; stored on ``request.state.principal``
    for the audit trail.
    """
    cached = getattr(request.state, "principal", None)
    if cached is not None:
        return cached
    principal = await resolve_principal(request, db)
    request.state.principal = principal
    return principal
