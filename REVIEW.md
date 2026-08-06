# ExpenseFlow — Production Handoff Review

Scope: `app/main.py`, `app/db.py`, `app/models.py`, `app/schemas.py`,
`app/routes.py`, `app/insights.py`, `ui/app.py`, as of the current working
tree. Findings only — no fixes or refactors proposed. Severity: Critical /
High / Medium / Low.

Note on scope: dependency-lock and version-control-hygiene findings below
are based only on what was directly observed in this session (no
`requirements.txt`/`pyproject.toml` was found in the repo root; `.env` was
listed as untracked in the initial git status). A full audit of `tests/`,
`.gitignore`, and CI configuration was not completed and is called out
explicitly as unverified where relevant.

---

## Cross-cutting

1. **No authentication or authorization anywhere in the system.**
   Every endpoint — including `POST /expenses`, `POST /expenses/{id}/approve`,
   `POST /expenses/{id}/reject`, and `GET /reports/insights` — is callable by
   any anonymous caller with no identity, session, or role check. For an
   expense *approval* workflow, this means anyone who can reach the API can
   approve or reject any expense, or submit unlimited expenses.
   **Severity: Critical.**

2. **No automated test suite was found or reviewed.** CLAUDE.md documents
   `python -m pytest -q` as the test command, but no test files exist among
   the directories examined in this session (`app/`, `ui/`). A JSON-parsing
   bug in `app/insights.py` was found and fixed live in this conversation
   with no test coverage catching it before or after. Shipping this as a
   production handoff means zero regression protection.
   **Severity: Critical.**

3. **No dependency pinning.** No `requirements.txt`, `pyproject.toml`, or
   lockfile exists in the repository (confirmed empty search earlier in
   this session). `anthropic`, `python-dotenv`, and `streamlit` were all
   installed ad hoc via `pip install`. A fresh deployment has no
   reproducible way to install the same dependency versions this code was
   built and exercised against.
   **Severity: Critical.**

4. **The project's own documentation states it is a PoC, not production.**
   CLAUDE.md's header explicitly reads "PoC, not production." None of the
   gaps in this review have been remediated to bridge that gap, so treating
   this codebase as ready for a production handoff directly contradicts its
   own documented scope.
   **Severity: Critical.**

5. **No CI/CD, containerization, or deployment artifacts exist.** No
   Dockerfile, workflow files, or deployment manifests were referenced or
   created anywhere in this session. There is currently no repeatable
   build or release process.
   **Severity: High.**

6. **No structured application logging configuration.** `logging.basicConfig`
   (or an equivalent structured-logging setup) is never called anywhere.
   `app/insights.py`'s `logger.error`/`logger.warning` calls depend entirely
   on whatever default logging configuration uvicorn happens to apply, with
   no request IDs, log levels policy, or log aggregation considered.
   **Severity: Medium.**

---

## `app/db.py`

7. **SQLite is the persistence layer for a financial approval system.**
   SQLite serializes writes behind a single database-level lock and has no
   built-in replication, point-in-time recovery, or high-availability story.
   Combined with finding 10 (concurrent-write contention) and finding 4
   (declared PoC scope), this is a structural limitation, not a
   configuration detail.
   **Severity: Critical.**

8. **No schema migration tooling.** `init_db()` calls
   `Base.metadata.create_all(bind=engine)`, which creates missing tables but
   never alters existing ones. Any future column addition or type change to
   the `Expense` model will not be applied to an existing `expenseflow.db`
   file — there is no Alembic (or equivalent) migration path.
   **Severity: High.**

9. **`DATABASE_URL` defaults to a relative path (`sqlite:///expenseflow.db`).**
   The resulting file location depends on the process's current working
   directory at startup. Running the app from a different directory will
   silently create or reference a different, unexpected database file with
   no warning.
   **Severity: Medium.**

10. **Synchronous SQLite access under concurrent load.** All route handlers
    are `def` (sync), so FastAPI runs each one in a thread-pool thread.
    Combined with SQLite's single-writer lock (finding 7), concurrent
    `POST`/approve/reject requests can produce `database is locked` errors
    under real traffic. This is not exercised or guarded against anywhere.
    **Severity: High.**

