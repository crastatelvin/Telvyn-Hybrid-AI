"""Request and response schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=128)
    name: str = Field(min_length=1, max_length=120)
    org_name: str | None = Field(default=None, max_length=120)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    email: str
    name: str
    is_superadmin: bool


class OrgOut(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    role: str


class MeResponse(BaseModel):
    user: UserOut
    orgs: list[OrgOut]
    active_org_id: uuid.UUID


class WorkspaceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    org_id: uuid.UUID
    name: str
    slug: str
    created_at: datetime


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name cannot be blank")
        return value


class WorkspaceUpdate(WorkspaceCreate):
    pass


class ConversationSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    workspace_id: uuid.UUID
    title: str
    created_at: datetime
    updated_at: datetime


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    role: str
    content: str
    citations: list[dict[str, Any]] | None = None
    usage: dict[str, Any] | None = None
    created_at: datetime


class ConversationDetail(ConversationSummary):
    messages: list[MessageOut]


class ConversationCreate(BaseModel):
    title: str | None = Field(default=None, max_length=160)


class ConversationUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=160)

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("title cannot be blank")
        return value


class ChatRequest(BaseModel):
    content: str = Field(min_length=1, max_length=32000)
    provider: str | None = Field(default=None, max_length=40)
    model: str | None = Field(default=None, max_length=160)
    use_knowledge: bool = True

    @field_validator("content")
    @classmethod
    def strip_content(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("message cannot be blank")
        return value


class ProviderCatalogItem(BaseModel):
    name: str
    label: str
    kind: str
    requires_key: bool
    default_base_url: str
    docs_url: str
    models: list[str]
    default_model: str
    configured: bool = False


class ProviderCredentialCreate(BaseModel):
    provider: str = Field(min_length=1, max_length=40)
    api_key: str | None = Field(default=None, max_length=4096)
    base_url: str | None = Field(default=None, max_length=300)
    label: str = Field(default="Default", max_length=120)
    workspace_id: uuid.UUID | None = None


class ProviderCredentialOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    provider: str
    label: str
    key_hint: str
    base_url: str | None
    status: str
    workspace_id: uuid.UUID | None
    last_validated_at: datetime | None
    created_at: datetime


class ProviderValidationOut(BaseModel):
    ok: bool
    message: str
    models: list[str] = Field(default_factory=list)


class ProviderOption(BaseModel):
    provider: str
    label: str
    credential_id: uuid.UUID | None
    models: list[str]
    default_model: str
    source: Literal["workspace", "org", "local"]


class UsageDay(BaseModel):
    day: str
    requests: int
    input_tokens: int
    output_tokens: int


class UsageSummary(BaseModel):
    requests: int
    input_tokens: int
    output_tokens: int
    estimated_requests: int
    by_day: list[UsageDay]
    by_provider: dict[str, int]


class AuditEntry(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    actor_id: uuid.UUID | None
    action: str
    target_type: str | None
    target_id: str | None
    meta: dict[str, Any] | None
    ip: str | None
    created_at: datetime


class AuditPage(BaseModel):
    items: list[AuditEntry]
    total: int
    limit: int
    offset: int


class Page(BaseModel):
    items: list[Any]
    total: int
    limit: int
    offset: int


class CitationOut(BaseModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    heading_path: list[str] = Field(default_factory=list)
    page: int | None = None
    section: str | None = None
    snippet: str
    score: float
    source_uri: str | None = None
    vector_rank: int | None = None
    fts_rank: int | None = None


class DocumentVersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    document_id: uuid.UUID
    version: int
    sha256: str
    content_type: str | None
    size_bytes: int
    parser: str | None
    embedding_model: str | None
    chunk_count: int
    status: str
    error: str | None
    created_at: datetime
    indexed_at: datetime | None


class DocumentOut(BaseModel):
    id: uuid.UUID
    org_id: uuid.UUID
    workspace_id: uuid.UUID
    title: str
    source_type: str
    uri: str | None
    sha256: str
    status: str
    current_version: int
    chunk_count: int
    version_count: int
    error: str | None = None
    scan_findings: dict[str, int] = Field(default_factory=dict)
    deduplicated: bool = False
    created_at: datetime
    updated_at: datetime


class DocumentDetailOut(DocumentOut):
    versions: list[DocumentVersionOut] = Field(default_factory=list)


class UrlIngestRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2000)
    title: str | None = Field(default=None, max_length=300)


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    limit: int = Field(default=6, ge=1, le=20)


class SearchResponse(BaseModel):
    query: str
    results: list[CitationOut]
