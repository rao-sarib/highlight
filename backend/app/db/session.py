"""
Database engine and session dependency for FastAPI.

Uses SQLModel's Session (which wraps SQLAlchemy's Session) so that
SQLModel table models work seamlessly with FastAPI's Depends().
"""

from collections.abc import Generator

from sqlmodel import Session, create_engine

from app.core.config import settings

# ── Engine ────────────────────────────────────────────────
# pool_pre_ping keeps connections healthy after DB restarts.
#
# The pool is capped deliberately. SQLAlchemy's defaults (pool_size=5,
# max_overflow=10) allow 15 connections per process, and this application runs
# two of them — the API and the Temporal worker. Temporal's own server opens a
# further pool against the same PostgreSQL instance for each of its two stores.
# Left at the defaults that totals around 70 connections, which exhausted a
# server configured for fewer and produced "sorry, too many clients already"
# for every caller, including psql.
#
# Ten per process keeps the application's worst case at twenty and leaves room
# for Temporal and for an administrator to get a session when something is
# wrong. Raise POOL_SIZE only alongside the server's max_connections.
engine = create_engine(
    settings.DATABASE_URL,
    echo=False,
    pool_pre_ping=True,
    pool_size=5,
    max_overflow=5,
    # Recycle below any idle timeout a proxy or the server might impose, so a
    # long-idle worker does not hand out a connection the server already closed.
    pool_recycle=1800,
)


# ── Dependency ────────────────────────────────────────────
def get_db() -> Generator[Session, None, None]:
    """Yield a SQLModel session and guarantee it is closed afterwards."""
    with Session(engine) as session:
        yield session
