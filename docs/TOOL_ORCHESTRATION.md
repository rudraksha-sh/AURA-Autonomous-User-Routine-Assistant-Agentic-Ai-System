# Goal-driven tool orchestration

Task 29 extends the existing LangGraph workflow and outbox. The registry contains 30 tools. The Planner provider can see the catalog, schemas and evidence types. The Supervisor permits a seven-tool subset with implemented workflow contracts. The deterministic provider supports three goal families and rejects unsupported or ambiguous goals.

## Supported goals

| Example goal title | Requirements | Selected workflow |
| --- | --- | --- |
| Analyze a dataset and generate a report | Optional values array of up to 200 integers and report_title | Create a CSV, analyze it with a fixed Python program in Docker, and render a verified Markdown report. With no sandbox image configured, the Planner selects the native CSV analyzer. With Docker configured, the same analyzer is a reviewed alternative for a definite sandbox failure. |
| Inspect a browser page and generate a document | html, selector, optional expected_text and report_title | Pin the source by workspace path and SHA-256, observe the approved DOM element using real Chromium, then render a clearly quoted Markdown report. |
| Prepare a meeting with Gmail and Calendar | recipient, title, notes, offset-aware start and end, IANA timezone | Render the meeting report. Then stage a Gmail draft with the report attached and a Calendar event with a popup reminder. The two approved provider actions can run concurrently. |

Goal titles use a bounded, case-insensitive grammar. Short forms Dataset report and Browser report are also accepted. Goal descriptions, context retrieval, tool output, and memory text cannot add tool calls or permissions. Requirements supply data only within the selected recipe. A replaceable ToolPlanProvider contract is available for Task 30.

## Start and approve

Create or reuse an owned goal through the existing Goals API. POST an execution request to /api/v1/workflows. For example:

```json
{
  "intent": "execute_tools",
  "run_id": "894e78f9-ef41-47a1-b1fc-4654e13eb08d",
  "goal_id": 42,
  "mode": "bounded_autonomous",
  "requirements": {"values": [2, 4, 12]},
  "budget": {
    "max_actions": 4,
    "max_retries": 1,
    "concurrency": 2,
    "duration_minutes": 10,
    "artifact_bytes": 65536,
    "sandbox_cpu_seconds": 12,
    "sandbox_memory_mib": 256,
    "spending_cents": 0
  }
}
```

Review result.tool_plan, the dependency layers in result.tool_schedule, and the resource simulation. POST approve with the current revision and result.tool_plan.fingerprint as plan_fingerprint to /api/v1/workflows/{run_id}/transition. The plan fingerprint covers the exact templates, allowed alternatives, resource namespace, capability bindings, mode and budgets. Changing the goal or applicable runtime configuration may require a new preview.

| Mode | Approval rule |
| --- | --- |
| manual | Approve the frozen plan, then confirm each staged action using the existing external-action API. |
| semi_autonomous | Confirm the frozen plan. Only low-risk workspace actions execute automatically. Sandbox, browser and external actions require individual confirmation. |
| bounded_autonomous | Confirm the frozen plan. Verified dependencies can release the approved workspace actions, fixed sandbox analysis and pinned offline browser calls. Sensitive provider writes still require individual confirmation. |

Progress is available at GET /api/v1/workflows/{run_id}. To see exact action arguments and receipts, list external actions with workflow_run_id. Confirm sensitive actions using their own action fingerprint, revision and consent version. Use the workflow transition endpoint for pause, resume and cancel. For semi-autonomous and bounded runs, the workflow reports its scoped grant ID. Pause or revoke it using the existing autonomy endpoints. The emergency stop cancels active tool workflows and revokes pending permissions.

## Durability and evidence

The graph checkpoints the approval interrupt and persists a verified-dependency ledger in the existing workflow row. The worker advances the same graph in short transactions. A workflow lock serializes staging. The outbox action and ledger reference commit atomically using deterministic action IDs. Per-workflow limits are rechecked before dispatch, and canonical arguments are rebuilt only from approved constants and verified, type-checked outputs. Deployment can run multiple workers on PostgreSQL. A per-process dispatch pool is capped at four, with a stricter per-workflow budget of at most three.

