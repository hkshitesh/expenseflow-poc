"""Pydantic v2 request/response models for ExpenseFlow.

API field names are the *submission* names (``amount_minor``, ``currency``);
these map onto the ORM columns ``amount_original_minor`` / ``currency_original``
(see ARCHITECTURE.md §1). Money is always integer minor units — never float.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models import Status

# Re-exported so routes can validate ``?status=`` without importing the ORM enum.
StatusEnum = Status


class ExpenseCreate(BaseModel):
    """Request body for ``POST /expenses``.

    ``amount_minor`` is the submitted amount in the original currency's minor
    units and must be positive; ``currency`` is a 3-letter ISO-4217 code.
    """

    amount_minor: int = Field(..., description="Submitted amount in minor units (>0).")
    currency: str = Field(..., description="3-letter ISO-4217 code, e.g. 'USD'.")
    description: str | None = Field(default=None, description="Optional free-text memo.")
    category: str | None = Field(default=None, description="Optional tag, e.g. 'travel'.")
    submitted_by: str | None = Field(
        default=None, description="Identifier of the submitter."
    )

    @field_validator("amount_minor")
    @classmethod
    def _amount_must_be_positive(cls, v: int) -> int:
        """Reject zero/negative amounts — a stored expense is always > 0."""
        if v <= 0:
            raise ValueError("amount_minor must be a positive integer")
        return v

    @field_validator("currency")
    @classmethod
    def _currency_must_be_three_letters(cls, v: str) -> str:
        """Normalise to upper-case and require exactly three ASCII letters."""
        code = v.strip().upper()
        if len(code) != 3 or not code.isalpha() or not code.isascii():
            raise ValueError("currency must be a 3-letter ISO-4217 code")
        return code


class RejectRequest(BaseModel):
    """Optional body for ``POST /expenses/{id}/reject`` — an audit reason."""

    reason: str | None = Field(default=None, description="Why the expense was rejected.")


class ExpenseOut(BaseModel):
    """Response body for every expense-returning endpoint.

    Built directly from an :class:`~app.models.Expense` ORM instance
    (``from_attributes=True``). Carries the full row plus the constant
    ``base_currency`` ('INR'), per ARCHITECTURE.md §2.
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    amount_original_minor: int
    currency_original: str
    amount_base_minor: int
    base_currency: str = "INR"
    fx_rate_ppm: int
    fx_rate_at: str
    status: Status
    description: str | None = None
    category: str | None = None
    reject_reason: str | None = None
    created_at: str
    decided_at: str | None = None
