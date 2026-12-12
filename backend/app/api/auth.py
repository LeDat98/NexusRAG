"""Authentication, accounts, personal API tokens, user administration and
the audit log (L5)."""
from __future__ import annotations

import time
from collections import defaultdict, deque
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import auth as A
from app.core.authz import require_admin
from app.core.config import settings
from app.core.deps import get_db
from app.models.auth import ApiToken, AuditLog, DocumentGrant, User, WorkspaceMember

router = APIRouter(prefix="/auth", tags=["auth"])
users_router = APIRouter(tags=["users"], dependencies=[Depends(A.get_principal)])


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=256)


class RegisterBody(Credentials):
    name: str = Field(default="", max_length=200)


class UserOut(BaseModel):
    id: int | None
    email: str
    name: str = ""
    is_admin: bool
    is_active: bool = True
    auth_provider: str = "local"
    monthly_budget_usd: float | None = None
    created_at: datetime | None = None
    last_login_at: datetime | None = None


class SessionOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut


class PasswordChange(BaseModel):
    current_password: str = Field(default="", max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


class TokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    expires_days: int | None = Field(default=None, ge=1, le=3650)


class TokenOut(BaseModel):
    id: int
    name: str
    prefix: str
    created_at: datetime
    expires_at: datetime | None
    last_used_at: datetime | None
    revoked: bool


class TokenCreated(TokenOut):
    token: str  # shown once


class UserCreate(RegisterBody):
    is_admin: bool = False


class UserUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    is_admin: bool | None = None
    is_active: bool | None = None
    monthly_budget_usd: float | None = Field(default=None, ge=0)
    clear_budget: bool = False


def _user_out(u: User) -> UserOut:
    return UserOut(id=u.id, email=u.email, name=u.name or "", is_admin=bool(u.is_admin),
                   is_active=bool(u.is_active), auth_provider=u.auth_provider,
                   monthly_budget_usd=u.monthly_budget_usd, created_at=u.created_at,
                   last_login_at=u.last_login_at)


def _normalize_email(email: str) -> str:
    email = email.strip().lower()
    local, _, domain = email.partition("@")
    if not local or "." not in domain or " " in email or len(email) > 320:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid e-mail address")
    return email


def _audit(request: Request, **fields) -> None:
    """Extra fields for the audit row the middleware writes for this request."""
    extra = getattr(request.state, "audit", None) or {}
    extra.update(fields)
    request.state.audit = extra


# ---------------------------------------------------------------------------
# Brute-force throttle: 5 failed logins per e-mail+IP per 15 minutes
# ---------------------------------------------------------------------------

_FAIL_WINDOW, _FAIL_LIMIT = 900.0, 5
_failures: dict[str, deque] = defaultdict(deque)


def _throttle_key(request: Request, email: str) -> str:
    ip = request.client.host if request.client else "?"
    return f"{email}|{ip}"


def _check_throttle(key: str) -> None:
    q, now = _failures[key], time.monotonic()
    while q and now - q[0] > _FAIL_WINDOW:
        q.popleft()
    if len(q) >= _FAIL_LIMIT:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed sign-ins; try again later",
                            headers={"Retry-After": str(int(_FAIL_WINDOW - (now - q[0])) + 1)})


def _session_response(response: Response, request: Request, user: User) -> SessionOut:
    token, ttl = A.issue_session(user)
    # The image route is the only place that reads this cookie.
    response.set_cookie(A.SESSION_COOKIE, token, max_age=ttl, path=A.IMAGE_PATH_PREFIX, httponly=True,
                        samesite="strict", secure=request.url.scheme == "https")
    return SessionOut(access_token=token, expires_in=ttl, user=_user_out(user))


# ---------------------------------------------------------------------------
# Public endpoints
# ---------------------------------------------------------------------------

@router.get("/config")
async def auth_config(db: AsyncSession = Depends(get_db)):
    """What the login screen should offer."""
    from app.services import oidc
    required = A.auth_required()
    has_users = bool((await db.execute(select(func.count(User.id)))).scalar()) if required else True
    return {
        "mode": "required" if required else "none",
        "signup": required and (settings.NEXUSRAG_ALLOW_SIGNUP or not has_users),
        "first_user": required and not has_users,
        "oidc": {"enabled": oidc.enabled(), "name": settings.NEXUSRAG_OIDC_DISPLAY_NAME} if required else
                {"enabled": False, "name": ""},
    }


