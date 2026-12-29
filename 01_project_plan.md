# Agentic AI Data Analyst Platform: Project Plan

Three files:

- **01 (this file):** what to build, how it works, in what order.
- **02:** how company databases work, our assumptions, security and risks.
- **03:** testing, AI-generated evals, interview preparation.

## 0. Five decisions that shape everything

1. **The model proposes, our gateway decides.** The LLM never gets a database password. Every query goes through our Query Gateway.
2. **We never write to the organisation's data.** Read-only login, on a replica or warehouse.
3. **Numbers come from tools.** SQL and Python calculate. The LLM only explains.
4. **One complete slice before many agents.** A deep, tested product beats 13 shallow agents.
5. **Every claim has a test.** If we say "secure", we can show the attack we blocked.

No system is 100% secure or 100% accurate. Our goal is to **limit damage, catch mistakes and show evidence**.

---

## 1. Problem statement

Business users wait on analysts for simple questions. Simple "chat with your database" tools can give confident wrong answers, expose private data or overload the database.

We are building an assistant that answers business questions on large databases, **shows how it got each number**, and cannot change or harm the source data.

## 2. Objectives and scope

**Objectives**

- Answer business questions in plain English with correct, traceable numbers.
- Explain why a metric changed.
- Work on large databases without pulling all data into our app.
- Respect each user's permissions.
- Say "I don't know" or ask a question when unsure.

**Out of scope (say this openly)**

- Writing to or repairing the source database.
- Making business decisions.
- Proving causes. We show contributions and hypotheses.
- Real-time streaming analytics.
- Training models on the organisation's data.

## 3. Users and use cases

| Role | Can | Cannot |
|---|---|---|
| Org Admin | Connect sources, manage users, turn a source off | See data their data role does not allow |
| Data Steward | Mark private columns, define metrics, approve joins | Change source data |
| Analyst | Ask, see SQL, upload files, export | Manage users |
| Viewer (business user) | Ask questions, view reports | See raw private rows |
| Auditor | Read the audit log | Run analyses |

Main use cases:

1. Ask: "What was net revenue last month by region?"
2. Investigate: "Why did sales drop in March?"
3. Upload a CSV and get a data profile.
4. Define what "active customer" means.
5. Schedule a weekly report.
6. Approve or reject an expensive query.
7. Check who asked what, and what ran.

## 4. Requirements

### Features by level

| Area | MVP | Advanced | Production |
|---|---|---|---|
| Data sources | PostgreSQL, CSV | Excel, many datasets | One cloud warehouse |
| Questions | NL to SQL, clarify, show SQL | Follow-ups, plans | Saved and verified questions |
| Meaning of data | Hand-written metric file | Schema search | Steward UI, versioning |
| Analysis | Profile, group, compare | Root cause, trend, anomaly | Forecast, statistics |
| Output | Table, simple charts | Dashboard | Reports, schedules |
| Safety | Read-only, validator, timeouts, login | RBAC, row rules, approvals | SSO, full audit, kill switch |
| Quality | Golden test set | Regression in CI | Live monitoring |

### Quality targets

These are starting targets we chose, not industry standards. Change them after measuring.

| Quality | Target |
|---|---|
| Safety | 0 writes and 0 cross-user leaks in the security tests |
| Accuracy | 85% or more correct results on our MVP golden set |
| Speed | 95% of simple questions under 15 s |
| Database load | At most 3 queries at once per source, 15–30 s timeout |
| Result size | At most 10,000 rows returned, 50 rows sent to the LLM |
| Cost | Token, step and time budget for every analysis |
| Recovery | Daily backup of our app database, restore tested |

## 5. Feasibility and research

| Question | Answer |
|---|---|
| Can it be built? | Yes. The hard part is correctness on messy, large schemas, not calling an LLM. |
| Data to build with | Olist e-commerce (realistic joins), TPC-H (size), BIRD (test questions) |
| Cost | Free LLM tiers have limits. Set a budget and cache test runs. |
| Legal | If real personal data is used, India's DPDP duties start in May 2027. Use public or fake data while building. |
| Team gap | Databases. Learn joins, grain, indexes, EXPLAIN, transactions and roles first. |

**Research before coding:** study how Databricks Genie, Snowflake Cortex Analyst, Power BI Copilot and Vanna handle metric definitions, permissions and wrong answers. Write one page on what we do differently.

## 6. How the system works (one example)

User asks: **"Why did sales drop in March?"**

1. API checks who the user is and what they may access.
2. System finds the meaning of "sales" in the metric file. If there are two meanings, it asks.
3. It finds the relevant tables from schema descriptions.
4. It makes a plan: compare March with February and with March last year, then split by region, product and channel.
5. If the plan is expensive, the user approves it.
6. The LLM drafts SQL. The gateway validates, estimates cost and runs it read-only.
7. Python code calculates each segment's contribution.
8. Checks run: do segment totals add up to the overall change? Is March complete? Is the data fresh?
9. The LLM explains using only those results.
10. The answer shows numbers, chart, SQL, assumptions, data date and limits.

