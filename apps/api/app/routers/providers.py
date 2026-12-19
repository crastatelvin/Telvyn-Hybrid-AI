"""BYOK provider credentials and options."""

from __future__ import annotations

import re
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select

from app.db import utcnow
from app.deps import ContextDep, SessionDep, SettingsDep, require_csrf
from app.errors import AppError, ForbiddenError, NotFoundError
from app.models import ProviderCredential
from app.routers.workspaces import get_workspace
from app.schemas import (
    ProviderCatalogItem,
    ProviderCredentialCreate,
    ProviderCredentialOut,
    ProviderOption,
    ProviderValidationOut,
)
from app.security import mask_secret
from app.services.audit import record_audit
from app.services.crypto import SecretBox
from app.services.net import validate_outbound_base_url
from app.services.providers.registry import SPECS, build_provider, get_spec, is_chat_spec
from app.services.rag.embeddings import validate_embedding_credential

router = APIRouter(prefix="/providers", tags=["providers"])


@router.get("/catalog", response_model=list[ProviderCatalogItem])
async def catalog(context: ContextDep, session: SessionDep) -> list[ProviderCatalogItem]:
    configured = set(
        (
            await session.execute(
                select(ProviderCredential.provider).where(
                    ProviderCredential.org_id == context.org.id,
                    ProviderCredential.status == "active",
                )
            )
        )
        .scalars()
        .all()
    )
    return [
        ProviderCatalogItem(
            name=spec.name,
            label=spec.label,
            kind=spec.kind,
            requires_key=spec.requires_key,
            default_base_url=spec.default_base_url,
            docs_url=spec.docs_url,
            models=list(spec.models),
            default_model=spec.default_model,
            configured=spec.name in configured,
        )
        for spec in SPECS
    ]


@router.get("", response_model=list[ProviderCredentialOut])
async def list_credentials(context: ContextDep, session: SessionDep) -> list[ProviderCredential]:
    rows = (
        await session.execute(
            select(ProviderCredential)
            .where(ProviderCredential.org_id == context.org.id)
            .order_by(ProviderCredential.created_at.desc())
        )
    ).scalars()
    return list(rows)