@router.post("/register", response_model=SessionOut, status_code=201)
async def register(body: RegisterBody, request: Request, response: Response,
                   db: AsyncSession = Depends(get_db)):
    """Create an account. The first account is an administrator; later ones
    need ``NEXUSRAG_ALLOW_SIGNUP`` (or an admin creates them)."""
    if not A.auth_required():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Accounts are disabled (NEXUSRAG_AUTH_MODE=none)")
    email = _normalize_email(body.email)
    _audit(request, actor=email)
    first = not (await db.execute(select(func.count(User.id)))).scalar()
    if not first and not settings.NEXUSRAG_ALLOW_SIGNUP:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Sign-up is closed; ask an administrator")
    problem = A.password_problem(body.password)
    if problem:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, problem)
    if (await db.execute(select(User.id).where(User.email == email))).first():
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this e-mail already exists")
    user = User(email=email, name=body.name.strip(), password_hash=A.hash_password(body.password),
                is_admin=first, auth_provider="local", last_login_at=datetime.utcnow())
    db.add(user)
    await db.commit()
    await db.refresh(user)
    request.state.principal = A.Principal(user.id, user.email, user.is_admin, "session")
    return _session_response(response, request, user)


@router.post("/login", response_model=SessionOut)
async def login(body: Credentials, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    if not A.auth_required():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Accounts are disabled (NEXUSRAG_AUTH_MODE=none)")
    email = body.email.strip().lower()
    _audit(request, actor=email[:320])
    key = _throttle_key(request, email)
    _check_throttle(key)
    user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if not A.verify_password(body.password, user.password_hash if user else None) or not user.is_active:
        _failures[key].append(time.monotonic())
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong e-mail or password")
    _failures.pop(key, None)
    user.last_login_at = datetime.utcnow()
    await db.commit()
    request.state.principal = A.Principal(user.id, user.email, user.is_admin, "session")
    return _session_response(response, request, user)


@router.post("/logout", status_code=204)
async def logout(request: Request, response: Response, everywhere: bool = False,
                 db: AsyncSession = Depends(get_db), principal: A.Principal = Depends(A.get_principal)):
    """Clear the image cookie; ``everywhere=true`` also revokes every session."""
    response.delete_cookie(A.SESSION_COOKIE, path=A.IMAGE_PATH_PREFIX)
    if everywhere and principal.is_user:
        await db.execute(update(User).where(User.id == principal.user_id)
                         .values(token_version=User.token_version + 1))
        await db.commit()


# ---------------------------------------------------------------------------
# Current user
# ---------------------------------------------------------------------------

@router.get("/me", response_model=UserOut)
async def me(db: AsyncSession = Depends(get_db), principal: A.Principal = Depends(A.get_principal)):
    if not principal.is_user:
        return UserOut(id=None, email=principal.email, name=principal.email, is_admin=principal.is_admin,
                       auth_provider=principal.via)
    return _user_out(await db.get(User, principal.user_id))


@router.post("/password", status_code=204)
async def change_password(body: PasswordChange, db: AsyncSession = Depends(get_db),
                          principal: A.Principal = Depends(A.get_principal)):
    if not principal.is_user:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No account")
    user = await db.get(User, principal.user_id)
    if user.password_hash and not A.verify_password(body.current_password, user.password_hash):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Current password is wrong")
    problem = A.password_problem(body.new_password)
    if problem:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, problem)
    user.password_hash = A.hash_password(body.new_password)
    user.token_version += 1  # sign out other sessions
    await db.commit()


@router.get("/tokens", response_model=list[TokenOut])
async def list_tokens(db: AsyncSession = Depends(get_db), principal: A.Principal = Depends(A.get_principal)):
    if not principal.is_user:
        return []
    rows = await db.execute(select(ApiToken).where(ApiToken.user_id == principal.user_id)
                            .order_by(ApiToken.created_at.desc()))
    return [TokenOut.model_validate(t, from_attributes=True) for t in rows.scalars()]


@router.post("/tokens", response_model=TokenCreated, status_code=201)
async def create_token(body: TokenCreate, request: Request, db: AsyncSession = Depends(get_db),
                       principal: A.Principal = Depends(A.get_principal)):
    """Personal API token for the MCP server or scripts; shown once."""
    if not principal.is_user:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Personal tokens need a user account")
    raw, digest, prefix = A.new_api_token()
    tok = ApiToken(user_id=principal.user_id, name=body.name.strip(), token_hash=digest, prefix=prefix,
                   expires_at=datetime.utcnow() + timedelta(days=body.expires_days) if body.expires_days else None)
    db.add(tok)
    await db.commit()
    await db.refresh(tok)
    _audit(request, resource=f"token:{tok.id}")
    return TokenCreated(**TokenOut.model_validate(tok, from_attributes=True).model_dump(), token=raw)


