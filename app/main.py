"""ExpenseFlow application entry point.

Creates the FastAPI app, initialises the database on startup, and mounts the
expenses router. Run with ``python -m uvicorn app.main:app --reload``.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI

from app.db import init_db
from app.routes import reports_router, router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Create database tables before the app starts serving requests."""
    init_db()
    yield


app = FastAPI(
    title="ExpenseFlow API",
    description="Submit, convert, and approve/reject expenses. PoC.",
    version="0.1.0",
    lifespan=lifespan,
)
app.include_router(router)
app.include_router(reports_router)