---

## `app/models.py`

11. **No index on `status`.** `list_expenses` filters on `Expense.status`,
    and `_decide` filters on `(Expense.id, Expense.status)` for every
    approve/reject call. Without an index, these become sequential scans as
    the table grows.
    **Severity: Medium.**

12. **No audit trail of status transitions.** Only the current `status` and
    a single `decided_at` timestamp are stored — there is no history of who
    changed what and when beyond the row's current state. For a financial
    approval workflow, the absence of an audit log is a real gap.
    **Severity: Medium-High.**

13. **No idempotency protection against duplicate submissions.** Nothing in
    the schema or the create-expense path prevents two identical
    `POST /expenses` calls (e.g., a double-click in the UI) from creating
    two separate expense rows.
    **Severity: Medium.**

14. **`fx_rate` is `Numeric` with no explicit precision/scale.** On SQLite
    this is permissive by default, but the type as declared carries no
    enforced precision — a future migration to a stricter backend (e.g.,
    Postgres) could behave differently from what's implicitly relied on
    here.
    **Severity: Low.**

15. **`description` has no length constraint.** An arbitrarily large string
    can be stored. This also feeds directly into the LLM prompt built in
    `app/insights.py` (see finding 21), so there is no bound on how much
    text ends up in a single prompt.
    **Severity: Low-Medium.**

---

## `app/schemas.py`

16. **`ExpenseCreate.description` has no non-empty or length validation.**
    Neither an empty string nor a very large string is rejected at the
    request-validation layer.
    **Severity: Medium.**

17. **`currency` validation only checks a 3-letter alphabetic pattern, not
    membership in an actual ISO-4217 code list.** A value like `"ZZZ"`
    passes validation despite not being a real currency.
    **Severity: Low.**

---

## `app/routes.py`

18. **FX conversion is not implemented — `amount_base_minor` is always set
    equal to `amount_minor` (identity conversion) regardless of the
    submitted `currency`.** A non-INR expense (e.g., USD) is persisted and
    later reported as if its `amount_base_minor` were a real INR-normalized
    figure, when it is numerically just the original amount unconverted.
    This misstates financial data for any currency other than INR, and
    every downstream consumer (the expenses table, the insights LLM prompt)
    treats `amount_base_minor` as ground truth.
    **Severity: Critical.**

19. **`list_expenses`'s `status` query parameter is not validated against
    `ALLOWED_STATUSES`.** An arbitrary or misspelled status value silently
    returns an empty list rather than a 400, masking client-side mistakes.
    **Severity: Low-Medium.**

20. **`get_insights` performs a synchronous, unbounded LLM round-trip inside
    a sync request handler on every call, with no caching.** Every hit to
    this endpoint blocks a worker thread for the duration of at least one
    (and on JSON-shape failure, two) live Anthropic API calls, with no
    result caching between requests and no concurrency limit on simultaneous
    LLM calls.
    **Severity: High.**

21. **`get_insights` loads every row in the `expenses` table with no limit or
    pagination before building the LLM prompt.** As the table grows, prompt
    size (and therefore token cost and latency) grows unbounded with every
    single request to this endpoint.
    **Severity: High.**

22. **No pagination on `list_expenses` or `get_insights`.** Both return the
    complete result set on every call; there is no `limit`/`offset` or
    cursor-based paging anywhere in the API.
    **Severity: Medium.**

23. **`get_insights` has no `response_model` and returns a raw
    `dict[str, dict[str, object]]`**, unlike every other endpoint in this
    file, which declares a Pydantic `response_model`. Its response shape is
    not documented in the OpenAPI schema and is not runtime-validated by
    FastAPI the way the other endpoints are.
    **Severity: Medium.**

24. **No transaction rollback handling in `_decide` (or elsewhere in this
    file).** If `db.query(...).update(...)` raises (e.g., a locked
    database), there is no `try`/`except` with an explicit `db.rollback()`
    — the exception propagates as a raw, unguarded 500.
    **Severity: Medium.**

25. **No application-level logging of approve/reject actions.** Beyond the
    row's own `status`/`decided_at` fields, there is no log record of which
    request performed a given approval or rejection.
    **Severity: Medium.**

