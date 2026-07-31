"""Streamlit front-end for the ExpenseFlow API.

A thin UI over the FastAPI service: submit a new expense, browse existing ones,
and generate LLM insights. It talks to the API over HTTP with httpx and never
touches the database directly. The API base URL is read from the ``API_BASE``
environment variable, defaulting to ``http://127.0.0.1:8000``.

Amounts are entered in major units (e.g. rupees) for convenience and converted
to the integer minor units (paise/cents) the API expects — money is never sent
as a float. Minor units are formatted back into rupees for display only.
Connection failures are caught and shown as a friendly message rather than a
stack trace.
"""

from __future__ import annotations

import os

import httpx
import streamlit as st

API_BASE = os.environ.get("API_BASE", "http://127.0.0.1:8000").rstrip("/")

# Network calls are cheap and local; a short timeout keeps the UI responsive,
# except for insights which invokes an LLM and needs longer.
_TIMEOUT = 10.0
_INSIGHTS_TIMEOUT = 60.0

_CONN_ERROR_MSG = (
    f"Could not reach the ExpenseFlow API at **{API_BASE}**. "
    "Is it running? Start it with `python -m uvicorn app.main:app --reload`."
)

# Human-friendly, colour-coded labels for the API's raw status strings.
_STATUS_LABELS = {
    "pending": "🟡 Pending",
    "approved": "🟢 Approved",
    "rejected": "🔴 Rejected",
}


def _format_amount(amount_minor: int, currency: str) -> str:
    """Format integer minor units as a major-unit amount, two decimals.

    Display only — the API is always the source of truth for stored values.
    INR is rendered with a ``₹`` symbol; other currencies keep their ISO code.
    """
    value = amount_minor / 100
    if currency == "INR":
        return f"₹{value:,.2f}"
    return f"{value:,.2f} {currency}"


def _status_label(status: str | None) -> str:
    """Map a raw status string to a clear, labelled form for display."""
    if not status:
        return "—"
    return _STATUS_LABELS.get(status, status.title())


st.set_page_config(page_title="ExpenseFlow", page_icon="💸")
st.title("💸 ExpenseFlow")
st.caption("Submit expenses, track approvals, and generate spending insights.")
st.caption(f"Connected to API at `{API_BASE}`")


# --- Submit a new expense ---------------------------------------------------
st.header("Submit an expense")

# Two-phase submit so the button can be disabled while the request is in flight:
# on click we stash the payload and rerun (button renders disabled), then the
# next run performs the request and reruns again to re-enable and show the result.
st.session_state.setdefault("submitting", False)
st.session_state.setdefault("pending_payload", None)
st.session_state.setdefault("submit_result", None)

with st.form("submit_expense", clear_on_submit=True):
    amount = st.number_input(
        "Amount (rupees)", min_value=0.01, step=1.0, value=1.0, format="%.2f"
    )
    currency = st.text_input("Currency (3-letter ISO code)", value="INR", max_chars=3)
    category = st.text_input("Category", value="", placeholder="e.g. travel")
    description = st.text_area("Description", value="", placeholder="Optional memo")
    submitted = st.form_submit_button(
        "Submit expense", disabled=st.session_state.submitting
    )

if submitted and not st.session_state.submitting:
    st.session_state.pending_payload = {
        # Convert major units to integer minor units; never send a float.
        "amount_minor": round(amount * 100),
        "currency": currency.strip().upper(),
        "category": category.strip() or None,
        "description": description.strip() or None,
    }
    st.session_state.submitting = True
    st.rerun()

# In-flight phase: the button is now rendered disabled; perform the request.
if st.session_state.submitting and st.session_state.pending_payload is not None:
    payload = st.session_state.pending_payload
    with st.spinner("Submitting…"):
        try:
            resp = httpx.post(f"{API_BASE}/expenses", json=payload, timeout=_TIMEOUT)
            if resp.status_code == 201:
                created = resp.json()
                amount_str = _format_amount(
                    created["amount_original_minor"], created["currency_original"]
                )
                st.session_state.submit_result = (
                    "success",
                    f"Expense #{created['id']} submitted ({amount_str}) — "
                    f"{_status_label(created['status'])}.",
                )
            else:
                st.session_state.submit_result = (
                    "error",
                    f"API rejected the submission ({resp.status_code}): {resp.text}",
                )
        except httpx.RequestError:
            st.session_state.submit_result = ("error", _CONN_ERROR_MSG)
    st.session_state.pending_payload = None
    st.session_state.submitting = False
    st.rerun()

# Show the outcome of the most recent submission (set on the in-flight run above).
if st.session_state.submit_result is not None:
    kind, message = st.session_state.submit_result
    (st.success if kind == "success" else st.error)(message)
    st.session_state.submit_result = None


# --- List existing expenses -------------------------------------------------
st.header("Existing expenses")

if st.button("Refresh list"):
    st.rerun()

try:
    resp = httpx.get(f"{API_BASE}/expenses", timeout=_TIMEOUT)
    resp.raise_for_status()
    expenses = resp.json()
    if expenses:
        rows = [
            {
                "ID": e["id"],
                "Original": _format_amount(
                    e["amount_original_minor"], e["currency_original"]
                ),
                "Base": _format_amount(e["amount_base_minor"], "INR"),
                "Category": e.get("category") or "—",
                "Status": _status_label(e["status"]),
                "Description": e.get("description") or "—",
                "Created": e["created_at"],
            }
            for e in expenses
        ]
        st.dataframe(rows, use_container_width=True, hide_index=True)
    else:
        st.info("No expenses yet. Submit one above to get started.")
except httpx.HTTPStatusError as exc:
    st.error(f"API returned an error listing expenses ({exc.response.status_code}).")
except httpx.RequestError:
    st.error(_CONN_ERROR_MSG)


# --- Generate insights ------------------------------------------------------
st.header("Insights")

if st.button("Generate insights"):
    with st.spinner("Generating insights…"):
        try:
            resp = httpx.get(
                f"{API_BASE}/reports/insights", timeout=_INSIGHTS_TIMEOUT
            )
            resp.raise_for_status()
            insight = resp.json().get("insight", {})
            summary = insight.get("summary")
            bullets = insight.get("bullets", [])
            if summary:
                st.subheader("Summary")
                st.write(summary)
            if bullets:
                st.subheader("Highlights")
                for bullet in bullets:
                    st.markdown(f"- {bullet}")
            if not summary and not bullets:
                st.info("No insights were returned.")
        except httpx.HTTPStatusError as exc:
            st.error(f"API returned an error generating insights ({exc.response.status_code}).")
        except httpx.RequestError:
            st.error(_CONN_ERROR_MSG)
