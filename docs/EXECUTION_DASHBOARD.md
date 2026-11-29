# Execution Dashboard

Task 31 adds `/planner/execution` to the existing authenticated Next.js workspace. It uses the existing workflow, tool, action, grant, AI-status and outbox APIs; it does not create another execution engine.

## Capabilities

- Submit a natural-language goal, typed JSON requirements, execution mode and bounded resource budget. Review the model/fallback provenance, tool sequence, typed arguments, dependencies and expected outcomes before approval.
- Monitor persisted workflow/action state, verification, receipts, retries, grant limits and the execution audit timeline. The UI refreshes authenticated state every two seconds while a run is active, pauses polling in hidden tabs, restores the selected run from session storage, and refreshes again after reload. SSE is not currently exposed by the backend, so polling is the live-update mechanism.
- Approve or reject a plan; approve, revoke or reconcile an individual action; pause, resume, cancel or revoke a bounded grant when its persisted state permits it. Confirmations explain that cancellation/revocation cannot recall an already in-flight provider effect.
- Discover registered tools grouped by capability, with permissions, risk, limits, workflow eligibility, availability and validation provenance. Credential-like values are redacted from displayed structured arguments.
- Browse and safely preview verified artifacts and download them as attachments. The API is tenant-scoped, checks that the workflow/action belongs to the authenticated user, re-verifies current artifact bytes and digest, and only returns allowlisted media. HTML is never rendered as active content.
- View configured AI provider/model, Ollama availability and discovered local models, fallback availability and sanitized errors in the dashboard and settings page. Configuration changes and secrets remain server-side.

## APIs added or extended

- `GET /api/v1/workflows/{run_id}/artifacts`
- `GET /api/v1/workflows/{run_id}/artifacts/{action_id}/{index}`
- Existing `GET /api/v1/external-actions/tools` now includes workflow eligibility, configured state and validation provenance in each tool's metadata.

All endpoints use the existing bearer authentication and tenant ownership checks. Artifact downloads return `Content-Disposition: attachment`, `X-Content-Type-Options: nosniff`, and private no-store caching.

## Reproduce local validation

Run the frontend quality checks from `frontend`:

```powershell
npm run lint
npx tsc --noEmit
npm run build
```

For browser journeys, start the existing disposable PostgreSQL service on host port `15432`, Ollama on loopback port `11435` with the configured local model, and run from `frontend`:

```powershell
$env:AURA_TEST_POSTGRES_URL = 'postgresql+psycopg://aura_test:<disposable-password>@127.0.0.1:15432/aura_workflow_test'
$env:AURA_E2E_AI_PROVIDER = 'ollama'
$env:AURA_E2E_OLLAMA_URL = 'http://127.0.0.1:11435'
$env:AURA_E2E_PYTHON_COMMAND = '..\backend\.venv\Scripts\python.exe e2e/backend.py'
npx playwright test e2e/execution-dashboard.spec.ts
```

The E2E backend validates the database identity/port, creates a unique disposable schema and runs a local worker. It registers a synthetic calendar provider; it never performs live Google writes. The local AI provider is selected only for this opt-in test process.

## Validation evidence

- `npm run lint`: passed.
- `npx tsc --noEmit`: passed.
- `npm run build`: passed, including static generation of `/planner/execution`.
- `backend/tests/workflows/test_tool_orchestration.py::test_verified_artifact_download_and_cross_tenant_isolation`: passed against the disposable PostgreSQL instance; verified content downloaded and a second tenant received 404 for list and download.
- `frontend/e2e/execution-dashboard.spec.ts`: **3 passed** (33.7 seconds) using Ollama `qwen2.5:1.5b` and the isolated PostgreSQL schema. The local-model journey exercised the browser UI, actual Ollama four-tool plan, persisted worker execution, independent verification, verified Markdown download/content check, reload recovery, and cross-tenant workflow/audit/artifact denial. Other journeys covered approval/rejection against a synthetic calendar adapter and cancellation before dispatch.

## Limits and handoff

- Google capability state is marked disabled or mock-validated based on server configuration; no live Google write is claimed or performed. Provider-specific consent and separate action approval remain authoritative.
- Live refresh uses polling, not server-sent events. The interface depends on the existing APIs; backend SSE should be added only if a later task requires push delivery.
- Artifact types and preview support follow the backend allowlist. Unsupported types remain downloadable only when the backend verifies their current content; HTML/script previews are not supported.
- Task 32 browser coverage validates pause/resume while a real backend worker is attached: action IDs remain stable, no new action dispatches while paused, and resume continues without duplicate actions. A single conflict refresh/retry is used for pause/resume when the worker advances a persisted revision between polling and click. Cancellation and grant revocation still cannot recall an in-flight provider effect.
- Remaining UI scope is pagination/retention controls and a richer dependency graph. SSE remains deferred; the existing two-second authenticated polling is retained.

## Task 32 final dashboard evidence

The final focused Playwright run completed **3/3 journeys** against the actual dashboard, FastAPI, Ollama and disposable PostgreSQL. It exercised a novel Ollama-generated local workflow through approval, worker execution, persisted verification, safe preview and verified download; page refresh recovery; cross-tenant denial for workflows, audit and artifacts; mocked Calendar approve/reject/revoke; and pause, no-dispatch observation, resume with stable action IDs, then cancellation. The same run checked keyboard focus, mobile viewport overflow, tool discovery, Ollama/fallback status and budget presentation. No live Google write was performed.
