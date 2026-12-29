# Data Analyst Agent

This repository contains a local Olist analysis MVP: a Groq question-to-SQL route, a read-only
PostgreSQL query gateway, curated analytics views, saved analysis history, a persistent audit
log, draft semantic metrics, bounded CSV profiling and analysis, and a small browser UI. SQL
passes parser, table, function, planner cost, transaction, time, and row limits before it runs.

## Run the local demo

Requirements: Docker Desktop, `uv`, the Olist CSV files in `data/olist/`, and a Groq API key if
you want to use natural-language questions.

1. Download and extract the Brazilian E-Commerce Public Dataset by Olist from
   [Kaggle](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce) into `data/olist/`.
   Keep all nine original CSV files there. The dataset is CC BY-NC-SA 4.0. See the
   [source and license notes](data/olist/README.md).
2. Copy `.env.example` to `.env` and set `GROQ_API_KEY` to a key from your Groq account.
   Keep the key private and out of Git.
3. Sync the Python environment and start only PostgreSQL in Docker:

```powershell
$env:UV_CACHE_DIR = Join-Path (Get-Location) ".uv-cache"
uv sync --locked
docker-compose up -d source-db redis
```

In a second PowerShell window, load the CSVs once and start the API with `uv`:

```powershell
$env:UV_CACHE_DIR = Join-Path (Get-Location) ".uv-cache"
$env:DEMO_DATABASE_URL = "postgresql://demo_admin:demo_admin_local_only@localhost:5433/analyst_demo"
$env:OLIST_DATA_DIR = (Join-Path (Get-Location) "data/olist")
uv run --locked python -m scripts.load_olist
uv run --locked alembic upgrade head
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8000
```

In a third PowerShell window, run the worker for queued analyses. It uses the same local SQLite
file as the API; Redis persists its queue with AOF:

```powershell
$env:UV_CACHE_DIR = Join-Path (Get-Location) ".uv-cache"
uv run --locked celery -A app.jobs.celery_app:celery_app worker --loglevel=INFO --pool=solo
```

The loader reports success or leaves an already loaded database unchanged. Open
`http://localhost:8000/docs`. The sample API key is `local-demo-key-change-me`; send it in the
`X-API-Key` header. PostgreSQL is published on port `5433`, and the API connects through the
separate `agent_ro` account. These sample credentials are for local development only.

Example request:

```powershell
$headers = @{ "X-API-Key" = "local-demo-key-change-me" }
$body = @{ sql = "SELECT DATE_TRUNC('month', o.order_purchase_timestamp) AS month, SUM(p.payment_value) AS payment_value FROM analytics.olist_orders o JOIN analytics.olist_order_payments p USING (order_id) WHERE o.order_status = 'delivered' GROUP BY month ORDER BY month" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://localhost:8000/v1/query -Headers $headers -ContentType "application/json" -Body $body
```

`GET /health` checks process configuration; `GET /ready` checks the app database schema and Redis
broker connection. `GET /v1/schema` returns allowlisted analytics-view columns.
`GET /v1/metrics` lists draft metric definitions and their caveats. `POST /v1/query` executes a
SQL draft. `POST /v1/ask` asks Groq to draft SQL, passes it through the same gateway, and returns
the SQL with capped results. `POST /v1/analyses` also saves the result; `GET /v1/analyses/{id}`
retrieves it, and `GET /v1/audit` lists audit events. `POST /v1/analysis-jobs` queues an analysis
and returns `202`; poll `GET /v1/analyses/{id}` for status and call
`POST /v1/analyses/{id}/cancel` to cancel queued or running work. The optional `Idempotency-Key`
header makes same-user retries for the same question return the existing job. The browser UI is at `/`. The question,
approved schema, and draft metric definitions go to Groq; source query results do not.
`POST /v1/query-plans` estimates a hand-written SQL draft without running it. Plans above
`MAX_EXPLAIN_COST` require an admin decision through `POST /v1/query-plans/{id}/decision` before
`POST /v1/query-plans/{id}/execute`; approvals expire after ten minutes, bind to the saved SQL,
and cannot raise the absolute `MAX_APPROVED_EXPLAIN_COST` ceiling. Production approvers cannot
approve their own plans.
`POST /v1/analytics/contributions` runs deterministic segment contribution analysis. Its SQL must
return one row per segment with `segment`, `baseline`, `current`, `overall_baseline`, and
`overall_current` columns; the overall totals must repeat on each row and segment deltas must
reconcile to the total change. Truncated or non-reconciling results are rejected.
`POST /v1/files/profile` accepts an authenticated CSV upload and returns a bounded column profile.
`POST /v1/files/ask` accepts a CSV and question, runs one constrained read-only query in a
temporary DuckDB workspace, then discards the file and workspace. CSV cell values are not sent to
Groq or saved in analysis history; column names, types, and your question are sent to Groq to
draft the SQL.
`GET /v1/analyses/{id}/export.csv` downloads a saved tabular result with spreadsheet formula
escaping.

