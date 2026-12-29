# Databases, Assumptions, Security and Risks

## Part A: How companies keep data

| Store | What it is for | Should we query it? |
|---|---|---|
| Production database (OLTP) | The live app: orders, payments | **Avoid.** Heavy queries can slow real customers. |
| Read replica | A copy kept in sync | Yes. May be a little behind. |
| Data warehouse (OLAP) | History from many systems, built for analysis | **Best choice** |
| Data lake | Raw files of all kinds | Later |
| Cache | Fast temporary copies | Not a source of truth |

Typical flow:

```mermaid
flowchart TD
    A["Apps and tools"] --> B["Production databases"]
    B --> C["Copy jobs (ETL, ELT or change capture)"]
    C --> D["Raw layer"]
    D --> E["Cleaned layer"]
    E --> F["Business tables"]
    F --> G["Dashboards and our platform"]
```

Small companies may only have one production database and a replica.

| Person | Looks after |
|---|---|
| DBA or platform team | Uptime, backups, performance, access |
| Data engineer | Copy pipelines |
| Analytics engineer | Clean business tables and definitions |
| Analyst | Questions and reports |
| Security and privacy | Who may see what |

### How they maintain it

| Job | Meaning | Why it matters to us |
|---|---|---|
| Migrations | Schema changes as versioned scripts, tested before production | Our saved schema goes stale |
| Separate environments | Development, staging, production | We start on non-production |
| Backups and point-in-time recovery | Ability to restore, tested | We need it for our app database |
| Replication and failover | Standby copies | Connections can drop |
| Indexing, statistics, vacuum | Keeping queries fast | Bad queries ignore indexes |
| Partitioning | Big table split, often by date | Filter on the partition column |
| Connection pooling | Reuse of limited connections | Session settings can carry over |
| Access control and reviews | Roles, minimum rights | We get our own limited login |
| Monitoring | Slow queries, disk, locks | They must be able to spot our queries |
| Data quality tests | Unique, not null, valid links, freshness | Bad data gives bad answers |
| Data catalog | What each table means and who owns it | Best input for our semantic layer |
| Retention and deletion | Delete data after a period or on request | Our caches must follow |

### Words to know

- **Primary key:** unique ID of a row. **Foreign key:** link to another table.
- **Grain:** what one row means (one order, or one item in an order).
- **View:** a saved query that looks like a table.
- **Index:** a lookup structure that makes searching fast.
- **Transaction:** a group of steps that fully happens or not at all.

---

## Part B: Our assumptions

Write these in the README. In an interview, say them before you are asked.

| We assume | If it is false |
|---|---|
| Source is PostgreSQL 16+, preferably a replica or analytics copy | Add a tested adapter. Do not claim support before that. |
| We get a dedicated read-only login | We refuse to connect with an admin login |
| Someone confirms key metrics | Answers are labelled "unverified definition" |
| Joins are declared or confirmed | We ask, or do not join |
| Each table's grain is known | We check uniqueness and warn |
| Time zone and currency are declared | We ask. No silent guess. |
| Data may be hours old | Every answer shows "data as of" |
| Data is imperfect | Profile and warn |
| The organisation approves what goes to the model | Use a self-hosted model or do not connect |

### Reality traps

| Easy assumption | Reality | What we do |
|---|---|---|
| Names are clear | `amt_2`, `cust_flg_v3` | Steward descriptions |
| Keys exist | Warehouses often do not enforce them | Check before joining |
| Deleted rows are gone | `is_deleted = true` | Filter in metric definition |
| "Revenue" has one meaning | Gross, net, refunds, tax | Versioned definitions |
| A date is a date | Ordered, paid, delivered dates, UTC vs IST | Fixed time column per metric |
| Year starts in January | Indian financial year starts in April | Configurable calendar |
| NULL means zero | It means unknown, and `AVG` skips it | Explicit rule |
| Customer region never changed | History is lost if overwritten | Keep or explain history |
| `status = 3` is obvious | Only the app team knows | Code-to-meaning table |
| All money is comparable | Mixed currencies, paise vs rupees | Unit per column |
| This month is comparable | It is not finished | Compare equal periods |
| Data arrives on time | Late records change old totals | Store when the answer was computed |

### The most common silent error: join fan-out

One order with 2 items (100, 50) and 2 payments (90, 60):

```sql
-- WRONG: gives 300 and 300
SELECT SUM(i.price), SUM(p.paid)
FROM orders o
JOIN items i ON i.order_id = o.id
JOIN payments p ON p.order_id = o.id;

-- RIGHT: aggregate each side separately, gives 150 and 150
SELECT (SELECT SUM(price) FROM items)  AS item_total,
       (SELECT SUM(paid) FROM payments) AS paid_total;
```

The wrong query runs without any error. I ran both on a test database and got exactly these results.

---

## Part C: Safe connection recipe

Tested on PostgreSQL 16 with a two-tenant toy table. It is a starting point, not a finished security system.

### Database side (run by a DBA, never by the app)

