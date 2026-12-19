"""Legacy migration script for Telvyn.

Migrates the pre-Telvyn-Hybrid-AI Streamlit app data into the current
Postgres-backed platform:

1. Export ``data/chat_history.json`` (Streamlit per-workspace message lists)
   to NDJSON at ``archive/legacy/chat_history_export.ndjson``.
2. Import ``knowledge/trained_fact_*.md`` as provenance-tagged documents
   (source type ``legacy``, metadata ``legacy:trained_fact``) into a target
   workspace, with hash embeddings so they are immediately retrievable.
3. Archive the legacy Streamlit app and sources read-only under
   ``archive/legacy/``.

Usage (from repo root, with the API venv active):

    TELVYN_TEST_DATABASE_URL=postgresql+asyncpg://devi@127.0.0.1:55432/telvyn_full \
    python apps/api/scripts/legacy_migrate.py \
        --org-slug demo-org \
        --workspace-slug legacy-import \
        --user-email migrator@example.com \
        --import-trained-facts \
        --archive-legacy
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import os
import shutil
from pathlib import Path

os.environ.setdefault("TELVYN_SECRET_KEY", "test-session-signing-key-that-is-long-enough-123")
os.environ.setdefault(
    "TELVYN_MASTER_KEY", base64.urlsafe_b64encode(b"m" * 32).decode("ascii")
)
os.environ.setdefault("TELVYN_ENV", "test")

from app.config import Settings  # noqa: E402
from app.db import Base, create_engine, create_sessionmaker, utcnow  # noqa: E402
from app.models import (  # noqa: E402
    Chunk,
    Document,
    DocumentVersion,
    Membership,
    Org,
    User,
    Workspace,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
LEGACY_CHAT_HISTORY = REPO_ROOT / "data" / "chat_history.json"
LEGACY_TRAINED_FACTS_DIR = REPO_ROOT / "knowledge"
ARCHIVE_DIR = REPO_ROOT / "archive" / "legacy"


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _embed_hash(text: str) -> list[float]:
    """Deterministic 768-dim hash embedding (mirrors HashEmbedder)."""
    import hashlib as _hl

    vec = []
    for i in range(768):
        h = _hl.sha256(f"{text}|{i}".encode()).digest()
        vec.append((h[i % len(h)] / 255.0) * 2.0 - 1.0)
    return vec


async def _ensure_org_user_workspace(session, org_slug, workspace_slug, user_email):
    org = (
        await session.execute(
            __import__("sqlalchemy").select(Org).where(Org.slug == org_slug)
        )
    ).scalar_one_or_none()
    if org is None:
        org = Org(name=org_slug.title(), slug=org_slug)
        session.add(org)
        await session.flush()

    user = (
        await session.execute(
            __import__("sqlalchemy").select(User).where(User.email == user_email)
        )
    ).scalar_one_or_none()
    if user is None:
        user = User(email=user_email, name=user_email, password_hash="migrated")  # noqa: S106 - migration script default
        session.add(user)
        await session.flush()

    # Ensure membership exists.
    mem = (
        await session.execute(
            __import__("sqlalchemy").select(Membership).where(
                Membership.org_id == org.id, Membership.user_id == user.id
            )
        )
    ).scalar_one_or_none()
    if mem is None:
        session.add(
            Membership(org_id=org.id, user_id=user.id, role="owner")
        )
        await session.flush()

    workspace = (
        await session.execute(
            __import__("sqlalchemy").select(Workspace).where(
                Workspace.org_id == org.id, Workspace.slug == workspace_slug
            )
        )
    ).scalar_one_or_none()
    if workspace is None:
        workspace = Workspace(
            org_id=org.id,
            name=workspace_slug.title(),
            slug=workspace_slug,
            created_by=user.id,
        )
        session.add(workspace)
        await session.flush()

    await session.commit()
    return org, user, workspace


async def export_chat_history(ndjson_path: Path) -> int:
    """Export legacy chat_history.json to NDJSON. Returns message count."""
    if not LEGACY_CHAT_HISTORY.exists():
        print(f"[legacy] no chat_history.json at {LEGACY_CHAT_HISTORY}; skipping export")
        return 0

    raw = json.loads(LEGACY_CHAT_HISTORY.read_text())
    count = 0
    ndjson_path.parent.mkdir(parents=True, exist_ok=True)
    with ndjson_path.open("w") as out:
        for workspace_name, messages in raw.items():
            for msg in messages:
                record = {
                    "exported_at": utcnow().isoformat(),
                    "workspace": workspace_name,
                    "role": msg.get("role"),
                    "content": msg.get("content", ""),
                }
                out.write(json.dumps(record, ensure_ascii=False) + "\n")
                count += 1
    print(f"[legacy] exported {count} messages to {ndjson_path}")
    return count


async def import_trained_facts(session, org, workspace, user) -> int:
    """Import knowledge/trained_fact_*.md as provenance-tagged documents."""
    fact_files = sorted(LEGACY_TRAINED_FACTS_DIR.glob("trained_fact_*.md"))
    if not fact_files:
        print(f"[legacy] no trained_fact_*.md in {LEGACY_TRAINED_FACTS_DIR}")
        return 0

    imported = 0
    for fact_file in fact_files:
        text = fact_file.read_text(encoding="utf-8")
        title = fact_file.stem.replace("_", " ").title()
        source_uri = f"legacy://trained_fact/{fact_file.name}"
        content_hash = _sha256(text)

        # Dedupe by workspace + sha256.
        existing = (
            await session.execute(
                __import__("sqlalchemy").select(Document).where(
                    Document.workspace_id == workspace.id,
                    Document.org_id == org.id,
                    Document.sha256 == content_hash,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            continue

        document = Document(
            org_id=org.id,
            workspace_id=workspace.id,
            title=title,
            source_type="legacy",
            uri=source_uri,
            object_key=f"legacy/trained_fact/{fact_file.name}",
            sha256=content_hash,
            status="indexed",
            current_version=1,
            created_by=user.id,
            meta={
                "legacy:trained_fact": True,
                "source_file": fact_file.name,
                "legacy_imported_at": utcnow().isoformat(),
            },
        )
        session.add(document)
        await session.flush()

        version = DocumentVersion(
            org_id=org.id,
            workspace_id=workspace.id,
            document_id=document.id,
            version=1,
            sha256=content_hash,
            object_key=document.object_key,
            content_type="text/markdown",
            size_bytes=len(text.encode("utf-8")),
            parser="legacy",
            embedding_model="hash",
            chunk_count=1,
            status="indexed",
            indexed_at=utcnow(),
            created_by=user.id,
            meta={"legacy:trained_fact": True},
        )
        session.add(version)
        await session.flush()

        embedding = _embed_hash(text)
        chunk = Chunk(
            org_id=org.id,
            workspace_id=workspace.id,
            document_id=document.id,
            document_version_id=version.id,
            chunk_index=0,
            content=text,
            heading_path=None,
            page=None,
            section=title,
            token_count=max(1, len(text) // 4),
            embedding=embedding,
            meta={"legacy:trained_fact": True, "source_file": fact_file.name},
            created_at=utcnow(),
        )
        session.add(chunk)
        await session.commit()
        imported += 1

    print(f"[legacy] imported {imported} trained facts into workspace '{workspace.slug}'")
    return imported


async def archive_legacy_files() -> None:
    """Move legacy Streamlit app + sources into archive/legacy/ read-only."""
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)

    candidates = [
        REPO_ROOT / "app.py",
        REPO_ROOT / "src",
        REPO_ROOT / "knowledge",
        REPO_ROOT / "memory",
        REPO_ROOT / "Dockerfile",
        REPO_ROOT / "requirements.txt",
        REPO_ROOT / "Makefile",
        REPO_ROOT / "MEMORY.md",
    ]

    for src in candidates:
        if not src.exists():
            continue
        dst = ARCHIVE_DIR / src.name
        if dst.exists():
            continue
        if src.is_dir():
            shutil.copytree(src, dst, symlinks=True)
        else:
            shutil.copy2(src, dst)
        # Make read-only.
        if dst.is_dir():
            for root, _dirs, files in os.walk(dst):
                for fn in files:
                    p = Path(root) / fn
                    p.chmod(0o444)
            dst.chmod(0o555)
        else:
            dst.chmod(0o444)
        print(f"[legacy] archived {src} -> {dst}")


async def main() -> None:
    parser = argparse.ArgumentParser(description="Legacy migration for Telvyn")
    parser.add_argument("--org-slug", default="demo-org")
    parser.add_argument("--workspace-slug", default="legacy-import")
    parser.add_argument("--user-email", default="migrator@example.com")
    parser.add_argument(
        "--import-trained-facts",
        action="store_true",
        help="Import knowledge/trained_fact_*.md as documents",
    )
    parser.add_argument(
        "--export-chat-history",
        action="store_true",
        help="Export data/chat_history.json to NDJSON",
    )
    parser.add_argument(
        "--archive-legacy",
        action="store_true",
        help="Archive legacy app/src/knowledge/ under archive/legacy/",
    )
    parser.add_argument(
        "--database-url",
        default=os.environ.get("TELVYN_TEST_DATABASE_URL"),
        help="Database URL (defaults to TELVYN_TEST_DATABASE_URL)",
    )
    args = parser.parse_args()

    if not args.database_url:
        print("[legacy] error: --database-url or TELVYN_TEST_DATABASE_URL required")
        raise SystemExit(1)

    settings = Settings(
        TELVYN_SECRET_KEY="test-session-signing-key-that-is-long-enough-123",  # noqa: S106 - migration script default
        TELVYN_MASTER_KEY=base64.urlsafe_b64encode(b"m" * 32).decode("ascii"),
        DATABASE_URL=args.database_url,
        TELVYN_ENV="test",
        TELVYN_COOKIE_SECURE=False,
        TELVYN_AUTO_CREATE_TABLES=True,
        TELVYN_RATE_LIMIT_BACKEND="memory",
        TELVYN_STORAGE_BACKEND="local",
        TELVYN_EMBEDDING_PROVIDER="hash",
    )
    engine = create_engine(settings.database_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessionmaker = create_sessionmaker(engine)

    total_exported = 0
    total_imported = 0

    async with sessionmaker() as session:
        org, user, workspace = await _ensure_org_user_workspace(
            session, args.org_slug, args.workspace_slug, args.user_email
        )

        if args.export_chat_history:
            ndjson_path = ARCHIVE_DIR / "chat_history_export.ndjson"
            total_exported = await export_chat_history(ndjson_path)

        if args.import_trained_facts:
            total_imported = await import_trained_facts(session, org, workspace, user)

    await engine.dispose()

    if args.archive_legacy:
        await archive_legacy_files()

    print(
        f"[legacy] done: exported={total_exported} messages, "
        f"imported={total_imported} trained facts"
    )


if __name__ == "__main__":
    asyncio.run(main())
