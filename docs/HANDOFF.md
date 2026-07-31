# ExpenseFlow — Handoff

Audience: an engineer taking over ownership or deploying this service. This
describes the code **as it actually is today**, and flags where it differs from
the aspirational design in [`ARCHITECTURE.md`](./ARCHITECTURE.md).

---

## 1. What it does

ExpenseFlow is a proof-of-concept expense submission-and-approval API.

One journey: **submit** an expense in some currency → it is stored with an INR
"base" amount → an approver **approves or rejects** it. A secondary endpoint
generates LLM-backed spending insights via the Anthropic API, and a Streamlit UI
(`ui/app.py`) wraps the flow.

It is **not production-ready**. See §5 for the specific reasons.

---

## 2. How it works

### Request flow

```
client ──HTTP──> FastAPI (app/main.py)
                   ├─ /expenses*        app/routes.py  (router)
                   └─ /reports/insights app/routes.py  (reports_router)
                          │
                          ├─ SQLAlchemy ORM ──> SQLite (expenseflow.db)
                          ├─ app/sanitize.py  (PII masking on output)
                          └─ app/insights.py ──HTTPS──> Anthropic API
```

- **`app/main.py`** — builds the FastAPI app and, in a `lifespan` handler, calls
  `init_db()` to create tables on startup. Mounts two routers: `router`
  (`/expenses`) and `reports_router` (`/reports`).
- **`app/db.py`** — SQLAlchemy engine + session factory. Reads `DATABASE_URL`
  (default `sqlite:///./expenseflow.db`). Uses `check_same_thread=False` for
  SQLite. `get_db()` yields a per-request session.
- **`app/models.py`** — the `Expense` ORM model and `Status` enum. DB-level
  `CHECK` constraints enforce positive amounts, 3-char currency, and valid status.
- **`app/schemas.py`** — Pydantic v2 models (`ExpenseCreate`, `ExpenseOut`,
  `RejectRequest`). Validates positive amount and 3-letter currency.
- **`app/routes.py`** — all endpoints. Approve/reject use an atomic conditional
  `UPDATE ... WHERE status='pending'` so concurrent decisions can't both win.
- **`app/sanitize.py`** — masks emails/phones/card-like runs in the free-text
  `description` before an expense is returned.
- **`app/insights.py`** — calls Claude (`claude-sonnet-4-6`) for a JSON summary +
  three bullets. Best-effort: never raises, returns a safe fallback on any error.

### Data model

Money is stored as **integer minor units** (INR paise) — never float. See the
ADR: [`adr/0001-money-as-integer-minor-units.md`](./adr/0001-money-as-integer-minor-units.md).
Full column reference is in [`ARCHITECTURE.md` §1](./ARCHITECTURE.md).

### State machine

`pending → approved` or `pending → rejected`, both terminal. A second decision on
a decided expense returns **409**. Status values are stored **lower-case**
(`pending`/`approved`/`rejected`).

### Endpoints (as built)

| Method | Path | Notes |
| --- | --- | --- |
| POST | `/expenses` | Create; **201**. `422` on bad body. |
| GET | `/expenses` | List, newest first. `?status=` and `?category=` filters. |
| GET | `/expenses/{id}` | Fetch one; `404` if missing. |
| POST | `/expenses/{id}/approve` | `200` / `404` / `409`. |
| POST | `/expenses/{id}/reject` | Optional `{reason}`; `200` / `404` / `409`. |
| GET | `/expenses/recent/{n}` | Utility; returns `{latest, items}`. **Not PII-masked** — see §5. |
| GET | `/reports/insights` | Always `200`; safe fallback on failure. |

Full request/response reference is in [`README.md`](../README.md).

---

## 3. What a deployment engineer needs to know

### Runtime

- **Python 3.10+** (bundled `.venv` is 3.10; project nominally targets 3.12).
- Serve with Uvicorn: `python -m uvicorn app.main:app` (drop `--reload` in prod).
  For multiple workers you would use a process manager (e.g.
  `uvicorn --workers N` or gunicorn with uvicorn workers) — **but read the SQLite
  caveat below first.**
- Default port **8000**. The optional Streamlit UI runs separately on **8501**.

### Configuration (environment variables)

Loaded via `python-dotenv` from a `.env` file if present; real deployments can
inject the environment directly.

