# Architecture and Data Pipelines

This is a **proposed design**. Nothing here is built yet.

## 1. High-level architecture

```mermaid
flowchart TB
    UI["Web app"]
    subgraph P["Our platform"]
        API["API: login, roles, rate limits"]
        ORCH["Orchestrator (LangGraph)"]
        WORK["Workers: long and scheduled jobs"]
        SEM["Semantic layer: metrics and joins"]
        LG["LLM gateway"]
        QG["Query gateway"]
        SBX["Isolated analysis sandbox"]
        APPDB[("Postgres: users, state, audit, search")]
        REDIS[("Redis: queue and cache")]
        FILES[("File storage and upload workspace")]
    end
    SRC[("Organisation replica or warehouse")]
    MODEL["Approved model: hosted or self-hosted"]

    UI -->|HTTPS| API
    API --> REDIS
    REDIS --> WORK
    WORK --> ORCH
    ORCH --> SEM
    ORCH --> LG
    ORCH --> QG
    ORCH --> SBX
    LG --> MODEL
    QG -->|read-only, TLS| SRC
    QG --> FILES
    SEM --> APPDB
    ORCH --> APPDB
    API --> APPDB
    SBX --> FILES
```

- The API puts each analysis on the queue, and a worker runs the orchestrator.
- **MVP:** API, orchestrator and gateways are modules in one codebase. Workers run the same code as a separate process. The sandbox is separate from day one.
- **Interview trap:** a module is not a security boundary. In production, make the query gateway its own service so only it can read source passwords.

## 2. What data crosses which boundary

```mermaid
flowchart TB
    subgraph ORG["Organisation"]
        DB[("Source data")]
    end
    subgraph US["Our platform"]
        QG["Query gateway: limit and mask"]
        CALC["Code calculates and verifies"]
        META["Approved names and definitions"]
        RED["LLM gateway: redact and check size"]
        ORCH["Orchestrator"]
    end
    subgraph EXT["Model"]
        LLM["LLM"]
    end

    DB -->|limited result| QG
    QG --> CALC
    CALC -->|small masked summary| RED
    META --> RED
    RED --> LLM
    LLM -->|plan, SQL draft, text| ORCH
    ORCH -->|SQL draft| QG
```

Never crosses to the model: passwords, connection strings, full tables, unapproved columns.

## 3. Query safety pipeline

```mermaid
flowchart TD
    A["SQL draft from model"] --> B{"User allowed on this source?"}
    B -->|no| X["Stop and audit"]
    B -->|yes| C{"SQL parses?"}
    C -->|no| R["Repair, max 3 tries"]
    R --> A
    C -->|yes| D{"Only one SELECT, allowed functions?"}
    D -->|no| X
    D -->|yes| N{"Names exist in user's approved schema?"}
    N -->|no| R
    N -->|yes| E{"Estimated cost OK?"}
    E -->|too high| F{"User approves and within hard limit?"}
    F -->|no| X
    F -->|yes| G["Wait for a concurrency slot"]
    E -->|yes| G
    G --> H["Read-only login, row rules"]
    H --> I["Run with timeout and row cap"]
    I --> J["Mask and audit"]
    J --> K["Result with query ID"]
```

- A syntax error or unknown name may be repaired. A **forbidden action ends the run**. A hidden column looks the same as a missing one, so nothing is revealed.
- The starter validator in file 02 covers only part of this flow (statement type, functions, tables).
- Every gate must **fail closed**: if the check itself crashes, the query does not run.

## 4. Pipeline: connecting a data source

```mermaid
flowchart TD
    A["Admin enters connection"] --> B["Check address is allowed"]
    B --> C["Connect with TLS"]
    C --> D{"Login can write or is superuser?"}
    D -->|yes| X["Refuse the connection"]
    D -->|no| E["Read catalog: tables, columns, keys"]
    E --> F["Profile small limited samples"]
    F --> G["Suggest private-data tags"]
    G --> H["Steward reviews tags, joins, metrics"]
    H --> I["Build search index for approved metadata"]
    I --> J["Publish schema version 1"]
```

