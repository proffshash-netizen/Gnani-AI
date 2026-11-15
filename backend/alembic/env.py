"""
Alembic environment configuration for LUGIA.

Reads the database URL from app.config.settings (which in turn reads it from
the DATABASE_URL environment variable / .env file).
No credentials are hard-coded here.
Dynamically adapts async MySQL/aiomysql driver to sync PyMySQL driver for Alembic.
"""
from __future__ import annotations

import re
from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

from alembic import context

# ---------------------------------------------------------------------------
# Alembic config object
# ---------------------------------------------------------------------------
config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# ---------------------------------------------------------------------------
# Inject the DATABASE_URL from our settings so we don't duplicate it in
# alembic.ini.
# Replace async MySQL driver (+aiomysql) with synchronous (+pymysql)
# for Alembic's synchronous migration engine.
# ---------------------------------------------------------------------------
from app.config import settings  # noqa: E402
from app.database import Base  # noqa: E402
import app.models  # noqa: F401

_async_url: str = settings.database_url
# Adapt async dialect to sync dialect for Alembic runner
_sync_url = re.sub(r"\+aiomysql", "+pymysql", _async_url, count=1)
_sync_url = re.sub(r"\+asyncpg", "+psycopg2", _sync_url, count=1)
config.set_main_option("sqlalchemy.url", _sync_url)

target_metadata = Base.metadata

# ---------------------------------------------------------------------------
# Migration runners
# ---------------------------------------------------------------------------

def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode (generates SQL without connecting)."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode (connects to the database directly)."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
