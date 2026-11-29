# AURA architecture

AURA retains Next.js, FastAPI, SQLAlchemy, PostgreSQL and Alembic. The goal detail page is the primary workspace for a goal-linked execution lifecycle; the global execution dashboard remains available for cross-workflow monitoring and controls.

```text
backend/app/agents/       Ten agent packages
backend/app/workflows/    Typed state, graph, node adapters, checkpoint journal, registry
backend/app/tools/        Local task creation and guarded recovery
backend/app/api/routes/   Versioned workflow and grant endpoints
backend/app/integrations/ Existing Google adapters and credential storage
backend/alembic/          Additive workflow and grant migration
backend/tests/agents/     Agent tests
backend/tests/workflows/  Workflow API and concurrency tests
frontend/app/(private)/planner/workflows/  Workspace
frontend/components/workflows/             Grant controls
```

```mermaid
flowchart LR
    User[Authenticated goal] --> Supervisor
    Supervisor --> Context[Context and Memory]
    Context --> Planner[Planner: local Ollama proposal or deterministic fallback]
    Planner --> Validate[Typed schemas, registered tools, scope, dependencies and budgets]
    Validate --> Preview[Persisted plan preview]
    Preview -->|Approve or reject| Approval[Deterministic authorization]
    Approval -->|Approved scope only| Scheduler[Bounded dependency scheduler]
    Scheduler --> Outbox[Durable external-action outbox]
    Outbox --> Worker[Background worker and atomic claim]
    Worker --> Execution[Existing Execution Agent and registered tools]
    Execution --> Verification[Verification Agent checks observable state]
    Verification -->|Verified| Complete[Persisted completion and artifacts]
    Verification -->|Eligible bounded failure| Replanning[Replanning Agent]
    Replanning -->|Same approved scope| Scheduler
    Replanning -->|Expanded scope| Preview
    Supervisor --> Simulation[Read-only simulation]
```

For the unified goal submission, the goal API persists the goal and an idempotent planning request. The background worker advances that request through the existing LangGraph; validated plan approval creates linked task and schedule records, and eligible due actions use the existing outbox. See [GOAL_LIFECYCLE.md](GOAL_LIFECYCLE.md) for classifications and progress synchronization.

```mermaid
sequenceDiagram
    actor User
    participant UI as Goal creation/detail UI
    participant API as Goal API
    participant DB as PostgreSQL
    participant Worker as Existing execution worker
    participant Graph as Existing LangGraph
    participant Outbox as Durable outbox/tools
    User->>UI: Submit goal with automatic lifecycle enabled
    UI->>API: POST goal + idempotency key + mode + schedule
    API->>DB: Persist goal and linked planning request
    API-->>UI: Return goal and workflow ID (planning)
    Worker->>DB: Claim planning request
    Worker->>Graph: Supervisor, context, Planner, scheduler, simulation
    Graph->>DB: Persist validated plan and approval checkpoint
    UI->>DB: Poll goal/workflow/task state
    User->>UI: Review and approve plan
    UI->>Graph: Resume existing checkpoint
    Graph->>DB: Persist linked tasks, schedule and runtime
    Worker->>Outbox: Dispatch authorized actions when due
    Outbox->>DB: Store receipts and action state
    Worker->>Graph: Verify and synchronize goal progress
    UI-->>User: Show verified tasks and artifacts
```

The ten existing agents remain the single workflow architecture. The Supervisor routes typed intents and owns no model-derived permissions. The Planner may call the configured loopback Ollama provider for a structured proposal; deterministic supported paths remain available. Backend schemas, registry allowlists, tenant ownership, grants and workflow budgets validate every proposal before the graph or outbox can execute it. Goal descriptions and retrieved content are data, not policy.

Graph state carries tenant, run and thread IDs, intent, scope, tool plan, dependency/runtime status, decisions, evidence and trace. Graph routes and retries are bounded. PostgreSQL workflow mutations set statement and lock timeouts. Manual approvals expire after 24 hours. Remote tracing is disabled during graph invocation. Local model generation is optional; it cannot execute a tool or authorize an effect.