**If it breaks:** a partly finished setup stays unusable. Never publish half a schema.

## 5. Pipeline: schema and data drift

```mermaid
flowchart TD
    A["Daily job, or failed query"] --> B["Read current catalog"]
    B --> C{"Different from saved version?"}
    C -->|no| D["Run freshness and quality checks"]
    C -->|yes| E["Save new version"]
    E --> F["Hide new columns until approved"]
    F --> G["Mark affected metrics unverified"]
    G --> H["Clear related caches and search entries"]
    H --> I["Notify data steward"]
    D --> J{"Checks pass?"}
    J -->|no| K["Warn on answers or block that metric"]
    J -->|yes| L["Update data-as-of time"]
```

**Interview trap:** a schema can stay the same while the **meaning** changes (a new status code). Value checks catch some of this. People catch the rest.

## 6. Pipeline: question to answer

The queue between API and orchestrator is left out here to keep it readable.

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant A as API
    participant O as Orchestrator
    participant S as Semantic layer
    participant L as LLM gateway
    participant G as Query gateway
    participant D as Source DB
    participant C as Analysis code

    U->>A: Ask question
    A->>O: Question and server-side permissions
    O->>S: Find allowed tables and metrics
    S-->>O: Definitions and joins
    O->>L: Understand and plan
    L-->>O: Structured plan
    alt Question is unclear
        O-->>U: Ask to clarify
        U->>O: Reply
    end
    O->>L: Draft SQL
    L-->>O: SQL draft
    O->>G: Validate and run
    G->>D: Read-only query
    D-->>G: Limited rows
    G-->>O: Result and query ID
    O->>C: Calculate and verify
    C-->>O: Checked numbers
    O->>L: Explain these numbers only
    L-->>O: Text
    O->>O: Check each number in text
    O-->>U: Answer, chart, SQL, data date, limits
```

## 7. Agent workflow

Purple = LLM. Green = code. Yellow = person.

```mermaid
flowchart TD
    I["Understand intent"]:::llm --> Q{"Clear?"}:::code
    Q -->|no| ASK["Clarify"]:::human
    ASK --> I
    Q -->|yes| PL["Plan"]:::llm
    PL --> AP{"Needs approval?"}:::code
    AP -->|yes| H["Approve plan"]:::human
    AP -->|no| SQL["Draft query"]:::llm
    H --> SQL
    SQL --> GW["Gateway run"]:::code
    GW --> TOOL["EDA, root cause, trend, forecast or anomaly tool"]:::code
    TOOL --> VER{"Verified?"}:::code
    VER -->|no, budget left| PL
    VER -->|no, budget used| PART["Report what is unverified"]:::code
    VER -->|yes| EX["Explain and describe chart"]:::llm
    EX --> FIN["Check claims and render"]:::code

    classDef llm fill:#ede9fe,stroke:#6d28d9,color:#111827
    classDef code fill:#dcfce7,stroke:#15803d,color:#111827
    classDef human fill:#fef9c3,stroke:#a16207,color:#111827
```

## 8. Life of one analysis

```mermaid
stateDiagram-v2
    [*] --> Queued
    Queued --> Planning
    Planning --> NeedsInput: unclear
    NeedsInput --> Planning: user replies
    Planning --> WaitingApproval: expensive
    WaitingApproval --> Running: approved
    WaitingApproval --> Cancelled: rejected or expired
    Planning --> Running: low cost
    Running --> Verifying
    Verifying --> Running: retry within budget
    Verifying --> Completed: passed
    Verifying --> Partial: cannot verify all
    Running --> Failed: error or timeout
    Running --> Cancelled: user cancels
    Completed --> [*]
    Partial --> [*]
    Failed --> [*]
    Cancelled --> [*]
```

Save each change of state in the database. That is how a restart knows where it was.

## 9. Pipeline: file upload

```mermaid
flowchart TD
    A["Upload"] --> B{"Size and type OK?"}
    B -->|no| X["Reject"]
    B -->|yes| C["Store in quarantine with random name"]
    C --> D["Parse in isolated process with limits"]
    D --> E{"Parsed safely?"}
    E -->|no| X
    E -->|yes| F["User confirms column types"]
    F --> G["Load into separate workspace database"]
    G --> H["Profile and tag private data"]
    H --> I["Ready to query through gateway"]
    I --> J["Delete after retention period"]
