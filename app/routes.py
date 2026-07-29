"""HTTP routes for ExpenseFlow.

The five endpoints from ARCHITECTURE.md §2: submit, list, get-one, approve,
reject. Conversion to the INR base amount happens on write; for now it is a
1:1 stub (see the TODO in ``create_expense``) until the FX helper lands.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status as http_status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Expense, Status, _utcnow_iso
from app.schemas import ExpenseCreate, ExpenseOut, RejectRequest

router = APIRouter(prefix="/expenses", tags=["expenses"])


@router.post("", response_model=ExpenseOut, status_code=http_status.HTTP_201_CREATED)
def create_expense(payload: ExpenseCreate, db: Session = Depends(get_db)) -> Expense:
    """Submit an expense.

    Normalises the amount to the INR base on write and stores the row in the
    initial ``pending`` state. Returns **201** with the created expense.
    """
    # TODO(FX): replace this 1:1 stub with the real conversion —
    #   fetch the rate for payload.currency, then
    #   amount_base_minor = round(amount_original_minor * fx_rate_ppm / 1_000_000).
    # On FX outage this handler must return 503 and persist nothing (ARCHITECTURE §4.A).
    amount_base_minor = payload.amount_minor
    fx_rate_ppm = 1_000_000  # 1.0 rate while the FX call is stubbed out.

    expense = Expense(
        amount_original_minor=payload.amount_minor,
        currency_original=payload.currency,
        amount_base_minor=amount_base_minor,
        fx_rate_ppm=fx_rate_ppm,
        fx_rate_at=_utcnow_iso(),
        status=Status.PENDING.value,
        description=payload.description,
        category=payload.category,
    )
    db.add(expense)
    db.commit()
    db.refresh(expense)
    return expense


@router.get("", response_model=list[ExpenseOut])
def list_expenses(
    status: Status | None = None,
    category: str | None = None,
    db: Session = Depends(get_db),
) -> list[Expense]:
    """List expenses, newest first.

    Optional ``status`` and ``category`` query parameters filter the result.
    """
    stmt = select(Expense).order_by(Expense.id.desc())
    if status is not None:
        stmt = stmt.where(Expense.status == status.value)
    if category is not None:
        stmt = stmt.where(Expense.category == category)
    return list(db.scalars(stmt).all())


@router.get("/{expense_id}", response_model=ExpenseOut)
def get_expense(expense_id: int, db: Session = Depends(get_db)) -> Expense:
    """Fetch a single expense by id. Returns **404** if it does not exist."""
    expense = db.get(Expense, expense_id)
    if expense is None:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND, detail="expense not found"
        )
    return expense


@router.post("/{expense_id}/approve", response_model=ExpenseOut)
def approve_expense(expense_id: int, db: Session = Depends(get_db)) -> Expense:
    """Approve a pending expense.

    Terminal state machine (ARCHITECTURE §4.B): **404** if unknown, **409** if
    already decided, otherwise **200** with the approved expense.
    """
    return _decide(db, expense_id, Status.APPROVED)


@router.post("/{expense_id}/reject", response_model=ExpenseOut)
def reject_expense(
    expense_id: int,
    payload: RejectRequest | None = None,
    db: Session = Depends(get_db),
) -> Expense:
    """Reject a pending expense, optionally recording a reason.

    Same terminal state machine as approve: **404** unknown, **409** already
    decided, otherwise **200** with the rejected expense.
    """
    reason = payload.reason if payload is not None else None
    return _decide(db, expense_id, Status.REJECTED, reject_reason=reason)


def _decide(
    db: Session,
    expense_id: int,
    target: Status,
    reject_reason: str | None = None,
) -> Expense:
    """Atomically transition a PENDING expense to a terminal state.

    Uses a conditional ``UPDATE ... WHERE status='pending'`` so concurrent
    decisions can't both win (ARCHITECTURE §4.B). ``rowcount == 1`` means this
    call made the transition; ``0`` means the row is missing (**404**) or was
    already decided (**409**).
    """
    now = _utcnow_iso()
    values: dict[str, object] = {"status": target.value, "decided_at": now}
    if target is Status.REJECTED:
        values["reject_reason"] = reject_reason

    result = db.execute(
        update(Expense)
        .where(Expense.id == expense_id, Expense.status == Status.PENDING.value)
        .values(**values)
    )

    if result.rowcount == 0:
        # Lost the transition: distinguish "missing" from "already decided".
        exists = db.get(Expense, expense_id)
        if exists is None:
            db.rollback()
            raise HTTPException(
                status_code=http_status.HTTP_404_NOT_FOUND, detail="expense not found"
            )
        db.rollback()
        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT, detail="expense already decided"
        )

    db.commit()
    expense = db.get(Expense, expense_id)
    assert expense is not None  # Just updated it; guaranteed present.
    return expense