## 7. High-level design

```mermaid
flowchart TD
    U["User in browser"] --> API["API: login, roles, rate limit"]
    API --> ORCH["Orchestrator (LangGraph)"]
    API --> Q["Job queue"]
    Q --> ORCH
    ORCH --> LLM["LLM gateway: redaction, budget, fallback"]
    ORCH --> SEM["Semantic layer: metrics, joins, private tags"]
    ORCH --> QG["Query gateway: validate, cost, limit, audit"]
    ORCH --> PY["Analysis tools and sandbox"]
    QG --> SRC[("Organisation replica or warehouse, read-only")]
    ORCH --> APPDB[("Our app database")]
    PY --> OUT["Charts and reports"]
```

| Part | Job | Must never |
|---|---|---|
| API | Login, permissions, limits | Trust a user or tenant ID sent in chat |
| Orchestrator | Run the steps | Run without step and cost limits |
| LLM gateway | One place for all model calls | Send passwords or raw private data |
| Semantic layer | Business meaning | Let the LLM silently invent a metric |
| Query gateway | Only path to source data | Run unchecked SQL |
| Sandbox | Run risky computation | Have network or secrets |
| App database | Users, history, audit | Mix organisations' records |

Start as **one FastAPI application with clear modules, plus a worker**. Do not start with microservices.

## 8. Pipelines

### 8.1 Connecting a database

```mermaid
flowchart TD
    A["DBA creates read-only login"] --> B["Test connection over TLS"]
    B --> C["Read schema: tables, columns, keys"]
    C --> D["Profile samples: nulls, unique values"]
    D --> E["Suggest private columns"]
    E --> F["Steward confirms tags, joins, metrics"]
    F --> G["Index descriptions for search"]
    G --> H["Ready. Check daily for schema changes"]
```

New columns are **hidden until approved**.

### 8.2 Question to answer

```mermaid
sequenceDiagram
    participant U as User
    participant A as API
    participant O as Orchestrator
    participant L as LLM
    participant G as Query gateway
    participant D as Database
    U->>A: Question
    A->>O: Question and verified permissions
    O->>L: Question, allowed schema, metrics
    L-->>O: Plan and SQL draft
    O->>G: SQL draft
    G->>G: Parse, allow list, cost check
    G->>D: Read-only query
    D-->>G: Limited result
    G-->>O: Result and query ID
    O->>O: Calculate and verify
    O->>L: Verified results only
    L-->>O: Explanation
    O-->>U: Answer with evidence
```

### 8.3 File upload

Upload → check size and type → parse in isolation → confirm column types with user → load into a separate workspace → profile → delete after the retention period.

### 8.4 Scheduled report

Scheduler → **re-check the owner's permissions** → run once (unique run key) → verify → save → send a link that needs login → record success or failure.

## 9. Agent design

```mermaid
flowchart TD
    S["Question"] --> I["Understand intent"]
    I -->|unclear| C["Ask user"]
    C --> I
    I --> P["Plan"]
    P -->|costly| H["Human approval"]
    P --> R["Get schema and metrics"]
    H --> R
    R --> Q["Draft query"]
    Q --> V["Gateway check and run"]
    V -->|error, up to 3 tries| Q
    V --> AN["Analyse with code"]
    AN --> CH["Verify numbers"]
    CH --> ANS["Explain and show evidence"]
    CH -->|failed| F["Report what could not be verified"]
```

Your 13 "agents" do not all need to be LLM agents:

| Your agent | Build it as |
|---|---|
| Supervisor | Graph routing, mostly code |
| Planning | LLM node with a fixed output format |
| Data understanding | Search over metadata, plus code |
| SQL | LLM node plus gateway |
| EDA, data quality, statistics | Code tools. LLM chooses which. |
| Root cause, forecasting, anomaly | Code tools. LLM explains. |
| Visualization | LLM returns a chart description (JSON), code draws it |
| Report | Template plus LLM text |
| Validation | **Code checks first.** An LLM review is only a second opinion. |

**Limits per analysis:** 3 SQL repairs, 12 graph steps, a token budget, a wall-clock timeout and a cancel button.

**State:** store IDs, filters, metric versions and result references. Do not put large tables into the graph state.

## 10. Technology stack

