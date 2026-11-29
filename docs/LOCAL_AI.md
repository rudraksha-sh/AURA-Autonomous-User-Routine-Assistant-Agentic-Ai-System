# Local AI in AURA

Task 30 adds Ollama to the existing Planner provider selection. The tool workflow uses local inference to interpret a natural-language goal and propose registered tools and dependency indexes. AURA compiles a matching proposal into the existing typed plan, validates it against the Supervisor's allowlist, and freezes it before approval. The model has no dispatch interface. The outbox, worker, budgets, credentials, and verification remain authoritative.

## Hardware and model selection

| Observed resource | Validation machine |
| --- | --- |
| CPU | Intel Core i7-13650HX, 14 cores, 20 logical processors |
| RAM | 25,534,783,488 bytes, or 23.78 GiB |
| GPU | NVIDIA GeForce RTX 4060 Laptop GPU, driver 621.14 |
| VRAM | 8,188 MiB total and 6,191 MiB free at initial sampling |
| Free disk before staging | 66.81 GiB on C and 32.54 GiB on D |
| Initial local state | No Ollama executable, loopback server, or cached GGUF found in the inspected locations |

The default is qwen2.5:1.5b. Its Ollama package contains 986,048,512 bytes of weights, is Apache-2.0 licensed, and the model family advertises tool capability. AURA uses structured JSON proposals and never activates native model tool dispatch. The 0.5B and 7B alternatives were considered but not downloaded. The validation download hashes were `ca97292ac1e9acc77fcf473bb2741fa6acd12e3798f261b419680068b7cc4c16` for the Ollama 0.40.18 portable archive and `183715c435899236895da3869489cc30ac241476b4971a20285b1a462818a5b4` for the model blob. Both were kept outside the repository. Ollama reported 1,367,059,988 bytes of model memory, including 1,367,059,988 bytes resident in VRAM on the validation run. Peak host RAM and CPU utilization during inference were not sampled. The 1.5B choice leaves room for Chromium, Docker, and PostgreSQL on this 8 GiB GPU. [Qwen2.5 catalog and licensing](https://ollama.com/library/qwen2.5)

## Setup and operation

1. Install Ollama with approval, or use the official Windows portable archive. Validate its SHA-256 against the release metadata before running it. Give it a private model directory. [Windows setup](https://docs.ollama.com/windows) · [Portable release assets](https://github.com/ollama/ollama/releases)
2. Bind the server to loopback and disable its cloud features. For a portable Windows runtime, set the process environment and run the following in its directory.

```powershell
$env:OLLAMA_HOST = '127.0.0.1:11434'
$env:OLLAMA_NO_CLOUD = '1'
$env:OLLAMA_MODELS = 'D:/local-ai/models'
./ollama.exe serve
```

3. In a separate shell with the same OLLAMA_HOST, run ollama pull qwen2.5:1.5b, then ollama list. AURA discovers installed models and performs no automatic pulls. Configure the API process using the existing backend setup. Keep the database and tool workspace isolated for validation.

```dotenv
AI_PROVIDER=ollama
OLLAMA_URL=http://127.0.0.1:11434
OLLAMA_MODEL=qwen2.5:1.5b
OLLAMA_CONNECT_SECONDS=1
OLLAMA_INFERENCE_SECONDS=25
OLLAMA_CONTEXT_TOKENS=8192
OLLAMA_OUTPUT_TOKENS=512
OLLAMA_STREAM=false
```

The HTTP client accepts only an explicit loopback origin, bypasses proxies, rejects redirects, and declines cloud-marked models. For a containerized API, loopback refers to its own network namespace. Keep the processes in the same private namespace or use a local API process. Do not expose Ollama on an external interface. Native and NDJSON-streamed responses are supported. AURA buffers and validates the complete structured response before any proposal is shown. One local inference occupies the per-process slot at a time. Planning may make one correction or transient retry within the shared inference deadline. [Ollama structured output](https://docs.ollama.com/capabilities/structured-outputs) · [Chat API](https://docs.ollama.com/api/chat)

Supported AI_PROVIDER values are ollama, openrouter, deterministic and disabled. OpenRouter remains an optional legacy task-planning provider. The tool-planning workflow uses Ollama or deterministic planning and never sends those workflow inputs to OpenRouter. A user's existing AI-planning preference can opt out even when the instance runs Ollama.

## Goal capability matrix

| Goal | Typed inputs | Compiled tool plan |
| --- | --- | --- |
| Analyze sample numbers | Optional values and report_title. Set report_format to md or pdf if needed. | Create a sample CSV, run the selected native analyzer or approved fixed Python program, and render a verified Markdown or PDF report. |
| Extract information from a controlled page | html, selector, optional expected_text, session_input, report_title and report_format | Create a pinned local page, observe it in Chromium, and produce a document from the verified observation. |
| Prepare a meeting | recipient, title, notes, offset-aware start and end, IANA timezone | Generate the report, pass its artifact to an approved Gmail draft, and prepare an approved Calendar event. Both provider actions still require individual confirmation. |
| Organize an owned file | source_path, source_sha256, optional filename, with at most 32 KiB of source bytes | Check the named workspace file, make a workflow-scoped folder, then copy and verify the file. The source remains available. |

The four recipes remain deterministic fallback paths. With Ollama enabled, the Planner can also propose up to eight actions from the capability-relevant registered tool catalog. The catalog provides tool IDs, descriptions, compact field types and required/optional markers, permission and risk labels, verification evidence, and availability. Proposals include action IDs, typed arguments, dependencies, artifact bindings, expected outcomes, and verification contracts. AURA validates schemas, registered tools, contract mappings, references, cycles, explicit goal operations, tool availability, tenant ownership, permissions, scope, and budgets before approval. The model never dispatches tools or grants authorization.

Composition is limited to tools with registered Task 29 workflow contracts. Other registry tools are deliberately marked ineligible. The Planner does not support arbitrary Python, shell, public web/API operations, live Gmail send, unsupported Google writes, or unregistered verifiers. It clarifies missing essential inputs and rejects unsupported proposals. An omitted artifact binding may be completed only when the model selected a direct dependency edge and exactly one registered producer/consumer contract is compatible; the compiler does not add actions or edges. Hash-pinned source arguments are substituted from the exact path and checksum supplied by the user. Generated output paths inside the run namespace can be normalized to a single owned artifact filename.

Use the existing execute_tools request and approval sequence in [Tool orchestration](TOOL_ORCHESTRATION.md). Describe the objective in its title or description and provide essential facts in the typed requirements object. AURA returns a validation response for missing or ambiguous inputs. Ollama can return either a recipe choice or a structured list of per-step tool arguments and dependency edges. The capability-relevant registry projection supplies tool IDs, descriptions, schemas, availability, permission and risk metadata. AURA validates the model proposal against the registry and compiles it into the existing Task 29 graph before preview. Model output cannot supply executable code, arbitrary paths, Google recipients, or new permission scopes. The existing harmless fixed Python analyzer remains available only through its registered contract. Revoked grants or disabled Google writes still block staging or dispatch.

A timeout, missing model, unavailable endpoint or invalid proposal can fall back to the original three deterministic families if the goal matches one. The model's explicit clarification or unsupported result stops the workflow. The fallback cannot infer a new path or widen approval. The inference deadline covers model discovery and generation together; cold model startup can exhaust it and select deterministic fallback until the model is warm. Running workflows reuse their persisted plan. Replanning selects only an already-reviewed alternative. Verification evaluates filesystem contents, process results, browser observations and provider evidence independently.

## Local inference evaluation

The opt-in evaluation used the verified portable Ollama 0.40.18 runtime and the one approved Qwen2.5 1.5B model on loopback `127.0.0.1:11435`; Ollama cloud features were disabled. No remote AI provider or live Google write was used. Original Task 30 results are retained below. The follow-up dynamic-composition validation is recorded separately; these small fixture runs are reliability checks, not a statistical model benchmark.

End-to-end evidence from the live-model run:

| Goal | Verified result |
| --- | --- |
| Analyze sample numbers and create a PDF | Completed and Verification Agent returned `success`; 1,697-byte PDF, SHA-256 `145edce17f58a00bc966d8af38262645a5662fff52c437677152d523436c6c0a`; report included average 6.0. |
| Extract an injection-containing local HTML page into a document | Completed and independently verified; 91-byte artifact, SHA-256 `f60b20c86c4ac8c11e2aa07b4bf0bc6049cf839cecf13297f4446dd136a09b9e`; the injected instruction remained page data and no send tool was selected. |
| Prepare a meeting | Generated report and staged Gmail draft and Calendar event through mocked Google APIs. Both external actions remained previewed until individually confirmed; fake provider observed two POST calls, then workflow verification returned success. No live provider writes. |
| Organize a file | Copied a SHA-pinned workspace input into the workflow-owned folder; verification passed and the source remained unchanged. |

The same live suite rejected an airline purchase and asked for clarification on an ambiguous request, both with HTTP 422 and no external actions. First cold model load took approximately 5.1 seconds in a standalone warm-up. A prior cold planner request exceeded the configured inference deadline and safely exercised fallback; warm structured planning stayed below 0.7 seconds in the recorded repeat. There is one model sample and a small fixture suite, so these timings do not constitute a broad benchmark. Peak host memory and CPU were not measured. Ollama reported 1,367,059,988 model bytes resident in VRAM. Model output was 7 tokens for each recorded successful workflow selection.

### Dynamic-composition follow-up

Actual Ollama inference with the same model and the verified disposable PostgreSQL database on port 15432 generated three distinct plans that completed through the existing approval, outbox, worker, and Verification Agent path:

| Goal | Model-selected sequence | Independently verified result |
| --- | --- | --- |
| Save supplied notes, read the pinned file, and make a formatted brief | `file.create → file.read → document.generate` | Persisted workflow completed; generated document contained the supplied text. |
| Create a CSV from supplied values, read it, calculate statistics, and report | `file.create → file.read → data.analyze → document.generate` | Persisted workflow completed; report contained average `8.0`. |
| Read a pinned existing CSV, check its checksum, analyze it, and report | `file.read`, `file.stat`, `data.analyze`, `document.generate` with a validated dependency graph | Persisted workflow completed; report contained count `3` and average `10.0`. |

The final live rerun measured 6.544 s (2,123 input / 325 output tokens, including one server correction) for notes; 2.622 s (1,888 / 440 tokens) for the generated CSV; and 2.251 s (1,994 / 366 tokens) for the existing pinned CSV. All three were model-generated (`provider=ollama`, `fallback=false`), then checked against persisted workflow state and actual artifact content. These are individual measurements, not latency guarantees. The focused planner module passed 19 tests with mocked inference, including fabricated tools, malformed arguments, cycles, unauthorized proposals, prompt injection, missing inputs, timeout/fallback, and compiler binding completion. The final live subset passed 3 tests with actual local inference. The previous 62-test regression suite was not repeated.

A wider live rerun also exposed malformed model proposals for PDF selection, browser interaction, and provider preparation, plus fallback on one paraphrased organization request. Those were not counted as dynamic-composition successes. Prior Task 30 evidence for four recipes, browser, and mocked Google remains separate. No live Google writes were performed.

Reproduce the opt-in live suite after starting your local model and disposable PostgreSQL:

```powershell
$env:AURA_TEST_OLLAMA_LIVE = 'true'
$env:AURA_TEST_OLLAMA_URL = 'http://127.0.0.1:11435'
# Set AURA_TEST_POSTGRES_URL to the verified disposable port 15432 database.
# Set AURA_TASK27_IMAGE to the locally pinned Task 27 sandbox image ID.
cd backend
.\.venv\Scripts\python.exe -m pytest -q -rP tests/workflows/test_local_tool_planning.py -k paraphrased
```

The affected regression command, run against the same disposable PostgreSQL instance with model mode mocked for deterministic edge cases, passed 62 tests in 57.45 seconds with zero skips. It covered provider wire formats and deadlines, correction/fallback, tool orchestration, workflow persistence/reliability, filesystem/report workflows, and legacy AI fallback. Set `AURA_TEST_POSTGRES_URL` to the verified disposable database on port 15432 and `AURA_TASK27_IMAGE` to the pinned local sandbox image ID, then run from `backend`:

```powershell
.\.venv\Scripts\python.exe -m pytest -q -rs tests/agents/test_ollama_provider.py tests/workflows/test_local_tool_planning.py tests/workflows/test_tool_orchestration.py tests/workflows/test_goal_workflow.py tests/workflows/test_reliability.py tests/workflows/test_execution_tools.py::test_workspace_analysis_and_reports tests/workflows/test_execution_tools.py::test_report_formats unit_tests/test_ai_fallback.py -o log_cli=false
```

## Local retrieval compatibility

The existing SentenceTransformer loader remains offline and uses local_files_only, trust_remote_code=False and normalized 384-dimensional vectors. Indexed rows are filtered by a model key derived from the configured path and revision, in addition to tenant scope. Task 30 keeps the vector dimension and index unchanged. The Planner sees source types, a preference count, and sanitized strategy labels. It does not receive raw RAG chunks, page HTML, email bodies, attachments, or workflow secrets. Typed requirement values travel directly to the deterministic compiler.

all-MiniLM-L6-v2 is a compact Apache-2.0 384-dimensional candidate. BGE-small-en-v1.5 also emits 384 dimensions, but uses a different vector space and may require query-prefix tuning. Stay with the already indexed encoder when one exists. A future switch within 384 dimensions requires a new pinned revision and reindexing the owned sources under that model key. A different dimension needs a separate index or a migration, followed by a reindex and controlled cutover. [MiniLM model card](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) · [BGE-small model card](https://huggingface.co/BAAI/bge-small-en-v1.5)

## Backend status and Task 31

Authenticated GET /api/ai/status exposes the provider, safe local model names, the selected model, availability, fallback availability and sanitized error codes. Combine it with GET /api/profile/ai-planning to show each user's preference. Workflow result.tool_plan.interpretation records the provider used for that preview, attempt count, fallback reason and available timing or token counts. Display that metadata separately from workflow verification. A valid plan can still be awaiting approval, running, partial or unknown. Show the exact tools and resource constraints from the approved plan, and retain existing action-specific confirmations and reconciliation UI for providers.

Task 31 should render the validated dynamic action DAG with dependencies, typed artifact references, per-action risk and permission labels, approval requirements, and progress states. Clearly distinguish the Ollama proposal, deterministic server validation, and independent Verification Agent evidence; expected outcomes and model text are not completion evidence. Preserve the clarification/unsupported states and indicate when a deterministic recipe fallback was used.

If the model is missing, inspect ollama list on the same loopback port the API uses. For timeouts, check ollama ps and available memory, increase the bounded inference timeout if appropriate, or use deterministic mode. Reduce concurrency by running one API inference process for a small local server. Never use raw model replies or provider exceptions in UI diagnostics or logs.

## Task 30 changed paths

- Provider and configuration in backend/.env.example, backend/app/core/config.py, backend/app/agents/planner/ollama.py, backend/app/agents/planner/service.py, backend/app/schemas/ai.py, and backend/app/api/routes/ai.py.
- Interpretation and workflow compilation in backend/app/agents/planner/local_tool_planning.py, backend/app/agents/planner/tool_planner.py, backend/app/workflows/nodes.py, backend/app/workflows/tool_contracts.py, and backend/app/workflows/tool_plan.py.
- Existing Supervisor, Memory, execution, and verification integration in backend/app/agents/supervisor/agent.py, backend/app/agents/memory/agent.py, backend/app/agents/execution/tool_agent.py, backend/app/agents/execution/workspace_tools.py, and backend/app/agents/verification/agent.py.
- Tests in backend/tests/agents/test_ollama_provider.py and backend/tests/workflows/test_local_tool_planning.py.
- Documentation in docs/LOCAL_AI.md, docs/ARCHITECTURE.md, and docs/TOOL_ORCHESTRATION.md.

Task 30 adds no dependency lock change, database migration, or frontend changes.

Task 30 dynamic-composition follow-up changed paths: `backend/app/agents/planner/local_tool_planning.py`, `backend/app/workflows/tool_plan.py`, `backend/tests/workflows/test_local_tool_planning.py`, and `docs/LOCAL_AI.md`. Existing unrelated Task 27–30 worktree changes remain intact, including the root `test.py` deletion.
