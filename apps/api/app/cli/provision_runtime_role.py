"""Provision the limited runtime database role used by the API and worker.

Fly runs ``alembic upgrade head`` and this script as the release command. The
owner/admin URL is ``MIGRATION_DATABASE_URL``; ``DATABASE_URL`` is the runtime
URL used by the API and worker and must name a different, non-owner role. This
module creates or alters that role without superuser/BYPASSRLS privileges,
grants DML on the current schema, and sets default privileges so future
migrations remain accessible without re-provisioning.

The release command must be::

    alembic upgrade head && python -m app.cli.provision_runtime_role

Row-level security only constrains non-owners, so sharing one owner role between
migrations and the API would silently remove that guarantee.
"""

from __future__ import annotations

import asyncio
import os
import sys

import asyncpg
from sqlalchemy.engine import make_url

from app.db import asyncpg_url


def _dsn(url) -> str:
    """Return a libpq-style DSN that asyncpg accepts (generic postgresql://).

    Rewrites libpq-only options (``sslmode``/``channel_binding``) that asyncpg
    rejects, then selects the plain ``postgresql`` scheme asyncpg wants.
    """
    normalized = asyncpg_url(url.render_as_string(hide_password=False))
    return make_url(normalized).set(drivername="postgresql").render_as_string(hide_password=False)


async def _formatted(conn: asyncpg.Connection, template: str, *args: object) -> None:
    """Build a statement with server-side identifier/literal quoting."""
    placeholders = ", ".join(f"CAST(${i} AS text)" for i in range(2, len(args) + 2))
    statement = await conn.fetchval(f"SELECT format(CAST($1 AS text), {placeholders})", template, *args)
    await conn.execute(statement)


async def provision() -> int:
    try:
        runtime_url = make_url(os.environ["DATABASE_URL"])
        owner_url = make_url(os.environ["MIGRATION_DATABASE_URL"])
    except KeyError as exc:
        print(f"error: missing environment variable {exc.args[0]}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - malformed URLs
        print(f"error: invalid database URL: {exc}", file=sys.stderr)
        return 1

    if not runtime_url.drivername.startswith("postgresql") or not owner_url.drivername.startswith("postgresql"):
        print("error: DATABASE_URL and MIGRATION_DATABASE_URL must use PostgreSQL", file=sys.stderr)
        return 1
    if runtime_url.username == owner_url.username:
        print(
            "error: DATABASE_URL and MIGRATION_DATABASE_URL use the same role; "
            "refusing to run the API as the table owner",
            file=sys.stderr,
        )
        return 1
    if runtime_url.database != owner_url.database:
        print(
            "error: DATABASE_URL and MIGRATION_DATABASE_URL target different databases",
            file=sys.stderr,
        )
        return 1
    if (runtime_url.host, runtime_url.port) != (owner_url.host, owner_url.port):
        print(
            "error: DATABASE_URL and MIGRATION_DATABASE_URL point at different hosts",
            file=sys.stderr,
        )
        return 1

    role = runtime_url.username
    password = runtime_url.password
    database = runtime_url.database
    if not role or not password or not database:
        print("error: DATABASE_URL must include a role, password, and database", file=sys.stderr)
        return 1

    conn = await asyncpg.connect(_dsn(owner_url))
    try:
        exists = await conn.fetchrow(
            "SELECT rolsuper, rolbypassrls, rolcreatedb, rolcreaterole FROM pg_roles WHERE rolname = $1",
            role,
        )
        if exists is None:
            await _formatted(
                conn,
                "CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS",
                role,
            )
        else:
            # Non-owners cannot revoke the SUPERUSER/BYPASSRLS bits (and in
            # general only superusers may change them), so refuse instead of
            # pretending the role is hardened. CREATEDB/CREATEROLE are also
            # refused: the runtime role must stay least-privileged.
            if exists["rolsuper"] or exists["rolbypassrls"] or exists["rolcreatedb"] or exists["rolcreaterole"]:
                print(
                    f"error: runtime role {role!r} already has elevated privileges "
                    "(SUPERUSER/BYPASSRLS/CREATEDB/CREATEROLE); drop it and re-run",
                    file=sys.stderr,
                )
                return 1
        # Password-only ALTER works for a non-owner; setting the security
        # attributes again would require superuser even when they are already off.
        await _formatted(conn, "ALTER ROLE %I LOGIN PASSWORD %L", role, password)
        await _formatted(conn, "GRANT CONNECT ON DATABASE %I TO %I", database, role)
        await _formatted(conn, "GRANT USAGE ON SCHEMA public TO %I", role)
        await _formatted(
            conn,
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO %I",
            role,
        )
        await _formatted(
            conn,
            "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO %I",
            role,
        )
        # Future migrations create objects as this connection's user; grant the
        # runtime role by default so new tables/sequences work without
        # re-provisioning.
        await _formatted(
            conn,
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO %I",
            role,
        )
        await _formatted(
            conn,
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO %I",
            role,
        )

        restricted = await conn.fetchval(
            "SELECT NOT rolsuper AND NOT rolbypassrls FROM pg_roles WHERE rolname = $1",
            role,
        )
        owns_table = await conn.fetchval(
            "SELECT EXISTS ("
            " SELECT 1 FROM pg_class c "
            " JOIN pg_namespace n ON n.oid = c.relnamespace "
            " WHERE n.nspname = 'public' "
            " AND c.relkind IN ('r', 'p') "
            " AND c.relowner = (SELECT oid FROM pg_roles WHERE rolname = $1)"
            ")",
            role,
        )
        if not restricted:
            print(
                f"error: runtime role {role!r} is a superuser or has BYPASSRLS",
                file=sys.stderr,
            )
            return 1
        if owns_table:
            print(
                f"error: runtime role {role!r} owns tables; RLS would not constrain it",
                file=sys.stderr,
            )
            return 1
    finally:
        await conn.close()

    print(f"provisioned runtime role {role!r} on database {database!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(provision()))
