"""
backend/db/session.py
=====================
WHAT: Async database engine, session factory, and initialization logic.
WHY:  This is the single place that configures the DB connection pool,
      engine settings, and provides the get_db() dependency injector
      used by FastAPI route handlers.

KEY DECISIONS:
--------------
1. ASYNC ENGINE (create_async_engine):
   Using async engine means DB operations never block the event loop.
   A synchronous DB call in an async web server would freeze all
   WebSocket connections for the duration of the query. With
   create_async_engine, the event loop continues serving WS messages
   while DB queries are awaited.

2. CONNECTION POOLING (pool_size, max_overflow):
   Each DB query needs a connection from the pool. pool_size=10 means
   we can handle 10 simultaneous DB operations. If we get 11, the 11th
   waits for a connection to free up (up to pool_timeout seconds).
   SQLite doesn't support connection pooling the same way, so we use
   StaticPool for development (single shared connection, thread-safe).

3. SESSION FACTORY (async_session_factory):
   AsyncSession is the unit-of-work pattern. All DB reads/writes
   within a single request share one session, so they're atomic.
   expire_on_commit=False means objects don't expire after commit,
   which avoids lazy-loading errors in async contexts.

4. get_db() as FastAPI Dependency:
   FastAPI's dependency injection (Depends(get_db)) automatically
   provides a session to route handlers AND ensures it's closed
   after the response, even if an exception occurs. This prevents
   connection leaks.
"""

from contextlib import asynccontextmanager
from typing import AsyncGenerator
import sys
import os

from sqlalchemy.ext.asyncio import (
    create_async_engine,
    AsyncSession,
    async_sessionmaker,
)
from sqlalchemy.pool import StaticPool
from loguru import logger

# Add parent to sys.path for imports when run as script
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import settings
from db.models import Base


def _build_engine():
    """
    Build the async SQLAlchemy engine with driver-specific settings.

    WHY SEPARATE SQLITE AND POSTGRESQL SETTINGS?
    SQLite has a different threading model: it's file-based and
    doesn't support concurrent connections by default. StaticPool
    shares a single in-memory/file connection across the whole app,
    which is appropriate for single-process development.

    PostgreSQL supports true concurrent connections, so we use a
    pool that creates new connections as needed up to pool_size.

    connect_args={"check_same_thread": False} is required for
    SQLite because asyncio's event loop may call from different
    threads. Without it, SQLite raises "ProgrammingError: SQLite
    objects created in a thread can only be used in that same thread."
    """
    db_url = settings.DATABASE_URL
    logger.info(f"Connecting to database: {db_url[:50]}...")

    if settings.DB_DRIVER == "sqlite+aiosqlite":
        # SQLite: single-connection pool for dev
        return create_async_engine(
            db_url,
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
            echo=settings.DEBUG,   # Logs every SQL query in debug mode
        )
    else:
        # PostgreSQL: real connection pool
        return create_async_engine(
            db_url,
            pool_size=10,           # Concurrent connections
            max_overflow=20,        # Extra connections under load
            pool_timeout=30,        # Seconds to wait for a connection
            pool_recycle=3600,      # Recycle connections after 1 hour
            echo=settings.DEBUG,
        )


# Module-level engine singleton
# Created once at import time, shared across all requests.
engine = _build_engine()

# Session factory: produces AsyncSession objects on demand.
# expire_on_commit=False: objects returned from queries remain
# accessible after session.commit() in async contexts.
async_session_factory = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=True,
    autocommit=False,
)


async def init_db() -> None:
    """
    Create all tables defined in models.py if they don't exist.

    WHY create_all() AND NOT ALEMBIC IN DEVELOPMENT?
    For development, create_all() is fast and simple.
    For production, alembic handles incremental migrations so
    existing data isn't lost when schema changes. Both use the
    same models.py as the source of truth.

    The checkfirst=True argument (implied by create_all) means
    existing tables are not re-created or truncated.
    """
    logger.info("Initializing database schema...")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.success("Database schema initialized.")


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """
    FastAPI dependency: yields a database session for one request.

    Usage in route handlers:
        @router.get("/data")
        async def get_data(db: AsyncSession = Depends(get_db)):
            result = await db.execute(select(TickData))

    The session is automatically closed in the finally block,
    even if the route handler raises an exception. This prevents
    connection pool exhaustion under error conditions.
    """
    async with async_session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


@asynccontextmanager
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    """
    Context manager version of get_db() for use OUTSIDE FastAPI routes.
    Used by the ingestion engine, resampler, and analytics workers
    which run as background tasks, not as request handlers.

    Usage:
        async with db_session() as db:
            db.add(TickData(...))
            await db.flush()
    """
    async with async_session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