@router.delete("/tokens/{token_id}", status_code=204)
async def revoke_token(token_id: int, db: AsyncSession = Depends(get_db),
                       principal: A.Principal = Depends(A.get_principal)):
    tok = await db.get(ApiToken, token_id)
    if tok is None or (tok.user_id != principal.user_id and not principal.is_admin):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Token not found")
    tok.revoked = True
    await db.commit()


# ---------------------------------------------------------------------------
# OIDC
# ---------------------------------------------------------------------------

@router.get("/oidc/login")
async def oidc_login():
    from app.services import oidc
    if not (A.auth_required() and oidc.enabled()):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Single sign-on is not configured")
    try:
        url, state_cookie = await oidc.authorization_redirect()
    except oidc.OIDCError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Identity provider unavailable: {e}")
    resp = RedirectResponse(url, status_code=302)
    resp.set_cookie(oidc.STATE_COOKIE, state_cookie, max_age=oidc.STATE_TTL, httponly=True, samesite="lax",
                    path="/api/v1/auth/oidc", secure=settings.NEXUSRAG_OIDC_REDIRECT_URI.startswith("https"))
    return resp


@router.get("/oidc/callback")
async def oidc_callback(request: Request, code: str = "", state: str = "", error: str = "",
                        db: AsyncSession = Depends(get_db)):
    """Provider redirect target. Lands the browser on the frontend with the
    session in the URL fragment (never sent to a server)."""
    from urllib.parse import quote

    from app.services import oidc
    if not (A.auth_required() and oidc.enabled()):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Single sign-on is not configured")
    front = settings.NEXUSRAG_FRONTEND_URL.rstrip("/")

    def fail(msg: str):
        _audit(request, details={"error": msg}, status_override=401)
        resp = RedirectResponse(f"{front}/#auth_error={quote(msg)}", status_code=302)
        resp.delete_cookie(oidc.STATE_COOKIE, path="/api/v1/auth/oidc")
        return resp

    if error:
        return fail(f"Provider error: {error}"[:200])
    try:
        ident = await oidc.complete(code, state, request.cookies.get(oidc.STATE_COOKIE))
    except oidc.OIDCError as e:
        return fail(str(e))
    _audit(request, actor=ident.email)

    user = (await db.execute(select(User).where(User.oidc_subject == ident.subject))).scalar_one_or_none()
    if user is None:
        user = (await db.execute(select(User).where(User.email == ident.email))).scalar_one_or_none()
        if user is not None:
            # Link an existing account only on a provider-verified e-mail.
            if not ident.email_verified or user.oidc_subject:
                return fail("An account with this e-mail exists; sign in with a password")
            user.oidc_subject = ident.subject
        else:
            first = not (await db.execute(select(func.count(User.id)))).scalar()
            if not (first or settings.NEXUSRAG_OIDC_AUTO_CREATE_USERS):
                return fail("No account for this e-mail; ask an administrator")
            user = User(email=ident.email, name=ident.name, auth_provider="oidc",
                        oidc_subject=ident.subject, is_admin=first, is_active=True, token_version=0)
            db.add(user)
    if not user.is_active:
        return fail("Account disabled")
    user.last_login_at = datetime.utcnow()
    await db.commit()
    await db.refresh(user)
    request.state.principal = A.Principal(user.id, user.email, user.is_admin, "session")
    token, ttl = A.issue_session(user)
    resp = RedirectResponse(f"{front}/#auth_token={token}", status_code=302)
    resp.set_cookie(A.SESSION_COOKIE, token, max_age=ttl, path=A.IMAGE_PATH_PREFIX, httponly=True,
                    samesite="strict", secure=request.url.scheme == "https")
    resp.delete_cookie(oidc.STATE_COOKIE, path="/api/v1/auth/oidc")
    return resp


# ---------------------------------------------------------------------------
# Administration
# ---------------------------------------------------------------------------

@users_router.get("/users", response_model=list[UserOut])
async def list_users(db: AsyncSession = Depends(get_db), principal: A.Principal = Depends(A.get_principal)):
    require_admin(principal)
    rows = await db.execute(select(User).order_by(User.email))
    return [_user_out(u) for u in rows.scalars()]


