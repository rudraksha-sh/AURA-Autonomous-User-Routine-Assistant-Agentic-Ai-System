# Advanced Execution Agent

The Execution Agent runs one registered call per existing external-action outbox record. Each action belongs to an authenticated user and an existing goal. LangGraph supports both goal-task planning and approved tool workflows. Tool effects use the durable outbox, avoiding dispatch during graph checkpoint replay.

## API

1. Discover tool IDs, permissions, risks, limits, and schemas with authenticated GET /api/v1/external-actions/tools.
2. POST to the same path with request_id (UUID), goal_id, tool, and arguments. Supply workflow_run_id to link the action to an owned run for the same goal. Review the normalized payload and destination returned in the preview.
3. POST to /api/v1/external-actions/{id}/transition with operation confirm, the current revision, consent_version, and fingerprint from the preview.
4. Let the worker claim the action, or post operation dispatch with the current revision to the same transition endpoint.
5. GET /api/v1/external-actions/{id} for the durable receipt and audit. The verification endpoint at /api/v1/external-actions/{id}/verification revalidates the receipt and checks artifact ownership, size, media type, and SHA-256 against the workspace.

List linked actions with GET /api/v1/external-actions?workflow_run_id={id}. A cancelled or otherwise unavailable linked workflow blocks execution. Preview expires after 15 minutes. Approval binds the normalized arguments, tool version, goal revision, and applicable runtime and endpoint configuration. Pause, revoke, and emergency stop apply before execution. A durable compare-and-swap claim prevents duplicate dispatch. A process or transport failure can leave a write in an unknown state. Resolve that outcome before creating a new request. Unknown effects are never replayed automatically. The existing workflow rate limit applies.

This preview creates a dataset for an owned goal. Substitute your goal ID and generate a new request ID for each distinct call.

```json
{
  "request_id": "fac2112e-9acd-47ca-94ef-b80ff9251e5d",
  "goal_id": 42,
  "tool": "file.create",
  "arguments": {
    "path": "sales.csv",
    "content": "team,sales\nA,4\nB,8\nC,12\n"
  }
}
```

Once it is verified, preview data.analyze with path sales.csv, format csv, and column sales. Pass the receipt values into document.generate to save a summary. For authenticated server startup and worker commands, see [Local setup](SETUP.md) and [Worker monitoring](WORKER_MONITORING.md).

## Registry and runtimes

| IDs | Behavior |
| --- | --- |
| directory.create, file.create, file.read, file.update, file.copy, file.move, file.search, file.stat | SQLite virtual filesystem keyed by owner and goal. Workspace paths are data and cannot address host files or represent symlinks. Copy and move apply to files. Limits are 1 MiB per file, 32 MiB per workspace, and 1,024 entries. Read up to 128 KiB per call using next_offset pagination. |
| data.analyze, document.generate | Summarize CSV, JSON arrays, and text using counts and numeric minimum, maximum, and mean. Render TXT, CSV, JSON, Markdown, PDF, and DOCX using the supplied report content. |
| sandbox.python, sandbox.command | Run Python or a fixed command with 8 seconds of run time, half a CPU, a 3-second CPU ulimit, 128 MiB RAM including swap, 24 PIDs, and 32 KiB per output stream. Run as non-root with a read-only root filesystem, 8 MiB tmpfs, no network, and dropped capabilities. Set stdout_artifact to persist stdout. Python can also write up to 8 KiB to /tmp/aura-output and supply file_artifact as the workspace destination. |
| http.get, http.post | Read or submit JSON through registered HTTPS endpoints. POST requires approval of the exact fields. Requests use public DNS address validation and pinning, normal TLS hostname checks, no redirects, bounded body sizes and deadlines, and process-local endpoint rate limits. Responses support a typed top-level shape and optional exact scalar fields. |
| browser.inspect, browser.submit | Inspect workspace HTML or registered public HTML in a fresh sandboxed Chromium browser. Fill inputs, use allowlisted native controls, extract text, and capture PNGs. Scripts, subresources, service workers, and browser submissions are blocked. browser.submit inspects a local form and sends approved JSON through the broker only when its destination, method, and values match the preview. |

To extend the catalog, define strict ToolModel input and Output subclasses, implement a handler and register its Tool. Use a unique ID and bump the version when a change alters a pending call's meaning. The registry validates capability metadata. Handlers enforce bounds through input limits, bounded queries and output, or runtime-specific deadlines.

## Local setup and deployment configuration

Use the normal disposable AURA backend setup and migrations. Tools reuse the external_actions table. Install optional runtimes in the backend environment.