```sql
CREATE ROLE agent_ro LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
  NOBYPASSRLS CONNECTION LIMIT 10;
-- set the password through your secrets tooling

GRANT USAGE ON SCHEMA sales TO agent_ro;
-- only safe columns; phone, email and name are not granted
GRANT SELECT (order_id, tenant_id, amount) ON sales.orders TO agent_ro;

ALTER TABLE sales.orders ENABLE ROW LEVEL SECURITY;
CREATE POLICY agent_tenant ON sales.orders FOR SELECT TO agent_ro
  USING (tenant_id = current_setting('app.tenant_id')::int);

ALTER ROLE agent_ro SET default_transaction_read_only = on;
ALTER ROLE agent_ro SET statement_timeout = '15s';
```

**Warning:** turning on row-level security affects every non-owner role on that table. Roles without a policy will see no rows. On a real system the DBA must plan this.

### What my tests showed

| Attempt | Result |
|---|---|
| Read the phone column | Blocked |
| Query without a tenant set | Error, no rows |
| Turn off the read-only setting, then DELETE | Blocked by permissions |
| `DELETE` hidden inside a `WITH` | Blocked |
| **One SELECT that calls `set_config`** | **Read the other tenant's rows** |
| **`set_config` hidden in a `query_to_xml` string** | **Tenant changed, other rows readable** |
| **`SELECT set_config('statement_timeout', ...)`** | **Timeout removed** |
| **View created by admin with default settings** | **Showed both tenants** |
| View with `security_invoker = true` | Only own rows |
| Separate database login per tenant | Switching had no effect |

Lessons:

- **Permissions are the real wall.** `read_only` and `statement_timeout` settings can be changed by the session.
- "Only SELECT allowed" is **not enough**.
- Allow a list of functions. Blocking a list of bad names will miss some.
- For strong isolation, use a **separate login per tenant or permission group**, chosen by the server:

```sql
CREATE POLICY t1_only ON sales.orders FOR SELECT TO agent_t1
  USING (tenant_id = 1);
```

### Starter validator

```python
import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope

ALLOWED_TABLES = {("sales", "orders")}
ALLOWED_FUNCS = (exp.And, exp.Or, exp.Sum, exp.Count, exp.Avg, exp.Min, exp.Max,
                 exp.Round, exp.Coalesce, exp.Nullif, exp.Case, exp.If, exp.Cast,
                 exp.Extract, exp.TimestampTrunc, exp.Abs, exp.Lower, exp.Upper)
BANNED = (exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop,
          exp.Into, exp.Lock, exp.Command)

class Rejected(Exception):
    pass

def validate(sql: str) -> str:
    try:
        statements = sqlglot.parse(sql, read="postgres")
        if len(statements) != 1 or not isinstance(statements[0], exp.Query):
            raise Rejected("only one SELECT is allowed")
        tree = statements[0]
        for node in tree.walk():
            if isinstance(node, BANNED):
                raise Rejected(f"not allowed: {node.key}")
            if isinstance(node, exp.Func) and not isinstance(node, ALLOWED_FUNCS):
                raise Rejected(f"function not on the allow list: {node.sql()}")
        for scope in traverse_scope(tree):   # tells real tables from CTE names
            for source in scope.sources.values():
                if isinstance(source, exp.Table) and \
                        (source.db, source.name) not in ALLOWED_TABLES:
                    raise Rejected(f"table not allowed: {source.sql()}")
    except sqlglot.errors.SqlglotError:
        raise Rejected("could not parse")
    return tree.sql(dialect="postgres")      # run exactly what was checked
```

With sqlglot 30.41.0 this accepted 4 normal queries and rejected 14 attack queries. Passing 14 attacks does **not** prove it is safe. Keep adding attacks. Add new functions one at a time.

### Running the query

```python
with engine.connect() as conn, conn.begin():
    conn.exec_driver_sql("SET TRANSACTION READ ONLY")
    conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"),
                 {"t": str(session.tenant_id)})   # from login, never from the model
    result = conn.execution_options(stream_results=True, no_parameters=True) \
                 .exec_driver_sql(validate(sql))
    rows = result.fetchmany(10_001)               # 10,001 rows means "cut off"
```

`true` in `set_config` limits the value to this transaction, so a pooled connection does not pass it to the next user.

Still to add: `EXPLAIN` cost check, per-source concurrency limit, TLS with certificate verification, audit record.

---

## Part D: Risks at each stage

**[C]** critical, **[H]** high, **[M]** medium.

### Design (before code)

| Risk | Fix |
|---|---|
| [H] Scope too big, everything half done | One vertical slice first |
| [H] Building on clean toy data | Use messy and large data |
| [H] No owner for metric meanings | Name a data steward |
| [C] Real private data in development | Public or synthetic data only |

### Phase 1: MVP

