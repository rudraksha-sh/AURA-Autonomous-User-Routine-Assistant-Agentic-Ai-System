# Development capability matrix

This matrix reflects the implementation and evidence available for the local development release. “Real local” means a local runtime/provider or isolated workspace; it does not imply production-grade reliability or arbitrary-plan coverage.

## Execution tools (30 registered)

| Registered tools | Capability | Status and boundary |
| --- | --- | --- |
| `file.create`, `file.read`, `file.update`, `file.copy`, `file.move`, `file.search`, `file.stat`, `directory.create` | Tenant/workflow-owned workspace file operations | **Implemented and real-local validated.** Paths are constrained to the private workspace; generated artifacts are independently checked. |
| `data.analyze` | Bounded CSV/statistics analysis | **Implemented and real-local validated.** Supported input and output formats are bounded and schema-checked. |
| `document.generate` | TXT, CSV, JSON, Markdown, PDF and DOCX report artifacts | **Implemented and real-local validated.** PDF/DOCX require their installed optional execution dependencies. |
| `sandbox.python`, `sandbox.command` | Python and fixed allowlisted command execution | **Implemented and real-local validated** with Docker. Fails closed without a pinned sandbox image/runtime. No unrestricted shell. |
| `browser.inspect`, `browser.submit` | Isolated Playwright inspection, screenshot and registered form submission | **Implemented and controlled-local validated.** Navigations and submissions are restricted by the browser/broker contract; arbitrary authenticated browsing is not supported. |
| `http.get`, `http.post` | Registered endpoint access | **Implemented, configuration-dependent.** Endpoint registration, destination checks, approval and limits apply. General internet access is not granted; live third-party service coverage is not claimed. |
| `productivity.prepare` | Local preparation of reminders, schedules, reports and communication actions | **Implemented and local validated.** Prepares proposals; does not itself send external effects. |
| `google.calendar.create`, `google.calendar.update`, `google.calendar.cancel` | Google Calendar write operations | **Implemented and mock-validated. Disabled by default.** Requires incremental consent, tenant-owned encrypted credentials, separate action approval and provider read-back. No live writes performed. |
| `google.gmail.draft.create`, `google.gmail.draft.update` | Gmail draft operations and approved attachments | **Implemented and mock-validated. Disabled pending explicit OAuth consent and individual action approval.** |
| `google.gmail.send`, `google.gmail.reply` | Gmail send/reply | **Implemented and mock-validated. Disabled pending explicit OAuth consent and individual action approval.** Ambiguous outcomes require reconciliation; no live writes performed. |
| `google.gmail.search`, `google.gmail.organize` | Bounded message search and label changes | **Implemented with read/modify scopes.** Search was validated with controlled providers; organizing requires provider authorization and is not live-validated. |
| `google.drive.folder`, `google.drive.upload`, `google.drive.document`, `google.drive.update` | Google Drive file/folder creation, upload, import and authorized update | **Implemented and mock-validated. Disabled pending consent and individual approval.** Google Docs body-editing remains outside the supported contract. |

Every proposed tool/argument/dependency is validated by backend schemas, allowlists, ownership, budgets and verification contracts. An LLM proposal is not a permission, dispatch, or success receipt. Only a bounded workflow subset has Planner contracts; the remaining registered tools are for explicitly previewed direct actions or are configuration-dependent. Malformed/unsupported proposals are rejected or fall back to a deterministic supported path.

## Agent and platform capabilities

| Agent/capability | Status |
| --- | --- |
| Supervisor | **Implemented.** Typed intent routing, scope and authorization remain deterministic. |
| Context | **Implemented.** Resolves authenticated, tenant-owned goal/context and provides bounded retrieval when configured. |
| Planner | **Implemented and local-model validated.** Ollama can propose dynamic multi-tool plans; server schemas and fixed workflow contracts validate them. Deterministic supported paths remain available. Model outputs vary. |
| Scheduler | **Implemented.** Produces bounded schedule proposals using local preferences and constraints. |
| Memory | **Implemented.** Explicit planning preferences and sanitized execution feedback; retrieved data is untrusted input, never policy. |
| Simulation | **Implemented.** Deterministic what-if analysis; does not dispatch side effects. |
| Execution | **Implemented and real-local validated.** Durable outbox/worker execution with scoped grants and explicit approvals. |
| Verification | **Implemented and real-local/mock-provider validated.** Uses observable workspace/process/browser/provider state. Provider receipts alone are not independent verification. |
| Replanning | **Implemented with bounded recovery.** Preserves completed verified work; expanded scope needs fresh authorization. |
| Intelligence | **Implemented.** Deterministic feasibility and remaining-capacity estimates; no trained predictions claimed. |
| LangGraph persistence | **Implemented.** Checkpointed workflow state and dependency lifecycle reuse the existing graph and PostgreSQL contracts. |
| Dashboard | **Implemented and browser validated.** Authenticated plan review, action approvals, persisted polling, audit, status and secure artifact download. Push/SSE is deferred. |
| RAG | **Implemented, configuration-dependent.** Existing `vector(384)` contract is preserved; local retrieval can be enabled with a compatible pinned encoder. No embedding migration is introduced here. |

## Model and resource limitations

- Qwen2.5 1.5B at local Q4 quantization was used for recorded Ollama workflows. A small evaluation suite is not a guarantee of consistent output for new prompts.
- Schema validation, bounded correction, deterministic fallback and unsupported-goal rejection are required. Never treat the displayed “fallback available” status as evidence that a specific proposal used the model.
- Peak CPU/RAM consumption was not measured for this release. Sandbox CPU/memory/time/output budgets are enforced by the local container runtime; host resource capacity still affects latency.
- No live Google writes, arbitrary browser sessions, unrestricted shell, remote LLM call, paid integration or production deployment is validated by this matrix.