```

The workspace is separate from our app database, so a generated query can never reach users or audit tables.

## 10. Pipeline: scheduled report

```mermaid
flowchart TD
    A["Scheduler"] --> I["Insert run with unique key"]
    I --> B{"Insert worked?"}
    B -->|no| S["Skip duplicate"]
    B -->|yes| C["Put job on queue"]
    C --> D["Worker picks job"]
    D --> E{"Owner still has access?"}
    E -->|no| P["Pause schedule and notify admin"]
    E -->|yes| F["Run analysis through same gateways"]
    F --> G{"Success and verified?"}
    G -->|no| R["Retry with backoff, then alert"]
    G -->|yes| H["Save report"]
    H --> N["Send login-protected link"]
```

The unique constraint stops duplicates. "Check, then insert" does not. **Trap:** if queuing fails after the insert, the job is lost, so a sweeper must re-queue runs stuck in "created".

## 11. App database model

```mermaid
erDiagram
    ORGANIZATION ||--o{ MEMBERSHIP : has
    USER ||--o{ MEMBERSHIP : joins
    ORGANIZATION ||--o{ DATA_SOURCE : owns
    DATA_SOURCE ||--o{ SCHEMA_VERSION : has
    SCHEMA_VERSION ||--o{ COLUMN_META : lists
    DATA_SOURCE ||--o{ METRIC : defines
    ORGANIZATION ||--o{ ANALYSIS : contains
    USER ||--o{ ANALYSIS : starts
    DATA_SOURCE ||--o{ ANALYSIS : serves
    ANALYSIS ||--o{ QUERY_RUN : executes
    ANALYSIS ||--o{ ARTIFACT : produces
    ANALYSIS ||--o{ APPROVAL : needs
    ORGANIZATION ||--o{ SCHEDULE : owns
    SCHEDULE ||--o{ JOB_RUN : triggers
    ORGANIZATION ||--o{ AUDIT_LOG : records
```

## 12. Deployment (AWS example)

```mermaid
flowchart TB
    NET["Internet"] --> LB["Load balancer with TLS"]
    subgraph VPC["Private cloud network"]
        LB --> API["API containers"]
        WRK["Worker containers"]
        SBX["Sandbox: no internet, no secrets"]
        RDS[("RDS Postgres")]
        RED[("Redis")]
        SEC["Secrets Manager"]
        EG["Outbound filter"]
    end
    S3[("S3 storage")]
    ORG[("Organisation database")]
    MODEL["Model provider"]

    API --> RDS
    API --> RED
    RED --> WRK
    WRK --> RDS
    WRK --> SBX
    API --> SEC
    WRK --> SEC
    API --> S3
    WRK --> S3
    WRK -->|VPN or private link| ORG
    WRK --> EG
    EG --> MODEL
```

Here all source queries and model calls run in workers, so only workers need those routes. For a first demo, one server with Docker Compose is enough.

## 13. Pipeline: testing and release

```mermaid
flowchart TD
    A["Code, prompt, model or metric change"] --> B["Lint and unit tests"]
    B --> C["Integration and security tests"]
    C --> D["Accuracy evals"]
    D --> E["Dependency, secret and image scans"]
    E --> F["Staging and load test"]
    F --> G{"Release gates pass?"}
    G -->|no| X["Fix"]
    X --> A
    G -->|yes| H["Manual approval"]
    H --> I["Production, with rollback ready"]
    I --> J["Monitor and collect wrong answers"]
    J --> K["Add them as new test cases"]
    K --> A
```


---

# Scope Addendum — BI Integration, Dashboarding, Cleaning and Lineage Architecture

## 14. Expanded modular architecture

```mermaid
flowchart TD
    USER["User / Analyst"] --> API["FastAPI: auth, RBAC, quotas"]
    API --> ORCH["LangGraph orchestrator"]
    ORCH --> SEM["Semantic layer and metadata RAG"]
    ORCH --> QG["SQL Query Gateway"]
    ORCH --> ANALYTICS["Deterministic analytics tools"]
    ORCH --> CLEAN["Cleaning assistant"]
    ORCH --> DASH["Dashboard builder"]
    ORCH --> BI["BI Integration Layer"]
    QG --> SRC[("Read-only source DB / warehouse")]
    CLEAN --> WS[("Isolated derived workspace")]
    ANALYTICS --> LINEAGE["Lineage and evidence registry"]
    DASH --> LINEAGE
    BI --> T["Tableau connector"]
    BI --> P["Power BI connector"]
    BI --> LINEAGE
    LINEAGE --> REPORT["Reports / exports / audit"]
```

The BI Integration Layer is a connector abstraction with capability discovery. Each platform adapter has its own authentication, permission checks, API handling, rate limits and tests. Keep modules in the modular monolith initially; move to separate services only when operational needs justify it.

## 15. BI connector interface and operation lifecycle

```mermaid
sequenceDiagram
    actor U as User
    participant API as FastAPI
    participant P as Policy / approval service
    participant BI as BI connector interface
    participant C as Tableau or Power BI adapter
    participant EXT as BI platform API
    participant AUD as Audit / lineage

    U->>API: Request discovery, export, refresh or publish
    API->>P: Verify user, tenant, scope, target and action
    P-->>API: Allowed capability / approval requirement
    API->>BI: Typed operation request
    BI->>C: Platform-specific operation
    C->>EXT: API call using protected token
    EXT-->>C: Result / job ID
    C-->>BI: Normalized result
    BI-->>API: Result and platform reference
    API->>AUD: Record actor, action, target, outcome
    API-->>U: Status and link (platform access still applies)
```

**Default posture:** discovery and link retrieval only. Publishing, updating, refreshing or sharing BI assets is a separate capability, disabled until configured, authorized, tested and approved. Do not allow the LLM to bypass the policy service.

## 16. Data cleaning workflow

```mermaid
flowchart TD
    A["Profile approved dataset"] --> B["Detect quality issues"]
    B --> C["Propose typed transformations"]
    C --> D["Preview rows, counts and impact"]
    D --> E{"User / steward approves?"}
    E -->|No| X["Discard proposal"]
    E -->|Yes| F["Run in isolated derived workspace"]
    F --> G["Validate schema, counts, keys and metrics"]
    G --> H{"Checks pass?"}
    H -->|No| R["Mark failed; preserve source and prior version"]
    H -->|Yes| I["Save derived dataset and recipe version"]
    I --> J["Record lineage and audit event"]
```

The source connector remains read-only. Transformations are expressed as validated operations, not unrestricted LLM-generated scripts.

## 17. Dashboard and evidence lineage

Every dashboard/report artifact should record:
- analysis/job ID and creator;
- source IDs and source schema versions;
- query IDs/hashes and query timestamps;
- metric definition versions;
- transformations/cleaning recipe versions;
- filters, timezone, units and data-as-of timestamp;
- chart specification version;
- BI destination asset ID and publish/refresh action ID, if applicable.

Permission checks must be repeated when opening, exporting, sharing, refreshing or publishing artifacts. A saved dashboard must not become a route to data the viewer cannot access.

## 18. Cross-source analysis workflow

```mermaid
flowchart TD
    A["User requests multi-source analysis"] --> B["Check permission per source"]
    B --> C["Discover approved schemas and metrics"]
    C --> D["Steward-approved join mapping and grain"]
    D --> E["Profile keys and cardinality"]
    E --> F["Detect join fan-out and conflicts"]
    F --> G{"Quality and authorization checks pass?"}
    G -->|No| H["Clarify, request approval or refuse"]
    G -->|Yes| I["Execute bounded queries through each gateway"]
    I --> J["Reconcile aggregates and calculate deterministically"]
    J --> K["Return result with source-level lineage and caveats"]
```

Do not join sources based only on an LLM guess. Approval and cardinality checks are required for sensitive or ambiguous joins.