Run the offline test suite with `uv run --locked python -m unittest discover -v`. It uses a fake
analyst in API tests, so test runs do not call Groq or depend on the current `.env` credentials.
With the local database loaded and a Groq key configured, run
`uv run --locked python -m scripts.eval_olist` for an 11-question smoke evaluation checked
against hand-written reference SQL. The script compares query results directly; it does not use
an LLM as the judge. This set is not large enough to claim an overall accuracy rate. Add
`--case total_orders` to run one case.

## Configure another source

Copy `.env.example` to `.env`, set a PostgreSQL URL for a dedicated least-privilege read-only
login, and list approved tables as `schema.table` values in `ALLOWED_TABLES`. Never use an
administrator credential. For a non-local source, configure TLS and certificate verification
for your environment. `GROQ_MODEL` selects an active model available to your Groq account; the
default can be changed without code edits. Start with a key your account is authorized to use.
Multiple keys must not be rotated to evade provider rate limits or plan limits. The current
demo's credentials and connection settings are not a production deployment recipe.

## Production foundation

Set `APP_ENV=production`, configure `OIDC_ISSUER`, `OIDC_AUDIENCE`, `OIDC_JWKS_URL`, and
`OIDC_ORGANIZATION_ID` for one organization deployment, plus the public browser app's
`OIDC_CLIENT_ID` and exact `OIDC_REDIRECT_URI`. Register the app as a public client supporting
authorization code with PKCE (S256). The issuer must return JWT access tokens whose audience matches
`OIDC_AUDIENCE` and whose signed claims contain the configured organization and role claims. Set
`APP_DATABASE_URL` to PostgreSQL and `REDIS_URL` to a TLS endpoint such as `rediss://...` for
Celery workers.
The API verifies bearer JWT signatures,
issuer, audience, and expiry using the configured JWKS. Each token must contain a non-empty
`organization_id` claim and a `roles` claim (both claim names are configurable). `admin` and
`analyst` may run analyses; `admin` and `auditor` may read audit events. Local `X-API-Key`
authentication is disabled in staging and production. The browser uses the authorization code
flow with PKCE and keeps its short lived access token in tab session storage. Authenticated API
requests are limited by `RATE_LIMIT_PER_MINUTE` per user across API replicas; production uses the
shared Redis counter and fails closed if Redis is unavailable.

Apply application database schema changes as a release step before deploying the API. Run a Celery
worker as a separate Linux process with the same environment as the API:

```powershell
$env:APP_ENV = "production"
$env:APP_DATABASE_URL = "postgresql+psycopg://..."
uv run --locked alembic upgrade head
uv run --locked celery -A app.jobs.celery_app:celery_app worker --loglevel=INFO --concurrency=2
```

The migrations create tenant-tagged analysis, audit, async job, and query approval storage. Analysis retrieval and
audit listing are scoped to the organization from the verified token, and tokens for other
organizations are rejected. A deployment currently serves one organization and must connect only
to that organization's source through a dedicated least-privilege login. Shared multi-organization
deployments still require server-managed source configuration and database-enforced row policies
or separate logins.

## Current boundaries

- The API key is a local bootstrap guard, not user login or organization-level RBAC.
- Groq creates SQL drafts, but the model never executes SQL directly; every draft goes through
  the same SQL validator and read-only gateway.
- The local database role can read curated analytics views only. Production row-level policies,
  source onboarding, query cancellation, and per-tenant isolation still need implementation.
- The app database is SQLite for the local MVP. Use PostgreSQL migrations, user-scoped history,
  and a managed identity provider before a multi-user deployment.
- Forecasting, cleaning workspaces, schedules, BI publishing, and cross-source analysis are not
  implemented in this first usable MVP.
- The function allowlist and planner-cost threshold need review against the chosen source schema.
- Use a replica or warehouse, and have a DBA configure source-side permissions and policies.

See the four numbered planning documents for the full roadmap, assumptions, and security model.
The current build and remaining local setup steps are tracked in
[implementation status](docs/implementation_status.md).

