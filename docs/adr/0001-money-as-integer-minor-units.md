# 1. Money as integer minor units

- **Status:** Accepted
- **Date:** 2026-07-31
- **Deciders:** ExpenseFlow maintainers

## Context

ExpenseFlow stores, converts, and reports monetary amounts. Amounts arrive in a
submission currency, are normalised to an INR base amount on write, and are later
displayed and reasoned over (including by an LLM insights endpoint).

Currency arithmetic with binary floating point (`float` / IEEE-754) is unsafe:
values like `0.10` are not exactly representable, so sums drift and rounding is
non-deterministic. For an approval system where a stored figure is the record of
record, silent sub-cent drift is unacceptable — an approver must see a true
number, and a re-derived FX conversion must match what was stored.

We need one representation for money that is exact, comparable, and portable
across SQLite, Pydantic, and JSON.

## Decision

Store and pass all monetary amounts as **integer minor units** (INR paise, or the
submission currency's minor unit) — never `float`.

- ORM columns are `INTEGER`: `amount_original_minor`, `amount_base_minor`.
- The FX rate is likewise integerised as **parts-per-million**
  (`fx_rate_ppm = rate × 1_000_000`), so no float enters the database.
- Conversion is integer-only with a single rounding rule:
  `amount_base_minor = round(amount_original_minor × fx_rate_ppm / 1_000_000)`.
- Pydantic request/response fields (`amount_minor`, `amount_original_minor`,
  `amount_base_minor`) are typed `int`.
- Conversion to a major-unit decimal (e.g. `₹1,500.00`) happens **only at the
  presentation edge** (the Streamlit UI), never in storage or transport.

DB-level `CHECK (amount_* > 0)` constraints enforce that a stored amount is always
a positive integer, independent of application logic.

## Alternatives considered

- **Floating-point (`float`/`REAL`).** Simplest to write, but inexact by
  construction: accumulation drift and platform-dependent rounding. Rejected — a
  system of record cannot tolerate silent monetary error.
- **`Decimal` / SQL `NUMERIC`.** Exact and arithmetic-friendly. Rejected for this
  PoC because SQLite has no native decimal type (it stores `NUMERIC` as REAL or
  text), `Decimal` does not round-trip cleanly through JSON without custom
  serialisation, and it adds ceremony disproportionate to a PoC. Integer minor
  units get the same exactness with primitive types everywhere.
- **String-encoded amounts.** Exact and lossless in transport, but unusable for
  arithmetic or DB range checks without parsing, and easy to feed malformed.
  Rejected.

## Consequences

**Positive**

- Exact arithmetic and comparison; no floating-point drift in stored figures.
- Uniform `int` type across ORM, Pydantic, and JSON — no custom serialisers.
- DB `CHECK` constraints can guard amounts directly.
- FX conversions are reproducible and auditable from stored integers
  (`amount_original_minor`, `fx_rate_ppm`, `amount_base_minor`).

**Negative / trade-offs**

- Every value must be scaled by its currency's minor-unit exponent on the way in
  and out. Presentation code must divide by 100 (for 2-decimal currencies) to
  display, and any input path must multiply up to minor units.
- **The exponent is currency-specific.** Assuming a universal "×100" is a bug:
  JPY has 0 decimal places, KWD has 3. The current code hardcodes a 100:1 ratio
  (in the UI's display formatting), so non-2-decimal currencies would be
  mis-scaled. A currency-exponent table is the production follow-up; until then,
  inputs should be restricted to 2-decimal currencies.
- Rounding must be applied at exactly one place (the conversion step) with one
  documented rule, or re-derivation won't reproduce the stored value.

## Notes

The FX conversion is currently a 1:1 stub (`amount_base_minor ==
amount_original_minor`); see `HANDOFF.md` §5. This ADR governs the money
*representation*, which stands regardless of when the real FX rate lands.