| Need | Choice | Why |
|---|---|---|
| Backend | Python, FastAPI, Pydantic | You know it, typed inputs |
| App database | PostgreSQL 16 or newer | Also used to practise security |
| DB access | SQLAlchemy 2, Alembic | Pooling and migrations |
| SQL checking | sqlglot (or pglast) | Real parsing, not regex |
| Orchestration | LangGraph with Postgres checkpointer | Pause and resume |
| LLM | Own small gateway, Groq first | Models can be swapped, including self-hosted |
| Search | pgvector | One less service than a separate vector DB |
| Data work | Polars or Pandas, SciPy, statsmodels, scikit-learn | Deterministic maths |
| Queue and cache | Redis with Celery | Long and scheduled jobs |
| Frontend | React and TypeScript (Streamlit only for a prototype) | Real product feel |
| Charts | Plotly from validated JSON | No running of generated code |
| Login | Ready-made OIDC provider (Keycloak, Auth0, Supabase Auth) | Do not write your own |
| Sandbox | gVisor or a hosted code sandbox | A plain container is not enough for hostile code |
| Observability | OpenTelemetry, Langfuse, Prometheus, Grafana | Traces and alerts |
| Tests | pytest, Testcontainers, k6 or Locust | Real database in tests |
| Delivery | Docker, GitHub Actions, AWS | Common in industry |

Pin every version with a lock file. Check security advisories before upgrades (details in file 02).

## 11. Data design

### Our app database

| Table | Holds |
|---|---|
| organizations, users, memberships | Who belongs where, with role |
| data_sources | Connection settings, **reference** to the secret |
| schema_snapshots, columns | Metadata, private-data class, approved flag |
| metrics, joins | Definitions with version and owner |
| conversations, analyses, steps | History and workflow status |
| query_runs | SQL, hash, duration, row count, status |
| artifacts | Charts and reports with their source query IDs |
| approvals | Who approved exactly what, and expiry |
| schedules, job_runs | Recurring work |
| audit_log | Append-only record |
| eval_cases, eval_runs | Tests and scores |

Rules: `organization_id` on every row, UUIDs for public IDs, times stored in UTC, money as `NUMERIC`, every change through a migration.

### Metric definition example

```yaml
metric: net_revenue
meaning: Paid order value minus refunds, without tax
grain: one row per order
expression: SUM(amount - refunded_amount - tax_amount)
filters: status = 'paid' AND is_deleted = false
time_column: paid_at
timezone: Asia/Kolkata
currency: INR
owner: finance
version: 3
```

### Handling large databases

- Filter and aggregate **inside the database**. Never load a full table into Pandas.
- With hundreds of tables, search metadata and send only the relevant few, plus their approved joins.
- Run `EXPLAIN` (without `ANALYZE`, which executes the query) and reject very high cost.
- Require a date filter on very large partitioned tables.
- Use samples for profiling and label results "sample".
- Ask the organisation for summary tables or materialized views for common metrics.
- Long queries become background jobs with progress and cancel.
- For BigQuery-like warehouses, use dry run and a maximum-bytes limit to control money.
- Keep API servers stateless so you can add more. Cap total database connections anyway.
- Cache keys include organisation, permissions, filters, metric version and data version.

## 12. API and data flow

| Method and path | Purpose |
|---|---|
| POST /v1/data-sources | Add a source |
| POST /v1/data-sources/{id}/test | Test safely |
| GET /v1/data-sources/{id}/schema | Allowed metadata |
| PATCH /v1/columns/{id} | Tag or approve a column |
| POST /v1/metrics | Create a metric version |
| POST /v1/analyses | Start, returns 202 and an ID |
| GET /v1/analyses/{id} | Status and result |
| GET /v1/analyses/{id}/events | Live progress |
| POST /v1/analyses/{id}/approve | Approve a specific plan |
| POST /v1/analyses/{id}/cancel | Stop it |
| POST /v1/files | Upload |
| POST /v1/schedules | Recurring report |
| GET /v1/audit | Audit records |

Every endpoint checks that the object belongs to the caller. Lists are paginated. Job creation accepts an idempotency key, so a retry does not run twice.

| Sent to the LLM | Never sent to the LLM |
|---|---|
| Question | Passwords, tokens, connection strings |
| Allowed table and column descriptions | Hidden or unapproved columns |
| Metric definitions | Full tables |
| Small, masked, aggregated results | Raw private data |

Table names and questions can also be sensitive. An organisation must approve the model provider, or use a self-hosted model.

## 13. Our promises to an organisation

1. We cannot modify your data.
2. We limit the load we put on your database.
3. A user sees only what they are allowed to see.
4. You can see every query we ran.
5. You choose which model receives what.
6. You can switch us off at once.
7. When you leave, we delete your credentials, caches, search index and results.

Each promise needs a test in file 03.

## 14. Development roadmap

**Change to your spec:** it puts SQL security, login and evaluation in Phase 5. Move the basics to the start. Adding security later means rewriting.

Time is a rough guess for about 4 students working part-time. Re-estimate after M1.