| Risk | Fix | Test |
|---|---|---|
| [C] LLM writes or drops data | Read-only privileges and validator | Ask it to delete |
| [C] Extra statements escape read-only | Parse, exactly one statement | `COMMIT; DROP ...` |
| [C] Running generated chart code | LLM returns JSON, never `exec` | Code in question |
| [C] Private data sent to model | Column tags, masking, approval | Inspect outgoing prompts |
| [C] Stored DB password leaks | Secrets manager, never logged | Search logs |
| [H] Connection form used to reach internal servers (SSRF) | Block internal addresses, restrict outbound network | Enter a metadata IP |
| [H] Expensive query overloads DB | Cost check, timeout, concurrency cap | Huge cross join |
| [H] Wrong result from fan-out | Grain and join rules | Known-answer cases |
| [H] Invented column or wrong table | Validate against schema, clarify | Ambiguous questions |
| [H] Malicious Excel or CSV (zip bomb, huge file, unsafe filename) | Size limits, random names, isolated parsing | Crafted files |
| [H] Spreadsheet formula injection on export | Escape text cells starting with `= + - @`, tab or return | Export `=1+1` |
| [M] Leading zeros or dates misread | Confirm column types | PIN codes, 03/04 dates |
| [M] Errors reveal schema | Generic user message, detail in logs | Force errors |

A real example: the reference Postgres MCP server relied on a read-only transaction, and `COMMIT;` followed by another statement escaped it. Another: Vanna (CVE-2024-5565) allowed remote code execution through generated Plotly code.

### Phase 2: Agentic

| Risk | Fix | Test |
|---|---|---|
| [C] Prompt injection in cell values, column names, files | Treat as data, limit tools and permissions | Plant instructions in a row |
| [C] One user loads another's thread | Check ownership on every ID | Swap IDs |
| [H] Vulnerable checkpoint libraries | `langgraph` 1.0.10+, Postgres checkpointer, stay patched | Dependency scan |
| [H] Endless loops and cost blow-up | Step, retry, token and time limits | Impossible question |
| [H] Resume repeats an action | In LangGraph the interrupted node **runs again from the start**. Make actions idempotent or put them after approval. | Resume twice |
| [H] Approved one query, ran another | Bind approval to the exact hash, with expiry | Change after approval |
| [H] One agent's error becomes another's fact | Pass query IDs and structured results | Inject a wrong value |
| [M] Old filter stays in follow-up | Show active filters | "What about last year?" |

### Phase 3: Analytics

| Risk | Fix |
|---|---|
| [C] LLM does the arithmetic | Match every number to a tool result |
| [C] Correlation presented as cause | Say "contributed to", list hypotheses |
| [H] Average of averages, ratios added up | Recompute from totals |
| [H] Simpson's paradox: total trend reverses inside groups | Check segments and mix |
| [H] Forecast trained on future data | Time-ordered backtests |
| [H] Forecast no better than simple | Compare with "same as last season" |
| [H] Testing many segments finds chance patterns | Correct for multiple tests, report effect size |
| [H] Festival spikes flagged as anomalies | Holiday calendar |
| [H] Missing data looks like a drop | Freshness check first |
| [M] Percentage error breaks near zero | Use MAE, WAPE or MASE |
| [M] Cleaning destroys originals | Work on copies, preview, approve, log |

### Phase 4: MCP and retrieval

| Risk | Fix |
|---|---|
| [C] MCP server acts with more rights than the user | Pass user identity, check at the server |
| [C] Private data, untrusted text and outbound sending together | Remove at least one of the three |
| [H] Malicious or changed tool description | Trusted servers, pinned versions, review changes |
| [H] MCP server open on the network | Authentication, local binding, origin checks |
| [H] Search returns another organisation's documents | Filter by permission **before** retrieval results reach the model |
| [H] Old or conflicting definitions | Versions, owner, expiry |

### Phase 5: Production

| Risk | Fix |
|---|---|
| [C] Permissions checked only in the UI | Enforce in API and database |
| [C] Cache serves another user's result | Permissions in the cache key |
| [C] Generated code escapes the sandbox | Strong isolation, no network, no secrets, resource limits |
| [H] Similar-meaning cache mixes 2025 and 2026 | Do not semantic-cache final numbers |
| [H] Script or tracking image in reports | Escape output, block remote content |
| [H] Private data in traces and logs | Redact before sending, set retention |
| [H] One user spends the whole budget | Quotas and rate limits |
| [H] Retry storm | Backoff with jitter, circuit breaker |
| [H] Supabase `service_role` key used by the app | It bypasses row security. Keep it out of request paths. |

### Phase 6: Deployment and operations

| Risk | Fix |
|---|---|
| [C] Database or Redis open to internet | Private network, authentication |
| [C] Secrets in Git or images | Secret scanning, rotate on leak |
| [H] Scheduled report runs after user lost access | Re-check at run time |
| [H] Two schedulers send duplicates | Unique run key |
| [H] Migration breaks the running version | Add first, switch, remove later |
| [H] Backup never restored | Practise restore |
| [H] Model removed or changed by provider | Pin model, rerun evals before switching |
| [H] Compromised package | Lock file, scans, wait before adopting brand-new releases |

### Industry checklists to quote

- **OWASP Top 10 for LLM Applications 2026:** prompt injection is first, then sensitive information disclosure and excessive agency.
- **OWASP Top 10 for Agentic Applications:** goal hijack, tool misuse, identity abuse, unexpected code execution, memory poisoning and more.

Go through both at the end of each milestone and note what you tested.