The maximum action count includes alternatives. Retries share one workflow budget. Only explicit no-effect quota rejections retry the same provider action. A confirmed local sandbox failure can switch once to its approved analyzer within budget. The earlier action and its evidence stay in the ledger. Expired approvals, revoked grants and paused workflows block new dispatch. In-flight effects can still finish and are recorded separately. The worker can recover a locally written artifact after a lost acknowledgement by checking its approved bytes. Ambiguous provider calls remain unknown until a read-only reconciliation establishes the outcome.

The registry labels receipt, workspace, process, browser and independent provider evidence. GET /api/v1/workflows/{run_id}/verification reports per-step evidence and aggregate status. It rechecks current local artifact state and uses the stored independent Google read for provider evidence. Individual Google action verification performs a fresh provider read where supported. Generic HTTP or browser submissions can retain their transport receipt, with independent verification explicitly reported as unverified. Workflow verification distinguishes success, partial completion, failure and unknown. Memory feedback preserves sanitized step classifications and strategy identifiers. It excludes raw content, scripts and credentials.

The sandbox keeps its existing Docker restrictions, including 128 MiB of memory, a half-CPU share, a per-process CPU ulimit and an eight-second wait. Workflow reservations cap sandbox attempts and concurrent sandbox memory. Output-producing nodes receive individual byte caps and consume the aggregate artifact reservation. Workspace limits still apply. The plan authorizes zero spending and exposes no payment actions.

## Browser continuation and provider boundaries

For a multi-action browser flow, supply session_input with selector and value. One action fills the approved native input and verifies its value. A later action restores just that observed value in a new sandboxed browser context, against the same hashed page, in the same workflow and before its deadline. Contexts close after each action. No persistent Chromium profile, cookies, browser storage, or remote session is retained. Scripts, network subresources and browser submissions remain blocked. Browser wall time, source size, steps and output are bounded. Host-wide Chromium CPU and RSS require limits at the service/container level.

Google writes remain disabled by default. They retain incremental OAuth, encrypted tenant-owned grants and independent per-action approval. Calendar conflict checking remains point-in-time. Gmail draft discovery remains bounded. Drive tools retain their existing Docs body-editing limits. Task 29 was tested through controlled provider fixtures.

## Setup and handoff

Use the existing [local setup](SETUP.md), [execution prerequisites](EXECUTION_TOOLS.md), and [worker runbook](WORKER_MONITORING.md). Set an absolute AURA_TOOL_WORKSPACE_DB path in a private directory, install Chromium for browser goals, and supply a trusted Linux Docker image ID for the sandbox path. Use the same settings in the API and worker. The meeting workflow also requires the documented [Google capabilities](GOOGLE_EXECUTION.md). The test fixture supplies them locally. No new database migration is required.

Task 30 can implement ToolPlanProvider with a local model and constrained structured output. Keep the Supervisor allowlist, dependency validator, deterministic security checks, approval hashes, and verification contracts outside model control. Add offline evals for unsupported or injected goals and tool argument generation. Task 31 should expose mode selection, plan and budget review, dependency progress, sensitive confirmations, per-step evidence, reconciliation, and grant controls. Keep raw receipts and provider data available only to their authenticated owners.

## Task 29 changed paths