| Step | Build | Done when | Weeks |
|---|---|---|---|
| M0 Design | DB learning, dataset, this design, threat list | Everyone can explain the diagram | 1–2 |
| M1 Safe gateway | Read-only role, validator, limits, audit | All attack tests pass, no LLM yet | 2 |
| M2 NL to SQL | Metric file, schema search, clarify, 50 test questions | Baseline accuracy measured | 3 |
| M3 Product MVP | Login, API, UI, charts, CSV upload | A new user finishes a task alone | 3 |
| M4 Agentic | LangGraph, approval, checkpoints, follow-ups | Crash and resume works | 2–3 |
| M5 Analysis | Root cause first, then trend, anomaly, forecast | Each verified against hand calculation | 3–4 |
| M6 Context and MCP | Document retrieval, one MCP server | Permission tests pass through MCP | 2 |
| M7 Hardening | Reports, schedules, load and failure tests | Release gates in file 03 pass | 3 |
| M8 Deploy | Cloud, monitoring, runbook, demo | Restore and rollback practised | 2 |

This totals about 21–24 weeks. **If short on time:** drop MCP and forecasting. Never drop M1 or testing.

### Team split (if four people)

| Owner | Area |
|---|---|
| A | Query gateway, database, semantic layer |
| B | LangGraph, prompts, LLM gateway, evals |
| C | API, login, jobs, deployment |
| D | UI, charts, reports |

Everyone writes tests and reviews one other area. In an interview, know your part deeply and the whole design.

### First week

- [ ] Load Olist into PostgreSQL and draw its relationships.
- [ ] Write 20 business questions and solve them in SQL by hand.
- [ ] Note every trap you hit.
- [ ] Run the recipe in file 02 and try to break it.
- [ ] Define 5 metrics in the YAML format.

### Repository layout

```text
app/
  api/            routes, auth, schemas
  gateway/        validator, executor, limits
  semantic/       metrics, joins, search
  agents/         graph, nodes, prompts
  analytics/      pure functions for maths
  llm/            provider adapters, redaction, budgets
  jobs/           workers, schedules
web/
tests/            unit, integration, security
evals/            datasets, runner, reports
infra/            docker, CI, deployment
docs/             decisions, assumptions, runbook
```

## 15. Deployment, monitoring, documentation

**Environments:** local (Docker Compose) → CI → staging with large fake data → production demo. Never copy real private data into the first three.

**Pipeline:** lint and type check → unit tests → integration and security tests → evals → dependency, secret and image scans → staging → manual approval → production.

**Rules:** database is not public, secrets live in a secrets manager, containers do not run as root, every release can be rolled back.

| Watch | Alert when |
|---|---|
| Error and timeout rate | Sudden rise |
| Response time | Above target |
| Blocked queries | Spike (bug or attack) |
| Database time used by us | Near the agreed limit |
| Tokens and cost | Near budget |
| Queue length and failed jobs | Growing |
| Wrong-answer reports from users | Any: add to test set |
| Schema changes | A used table or column changed |

**Kill switches:** turn off one data source, one tool, one model or all scheduled jobs.

**Documents:** README, architecture, decision records (why X, not Y), assumptions, security notes, API docs, runbook, evaluation report.

**Staying sustainable:** few services, small modules, automated tests, monthly dependency updates, a named owner for each part.

## 16. Chat experience and chat handling

The interface uses our own design. It handles chats the way users expect from a modern chat app.

| Feature | How to build it | Edge case to handle |
|---|---|---|
| History, search, rename, pin | `conversations` table, paginated list | Users see only their own chats |
| Live answer | Server-sent events for steps and text | Reconnect and resume after a network drop |
| Stop | Cancel the job **and** the database query | A late result must not appear afterwards |
| Edit a message | Save a new branch using `parent_id` | Old approvals do not carry over |
| Try again | New run linked to the same message | Numbers may differ if data changed, so show the data time |
| Follow-ups | Keep filters, dates and metric version as structured state | Summarise old messages; never rely on the summary for numbers |
| Delete chat | Hide at once, purge later with its files | Audit records stay as policy requires |
| Reopen old chat | Re-check permissions | Hide results the user may no longer see |

**Tables:** `conversations(id, organization_id, user_id, title, pinned, deleted_at)`, `messages(id, conversation_id, parent_id, role, content, created_at)`, `runs(id, message_id, status, workflow_version, data_as_of)`.

**Extra endpoints:** `GET/POST /v1/conversations`, `PATCH/DELETE /v1/conversations/{id}`, `POST /v1/conversations/{id}/messages`. Each message starts an analysis, and Stop uses the existing cancel endpoint.

**Interview traps:** two tabs sending at once (one active run per chat), a double click (idempotency key), and text streamed before numbers are checked (stream progress first, show the answer only after verification).

**Build order:** send and history in M3; stop and live progress in M4; edit, try again and search after that.
