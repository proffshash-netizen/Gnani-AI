"""
Database engine and session factory.

Uses SQLAlchemy's async engine backed by aiomysql/pymysql for MySQL 8.0.
No tables are created or migrated here — use Alembic for that.

The connection URL is read exclusively from the DATABASE_URL environment
variable via app.config.settings. No credentials are hard-coded or logged.
"""
from __future__ import annotations

import logging
from typing import AsyncGenerator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import settings

logger = logging.getLogger(__name__)

# Configure engine with robust pooling, recycles, and timeout protections for MySQL
engine = create_async_engine(
    settings.database_url,
    echo=(settings.app_env == "development"),
    pool_size=10,
    max_overflow=20,
    pool_recycle=3600,  # Recycle connections after 1 hour to prevent MySQL wait_timeout drops
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    """Base class for all ORM models."""
    pass


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency that yields a database session per request."""
    async with AsyncSessionLocal() as session:
        yield session


async def check_db_health() -> bool:
    """
    Executes a safe ping on the active database connection.
    Returns True if healthy, False otherwise.
    Never logs or exposes credentials.
    """
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except Exception as exc:
        logger.error("Database health check failed: %s", type(exc).__name__)
        return False