@users_router.post("/users", response_model=UserOut, status_code=201)
async def create_user(body: UserCreate, db: AsyncSession = Depends(get_db),
                      principal: A.Principal = Depends(A.get_principal)):
    require_admin(principal)
    email = _normalize_email(body.email)
    problem = A.password_problem(body.password)
    if problem:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, problem)
    if (await db.execute(select(User.id).where(User.email == email))).first():
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this e-mail already exists")
    user = User(email=email, name=body.name.strip(), password_hash=A.hash_password(body.password),
                is_admin=body.is_admin)
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return _user_out(user)


async def _admin_count(db: AsyncSession) -> int:
    return (await db.execute(select(func.count(User.id)).where(User.is_admin, User.is_active))).scalar() or 0


@users_router.patch("/users/{user_id}", response_model=UserOut)
async def update_user(user_id: int, body: UserUpdate, db: AsyncSession = Depends(get_db),
                      principal: A.Principal = Depends(A.get_principal)):
    require_admin(principal)
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    losing_admin = user.is_admin and user.is_active and (body.is_admin is False or body.is_active is False)
    if losing_admin and await _admin_count(db) <= 1:
        raise HTTPException(status.HTTP_409_CONFLICT, "Cannot remove the last administrator")
    if body.name is not None:
        user.name = body.name.strip()
    if body.is_admin is not None:
        user.is_admin = body.is_admin
    if body.is_active is not None:
        if not body.is_active and user.is_active:
            user.token_version += 1  # end its sessions now
        user.is_active = body.is_active
    if body.clear_budget:
        user.monthly_budget_usd = None
    elif body.monthly_budget_usd is not None:
        user.monthly_budget_usd = body.monthly_budget_usd
    await db.commit()
    await db.refresh(user)
    return _user_out(user)


@users_router.delete("/users/{user_id}", status_code=204)
async def delete_user(user_id: int, db: AsyncSession = Depends(get_db),
                      principal: A.Principal = Depends(A.get_principal)):
    """Erase an account and its personal data: chat history, tokens,
    memberships and document grants. Audit entries keep the user id but lose
    the e-mail address."""
    from app.models.chat import Chat
    from app.models.chat_message import ChatMessage

    require_admin(principal)
    user = await db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    if user.is_admin and user.is_active and await _admin_count(db) <= 1:
        raise HTTPException(status.HTTP_409_CONFLICT, "Cannot delete the last administrator")
    await db.execute(delete(ChatMessage).where(ChatMessage.user_id == user_id))
    await db.execute(delete(Chat).where(Chat.user_id == user_id))
    await db.execute(delete(ApiToken).where(ApiToken.user_id == user_id))
    await db.execute(delete(WorkspaceMember).where(WorkspaceMember.user_id == user_id))
    await db.execute(delete(DocumentGrant).where(DocumentGrant.user_id == user_id))
    await db.execute(update(AuditLog).where(AuditLog.user_id == user_id).values(actor=f"deleted-user-{user_id}"))
    await db.delete(user)
    await db.commit()


@users_router.get("/audit")
async def audit_log(db: AsyncSession = Depends(get_db), principal: A.Principal = Depends(A.get_principal),
                    user_id: int | None = None, workspace_id: int | None = None,
                    action: str | None = Query(default=None, max_length=100),
                    since: datetime | None = None, limit: int = Query(default=100, ge=1, le=1000),
                    offset: int = Query(default=0, ge=0)):
    """Audit trail (admins). Workspace owners can read their workspace's
    entries with ``/workspaces/{id}/audit``."""
    require_admin(principal)
    return await query_audit(db, user_id=user_id, workspace_id=workspace_id, action=action,
                             since=since, limit=limit, offset=offset)


async def query_audit(db: AsyncSession, *, user_id=None, workspace_id=None, action=None, since=None,
                      limit=100, offset=0) -> dict:
    q = select(AuditLog)
    if user_id is not None:
        q = q.where(AuditLog.user_id == user_id)
    if workspace_id is not None:
        q = q.where(AuditLog.workspace_id == workspace_id)
    if action:
        q = q.where(AuditLog.action.ilike(f"%{action}%"))
    if since:
        q = q.where(AuditLog.ts >= since)
    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar() or 0
    rows = (await db.execute(q.order_by(AuditLog.id.desc()).limit(limit).offset(offset))).scalars()
    return {"total": total, "entries": [
        {"id": r.id, "ts": r.ts.isoformat() + "Z", "user_id": r.user_id, "actor": r.actor, "action": r.action,
         "method": r.method, "path": r.path, "status": r.status_code, "workspace_id": r.workspace_id,
         "resource": r.resource, "ip": r.ip, "details": r.details}
        for r in rows]}
