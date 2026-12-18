"""Golden-set retrieval evaluation (subset that runs in CI).

Each case seeds three documents through the real upload path and asserts the
expected document is retrieved in the top results for a natural-language
question. This is the small CI subset from the plan; a larger nightly
golden set remains future work.
"""

from __future__ import annotations

import pytest

from tests.conftest import csrf_headers, register

DOCUMENTS: dict[str, bytes] = {
    "runbook.md": b"""# Operations Runbook

## Migrations

Run `alembic upgrade head` before starting a new API image so the schema
matches the code. The Postgres migration creates the pgvector extension.

## Backups

Postgres is dumped nightly with pg_dump and the archive is encrypted with
age before it leaves the host. Restore drills run monthly.
""",
    "billing.md": b"""# Billing and Usage

## Charges

Telvyn is self-hosted and free. There is no platform billing and no markup:
users supply their own provider keys (BYOK) and pay providers directly.

## Usage tracking

Every provider call records input and output tokens per workspace in the
usage dashboard. Estimated counts are labelled when a provider does not
report exact token usage.
""",
    "security.md": b"""# Security Model

## Sessions

Passwords use Argon2id. Session tokens are random, stored only as SHA-256
hashes, expire after the configured TTL, and are revoked on logout.

## Master key

TELVYN_MASTER_KEY wraps encrypted provider credentials. Losing it makes
stored BYOK keys unrecoverable, so it is backed up separately from the
database and rotated only with a re-encryption migration.
""",
}

# (question, expected document title, required rank: 1-based worst acceptable)
GOLDEN_CASES: list[tuple[str, str, int]] = [
    ("How do I apply database migrations before deploying a new API image?", "runbook", 1),
    ("Are backups encrypted, and is there a restore drill?", "runbook", 2),
    ("Does Telvyn charge for BYOK provider keys?", "billing", 1),
    ("Where can I see token usage per workspace?", "billing", 2),
    ("How are session tokens stored and when do they expire?", "security", 1),
    ("What happens if the master key is lost?", "security", 1),
]


@pytest.mark.parametrize(("question", "expected_title", "max_rank"), GOLDEN_CASES)
async def test_golden_retrieval(client, question: str, expected_title: str, max_rank: int) -> None:
    await register(client)
    workspaces = (await client.get("/api/v1/workspaces")).json()
    workspace_id = workspaces[0]["id"]
    for filename, content in DOCUMENTS.items():
        uploaded = await client.post(
            f"/api/v1/workspaces/{workspace_id}/documents",
            files={"file": (filename, content, "text/markdown")},
            headers=csrf_headers(client),
        )
        assert uploaded.status_code == 201, uploaded.text
        assert uploaded.json()["status"] == "indexed"

    search = await client.post(
        f"/api/v1/workspaces/{workspace_id}/search",
        json={"query": question, "limit": 3},
    )
    assert search.status_code == 200, search.text
    titles = [result["document_title"] for result in search.json()["results"]]
    assert titles, "retrieval returned no results"
    assert expected_title in titles[:max_rank], (
        f"expected {expected_title!r} within rank {max_rank} for {question!r}; got {titles!r}"
    )