```powershell
cd backend
.venv/Scripts/python.exe -m pip install -r requirements-execution.txt
.venv/Scripts/python.exe -m playwright install chromium
```

Set AURA_TOOL_WORKSPACE_DB to an absolute SQLite file in a private directory. The API and worker need the same runtime configuration and private persistent volume. Pair that workspace database with one application database. Install Chromium system libraries on the execution host and verify the browser sandbox under the service account. For shell-free container execution, provide an approved Linux Docker engine and set AURA_TOOL_SANDBOX_IMAGE to the immutable local image ID of a trusted, volume-free Python image. Docker daemon access is privileged. Use a separate execution host for untrusted workloads. See the [Docker runtime options](https://docs.docker.com/reference/cli/docker/container/run) and [Playwright routing documentation](https://playwright.dev/python/docs/network).

AURA_TOOL_ENDPOINTS is a JSON object keyed by registered name. Each entry has url, response (json_object, json_array, or html), optional method (GET by default), and optional credential_env naming an AURA_TOOL_CREDENTIAL_* bearer token variable. POST requires a fields map. Optional response_fields validates response object keys and types. Both maps support string, integer, number, and boolean. Keep secrets out of URLs, bodies, and response fields. Deploy with infrastructure egress rules appropriate to the configured endpoints.

Production hosting was deferred. Package the optional dependencies and browser binaries where dispatch is enabled, persist the private workspace volume, keep host directories out of the sandbox, and run the targeted suite on the intended runtime before enabling execution.

## Current limits

Direct tool calls require individual approval. Supported multi-step plans can also use a scoped workflow grant. Browser support covers static HTML, approved local form submissions and bounded workflow-scoped form continuation. A generic HTTP write records its transport response and reports independent verification as unverified. Workspace effects and outbox receipts use separate transactions. Supported workflow artifacts can be recovered by observing their approved bytes. Workspace lifecycle cleanup and distributed storage remain open.

## Task 27 validation

On November 26, 2026, the targeted execution, secure outbox, and worker suites completed with **27 passed and zero skips in 34.31 seconds** on the documented disposable PostgreSQL 17/pgvector database at loopback port 15432. The database fixture created and cleaned isolated per-test schemas. Docker and Playwright ran locally. HTTP submissions used a controlled test transport.

| Demonstration | Observed result |
| --- | --- |
| Workspace and dataset | The worker created sales.csv, analyzed 3 rows with minimum 4, maximum 12, and mean 8, and stored a Markdown summary. Changing the input file caused its earlier receipt to verify as changed. |
| Report formats | The six output formats generated successfully. The PDF was 1,627 bytes and its SHA-256 was 87ffeb5e22d1767149c2fa885c3be1860af497fe97b409ce3aefb67181fe2d3b. The DOCX was 36,614 bytes. Document hashes can change between runs because the libraries embed metadata. |
| Browser | Chromium read Sales dashboard, filled AURA, interacted with a checkbox, and stored an 8,233-byte PNG with SHA-256 0f870dc4e6b2e40a0f76a1410b12429628ba07116bd1825a7a41e77a6b443fa6. A mismatched form made no broker call. The approved matching form reached the controlled transport once. |
| Docker | A Python script and a fixed command ran successfully. The script persisted stdout and a generated file. Tests covered failure without a configured image, denied network access and root writes, rejected symlink artifact transfer, nonzero exit, wall-time termination, and capped output. |
| Authorization | Tests covered malformed input, traversal, tenant boundaries, fingerprint checks, cancellation of linked workflow actions, public-address checks, redirect rejection, and concurrent outbox claiming. |

To reproduce from the repository root, configure the guarded disposable AURA_TEST_POSTGRES_URL as described in Local setup, set AURA_TASK27_IMAGE to the installed sandbox image ID, and run the following.

```powershell
backend/.venv/Scripts/python.exe -m pytest -q backend/tests/workflows/test_execution_tools.py backend/tests/workflows/test_secure_execution.py backend/tests/agents/test_worker_supervision.py
```

## Google productivity tools

The registry also exposes capability-scoped Calendar, Gmail and Drive tools and a local productivity brief generator. Google writes are opt-in and use encrypted grants separate from the existing read-only integration. See the [Google productivity capability matrix and validation guide](GOOGLE_EXECUTION.md).

## Goal-driven workflow execution

Approved multi-step plans now reuse the same registry, outbox, and worker. See [Goal-driven tool orchestration](TOOL_ORCHESTRATION.md) for supported goals, per-mode approval, sandbox reservations, verification contracts, and local browser continuation.
