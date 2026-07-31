# ExpenseFlow — Production Gap Analysis

Audit of the service **as it exists today** against a production bar. Each area
states the gap, classifies it **Blocking** (must fix before any real deployment)
or **Deferrable** (acceptable to ship behind a flag / for a limited pilot, fix
soon after), and gives a rough effort estimate.

Effort is engineering time for one developer familiar with the stack:
**S** ≈ <½ day · **M** ≈ ½–2 days · **L** ≈ 3–5 days · **XL** ≈ >1 week.

## Summary

| # | Area | Classification | Effort |
| --- | --- | --- | --- |
| 1 | Authentication & key rotation | **Blocking** | L |
| 2 | Input validation | **Blocking** (partial) | S–M |
| 3 | Rate limiting | Deferrable | S–M |
| 4 | Observability & logging | **Blocking** (one item) | M |
| 5 | Error handling | Deferrable | S–M |
| 6 | DB migrations & pooling | **Blocking** | M–L |
| 7 | Secrets management | **Blocking** | S–M |
| 8 | Tests & coverage | **Blocking** | L |
| 9 | Deployment & health checks | **Blocking** | M |
| 10 | Data privacy (expense data) | **Blocking** (one item) | M–L |

Fastest path to a defensible pilot: #7, #1, #9, #4 (the TEMP print), #10 (the
`recent` PII leak), #2 (amount bound). The rest can follow.

---

## 1. Authentication & key rotation

**Gap.** There is **no authentication or authorization anywhere**. No middleware,
no `Depends`-based auth, no API key or bearer check (`grep` across `app/` finds
none). Every endpoint — submit, approve, reject, list, insights — is fully open to
anyone who can reach the port. There is no notion of a user or approver identity;
`submitted_by` is an optional free-text field, never verified. There is likewise
no mechanism to rotate the one credential the app does hold
(`ANTHROPIC_API_KEY`) without an app restart.

**Impact.** Anyone on the network can read all expense data and approve/reject
arbitrary expenses. Approval is a financial control; unauthenticated approval is
unacceptable in production.

**Classification: Blocking.**

