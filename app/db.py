"""Database wiring for ExpenseFlow.

Owns the SQLAlchemy engine, the session factory, the declarative ``Base`` that
models inherit from, the FastAPI ``get_db`` dependency, and ``init_db`` which
creates all tables. The database is SQLite (``expenseflow.db`` for the PoC); the
connection URL is read from the ``DATABASE_URL`` environment variable so nothing
is hardcoded.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

# Load variables from a local .env file if present. Real deployments inject the
# environment directly; load_dotenv is a no-op when the file is absent.
load_dotenv()

# Default to a file-based SQLite DB in the project root for the PoC.
DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite:///./expenseflow.db")

# check_same_thread=False is required because FastAPI serves requests from a
# thread pool while a single SQLite connection may be reused across them.
_connect_args: dict[str, object] = (
    {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
)

engine: Engine = create_engine(
    DATABASE_URL,
    connect_args=_connect_args,
    future=True,
)

# Session factory. Sessions are created per-request via the get_db dependency.
SessionLocal: sessionmaker[Session] = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    future=True,
)


class Base(DeclarativeBase):
    """Declarative base class that all ORM models inherit from."""


def get_db() -> Iterator[Session]:
    """Yield a database session for the lifetime of a single request.

    Use as a FastAPI dependency: ``db: Session = Depends(get_db)``. The session
    is always closed once the request finishes, even on error.
    """
    db: Session = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """Create all tables registered on ``Base.metadata``.

    Importing ``app.models`` here ensures every model is registered on the
    metadata before ``create_all`` runs. Safe to call repeatedly — existing
    tables are left untouched.
    """
    # Imported for its side effect of registering models on Base.metadata.
    from app import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
