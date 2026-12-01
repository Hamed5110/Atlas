"""Alembic migration environment.

DATABASE URL only — never construct full production Settings here.
Research: migrations must not fail on unrelated validators (e.g. MCP API key).
Installer S06 E304 was caused by get_settings() requiring AIRFARE_MCP_API_KEY.
"""

from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from airfare_management.infrastructure import schema as operational_schema
from airfare_management.infrastructure.database import Base

_ = operational_schema


def _migration_database_url() -> str:
    """Resolve SQLAlchemy URL without validating the full Settings model."""
    url = (os.environ.get("AIRFARE_DATABASE_URL") or "").strip()
    if url:
        return url
    # Fallback for developer `alembic upgrade` with a complete .env on disk.
    try:
        from airfare_management.config import get_settings

        return get_settings().database_url
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            "AIRFARE_DATABASE_URL is not set and Settings() could not load. "
            "Export AIRFARE_DATABASE_URL or fix .env before running migrations."
        ) from exc


config = context.config
config.set_main_option("sqlalchemy.url", _migration_database_url().replace("%", "%%"))
if config.config_file_name:
    fileConfig(config.config_file_name)
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Run migrations without creating an Engine."""
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations with a pooled connection."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
