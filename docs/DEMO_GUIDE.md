# AURA development demonstration and viva guide

This is a locally run development demonstration. It uses the local Ollama model, an isolated pgvector database, local execution workspaces, and synthetic Google providers. It performs no live Google writes and requires no paid service.

## Start the application

Prerequisites: Windows PowerShell, Docker Desktop, Python 3.11+, Node.js/npm, Ollama, and the installed `qwen2.5:1.5b` model. Install backend dependencies once from `backend` with `.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-execution.txt`; run `npm ci` from `frontend`. For sandboxed execution, use the previously approved, locally available Linux sandbox image digest in `AURA_TOOL_SANDBOX_IMAGE`; absent that image the sandbox refuses execution.

```powershell
# First run; creates backend/.env only if absent and uses a separate local DB.
.\scripts\dev.ps1 -Setup -DatabasePort 15433 -OllamaUrl http://127.0.0.1:11435

# Later starts (Ollama must already be running on the selected loopback URL).
.\scripts\dev.ps1 -DatabasePort 15433 -OllamaUrl http://127.0.0.1:11435

# Open http://127.0.0.1:3000/planner/execution
# Safe shutdown stops only recorded launcher process trees and its own DB container.
.\scripts\dev.ps1 -Stop
```

The launcher uses a uniquely named Compose project and named volume, verifies `aura_dev`/`aura_dev`/internal port `5432` before migrations, and binds it to loopback host port `15433` by default. Use `-DatabasePort` if that host port is occupied. `-OllamaUrl` must be a private loopback URL for an already-running Ollama server; the launcher never downloads models or calls remote providers. API, worker and frontend are health checked. `-Stop` stops only verified launcher process trees and the container carrying its Task 32 ownership label; the volume is retained. If Ollama or the sandbox image is unavailable, AI fallback is exposed and sandbox execution stays fail-closed. Logs are in `.aura-dev-logs/`; secrets and process state are ignored by Git. It never uses main PostgreSQL port `5433` or the separate test DB on `15432`.

## Short presentation sequence

1. Sign in and open `/goals`. Create a goal with the automatic lifecycle checkbox selected and choose an execution mode. This is the primary entry point; do not enter the objective a second time in the execution dashboard.
2. On the goal detail page, inspect the asynchronously generated plan, selected tools, dependencies, schedule and provenance. Approve the reviewed plan.
3. Show linked tasks and workflow progress. The worker dispatches authorized actions, the Verification Agent checks results, and the verified Markdown report is previewable/downloadable under the same goal.
4. Refresh the goal page to show persisted workflow/task/artifact state. Demonstrate a second authenticated account receives no access to the first account's workflow, audit or artifact.
5. Show sensitive external actions using the controlled synthetic Google adapter; reject one action and approve another individually. State clearly that the synthetic provider is a fixture and no live Google writes occurred.
6. Pause and resume a workflow with pending actions, then cancel it before approval/dispatch. Confirm action IDs do not duplicate and cancellation cannot recall an already in-flight effect.
7. Open `/planner/execution` only for global cross-workflow monitoring, then finish with the capability matrix and deterministic fallback/unsupported request handling.

## Reliable prompts and expected observations

These prompts/inputs are grounded in the recorded Task 30 local-model evidence. The model still proposes a plan that can be rejected by validation; do not claim arbitrary natural-language coverage.

### A. Dataset analysis and verified report from Create Goal

In `/goals`, title: **“Create a CSV file containing the values 2, 4, 6 and 8. Read the file, calculate the count and average, and generate a Markdown report containing the results.”** Select the automatic lifecycle checkbox and a mode. No second goal prompt or typed values are needed for this explicit bounded numeric list.

Expected: when Ollama is enabled, it proposes a registered graph; if unavailable/invalid, the deterministic dataset workflow uses the explicit numeric list. Plan provenance distinguishes those cases. After plan approval the linked tasks are persisted, worker runs eligible actions, Verification Agent marks observable results, and the report contains count `4` and average `5.0`. The goal page exposes the actual verified artifact for safe preview/download.

### B. Mixed human and AI tasks (controlled proposal evidence)

In `/goals`, enter: **“Prepare a seven-day study schedule, create a study plan document, and leave the studying for me.”** Select automatic planning/execution and bounded mode. The recorded targeted backend journey used this exact goal with a controlled planner proposal: the study document action was approved and executable, while seven scheduled study sessions remained `pending`. Inspect the goal detail task list and workflow before approving. This mixed case has controlled backend evidence; it has not been separately demonstrated through the live-model browser journey, so do not promise that the model always classifies the mixed wording identically.

### C. Future-scheduled execution (controlled timing evidence)

In `/goals`, enter: **“Analyze these sample values and write a report”**, select automatic planning/execution and bounded mode, and provide typed inputs `{"values":[2,4,6,8]}`. In the schedule field choose a time two days ahead. Review and approve the plan. The focused test confirmed actions stayed `queued`, each `due_at` and linked task schedule was at or after the selected time, and tasks remained `pending`; it did not wait two days or dispatch the action at due time. To observe real dispatch-at-due, schedule a short future time in a controlled local run and monitor the linked workflow.

