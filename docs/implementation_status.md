# Implementation status

## Production foundation added

- Generic OIDC bearer token verification using a configured HTTPS issuer, audience, and JWKS URL.
- Organization and role claims come from the verified token; analysis and audit records are tagged
  with that organization, and reads filter by it.
- Analysis routes require the `admin` or `analyst` role; audit reads require `admin` or `auditor`.
- Local API-key authentication remains available in local mode and is rejected in staging/production.
- Staging/production configuration requires PostgreSQL for app state and `verify-full` for a
  configured source database.
- Staging/production deployments are pinned to one configured OIDC organization ID; tokens from
  other organizations are rejected.
- Alembic migrations cover tenant-scoped storage, async jobs, query approvals, and append-only
  audit records.
- Celery/Redis analysis jobs support queued/running/completed/failed/cancelled states, polling,
  cancellation, and idempotency keys. The API and worker have separate processes in Compose, and
  the app database migration runner starts before both.
- Browser OIDC authorization-code login uses PKCE; local mode still accepts the demo API key.
- Per-user analysis listing and retrieval, with admin/auditor organization-wide read access.
- Redis-backed per-user rate limits outside local mode, readiness checks, and database triggers
  blocking audit row updates and deletes.
- Expiring approval records for expensive SQL, admin decisions, exact-SQL binding, one-time
  execution, and a hard planner cost ceiling.
- Deterministic contribution decomposition over gateway results, with independent overall totals,
  truncation rejection, and a reconciliation check.
- Current static checks pass: locked dependencies resolve offline, Python compiles, migration SQL
  renders, the Compose YAML parses, and the browser script passes Node syntax checking. The unit
  suite has not been rerun after these changes.

This is a production foundation, not a production-ready deployment. Tenant isolation currently
covers app history and audit records only. Each deployment must use a source dedicated to its
configured organization. Shared multi-organization source access must not be enabled until
server-managed source mapping and database-enforced per-organization permissions are implemented.
The OIDC browser flow requires a public client registration that allows authorization code with
PKCE and token-endpoint CORS for the app origin.

## Implemented in the local MVP

- Olist CSV loading into a local PostgreSQL database.
- Curated `analytics` views that omit customer identifiers, exact geolocation, and review text.
- SQL parser and allowlist checks, read-only transaction, `EXPLAIN` cost limit, timeout, and row cap.
- SQL validator rejects data-changing statements nested inside common table expressions.
- Groq SQL-draft adapter, smoke-tested against the configured model and local Olist database.
- Draft semantic metrics with grain and fan-out caveats.
- Local SQLite analysis history and append-only application audit API.
- Browser UI for questions, results, simple charts, metrics, and saved history.
- Authenticated CSV profiling with a 10 MB upload limit, 20,000-row sample cap, and in-memory
  processing; it returns column types, missing counts, and distinct counts without cell samples.
- Ephemeral CSV question answering with DuckDB: one uploaded table, one simple read-only query,
  bounded memory/time/rows, and no file persistence.
- Download saved result tables as CSV, escaping formula-like text cells for spreadsheet safety.
- `uv.lock`, a `uv`-based Dockerfile, and unit/API tests.

## Verified local run

- Docker PostgreSQL is healthy and the Olist loader applied the approved views and privileges.
- The API is running at `http://127.0.0.1:8001` in the current local session.
- A live read-only query returned 99,441 orders through `analytics.olist_orders`.
- A live Groq question-to-SQL request completed and returned the same order count.
- A live Groq question against a synthetic CSV completed in DuckDB and returned the expected
  grouped totals; the CSV workspace was temporary.
- The 11-case Groq smoke evaluation passed against hand-written reference SQL, covering scalar
  totals, grouped results, dates, joins, delivery measures, and a clarification case. This is a
  smoke check, not an overall accuracy estimate.
- The offline test suite passes 28 tests, including auth, ask/clarify/history behavior, CSV upload
  limits, one-table query policy, boolean SQL operators, and write-blocking cases. Tests use a
  fake model and do not require Groq credentials or network.
- The local planner-cost ceiling is 300,000. A three-table seller/order aggregation was still
  rejected at an estimated cost above 106 million, although `EXPLAIN ANALYZE` measured about
  1.55 seconds on this dataset. That query remains blocked pending better planner calibration.

The API and PostgreSQL container need to be started again after a Windows restart. See the
commands in the repository README.

## Still outside the current implementation

- Shared multi-organization source mapping, per-source row policies, and source onboarding.
- Approval UI and natural-language-to-approval integration, recurring schedules, and report delivery.
- Excel uploads, persistent upload workspaces, and approved cleaning recipes.
- Verified metrics, multi-step root-cause workflows, forecasting, anomaly checks, and exportable charts.
- BI connectors, cross-source joins, production telemetry, cloud deployment, and recovery runbooks.
- Live OIDC provider, Redis, and PostgreSQL integration checks; broad security and load evaluation.
- Broader security, accuracy, load, and failure evaluation sets from the project plan.
