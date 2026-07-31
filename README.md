# ExpenseFlow API

A small expense submission and approval service. **Proof of concept, not production.**

One user journey: submit an expense, have it normalised to a base currency (INR),
then approve or reject it. An optional endpoint generates LLM-backed spending
insights, and a Streamlit UI wraps the whole thing.

> Money is stored and returned as **integer minor units** (paise/cents), never as
> a float. Amounts are only formatted into major units for display.

---

## What it does

- **Submit** an expense in any 3-letter currency; it is stored in the `pending` state.
- **Normalise** the amount to the INR base on write. The FX conversion is currently
  a **1:1 stub** (`app/routes.py`, `create_expense`) until the real FX helper lands —
  `amount_base_minor == amount_original_minor` for now.
- **List / fetch** expenses, with optional status and category filters.
- **Approve / reject** a pending expense via an atomic, terminal state machine
  (`pending → approved` or `pending → rejected`; a decided expense cannot change).
- **Redact PII** — emails, phone numbers, and card/account-like digit runs in the
  free-text `description` are masked (`[EMAIL]`, `[PHONE]`, `[CARD]`) before any
  expense leaves the API (`app/sanitize.py`).
- **Generate insights** — `GET /reports/insights` asks Claude for a short summary
  plus three bullets. Best-effort: it never raises, returning a safe fallback on
  any failure.

---

## Stack

