"""enforce row-level tenancy on PostgreSQL

Revision ID: c1e7a4f9b2d6
Revises: a7b3c9d1e2f4
Create Date: 2026-12-18 21:30:00.000000

Every tenant-owned table gets row-level security. Requests set
``telvyn.tenant_id`` (and ``telvyn.user_id``) with ``SET LOCAL`` at the start
of their transaction; rows from any other organization are invisible and
inserts for another organization are rejected. The ``telvyn.system`` bypass is
reserved for trusted server-side bootstrap (registration and migrations) and
scheduled maintenance; request-scoped code never sets it.

The app role must not be a superuser or the table owner for these policies to
apply. Deployments run migrations as the owner/admin and point the API at a
limited role with DML grants; see docs/platform/FLY_DEPLOY.md.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "c1e7a4f9b2d6"
down_revision = "a7b3c9d1e2f4"
branch_labels = None
depends_on = None


def _tenant_policy(table: str) -> str:
    return (
        f'CREATE POLICY tenant_isolation ON "{table}" '
        "USING (org_id = nullif(current_setting('telvyn.tenant_id', true), '')::uuid "
        "OR current_setting('telvyn.system', true) = 'on') "
        "WITH CHECK (org_id = nullif(current_setting('telvyn.tenant_id', true), '')::uuid "
        "OR current_setting('telvyn.system', true) = 'on')"
    )


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    # Apply the same policy to every table that carries an org_id, so a new
    # tenant model cannot be added without tenancy enforcement.
    tables = bind.execute(
        sa.text(
            "SELECT c.table_name "
            "FROM information_schema.columns c "
            "JOIN information_schema.tables t "
            "  ON t.table_name = c.table_name AND t.table_schema = 'public' "
            "WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE' "
            "  AND c.column_name = 'org_id' AND c.table_name <> 'memberships'"
        )
    ).scalars().all()

    for table in tables:
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
        op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
        op.execute(f'DROP POLICY IF EXISTS tenant_isolation ON "{table}"')
        op.execute(_tenant_policy(table))

    # ``orgs`` keys the tenant on ``id`` and also has to be listable through a
    # user's memberships so the UI can switch organizations.
    op.execute('ALTER TABLE "orgs" ENABLE ROW LEVEL SECURITY')
    op.execute('ALTER TABLE "orgs" FORCE ROW LEVEL SECURITY')
    op.execute('DROP POLICY IF EXISTS orgs_access ON "orgs"')
    op.execute(
        '''
        CREATE POLICY orgs_access ON "orgs"
          USING (
            id = nullif(current_setting('telvyn.tenant_id', true), '')::uuid
            OR id IN (
              SELECT m.org_id FROM memberships m
              WHERE m.user_id = nullif(current_setting('telvyn.user_id', true), '')::uuid
            )
            OR current_setting('telvyn.system', true) = 'on'
          )
          WITH CHECK (
            id = nullif(current_setting('telvyn.tenant_id', true), '')::uuid
            OR current_setting('telvyn.system', true) = 'on'
          )
        '''
    )

    # Memberships need one extra read path: a user must be able to see their own
    # memberships to choose an organization before a tenant is selected. Writes
    # stay scoped to the active organization.
    op.execute('ALTER TABLE "memberships" ENABLE ROW LEVEL SECURITY')
    op.execute('ALTER TABLE "memberships" FORCE ROW LEVEL SECURITY')
    for name in (
        "memberships_read",
        "memberships_write",
        "memberships_update",
        "memberships_delete",
    ):
        op.execute(f'DROP POLICY IF EXISTS {name} ON "memberships"')
    op.execute(
        '''
        CREATE POLICY memberships_read ON "memberships" FOR SELECT
        USING (
          user_id = nullif(current_setting('telvyn.user_id', true), '')::uuid
          OR org_id = nullif(current_setting('telvyn.tenant_id', true), '')::uuid
          OR current_setting('telvyn.system', true) = 'on'
        )
        '''
    )
    op.execute(
        '''
        CREATE POLICY memberships_write ON "memberships" FOR INSERT
        WITH CHECK (
          org_id = nullif(current_setting('telvyn.tenant_id', true), '')::uuid
          OR current_setting('telvyn.system', true) = 'on'
        )
        '''
    )
    op.execute(
        '''
        CREATE POLICY memberships_update ON "memberships" FOR UPDATE
        USING (
          org_id = nullif(current_setting('telvyn.tenant_id', true), '')::uuid
          OR current_setting('telvyn.system', true) = 'on'
        )
        WITH CHECK (
          org_id = nullif(current_setting('telvyn.tenant_id', true), '')::uuid
          OR current_setting('telvyn.system', true) = 'on'
        )
        '''
    )
    op.execute(
        '''
        CREATE POLICY memberships_delete ON "memberships" FOR DELETE
        USING (
          org_id = nullif(current_setting('telvyn.tenant_id', true), '')::uuid
          OR current_setting('telvyn.system', true) = 'on'
        )
        '''
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    tables = bind.execute(
        sa.text(
            "SELECT c.relname FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'r' AND c.relrowsecurity"
        )
    ).scalars().all()
    for table in tables:
        op.execute(f'ALTER TABLE "{table}" DISABLE ROW LEVEL SECURITY')
        for name in (
            "tenant_isolation",
            "orgs_access",
            "memberships_read",
            "memberships_write",
            "memberships_update",
            "memberships_delete",
        ):
            op.execute(f'DROP POLICY IF EXISTS {name} ON "{table}"')