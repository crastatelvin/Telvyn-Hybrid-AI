"""Registration, login, logout, and current-user endpoints."""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.config import Settings
from app.db import utcnow
from app.deps import ContextDep, SessionDep, SystemDep, client_ip, require_csrf
from app.errors import AppError, AuthError, ConflictError, RateLimitError
from app.models import AuditLog, Membership, Org, User, UserSession, Workspace
from app.schemas import LoginRequest, MeResponse, OrgOut, RegisterRequest, UserOut
from app.security import (
    hash_password,
    hash_token,
    needs_rehash,
    new_token,
    normalize_email,
    unique_slug,
    verify_password,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])

_COMMON_PASSWORDS = {
    "password123",
    "password1234",
    "12345678910",
    "qwertyuiop1",
    "letmein1234",
    "admin123456",
    "welcome1234",
    "iloveyou123",
}


def _validate_password_strength(password: str) -> None:
    if password.lower() in _COMMON_PASSWORDS:
        raise AppError(400, "weak_password", "Choose a less common password.")
    classes = sum(
        (
            any(char.islower() for char in password),
            any(char.isupper() for char in password),
            any(char.isdigit() for char in password),
            any(not char.isalnum() for char in password),
        )
    )
    if classes < 2:
        raise AppError(
            400,
            "weak_password",
            "Use at least two character types (letters, numbers, or symbols).",
        )


async def _create_session(
    session: SessionDep,
    request: Request,
    settings: Settings,
    user: User,
) -> tuple[str, str]:
    token = new_token()
    csrf = new_token()
    db_session = UserSession(
        user_id=user.id,
        token_hash=hash_token(token),
        csrf_hash=hash_token(csrf),
        expires_at=utcnow() + timedelta(hours=settings.session_ttl_hours),
        ip=client_ip(request),
        user_agent=(request.headers.get("user-agent") or "")[:512] or None,
    )
    session.add(db_session)
    return token, csrf


def _set_cookies(response: Response, settings: Settings, token: str, csrf: str) -> None:
    max_age = settings.session_ttl_hours * 3600
    response.set_cookie(
        settings.session_cookie,
        token,
        max_age=max_age,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        domain=settings.cookie_domain,
        path="/",
    )
    response.set_cookie(
        settings.csrf_cookie,
        csrf,
        max_age=max_age,
        httponly=False,
        secure=settings.cookie_secure,
        samesite="lax",
        domain=settings.cookie_domain,
        path="/",
    )


def _clear_cookies(response: Response, settings: Settings) -> None:
    response.delete_cookie(settings.session_cookie, path="/", domain=settings.cookie_domain)
    response.delete_cookie(settings.csrf_cookie, path="/", domain=settings.cookie_domain)


async def _me_payload(session: SessionDep, user: User, active_org_id: uuid.UUID) -> MeResponse:
    memberships = (
        (
            await session.execute(
                select(Membership)
                .options(joinedload(Membership.org))
                .where(Membership.user_id == user.id)
                .order_by(Membership.created_at)
            )
        )
        .scalars()
        .all()
    )
    orgs = [
        OrgOut(id=membership.org.id, name=membership.org.name, slug=membership.org.slug, role=membership.role)
        for membership in memberships
    ]
    if not orgs:
        raise AuthError("This account has no organization.", code="no_org")
    return MeResponse(
        user=UserOut.model_validate(user),
        orgs=orgs,
        active_org_id=active_org_id,
    )


@router.post("/register", response_model=MeResponse, status_code=201)
async def register(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    session: SessionDep,
    system_dep: SystemDep,
) -> MeResponse:
    settings: Settings = request.app.state.settings
    limiter = request.app.state.limiter
    allowed, _ = await limiter.allow(
        f"register:{client_ip(request)}", limit=5, window_seconds=3600
    )
    if not allowed:
        raise RateLimitError("Too many registration attempts. Try again later.")

    _validate_password_strength(payload.password)
    email = normalize_email(str(payload.email))
    existing = await session.execute(select(User.id).where(User.email == email))
    if existing.scalar_one_or_none() is not None:
        raise ConflictError("An account with this email already exists.")

    user = User(email=email, password_hash=hash_password(payload.password), name=payload.name.strip())
    session.add(user)
    await session.flush()

    org_name = (payload.org_name or f"{user.name}'s workspace").strip()
    existing_slugs = set((await session.execute(select(Org.slug))).scalars().all())
    org = Org(name=org_name, slug=unique_slug(org_name, existing_slugs), created_by=user.id)
    session.add(org)
    await session.flush()

    session.add(Membership(org_id=org.id, user_id=user.id, role="owner"))
    workspace = Workspace(org_id=org.id, name="General", slug="general", created_by=user.id)
    session.add(workspace)
    await session.flush()

    token, csrf = await _create_session(session, request, settings, user)
    session.add(
        AuditLog(
            org_id=org.id,
            actor_id=user.id,
            action="auth.register",
            target_type="user",
            target_id=str(user.id),
            ip=client_ip(request),
        )
    )
    await session.commit()
    await session.refresh(user)

    _set_cookies(response, settings, token, csrf)
    return await _me_payload(session, user, org.id)


@router.post("/login", response_model=MeResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    session: SessionDep,
) -> MeResponse:
    settings: Settings = request.app.state.settings
    limiter = request.app.state.limiter
    email = normalize_email(str(payload.email))
    ip = client_ip(request)
    allowed, _ = await limiter.allow(f"login:{ip}:{email}", limit=10, window_seconds=900)
    if not allowed:
        raise RateLimitError("Too many sign-in attempts. Try again in a few minutes.")

    result = await session.execute(select(User).where(User.email == email))
    user = result.scalar_one_or_none()
    if user is None or not verify_password(payload.password, user.password_hash):
        raise AuthError("Email or password is incorrect.", code="invalid_credentials")
    if not user.is_active:
        raise AuthError("This account is disabled.", code="account_disabled")

    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(payload.password)

    membership = (
        (
            await session.execute(
                select(Membership).where(Membership.user_id == user.id).order_by(Membership.created_at)
            )
        )
        .scalars()
        .first()
    )
    if membership is None:
        raise AuthError("This account has no organization.", code="no_org")

    token, csrf = await _create_session(session, request, settings, user)
    await session.commit()
    _set_cookies(response, settings, token, csrf)
    return await _me_payload(session, user, membership.org_id)


@router.post("/logout", status_code=204)
async def logout(
    request: Request,
    response: Response,
    context: ContextDep,
    session: SessionDep,
    _csrf: Annotated[None, Depends(require_csrf)],
) -> None:
    context.session.revoked_at = utcnow()
    await session.commit()
    _clear_cookies(response, request.app.state.settings)


@router.get("/me", response_model=MeResponse)
async def me(context: ContextDep, session: SessionDep) -> MeResponse:
    return await _me_payload(session, context.user, context.org.id)