- **Python** 3.10+ (the project targets 3.12; the bundled `.venv` runs 3.10)
- **FastAPI** + **Uvicorn** — HTTP layer
- **SQLAlchemy** ORM on **SQLite** (`expenseflow.db`) for the PoC
- **Pydantic v2** — request/response models
- **httpx** — HTTP client (used by the UI; reserved for the future FX call)
- **python-dotenv** — loads `.env`
- **anthropic** — Claude client for insights (`claude-sonnet-4-6`)
- **Streamlit** — optional front-end (`ui/app.py`)
- **pytest** — test runner (see [Tests](#tests))

### Layout

```
app/
  main.py       FastAPI app, startup DB init, router mounting
  db.py         engine, session factory, get_db dependency, init_db
  models.py     Expense ORM model + Status enum
  schemas.py    Pydantic request/response models
  routes.py     all HTTP endpoints
  insights.py   Claude-backed insight generation
  sanitize.py   PII masking helpers
ui/
  app.py        Streamlit front-end
docs/
  ARCHITECTURE.md
```

---

## Setup (Windows)

The repo has no `requirements.txt`, so dependencies are installed explicitly.

Using **PowerShell** or **Command Prompt** from the project root:

```powershell
:: 1. Create and activate a virtual environment
py -m venv .venv
.venv\Scripts\activate

:: 2. Upgrade pip, then install dependencies
python -m pip install --upgrade pip
python -m pip install fastapi uvicorn sqlalchemy pydantic httpx python-dotenv anthropic pytest

:: 3. (Optional) install the Streamlit UI dependency
python -m pip install streamlit
```

To leave the environment later: `deactivate`.

> On macOS/Linux the equivalent is `python3 -m venv .venv && source .venv/bin/activate`,
> then the same `pip install` commands.

---

## Configure `.env`

Secrets and connection settings are read from environment variables via
python-dotenv — nothing is hardcoded. Create a `.env` file in the project root:

```dotenv
# Required only for GET /reports/insights (Claude API key).
ANTHROPIC_API_KEY=sk-ant-...

# Optional — defaults to a local SQLite file if unset.
DATABASE_URL=sqlite:///./expenseflow.db

# Optional — only read by the Streamlit UI (ui/app.py). Defaults shown.
API_BASE=http://127.0.0.1:8000
```

| Variable            | Read by            | Required          | Default                        |
| ------------------- | ------------------ | ----------------- | ------------------------------ |
| `ANTHROPIC_API_KEY` | `app/insights.py`  | For insights only | — (fallback text if missing)   |
| `DATABASE_URL`      | `app/db.py`        | No                | `sqlite:///./expenseflow.db`   |
| `API_BASE`          | `ui/app.py`        | No                | `http://127.0.0.1:8000`        |

Without `ANTHROPIC_API_KEY`, every endpoint still works except that
`GET /reports/insights` returns its "insights unavailable" fallback.

---

## Run the server

```powershell
python -m uvicorn app.main:app --reload
```

The database tables are created automatically on startup (`init_db` in the
lifespan handler), so no migration step is needed. The API is then available at:

- Base URL: <http://127.0.0.1:8000>
- Interactive docs (Swagger UI): <http://127.0.0.1:8000/docs>
- OpenAPI schema: <http://127.0.0.1:8000/openapi.json>

### Run the Streamlit UI (optional)

With the API running, in a second terminal:

```powershell
streamlit run ui/app.py
```

It reads `API_BASE` (default `http://127.0.0.1:8000`) and lets you submit
expenses, browse them, and generate insights.

---

## Tests

The project convention (see `CLAUDE.md`) is:

```powershell
python -m pytest -q
```

> **Note:** there are currently **no test files** in the repository, so this
> command collects zero tests until a `tests/` suite is added.

---

## Endpoint reference

All expense routes are under `/expenses`; insights are under `/reports`.

Every expense-returning endpoint responds with an **`ExpenseOut`** object
(description PII-masked):

| Field                   | Type          | Notes                                             |
| ----------------------- | ------------- | ------------------------------------------------- |
| `id`                    | int           | Primary key                                       |
| `amount_original_minor` | int           | Submitted amount, original currency minor units   |
| `currency_original`     | str (3)       | ISO-4217 code, upper-cased                         |
| `amount_base_minor`     | int           | Amount in INR paise (1:1 stub for now)             |
| `base_currency`         | str           | Always `"INR"`                                     |
| `fx_rate_ppm`           | int           | Applied FX rate × 1,000,000 (currently 1,000,000) |
| `fx_rate_at`            | str           | ISO-8601 timestamp the rate was fetched           |
| `status`                | str           | `pending` \| `approved` \| `rejected`             |
| `description`           | str \| null   | Free text, PII-masked on output                   |
| `category`              | str \| null   | Optional tag                                       |
| `reject_reason`         | str \| null   | Set only when rejected                            |
| `created_at`            | str           | ISO-8601 submission time                          |
| `decided_at`            | str \| null   | ISO-8601 decision time; null while pending        |

### `POST /expenses` — submit an expense

Creates an expense in the `pending` state, normalising the amount to INR on write.

Request body (`ExpenseCreate`):

| Field          | Type        | Required | Rules                                    |
| -------------- | ----------- | -------- | ---------------------------------------- |
| `amount_minor` | int         | yes      | Must be `> 0` (minor units)              |
| `currency`     | str         | yes      | Exactly 3 ASCII letters; upper-cased     |
| `description`  | str \| null | no       | Free-text memo                           |
| `category`     | str \| null | no       | e.g. `"travel"`                          |
| `submitted_by` | str \| null | no       | Identifier of the submitter              |

Responses: **201** `ExpenseOut` · **422** validation error (bad amount/currency).

```bash
curl -X POST http://127.0.0.1:8000/expenses \
  -H "Content-Type: application/json" \
  -d '{"amount_minor": 150000, "currency": "USD", "category": "travel", "description": "Flight"}'
```

### `GET /expenses` — list expenses

Returns all expenses, **newest first**. Optional filters:

| Query param | Type | Notes                                              |
| ----------- | ---- | -------------------------------------------------- |
| `status`    | enum | `pending` \| `approved` \| `rejected`              |
| `category`  | str  | Exact-match category                               |

Responses: **200** `ExpenseOut[]`.

```bash
curl "http://127.0.0.1:8000/expenses?status=pending&category=travel"
```

### `GET /expenses/{expense_id}` — fetch one

Responses: **200** `ExpenseOut` · **404** if not found.

```bash
curl http://127.0.0.1:8000/expenses/1
```

### `POST /expenses/{expense_id}/approve` — approve

Transitions a `pending` expense to `approved` (atomic, terminal).

Responses: **200** `ExpenseOut` · **404** unknown · **409** already decided.

```bash
curl -X POST http://127.0.0.1:8000/expenses/1/approve
```

### `POST /expenses/{expense_id}/reject` — reject

Transitions a `pending` expense to `rejected`, optionally recording a reason.

Optional request body (`RejectRequest`): `{ "reason": "string | null" }`.

Responses: **200** `ExpenseOut` · **404** unknown · **409** already decided.

```bash
curl -X POST http://127.0.0.1:8000/expenses/1/reject \
  -H "Content-Type: application/json" \
  -d '{"reason": "Missing receipt"}'
```

### `GET /expenses/recent/{n}` — recent expenses (utility)

Returns the `n` most recent expenses plus the newest description upper-cased.

Response: **200**

```json
{ "latest": "FLIGHT", "items": [ /* up to n expense rows */ ] }
```

### `GET /reports/insights` — spending insights

Loads every expense, reduces each to `amount_base_minor` / `category` / `status`,
and asks Claude for a summary and three bullets. Best-effort — **always 200**,
returning a safe fallback object if the model is unreachable or misbehaves.

Response: **200**

```json
{
  "insight": {
    "summary": "…",
    "bullets": ["…", "…", "…"]
  }
}
```

```bash
curl http://127.0.0.1:8000/reports/insights
```

---

## Notes and conventions

- **Money** is integer minor units end-to-end; conversion to major units happens
  only for display (e.g. the Streamlit UI).
- **Base currency** is INR; amounts are normalised to base on write.
- **State machine**: `approve`/`reject` use a conditional `UPDATE ... WHERE
  status='pending'`, so concurrent decisions can't both win.
- **PII** in `description` is masked on every expense-returning response.
- **Do not** edit `.venv`, `.git`, or `expenseflow.db` directly (see `CLAUDE.md`).
- **Prompt-injection hardening**: expense fields sent to Claude are wrapped in an
  untrusted `<expense_data>` block and never concatenated into the instructions
  (`app/insights.py`).