| Variable | Read by | Required | Default | Notes |
| --- | --- | --- | --- | --- |
| `ANTHROPIC_API_KEY` | `app/insights.py` | Only for `/reports/insights` | — | Missing key → insights return fallback text; all other endpoints fine. |
| `DATABASE_URL` | `app/db.py` | No | `sqlite:///./expenseflow.db` | SQLAlchemy URL. |
| `API_BASE` | `ui/app.py` | No | `http://127.0.0.1:8000` | Streamlit UI only; the API itself never reads it. |

There is **no `.env.example`** committed (ARCHITECTURE.md mentions one; it does
not exist). The only variable actually consumed by the API today is
`ANTHROPIC_API_KEY` (plus `DATABASE_URL`).

### Database

- **SQLite file** `expenseflow.db` in the working directory. Ensure the process
  has write access to it and its parent dir.
- Tables are **auto-created on startup** (`init_db` → `create_all`). There are
  **no migrations** — schema changes are not versioned. `create_all` never
  alters existing tables, so a changed model will not update an existing DB.
- **SQLite is single-writer.** Multiple Uvicorn workers all pointing at one
  SQLite file will contend and can hit `database is locked` under concurrent
  writes. For anything beyond a single-process PoC, point `DATABASE_URL` at a
  real RDBMS (e.g. Postgres) — the ORM code is portable; the SQLite-specific
  `check_same_thread` arg in `db.py` is applied only when the URL starts with
  `sqlite`.
- Do **not** hand-edit `expenseflow.db` (per `CLAUDE.md`).

### External dependency: Anthropic API

- `/reports/insights` makes an outbound HTTPS call to the Anthropic API. Deploy
  environments must allow **egress to `api.anthropic.com`** and supply
  `ANTHROPIC_API_KEY`.
- This call has **cost and latency** (LLM inference) and loads **every expense
  row** on each request. It is best-effort and never fails the endpoint, but it
  is not cached and does not paginate — watch it as the table grows.

### Observability

- Logs go to stdout/stderr (standard Uvicorn + Python `logging`). Insight
  failures are logged at WARNING.

---

## 4. Run locally

```bash
python -m uvicorn app.main:app --reload      # API on :8000
streamlit run ui/app.py                       # optional UI on :8501
python -m pytest -q                           # see caveat in §5
```

Interactive docs at <http://127.0.0.1:8000/docs>.

---

## 5. Known gaps / risks (read before shipping)

1. **FX conversion is a 1:1 stub.** `create_expense` sets
   `amount_base_minor = amount_original_minor` and `fx_rate_ppm = 1_000_000`
   (see the `TODO(FX)` in `app/routes.py`). **Non-INR amounts are stored as if
   1:1** — the "base amount" is currently meaningless for foreign currencies.
   The real FX call, 503-on-outage, and currency-exponent handling described in
   `ARCHITECTURE.md` §4 are **not implemented**.
2. **No authentication or authorization.** Every endpoint is open. Anyone who can
   reach the port can submit, approve, reject, and read all expenses.
3. **`GET /expenses/recent/{n}` bypasses PII masking.** It returns raw ORM rows
   (no `response_model`, no `_to_masked_out`), so `description` PII is **not**
   redacted on that route, unlike every other expense endpoint. Treat as a data
   leak until fixed.
4. **Debug `print` in `app/insights.py`.** `generate_insight` prints the full
   prompt payload to stdout on every call (marked `TEMP … REMOVE`). It logs the
   (PII-masked) expense data to your logs. Remove before production.
5. **No tests exist.** `ARCHITECTURE.md` references `tests/test_expenses.py`, but
   there is no `tests/` directory — `pytest -q` collects zero tests.
6. **No `requirements.txt`.** Dependencies are not pinned; see `README.md` for
   the explicit install list. Pin these before deploying.
7. **No CORS / rate limiting / request-size limits.** Fine for a local PoC, not
   for exposure.
8. **Design doc drift.** `ARCHITECTURE.md` uses UPPERCASE statuses and describes
   FX/tests/`.env.example` that don't match the code. Trust the code (and this
   handoff) over that document.

---

## 6. Pointers

- API reference & setup: [`README.md`](../README.md)
- Original design intent: [`ARCHITECTURE.md`](./ARCHITECTURE.md)
- Money representation decision: [`adr/0001-money-as-integer-minor-units.md`](./adr/0001-money-as-integer-minor-units.md)
- Project conventions & guardrails: [`CLAUDE.md`](../CLAUDE.md)