**Effort: L.** Add an auth dependency (e.g. OAuth2/JWT bearer or a gateway that
injects a verified identity), thread an authenticated principal into the approve/
reject paths, and separate "submitter" from "approver" roles. Key rotation is
mostly operational (read `ANTHROPIC_API_KEY` from a secret store that supports
versioned rotation — see #7).

---

## 2. Input validation

**Gap.** Pydantic covers the basics: `amount_minor` must be `> 0` and `currency`
must be exactly three ASCII letters (`app/schemas.py`). But:

- `amount_minor` has **no upper bound** — a caller can submit an arbitrarily large
  integer (overflow of business meaning, and a huge value flows straight into the
  DB and the FX math).
- `description`, `category`, and `submitted_by` have **no length limits** — the
  ORM columns are unbounded `String`, so multi-megabyte fields are accepted.
- `currency` passes the 3-letter shape check but is **not** validated against a
  real ISO-4217 allowlist, and — critically — not against the minor-unit exponent
  (JPY/KWD differ from the assumed 2 decimals; see #10 and the ADR).
- `GET /expenses/recent/{n}` accepts any `int n` with **no bound** — a large `n`
  materialises the whole table.

**Classification: Blocking (partial).** The missing amount/length bounds are
blocking (DoS and data-integrity surface); the currency-allowlist refinement is
deferrable if input currencies are controlled upstream.

**Effort: S–M.** Add `Field(gt=0, le=...)`, `max_length` on string fields, a
bound on `n`, and a currency allowlist validator.

---

## 3. Rate limiting

**Gap.** No rate limiting or request throttling of any kind. This matters most for
`GET /reports/insights`, which on **every** call loads all expenses and makes a
paid, latency-heavy Anthropic API call (`app/insights.py`) — an easy way to run up
cost or exhaust the LLM quota. `POST /expenses` is also unthrottled.

**Classification: Deferrable** — provided the service sits behind an API gateway
or ingress that can enforce limits, and/or auth (#1) bounds who can call it. If
exposed directly, this rises to Blocking for the insights route specifically.

**Effort: S–M.** A middleware/dependency limiter (e.g. `slowapi`) or gateway
policy; tighter limit on `/reports/insights`.

---

## 4. Observability & logging

**Gap.**
- **A debug `print` leaks data on every insights call.** `app/insights.py:153`
  prints the full prompt payload to stdout (marked `TEMP … REMOVE`). It dumps the
  (PII-masked) expense batch to logs on every request. **This must be removed.**
- No structured logging, no request/response logging, no correlation/request IDs,
  no metrics (latency, error rate, insight failure rate), no tracing. Only ad-hoc
  `logger.warning` calls in `insights.py`; there is no `logging` configuration, so
  the app relies on Uvicorn defaults.
- No audit log of approve/reject decisions (who/when) beyond the `decided_at`
  column — and "who" isn't captured at all (see #1).

**Classification: Blocking** for the TEMP-print removal (data-in-logs). The rest
(structured logs, metrics, tracing) is **Deferrable** but should land early.

**Effort: M.** Remove the print (minutes), add a logging config + request-ID
middleware, and export basic metrics; an approval audit trail depends on #1.

---

## 5. Error handling

**Gap.** Expected domain errors are handled well (404/409 via `HTTPException`,
422 via Pydantic). But:

- There is **no global exception handler**. An unexpected error (e.g. a DB write
  failure in `create_expense`) surfaces as FastAPI's default 500 with a generic
  body; in some configs a stack trace can leak.
- The FX path is a stub, so the documented **503-on-FX-outage** behaviour
  (`ARCHITECTURE.md` §4.A) does not exist yet — a real FX integration will need
  explicit timeout/retry/fail-closed handling.
- `insights.py` swallows all failures into a fallback (correct for that
  best-effort feature) but that means insight outages are invisible without the
  metrics from #4.

**Classification: Deferrable** (current handling is safe, if coarse), but add a
global handler before exposure.

**Effort: S–M.** Register exception handlers returning sanitized error bodies;
build real FX error handling when the FX call lands.

---

## 6. Database migrations & connection pooling

**Gap.**
- **No migrations.** Schema is created by `Base.metadata.create_all` on startup
  (`app/db.py`, `init_db`). `create_all` never alters existing tables, so any
  model change silently fails to apply to an existing database. No Alembic, no
  versioning, no rollback path.
- **SQLite in a server context.** The store is a single SQLite file
  (`expenseflow.db`) with `check_same_thread=False`. SQLite is single-writer;
  multiple Uvicorn workers against one file will contend and hit
  `database is locked` under concurrent writes. Default SQLAlchemy pooling is not
  meaningfully applied to file SQLite.
- No pool sizing/timeout configuration for a real RDBMS.

**Classification: Blocking.** Neither "no migrations" nor "SQLite for concurrent
writes" is production-viable.

**Effort: M–L.** Introduce Alembic and an initial migration; move to Postgres via
`DATABASE_URL` (the ORM code is portable) and configure `pool_size` /
`max_overflow` / `pool_pre_ping` / timeouts.

---

## 7. Secrets management

**Gap.**
- **No `.gitignore` exists at all**, and `.env` is **not ignored**
  (`git check-ignore .env` → not ignored). The real `ANTHROPIC_API_KEY` lives in
  `.env` in the working tree and is one `git add .` away from being committed.
- Secrets are loaded only from `.env` via `python-dotenv`. There is no integration
  with a managed secret store (Vault, AWS/GCP Secrets Manager, K8s secrets), and
  therefore no rotation, no per-environment scoping, and no audit of secret access
  (ties to #1's key-rotation gap).

**Classification: Blocking.** An uncommitted-but-unignored key file is a real
leak risk; production keys must come from a managed store.

**Effort: S–M.** Add a `.gitignore` (ignore `.env`, `.venv`, `*.db`, `__pycache__`)
immediately (S); wire secrets from a managed store per environment and rotate the
existing key if it has ever been shared (M).

---

## 8. Tests & coverage

**Gap.** There are **no test files** in the repository (no `tests/` directory;
`pytest -q` collects zero). `ARCHITECTURE.md` references `tests/test_expenses.py`,
but it does not exist. There is no CI, no coverage measurement, and therefore no
regression safety net for the state machine, the integer-money math, PII masking,
or the insight JSON-parsing (which already regressed once on code-fenced output).

**Classification: Blocking.** Shipping financial-control logic with zero automated
tests is not defensible.

**Effort: L.** Build a pytest suite (submit→approve, submit→reject,
double-decide→409, unknown→404, validation→422, integer rounding, PII masking,
insight shape/fence handling with the Anthropic client mocked), wire coverage, and
add a CI gate.

---

## 9. Deployment & health checks

**Gap.**
- **No health/readiness endpoint.** `app/main.py` mounts only the two routers;
  there is no `/health` or `/healthz` for a load balancer / orchestrator to probe.
- No container/deployment artifacts (no Dockerfile, no process manager config, no
  `requirements.txt` to pin the build — see `README.md`).
- No graceful-startup gating: the app serves as soon as it is up; there is no
  readiness signal that the DB (or, for insights, the Anthropic dependency) is
  reachable.
- Dev run uses `--reload`; there is no documented production server invocation
  (workers, bind host, timeouts).

**Classification: Blocking.** Orchestrated deployment needs a health probe and a
reproducible build.

**Effort: M.** Add `/healthz` (liveness) and `/readyz` (DB ping), a Dockerfile and
pinned `requirements.txt`, and a documented production Uvicorn/gunicorn command.

---

## 10. Data privacy (expense data)

**Gap.**
- **`GET /expenses/recent/{n}` bypasses PII masking.** It returns raw ORM rows
  (no `response_model`, no `_to_masked_out`), so `description` PII is **not**
  redacted on that route, unlike every other expense endpoint (`app/routes.py`).
  A direct data leak.
- **Masking is output-only and partial.** PII is stored **unmasked** in the DB
  (`description` is persisted verbatim; masking happens on serialization). And
  `_to_masked_out` masks only `description` — `reject_reason` (free text, can
  contain PII) and `category` are **not** masked on any endpoint.
- **Expense data is sent to a third party.** `/reports/insights` transmits
  every expense (masked) to the Anthropic API. That is a data-processor
  relationship needing a documented legal basis / DPA and, ideally, a way to
  disable it per tenant.
- No encryption at rest (plain SQLite file), no data-retention/deletion policy,
  no subject-access/erasure path.

**Classification: Blocking** for the `recent` leak (fix immediately) and for
having a documented basis for the third-party LLM processing. The
encryption-at-rest / retention items are **Deferrable** but expected for real PII.

**Effort: M–L.** Fix `recent` to use `ExpenseOut`/masking (S, do now); extend
masking to `reject_reason`; decide store-masked-vs-store-raw; add
retention/erasure and at-rest encryption (DB-level) as follow-ups; document the
Anthropic data flow.

---

## Quick wins (hours, not days)

These are cheap and high-value; do them first regardless of the larger roadmap:

1. Add a `.gitignore` and confirm `.env` is untracked and ignored (#7).
2. Remove the `TEMP` debug `print` in `app/insights.py` (#4).
3. Make `GET /expenses/recent/{n}` return masked `ExpenseOut` and bound `n` (#2, #10).
4. Add `le=` / `max_length` bounds to `ExpenseCreate` (#2).
5. Add a `/healthz` endpoint (#9).
