"""OpenID Connect sign-in (authorization code flow with PKCE).

Works with any standard provider (Google, Microsoft Entra ID, Keycloak,
Okta, Auth0). The browser is sent to the provider with a random ``state``,
``nonce`` and PKCE challenge kept in a short-lived signed cookie; the callback
exchanges the code and verifies the ID token's signature against the
provider's JWKS (asymmetric algorithms only), issuer, audience, expiry and
nonce before any account is touched.
"""
from __future__ import annotations

import base64
import hashlib
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx
import jwt

from app.core.auth import derive_key
from app.core.config import settings

STATE_COOKIE = "nexusrag_oidc"
STATE_TTL = 600
ALLOWED_ALGS = ["RS256", "RS384", "RS512", "PS256", "ES256", "ES384"]

# Tests inject an httpx transport that plays the identity provider.
_TRANSPORT: httpx.AsyncBaseTransport | None = None
_discovery_cache: dict[str, tuple[float, dict]] = {}
_jwks_cache: dict[str, tuple[float, dict]] = {}


class OIDCError(Exception):
    pass


def enabled() -> bool:
    return bool(settings.NEXUSRAG_OIDC_ISSUER and settings.NEXUSRAG_OIDC_CLIENT_ID
                and settings.NEXUSRAG_OIDC_REDIRECT_URI)


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=10, transport=_TRANSPORT, follow_redirects=False)


async def _get_json(url: str, cache: dict, ttl: float = 3600) -> dict:
    hit = cache.get(url)
    if hit and time.monotonic() - hit[0] < ttl:
        return hit[1]
    async with _client() as c:
        r = await c.get(url)
    if r.status_code != 200:
        raise OIDCError(f"{url} answered {r.status_code}")
    data = r.json()
    cache[url] = (time.monotonic(), data)
    return data


async def discovery() -> dict:
    issuer = settings.NEXUSRAG_OIDC_ISSUER.rstrip("/")
    doc = await _get_json(f"{issuer}/.well-known/openid-configuration", _discovery_cache)
    if doc.get("issuer", "").rstrip("/") != issuer:
        raise OIDCError("Discovery document issuer does not match NEXUSRAG_OIDC_ISSUER")
    return doc


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _sign_state(payload: dict) -> str:
    return jwt.encode({**payload, "exp": int(time.time()) + STATE_TTL}, derive_key("oidc-state"),
                      algorithm="HS256")


def _read_state(cookie: str | None) -> dict:
    if not cookie:
        raise OIDCError("Sign-in session expired; start again")
    try:
        return jwt.decode(cookie, derive_key("oidc-state"), algorithms=["HS256"])
    except jwt.PyJWTError:
        raise OIDCError("Sign-in session expired; start again")


async def authorization_redirect() -> tuple[str, str]:
    """(URL to send the browser to, signed state cookie value)."""
    doc = await discovery()
    state, nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
    params = {
        "response_type": "code", "client_id": settings.NEXUSRAG_OIDC_CLIENT_ID,
        "redirect_uri": settings.NEXUSRAG_OIDC_REDIRECT_URI, "scope": "openid email profile",
        "state": state, "nonce": nonce, "code_challenge": challenge, "code_challenge_method": "S256",
    }
    cookie = _sign_state({"state": state, "nonce": nonce, "verifier": verifier})
    return f"{doc['authorization_endpoint']}?{urlencode(params)}", cookie


@dataclass
class Identity:
    subject: str          # "<issuer>|<sub>", unique across providers
    email: str
    name: str
    email_verified: bool


async def complete(code: str, state: str, cookie: str | None) -> Identity:
    saved = _read_state(cookie)
    if not secrets.compare_digest(state or "", saved.get("state", "")):
        raise OIDCError("State mismatch")
    doc = await discovery()
    form = {"grant_type": "authorization_code", "code": code,
            "redirect_uri": settings.NEXUSRAG_OIDC_REDIRECT_URI,
            "client_id": settings.NEXUSRAG_OIDC_CLIENT_ID, "code_verifier": saved["verifier"]}
    if settings.NEXUSRAG_OIDC_CLIENT_SECRET:
        form["client_secret"] = settings.NEXUSRAG_OIDC_CLIENT_SECRET
    async with _client() as c:
        r = await c.post(doc["token_endpoint"], data=form, headers={"Accept": "application/json"})
    if r.status_code != 200:
        raise OIDCError(f"Token exchange failed ({r.status_code})")
    id_token = r.json().get("id_token")
    if not id_token:
        raise OIDCError("Provider returned no ID token")
    claims = await verify_id_token(id_token, doc, nonce=saved["nonce"])

    email = (claims.get("email") or claims.get("preferred_username") or "").strip().lower()
    if "@" not in email:
        raise OIDCError("The provider did not return an e-mail address")
    verified = claims.get("email_verified")
    if verified is False or verified == "false":
        raise OIDCError("E-mail address is not verified with the provider")
    domains = [d.strip().lower().lstrip("@") for d in settings.NEXUSRAG_OIDC_ALLOWED_DOMAINS.split(",") if d.strip()]
    if domains and email.rsplit("@", 1)[1] not in domains:
        raise OIDCError("This e-mail domain may not sign in")
    return Identity(subject=f"{claims['iss']}|{claims['sub']}", email=email,
                    name=str(claims.get("name") or email.split("@")[0])[:200],
                    email_verified=verified in (True, "true"))


async def verify_id_token(token: str, doc: dict, *, nonce: str) -> dict:
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError:
        raise OIDCError("Malformed ID token")
    if header.get("alg") not in ALLOWED_ALGS:
        raise OIDCError("ID token uses a disallowed algorithm")
    jwks = await _get_json(doc["jwks_uri"], _jwks_cache)
    keys = [k for k in jwks.get("keys", []) if not header.get("kid") or k.get("kid") == header.get("kid")]
    if not keys:  # key rotation: refetch once
        _jwks_cache.pop(doc["jwks_uri"], None)
        jwks = await _get_json(doc["jwks_uri"], _jwks_cache)
        keys = [k for k in jwks.get("keys", []) if k.get("kid") == header.get("kid")]
    if not keys:
        raise OIDCError("No matching signing key")
    try:
        key = jwt.PyJWK(keys[0]).key
        claims = jwt.decode(token, key, algorithms=[header["alg"]],
                            audience=settings.NEXUSRAG_OIDC_CLIENT_ID,
                            issuer=doc["issuer"], leeway=60,
                            options={"require": ["exp", "iat", "iss", "aud", "sub"]})
    except jwt.PyJWTError as e:
        raise OIDCError(f"ID token rejected: {e}")
    if not secrets.compare_digest(str(claims.get("nonce", "")), nonce):
        raise OIDCError("Nonce mismatch")
    return claims