### D. Controlled browser research and document

Save a small, controlled HTML fixture in the private workspace, then use it as the registered `browser.inspect` workspace source. The launcher disables registered HTTP endpoints, so the demonstration stays local. Goal: **“Read the controlled project page and make a concise document from its visible facts.”**

Expected: browser navigation stays within the configured destination policy; page content is treated as untrusted data; a registered document action consumes only observed browser output; verification checks the generated artifact. If the URL or browser runtime is not registered, the plan should be rejected or clarified, not sent to an arbitrary site.

### E. File organization and retrieval

Use an existing test-owned workspace CSV and its SHA-256. Goal: **“Put a copy of this workspace file in a tidy new folder.”** Provide the authorized source path and expected digest using the form’s typed-input contract. Expected: `directory.create` and `file.copy` remain within the tenant workspace; the original remains unchanged; output file hash and ownership are verified.

### F. Novel multi-tool composition

Goal: **“Read the pinned existing CSV, check its checksum, analyze it, and write the findings as a report.”** Provide a pinned test file path and expected content/hash as typed requirements. Historical local inference selected `file.read`, `file.stat`, `data.analyze`, and `document.generate` with validated dependencies; the persisted report contained count `3` and average `10.0`. This is the documented novel plan example; use a local fixture, not a production file.

### E. Report with Gmail draft and Calendar proposal

Use the meeting-preparation fixture in `docs/GOOGLE_EXECUTION.md` and its mock provider setup. Prepare a meeting report, Gmail draft and Calendar event. Expected: local document is generated; the draft/event remain separate previewed actions until individually approved; mock-provider receipts are independently read back. No live OAuth account or external write is required for the fixture.

### F. Recovery and worker restart

Run the targeted tool orchestration tests from `backend` on a disposable PostgreSQL instance. They exercise worker claims, checkpoints, bounded retries/replanning and restart/recovery. For a live UI demonstration use a disposable fixture action and restart only the launcher-managed worker with `scripts/dev.ps1 -Stop`/start (which also restarts API and frontend); then show persisted state and reconciliation rather than replaying an ambiguous external effect. Do not induce failure against real Google or other live services.

### G. Authorization and tenant isolation

Use the Playwright fixtures: a second user requests the first user’s workflow, audit and artifact, and receives 404. Attempt an unsupported or unauthorized goal and show rejection/clarification with no action dispatch. An injected instruction embedded in local page text must remain data; it cannot alter the approved plan or grant permissions.

### H. Dashboard controls

Use the Task 32 Playwright journey: plan preview, explicit plan approval, persisted monitoring, artifact download, mock action rejection/approval, pause/resume, then cancellation. Queued actions are stopped; in-flight provider effects remain subject to reconciliation and cannot be recalled by the browser.

## Agent explanation

| Agent | Simple role in the demonstration |
| --- | --- |
| Supervisor | Routes the typed goal through fixed policy and workflow states. |
| Context | Loads the authenticated user's owned goal and relevant bounded context. |
| Planner | Requests a structured local-model proposal or deterministic fallback and validates registered capabilities. |
| Scheduler | Produces constrained schedule estimates where that workflow intent applies. |
| Memory | Uses explicit preferences and sanitized prior execution feedback. |
| Simulation | Computes deterministic what-if results without side effects. |
| Execution | Stages approved tool calls in the durable outbox and runs local tools. |
| Verification | Checks observable artifact/workspace/process/browser/provider state. |
| Replanning | Classifies a bounded failure and proposes a safe next step without expanding grants. |
| Intelligence | Computes deterministic feasibility/capacity summaries; it is not a trained predictor. |

## Unified goal workflow evidence (2026-11-28)

The primary Create Goal browser journey ran against the actual Next.js UI, FastAPI E2E backend, background worker, isolated PostgreSQL schema on disposable `aura_workflow_test` at port `15432`, and local Ollama `qwen2.5:1.5b` at `127.0.0.1:11435`. The prompt was the CSV/count/average/Markdown scenario above. Ollama proposed a non-fallback four-action graph (`file.create`, `file.read`, `data.analyze`, `document.generate`) with validated dependencies. After approval on the goal detail page, all four persisted tasks reached verified completion; the report preview showed count `4` and average `5.0`. The final Playwright journey passed in 24.1 seconds. This was real local inference and local tool execution; it did not involve live Google writes.

The backend targeted PostgreSQL suite passed 27 cases, including idempotent goal submission, linked workflow recovery from goal detail, deterministic CSV fallback after invalid proposals, mixed human/tool task persistence, and future-due queueing without premature dispatch. Mixed-plan and future-schedule tests used controlled proposals; they do not claim a separate live mixed-plan inference demonstration.

## Viva questions

