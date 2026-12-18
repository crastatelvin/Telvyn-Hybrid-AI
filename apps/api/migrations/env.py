"""Alembic environment.

The database URL comes from the same settings object the API uses, so
migrations and runtime never disagree about the target database.
"""

from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool, text
from sqlalchemy.ext.asyncio import async_engine_from_config

from app import models  # noqa: F401 - registers all tables on Base.metadata
from app.config import Settings
from app.db import Base, asyncpg_url

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata
settings = Settings()
# Migrations may run as the owner/admin while the API runs as a limited role.
database_url = asyncpg_url(settings.migration_database_url or settings.database_url)
config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))


def run_migrations_offline() -> None:
    context.configure(
        url=database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=True,
    )
    # The system flag is scoped to this trusted migration connection, never to
    # request-scoped application connections. It must be set inside Alembic's
    # transaction so the migration transaction is committed as a unit.
    with context.begin_transaction():
        if connection.dialect.name == "postgresql":
            connection.execute(text("SET telvyn.system = 'on'"))
        context.run_migrations()


async def run_async_migrations() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
