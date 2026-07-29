"""ORM models for ExpenseFlow.

Defines the :class:`Expense` model and the :class:`Status` enum. Column names,
types, and constraints follow ``docs/ARCHITECTURE.md`` §1. Money is stored only
as integer minor units (paise); timestamps are ISO-8601 strings.
"""

from __future__ import annotations

import enum
from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class Status(str, enum.Enum):
    """Lifecycle states for an expense. PENDING is the initial state;
    APPROVED and REJECTED are terminal (see ARCHITECTURE.md §4.B)."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


def _utcnow_iso() -> str:
    """Return the current UTC time as an ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()


class Expense(Base):
    """A submitted expense and its approval state.

    ``amount_original_minor`` holds the submitted amount (API field
    ``amount_minor``) in the original currency's minor units;
    ``amount_base_minor`` holds the amount normalised to INR paise on write.
    Both are integers — never float.
    """

    __tablename__ = "expenses"
    __table_args__ = (
        CheckConstraint("amount_original_minor > 0", name="ck_amount_original_positive"),
        CheckConstraint("amount_base_minor > 0", name="ck_amount_base_positive"),
        CheckConstraint("length(currency_original) = 3", name="ck_currency_len"),
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected')", name="ck_status_valid"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # Original submitted amount, in the original currency's minor units.
    amount_original_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    # ISO-4217 code of the submitted currency, e.g. "USD".
    currency_original: Mapped[str] = mapped_column(String(3), nullable=False)

    # Normalised amount in INR paise. NOT NULL — never persisted without a real
    # base amount (ARCHITECTURE.md §4.A, fail-closed on FX outage).
    amount_base_minor: Mapped[int] = mapped_column(Integer, nullable=False)

    # The FX rate actually applied, as parts-per-million (rate * 1_000_000).
    fx_rate_ppm: Mapped[int] = mapped_column(Integer, nullable=False)
    # ISO-8601 timestamp of when the rate was fetched.
    fx_rate_at: Mapped[str] = mapped_column(String, nullable=False)

    # State machine value; guarded by the ck_status_valid CHECK constraint.
    status: Mapped[str] = mapped_column(
        String,
        nullable=False,
        default=Status.PENDING.value,
        server_default=Status.PENDING.value,
    )

    description: Mapped[str | None] = mapped_column(String, nullable=True)
    category: Mapped[str | None] = mapped_column(String, nullable=True)
    # Populated only on reject.
    reject_reason: Mapped[str | None] = mapped_column(String, nullable=True)

    # Submission time; defaults to now (UTC, ISO-8601).
    created_at: Mapped[str] = mapped_column(
        String, nullable=False, default=_utcnow_iso
    )
    # Set exactly once, when approved or rejected. NULL while pending.
    decided_at: Mapped[str | None] = mapped_column(String, nullable=True)

    def __repr__(self) -> str:
        return (
            f"<Expense id={self.id} status={self.status!r} "
            f"amount_base_minor={self.amount_base_minor}>"
        )