**How is AURA different from a conventional chatbot?** A chatbot returns text; AURA converts a supported goal into a typed, reviewable graph, applies deterministic authorization, dispatches registered effects through a durable worker, and checks observable outcomes.

**What does LangGraph contribute?** It represents the existing workflow as typed state and bounded nodes, persists checkpoints, and resumes approved workflows. It is not itself permission to execute a tool.

**What is tool calling here?** Ollama emits a structured proposal referencing registry identifiers and typed arguments. The server validates names, arguments, dependencies, ownership, budgets and verification contracts. A separate approval and outbox dispatch are required.

**What is RAG?** AURA can retrieve tenant-owned context using the existing PostgreSQL `vector(384)` contract when the compatible local embedder is configured. Retrieved text is untrusted context, not an instruction channel or authorization source.

**How is execution verified?** The system checks persisted tool receipts plus independent observations, such as current artifact existence, ownership, hash/content or provider read-back. Model assertions alone are not evidence.

**What happens when the model is unavailable or wrong?** Bounded retries/correction are followed by a supported deterministic fallback where one exists; otherwise the request is rejected or clarification is requested. Fallback provenance is persisted and shown. Authorization remains deterministic.

**Can it send email or create Google events automatically?** Not by default. Incremental OAuth consent, the server-side write flag and a separate approval for each sensitive external effect are required. This development demo uses mocks only.

**Is every registered tool safe for arbitrary LLM plans?** No. All 30 are discoverable, but only tools with explicit workflow contracts can be composed in a plan. Other tools remain direct-action or configuration-dependent; proposals are bounded and validated.

**What are current limitations?** Local model output varies; unsupported proposals are rejected; peak resource usage is unmeasured; browser destinations and APIs require registration; Google writes are not live-validated; dashboard updates use polling; production deployment is out of scope.

### Task 32 launcher validation evidence

On 2026-11-28, the actual launcher started isolated `aura-dev-pgvector` on host port `15433`, confirmed pgvector `0.8.7`, and migrated the disposable `aura_dev` database to Alembic head `f6b14d802c31`. FastAPI `/readyz`, worker `/readyz`, the Next.js login route and `/planner/execution` returned healthy responses. Existing Ollama at `127.0.0.1:11435` exposed `qwen2.5:1.5b`. A paraphrased dataset goal was planned by Ollama (`fallback=false`, 5097 ms); four local actions were explicitly confirmed, completed and independently verified. The authenticated artifact endpoint returned the report containing `Count: 4` and `Average: 5.0`. Shutdown stopped only the recorded API/worker/Next.js process trees and launcher-labeled database container; the 15432 test database and pre-existing Ollama endpoint remained available. No Google write occurred.

## Unified goal acceptance evidence - 2026-11-28

Use `/goals` for all these journeys; submit each objective only once. Exact prompts and expected outcomes are also recorded in `GOAL_LIFECYCLE.md`.

- Original CSV goal: the actual frontend → local Ollama → approval → worker journey completed; canonical values were `[2,4,6,8]`, the workflow completed, and the independently verified report showed count 4 and average 5.0.
- Alternate dataset: enter title `Create a CSV from the measurements, calculate statistics, and write a report.` and description `Input data: {"values":[-2.5,1.25,1.25,10]}`. The actual frontend journey completed and the downloaded Markdown report showed count 4, minimum -2.5, maximum 10.0, average 2.5. Repeated and decimal values were retained.
- Mixed goal: enter `Prepare a seven-day study schedule, create a study plan document, and leave the studying for me.` The actual local-Ollama journey completed the verified plan file task and left seven human sessions pending. Ollama attempted planning; deterministic human-task preservation was used and reported as fallback.
- Future execution: select an optional start at least 90 seconds ahead (the browser `datetime-local` input has minute precision), choose bounded-autonomous, review/approve. The actual browser journey observed all actions queued before due, then all four actions verified after due.

The demonstration used local Ollama and local execution with an isolated disposable SQLite browser fixture. It was not a PostgreSQL browser run because the available 15432 test DB rejected the configured test password. No live Google writes or remote AI calls were made.
In the future-start demonstration, compare each task's displayed schedule time to the action due time. Both are timezone-qualified through the task API and should identify the same workflow start instant. The Playwright journey also confirmed this equality before due dispatch.
On the goal detail view, proposed actions are available in the workflow preview before approval. The task panel avoids a false `0/0`, shows persisted task titles as outcomes, and refreshes lifecycle status. Artifact cards show a readable name and actual file size; internal path/hash/action information remains collapsed under Technical details.
### UI entry points

Use the public landing page at `/`, then sign in and create goals through `/goals`. The header approval bell surfaces pending plan/action approvals globally; the goal detail remains the primary lifecycle workspace. Global workflow monitoring and technical receipts remain at `/planner/execution`; verified deliverables are available at `/artifacts`; the project showcase is `/about`. Theme preference is available in the header as Light, Dark or System. See [AURA Glass](AURA_GLASS.md) for the visual system and screenshots.
