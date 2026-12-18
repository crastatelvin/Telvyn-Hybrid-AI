"""Request authentication, CSRF, and authorization dependencies."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.config import Settings
from app.db import apply_tenant, get_session, tenant_scope, utcnow
from app.errors import AuthError, ForbiddenError
from app.models import Membership, Org, User, UserSession
from app.security import constant_time_equal, hash_token

SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def system_tenant(session: SessionDep) -> AsyncIterator[None]:
    """Trusted bootstrap scope for registration and maintenance.

    Only server-side code paths that must create or purge across tenants use
    this; no request input can select it.
    """
    async with tenant_scope(system=True):
        await apply_tenant(session, system=True)
        yield


SystemDep = Annotated[None, Depends(system_tenant)]


@dataclass
class AuthContext:
    user: User
    session: UserSession
    org: Org
    role: str

    def require_role(self, *roles: str) -> None:
        if self.role not in roles:
            raise ForbiddenError()

    @property
    def can_admin(self) -> bool:
        return self.role in {"owner", "admin"}


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    return request.client.host[:64] if request.client else None


async def get_context(request: Request, session: SessionDep) -> AuthContext:
    settings: Settings = request.app.state.settings
    token = request.cookies.get(settings.session_cookie)
    if not token:
        raise AuthError()

    result = await session.execute(
        select(UserSession)
        .options(joinedload(UserSession.user))
        .where(UserSession.token_hash == hash_token(token))
    )
    user_session = result.scalar_one_or_none()
    if user_session is None or user_session.revoked_at is not None:
        raise AuthError("Your session is no longer valid. Sign in again.", code="session_invalid")
    if _aware(user_session.expires_at) <= utcnow():
        raise AuthError("Your session expired. Sign in again.", code="session_expired")
    if not user_session.user.is_active:
        raise AuthError("This account is disabled.", code="account_disabled")

    # The auth lookup used the unscoped identity tables. From here on every
    # query is bound to the acting user, then to the selected organization.
    await apply_tenant(session, user_id=user_session.user_id)

    requested_org = request.headers.get("x-org-id")
    query = (
        select(Membership)
        .options(joinedload(Membership.org))
        .where(Membership.user_id == user_session.user_id)
        .order_by(Membership.created_at)
    )
    if requested_org:
        try:
            org_id = uuid.UUID(requested_org)
        except ValueError as exc:
            raise ForbiddenError("Invalid organization header.") from exc
        query = query.where(Membership.org_id == org_id)
    memberships = (await session.execute(query)).scalars().all()
    if not memberships:
        raise ForbiddenError("You are not a member of this organization.")
    membership = memberships[0]
    await apply_tenant(session, org_id=membership.org_id)

    return AuthContext(
        user=user_session.user,
        session=user_session,
        org=membership.org,
        role=membership.role,
    )


ContextDep = Annotated[AuthContext, Depends(get_context)]


async def require_csrf(
    request: Request,
    context: ContextDep,
    x_csrf_token: Annotated[str | None, Header()] = None,
) -> None:
    if not x_csrf_token:
        raise ForbiddenError("Missing CSRF token.")
    cookie_token = request.cookies.get(request.app.state.settings.csrf_cookie, "")
    if not cookie_token or not constant_time_equal(cookie_token, x_csrf_token):
        raise ForbiddenError("CSRF token mismatch.")
    if not constant_time_equal(hash_token(x_csrf_token), context.session.csrf_hash):
        raise ForbiddenError("CSRF token is not valid for this session.")


def require_roles(*roles: str):
    async def dependency(context: ContextDep) -> AuthContext:
        context.require_role(*roles)
        return context

    return dependency


AdminDep = Annotated[AuthContext, Depends(require_roles("owner", "admin"))]
WriterDep = Annotated[AuthContext, Depends(require_roles("owner", "admin", "member"))]


def settings_dep(request: Request) -> Settings:
    return request.app.state.settings


SettingsDep = Annotated[Settings, Depends(settings_dep)]
