"""PII redaction helpers for ExpenseFlow.

Provides :func:`mask_pii`, which replaces emails, phone numbers, and long digit
runs that look like card or account numbers with typed placeholders
(``[EMAIL]``, ``[PHONE]``, ``[CARD]``), and :func:`mask_expense`, which returns
a copy of an expense dict with only its free-text ``description`` masked.

Redaction is applied to free text only. Structured numeric fields such as
``amount_base_minor`` are never touched — masking them would corrupt the
integer minor-unit amounts the rest of the app depends on. The patterns favour
over-redaction: it is safer to mask a borderline number than to leak PII.
"""

from __future__ import annotations

import re

# Order matters: emails first (so their digits/@ don't confuse later patterns),
# then card/account runs (the longest digit sequences), then phone numbers.
# Running the card pattern before the phone pattern stops a 16-digit card from
# being partially eaten by the shorter phone pattern.

_EMAIL_RE: re.Pattern[str] = re.compile(
    r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
)

# 13–19 digits, optionally grouped by single spaces or hyphens — covers card
# numbers (e.g. "4111 1111 1111 1111") and long bare account numbers.
_CARD_RE: re.Pattern[str] = re.compile(r"\b\d(?:[ -]?\d){12,18}\b")

# Phone numbers: an optional leading "+", then 2–5 digit groups (each 1–4 digits,
# optionally parenthesised and separated by space/dot/hyphen) plus a final group.
# Also matches a bare run of 7–12 digits with no separators.
_PHONE_RE: re.Pattern[str] = re.compile(
    r"""
    (?<![\w.])                                # not mid-number / mid-word
    (?:
        \+?                                   # optional leading +
        (?:\(?\d{1,4}\)?[\s.\-]?){2,5}        # 2–5 grouped chunks
        \d{2,4}                               # final chunk
      |
        \d{7,12}                              # or a bare 7–12 digit run
    )
    (?![\w])                                  # not followed by a word char
    """,
    re.VERBOSE,
)


def mask_pii(text: str) -> str:
    """Redact emails, phone numbers, and card/account numbers from ``text``.

    Each match is replaced with a typed placeholder — ``[EMAIL]``, ``[PHONE]``,
    or ``[CARD]``. Substitutions run in a fixed order (email, then card, then
    phone) so that longer card/account runs are masked before the shorter phone
    pattern is applied.
    """
    masked = _EMAIL_RE.sub("[EMAIL]", text)
    masked = _CARD_RE.sub("[CARD]", masked)
    masked = _PHONE_RE.sub("[PHONE]", masked)
    return masked


def mask_expense(expense: dict) -> dict:
    """Return a shallow copy of ``expense`` with its ``description`` masked.

    Only the free-text ``description`` field is passed through :func:`mask_pii`.
    Structured numeric fields (``amount_base_minor``, ``fx_rate_ppm``, …) are
    copied verbatim and never redacted. A missing or non-string ``description``
    is left unchanged.
    """
    masked = dict(expense)
    description = masked.get("description")
    if isinstance(description, str):
        masked["description"] = mask_pii(description)
    return masked