@router.get("/options", response_model=list[ProviderOption])
async def provider_options(
    context: ContextDep,
    session: SessionDep,
    settings: SettingsDep,
    workspace_id: uuid.UUID | None = Query(default=None),
) -> list[ProviderOption]:
    if workspace_id is not None:
        await get_workspace(session, context.org.id, workspace_id)
    rows = (
        (
            await session.execute(
                select(ProviderCredential)
                .where(
                    ProviderCredential.org_id == context.org.id,
                    ProviderCredential.status == "active",
                )
                .order_by(ProviderCredential.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    choices: dict[str, ProviderOption] = {}
    for credential in rows:
        if credential.workspace_id is not None and credential.workspace_id != workspace_id:
            continue
        if credential.provider in choices:
            continue
        spec = get_spec(credential.provider)
        if not is_chat_spec(spec):
            continue
        models = list(spec.models)
        choices[credential.provider] = ProviderOption(
            provider=spec.name,
            label=spec.label,
            credential_id=credential.id,
            models=models,
            default_model=spec.default_model,
            source="workspace" if credential.workspace_id else "org",
        )

    for local_name in ("ollama", "lmstudio", "llamacpp"):
        if local_name not in choices:
            spec = get_spec(local_name)
            choices[local_name] = ProviderOption(
                provider=spec.name,
                label=spec.label,
                credential_id=None,
                models=list(spec.models),
                default_model=settings.default_model if local_name == "ollama" else spec.default_model,
                source="local",
            )
    return list(choices.values())


@router.post("", response_model=ProviderCredentialOut, status_code=201)
async def create_credential(
    payload: ProviderCredentialCreate,
    context: ContextDep,
    session: SessionDep,
    settings: SettingsDep,
    _csrf: Annotated[None, Depends(require_csrf)],
) -> ProviderCredential:
    context.require_role("owner", "admin", "member")
    spec = get_spec(payload.provider)

    if spec.requires_key and not (payload.api_key or "").strip():
        raise AppError(400, "provider_key_required", f"{spec.label} requires an API key.")
    if payload.workspace_id is not None:
        await get_workspace(session, context.org.id, payload.workspace_id)

    base_url: str | None = None
    if spec.name == "ollama":
        base_url = None
    elif spec.name == "bedrock":
        region = (payload.base_url or "").strip() or settings.bedrock_region
        if not re.fullmatch(r"[a-z]{2}-[a-z]+-\d+", region):
            raise AppError(400, "invalid_region", "Enter an AWS region such as us-east-1 or eu-west-1.")
        base_url = region
    else:
        effective_base = (payload.base_url or spec.default_base_url).strip().rstrip("/")
        if not effective_base:
            raise AppError(400, "base_url_required", f"{spec.label} needs a base URL.")
        await validate_outbound_base_url(
            effective_base,
            allow_private=settings.allow_private_provider_urls,
            allow_http=not settings.is_production,
        )
        base_url = effective_base

    api_key = (payload.api_key or "").strip() or None
    if spec.kind == "embeddings":
        try:
            await validate_embedding_credential(spec.name, api_key, base_url, settings)
        except AppError as exc:
            raise AppError(400, "provider_validation_failed", exc.message) from exc
    else:
        try:
            adapter = build_provider(spec.name, api_key, base_url, settings)
        except AppError as exc:
            raise AppError(400, "provider_validation_failed", exc.message) from exc
        try:
            await adapter.validate_key()
        except AppError as exc:
            raise AppError(400, "provider_validation_failed", exc.message) from exc

    ciphertext = SecretBox(settings.master_key_bytes).encrypt(
        api_key or "", org_id=str(context.org.id), provider=spec.name
    )
    credential = ProviderCredential(
        org_id=context.org.id,
        workspace_id=payload.workspace_id,
        provider=spec.name,
        label=payload.label.strip() or "Default",
        ciphertext=ciphertext,
        key_hint=mask_secret(api_key) if api_key else "local",
        base_url=base_url,
        status="active",
        last_validated_at=utcnow(),
        created_by=context.user.id,
    )
    session.add(credential)
    record_audit(
        session,
        action="provider.create",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="provider_credential",
        target_id=str(credential.id),
        meta={"provider": spec.name, "workspace_id": str(payload.workspace_id) if payload.workspace_id else None},
    )
    await session.commit()
    await session.refresh(credential)
    return credential


@router.post("/{credential_id}/validate", response_model=ProviderValidationOut)
async def validate_credential(
    credential_id: uuid.UUID,
    context: ContextDep,
    session: SessionDep,
    settings: SettingsDep,
    _csrf: Annotated[None, Depends(require_csrf)],
) -> ProviderValidationOut:
    credential = await _get_credential(session, context, credential_id)
    api_key = SecretBox(settings.master_key_bytes).decrypt(
        credential.ciphertext, org_id=str(context.org.id), provider=credential.provider
    )
    spec = get_spec(credential.provider)
    try:
        if spec.kind == "embeddings":
            model_used = await validate_embedding_credential(
                spec.name, api_key or None, credential.base_url, settings
            )
            models = [model_used]
        else:
            adapter = build_provider(spec.name, api_key or None, credential.base_url, settings)
            await adapter.validate_key()
            models = [model.id for model in await adapter.list_models()]
    except AppError as exc:
        credential.status = "invalid"
        await session.commit()
        raise AppError(400, "provider_validation_failed", exc.message) from exc
    credential.status = "active"
    credential.last_validated_at = utcnow()
    record_audit(
        session,
        action="provider.validate",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="provider_credential",
        target_id=str(credential.id),
    )
    await session.commit()
    return ProviderValidationOut(ok=True, message="Credential is valid.", models=models)


@router.delete("/{credential_id}", status_code=204)
async def delete_credential(
    credential_id: uuid.UUID,
    context: ContextDep,
    session: SessionDep,
    _csrf: Annotated[None, Depends(require_csrf)],
) -> Response:
    credential = await _get_credential(session, context, credential_id)
    await session.delete(credential)
    record_audit(
        session,
        action="provider.delete",
        org_id=context.org.id,
        actor_id=context.user.id,
        target_type="provider_credential",
        target_id=str(credential_id),
        meta={"provider": credential.provider},
    )
    await session.commit()
    return Response(status_code=204)


async def _get_credential(
    session: SessionDep, context: ContextDep, credential_id: uuid.UUID
) -> ProviderCredential:
    credential = (
        await session.execute(
            select(ProviderCredential).where(
                ProviderCredential.id == credential_id,
                ProviderCredential.org_id == context.org.id,
            )
        )
    ).scalar_one_or_none()
    if credential is None:
        raise NotFoundError("Provider credential not found.")
    if credential.created_by != context.user.id and not context.can_admin:
        raise ForbiddenError("Only the creator or an admin can manage this credential.")
    return credential