- Execution tools and worker in backend/app/agents/execution/browser_tools.py, backend/app/agents/execution/google_tools.py, backend/app/agents/execution/outbox.py, backend/app/agents/execution/registry.py, backend/app/agents/execution/sandbox.py, backend/app/agents/execution/tool_agent.py, backend/app/agents/execution/worker.py, backend/app/agents/execution/workspace.py, and backend/app/agents/execution/workspace_tools.py.
- Existing agents in backend/app/agents/memory/agent.py, backend/app/agents/planner/tool_planner.py, backend/app/agents/replanning/agent.py, backend/app/agents/supervisor/agent.py, backend/app/agents/supervisor/schemas.py, backend/app/agents/verification/agent.py, and backend/app/agents/verification/schemas.py.
- Workflow and authorization interfaces in backend/app/api/routes/autonomy.py, backend/app/api/routes/workflows.py, backend/app/schemas/autonomy.py, and backend/app/schemas/workflow.py.
- Graph and ledger in backend/app/workflows/graph.py, backend/app/workflows/nodes.py, backend/app/workflows/registry.py, backend/app/workflows/state.py, backend/app/workflows/tool_contracts.py, backend/app/workflows/tool_plan.py, and backend/app/workflows/tool_runtime.py.
- Tests in backend/tests/workflows/test_google_execution.py and backend/tests/workflows/test_tool_orchestration.py.
- Documentation in docs/ARCHITECTURE.md, docs/EXECUTION_TOOLS.md, docs/GOOGLE_EXECUTION.md, and docs/TOOL_ORCHESTRATION.md.

The existing Alembic head is f6b14d802c31. Task 29 adds no migration.

## Task 29 validation evidence

On November 26, 2026, the affected workflow and worker suites completed with **90 passed, zero failures, and zero skips in 114.77 seconds** on the verified disposable PostgreSQL instance at 127.0.0.1:15432. The suite emitted one existing sentence-transformers deprecation warning. A separate **1 passed in 5.95 seconds** run exercised a fresh worker process against the same isolated workflow schema. Port 5433 was unused.

| Demonstration | Observed result |
| --- | --- |
| Dataset → Python → report | The real Docker analyzer processed 2, 4, and 12. The workspace report contained an average of 6.0. Each action dispatched once. |
| Browser → document | Real Chromium extracted the controlled page's text and a separate run continued a verified form value across worker polls. The workflow treated injected instructions as page text and issued no mail action. |
| Report → Gmail draft and Calendar | The provider fixture observed the approved report attachment and Calendar event. A barrier confirmed that the independently approved writes reached their respective adapters concurrently. |
| Replanning and budgets | A definite Python exit failure selected the approved native analyzer without recreating the dataset. A four-action budget completed. A three-action budget stopped before report generation and recorded partial completion. A zero CPU budget prevented plan approval. |
| Recovery | The worker recovered an already-written artifact after lease expiry by reading its approved bytes. A missing artifact left the action unknown. A fresh OS process completed a pending workflow, with one attempt per action. Lost mocked Google acknowledgements required independent reconciliation. |
| Authorization and verification | Tests covered cross-tenant artifact and action denial, unsupported goals, bad dependencies, pause and resume, cancellation, and revocation while a provider write was in flight. Modifying a completed report produced changed evidence and partial aggregate verification. |

From the backend directory with the guarded disposable AURA_TEST_POSTGRES_URL configured, set AURA_TASK27_IMAGE to the locally installed sandbox image ID and run the following. Chromium and the optional execution requirements must be installed.

```powershell
.venv/Scripts/python.exe -m pytest -q -rs tests/workflows tests/agents/test_worker_supervision.py --deselect tests/workflows/test_tool_orchestration.py::test_fresh_worker_process_finishes_started_tool_workflow
.venv/Scripts/python.exe -m pytest -q tests/workflows/test_tool_orchestration.py::test_fresh_worker_process_finishes_started_tool_workflow
```

The dataset and Chromium runs were real local execution. Google calls used controlled fixtures only.

## Task 30 local goal interpretation

Ollama can interpret paraphrased goals into the existing workflow contracts. Dataset and browser workflows can produce verified PDFs, and an owned file can be copied into a workflow-scoped folder. The three deterministic goal families remain available as fallback. See [Local AI in AURA](LOCAL_AI.md) for provider configuration, supported inputs, status fields and Task 31 handoff.