---

## `app/insights.py`

26. **The endpoint this module backs has no authentication, rate limiting,
    or per-caller quota, and every call spends real money against the
    Anthropic API.** Anyone who can reach `GET /reports/insights` can call
    it repeatedly with no limit, directly inflating API cost.
    **Severity: Critical.**

27. **No explicit request timeout is set on the Anthropic API call.**
    `client.messages.create(...)` is called with no `timeout=` override, so
    a slow or hanging call can hold the request (and the worker thread
    handling it) open for however long the SDK's own default timeout is.
    **Severity: High.**

28. **The retry loop retries on JSON-shape failure with no backoff and no
    differentiation of retryable vs. non-retryable failure modes.** As
    observed directly in this session, both the first attempt and the retry
    frequently reproduce the same code-fence-wrapping behavior, so the retry
    often just doubles cost and latency without changing the outcome.
    **Severity: Medium.**

29. **A new `anthropic.Anthropic()` client is constructed on every call to
    `_call_model`**, rather than a single client being reused across calls.
    **Severity: Low-Medium.**

30. **Fallback output is indistinguishable from a genuine model response.**
    `_FALLBACK_INSIGHT` is returned with the same shape and the same HTTP
    200 status as a real insight. There is no field or flag a caller (or
    the Streamlit UI) can check to tell "this is a canned fallback" apart
    from "this is a real LLM-generated assessment of your data."
    **Severity: Medium-High.**

31. **User-supplied, unsanitized text is interpolated directly into the LLM
    prompt.** `_summarize_expenses` renders each expense's `category` value
    (which, per `app/routes.py`, is literally the user's free-text
    `description` field) into the prompt with only a plain `|` delimiter and
    no escaping or sandboxing. A crafted expense description becomes
    untrusted content injected into the prompt whose output is later shown
    to any user viewing insights — a prompt-injection vector.
    **Severity: Medium-High.**

32. **Failed-parse attempts log the full raw model response at WARNING level
    with no redaction or size cap.** Given finding 31, this means
    potentially attacker-influenced or arbitrarily large content is written
    into application logs unfiltered.
    **Severity: Low-Medium.**

33. **No unit tests exist for the JSON-parsing/validation/fence-stripping
    logic** (`_parse_insight`, `_strip_code_fence`), despite this being
    exactly the code path that already produced a live bug in this
    conversation (the code-fence-wrapping failure that made every insight
    request return the fallback object).
    **Severity: High.**

34. **`max_tokens=200` is a fixed, unexplained constant with no test
    coverage of the truncation failure mode.** If a model response is long
    enough to be cut off mid-JSON, `json.loads` will fail exactly like the
    code-fence case did — that failure path is unverified.
    **Severity: Low-Medium.**

---

## `ui/app.py`

35. **The full expenses list is re-fetched from the API on every Streamlit
    script rerun, not just on relevant user actions.** Streamlit reruns the
    entire script on every widget interaction, and the current submit flow
    alone triggers two additional `st.rerun()` calls per submission — so a
    single "Submit expense" click causes at least three separate
    `GET /expenses` round-trips (initial render plus two reruns), not one.
    **Severity: Medium-High.**

36. **No authentication between the Streamlit UI and the API**, consistent
    with finding 1, but worth calling out at this layer specifically: there
    is no login screen, session, or user concept anywhere in the UI.
    **Severity: Critical.**

37. **`API_BASE` defaults to plain `http://` with no TLS consideration
    documented or enforced.** Nothing in the code warns against or prevents
    pointing `API_BASE` at a non-localhost, non-HTTPS endpoint in a real
    deployment, which would put request/response data on the wire in
    plaintext.
    **Severity: Medium.**

38. **`st.session_state` keys (`"submitting"`, `"pending_expense"`,
    `"flash"`) are plain, unnamespaced strings.** In a larger app or with
    additional components added later, these are collision-prone against
    other state keys.
    **Severity: Low.**

39. **No automated test coverage for any of the UI's control flow** —
    the submit/session-state machinery, error-message branches,
    `_format_rupees`, and `_label_status` are all untested.
    **Severity: Medium.**