At the approval boundary, the API commits a restricted checkpoint journal to PostgreSQL. Later requests restore it through LangGraph. Terminal runs clear the journal and retain results. Local writes, grant use, verification and the terminal result commit together. Starts use a client UUID and request fingerprint. Mutations use revisions. [LangGraph interrupt contract](https://docs.langchain.com/oss/python/langgraph/interrupts)

## HTTP contract

All paths require JWT authentication. FastAPI exposes machine-readable schemas at `/openapi.json`.

| Method and path | Contract |
| --- | --- |
| `POST /api/v1/workflows` | Start `plan_goal` or `simulate` using a fresh UUID. Use `previous_run_id` for a replan or `grant_id` for scoped local execution. |
| `GET /api/v1/workflows` | Up to 20 recent owned runs |
| `GET /api/v1/workflows/{id}` | Owned run status and result |
| `POST /api/v1/workflows/{id}/transition` | Approve, reject, pause, resume or cancel using the current revision |
| `GET /api/v1/workflows/{id}/audit` | Node outcomes and timestamps |
| `GET /api/v1/workflows/{id}/verification` | Recheck the task receipt |
| `POST /api/v1/workflows/{id}/undo` | Requires `confirm: true` and current revision |
| `GET, POST /api/v1/autonomy/grants` | List up to 50 owned grants or give scoped consent |
| `POST /api/v1/autonomy/grants/{id}/transition` | Pause, resume or revoke |
| `POST /api/v1/autonomy/stop` | Revoke current grants |
| `DELETE /api/planner/preferences` | Reset stored planning preferences |
| `PUT /api/v1/context/sources` | Index or reindex an owned goal, task or UTF-8 text/Markdown document with `authorized: true` |
| `GET, DELETE /api/v1/context/sources/{source_id}` | Read index status or revoke and purge the source |
| `POST /api/v1/context/search` | Semantic search over the owner's active corpus. Returns scores, chunk text and source/version references. |

A manual start accepts `{"intent":"plan_goal","run_id":"0142195d-2ccb-4b62-83e4-c25fb6852824","goal_id":42,"target_date":"2030-01-02","task_count":5}`. Simulation accepts a `scenario` matching the existing what-if schema. Refresh after a 409 revision conflict.

## Context retrieval

`backend/app/agents/context/` owns embedding, ingestion and retrieval. The context models and Alembic revision `53c42be41d70` store a tenant-owned source and overlapping 800-character chunks with 384-dimensional embeddings. A stable source identity and content digest make same-source retries idempotent. Document updates reuse the client `document_id`. Goal/task inputs use `kind` and `local_id`. Only title and description are indexed for local records. Edits to indexed goal/task fields invalidate and purge old chunks, and deletions cascade. Submit another authorized PUT to reindex; DELETE immediately revokes the index authorization.

Search filters by authenticated owner, active version and encoder revision in SQL before ranking with pgvector cosine distance. It uses exact search, up to 8 chunks, a 0.2 similarity floor, 100 sources per owner and 16,000 characters per source. Graph retrieval includes the selected goal, its indexed tasks and owned documents. The Planner receives one snapshot containing the goal fields and up to four provenance references. The rule planner adds a fixed reminder to review relevant sources. Retrieved text stays outside agent prompts, workflow state, plans and logs. Ingestion rejects recognized credential patterns, and context request validation suppresses caller input in logs. Integrations and OAuth records are outside ingestion scope. Owners must exclude credentials and unauthorized content from documents.

Execution checks the goal version and locks and revalidates referenced source versions in the write transaction. Updates, deletion, revocation and encoder revision changes cause a conflict for affected previews. Adding unrelated sources leaves existing previews valid. The workflow UI displays the provenance stored at preview time. An unavailable encoder yields a goal-only workflow and a 503 from search or ingestion.

### Setup and rollout

Install the approved `sentence-transformers` dependency in the backend environment and stage a trusted local CPU model directory that produces 384-dimensional embeddings. Set `CONTEXT_MODEL_PATH` and `CONTEXT_MODEL_REVISION` in the backend environment. Change the revision when weights, preprocessing or chunking change, then reindex with consent. Enable pgvector on the target PostgreSQL server and apply `alembic upgrade head` from `backend/` before starting the updated backend. Keep the encoder offline. SQLite cosine scoring is limited to isolated tests. Binary document parsing, automatic re-embedding and external connectors are outside this release.

## Readiness

| Area | State |
| --- | --- |
| Local graph, permissions and recovery | Implemented with transactional task creation, typed verification and conditional undo. |
| UI | Workflow history, plan and schedule estimates, simulation, replanning, grants, verification and undo use real API data. |
| Planning depth | Explicit milestone and task dependency graphs remain open. Approval creates tasks. Actual daily schedule approval continues through the existing daily planner. |
| Context and memory | Owned goals, working preferences and opt-in local retrieval are implemented. PostgreSQL vector execution still needs an extension-enabled verification run. External connectors and arbitrary durable facts remain open. |
| Intelligence | Deterministic workday feasibility and overdue count. Trained prediction requires evaluated data. |
| External effects | Transactional outbox, leased retries, dead letters and provider compensation are future work. |
| Operations | Distributed rate limiting, durable OAuth state, automated retention, full accessibility QA and production deployment remain open. |

## External action release boundary

External actions are one-resource, one-effect previews stored in `external_actions`. Confirmation binds a request UUID, user, goal, provider, operation, payload fingerprint, expiry and revision. Dispatch requires an allowlisted adapter. The default registry is empty, so external writes stay disabled. Run the bounded worker with `python -m app.agents.execution.worker`. Retries require evidence of no effect. Uncertain outcomes use lookup. Callback ingestion and compensation require provider-specific authentication and tests before production use. Database transactions provide atomic local state only.

Release gates: [Release readiness](RELEASE_READINESS.md).

## Tool-enabled execution

The Execution Agent runs typed, goal-scoped tool calls through the existing external-action approval and outbox lifecycle. An optional owned workflow ID binds a tool action to its LangGraph run without putting the effect in the checkpoint journal. A durable worker claim precedes each effect. The Verification Agent validates receipts and checks artifact hashes in a private virtual workspace. Python and fixed commands run in networkless Linux containers. Playwright processes static HTML in an isolated Chromium context and sends explicitly approved submissions through the registered HTTPS broker. See [Advanced Execution Agent](EXECUTION_TOOLS.md) for setup, schemas, limits, and operations.

## Google productivity integrations

An optional write capability connects a tenant-owned encrypted Google grant to an approved registry call. The outbox persists the provider lookup plan before dispatch and persists the acknowledged identifier before independent verification. Rate-limit rejections can retry within the original approval window. Ambiguous requests require provider-specific read-only reconciliation. The existing read-only Google grant remains separate. See [Google productivity execution](GOOGLE_EXECUTION.md).

## Goal-driven tool plans

Task 29 adds an execute_tools intent to the existing LangGraph workflow. It checkpoints a typed dependency graph and reviews the plan fingerprint before creating any tool actions. The worker stages deterministic outbox actions atomically with the workflow ledger, dispatches only within the scoped grant, and advances based on verified outcomes. See [Goal-driven tool orchestration](TOOL_ORCHESTRATION.md), including the approval modes, recovery behavior and resource limits. The decision to keep tool effects out of replayable graph steps follows [LangGraph's durable execution model](https://docs.langchain.com/oss/python/langgraph/durable-execution).

## Local planning intelligence

Ollama adds an optional loopback-only interpretation stage to the existing Planner. The model receives compact descriptions and typed schemas for registered tools and sanitized relevant context. It may propose a typed action graph; AURA rejects fabricated tools, invalid arguments, invalid dependencies, unauthorized scope and unsupported verification contracts. The accepted plan continues through the existing workflow checkpoint, approvals, budget checks, outbox, worker and independent verification. Deterministic supported paths are the fallback when inference is unavailable or malformed. See [Local AI in AURA](LOCAL_AI.md) and the [development capability matrix](CAPABILITY_MATRIX.md).

## Local development release

The Windows launcher is `scripts/dev.ps1`; it starts only the dedicated loopback pgvector development database at port 15432, applies migrations to that database, then starts FastAPI, the worker and Next.js after health checks. It refuses a configured or occupied database/port outside its explicit scope and tracks only processes it launched. The demo, validation evidence and known limitations are in [DEMO_GUIDE.md](DEMO_GUIDE.md), [TEST_REPORT.md](TEST_REPORT.md), and [RELEASE_READINESS.md](RELEASE_READINESS.md). This does not certify production readiness.

## Goal lifecycle UI and project showcase

The goal detail workspace remains the primary place to follow a goal, while `/planner/execution` is the global monitoring and audit view. The authenticated header polls the existing workflow/goal APIs for plan and staged-action approvals; approve/reject decisions use existing transitions, and deferral is local to that browser for one hour. Closing or pressing Escape defers and never approves. The Artifacts workspace lists verified tenant-owned deliverables from existing workflow contracts. See [AURA Glass](AURA_GLASS.md) for design tokens and [evidence screenshots](evidence/).

The `/about` page describes the existing ten-agent registry and registered tool capabilities. It is explanatory UI, not proof that every registered integration is configured or live-enabled. Visual/Axe coverage in this iteration is focused on public home and About; other authenticated routes still require broader screenshot review.
