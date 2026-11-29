# Google productivity execution

AURA registers 13 Google tools and one local preparation tool alongside the Task 27 catalog. Existing authenticated external-action endpoints provide discovery, preview, confirmation, status, and reconciliation. The worker can run approved actions. A tool action can be linked to an owned workflow run without adding provider writes to its LangGraph checkpoint.

## Capability matrix

| Tool IDs | Google consent | Behavior and independent observation |
| --- | --- | --- |
| google.calendar.create, google.calendar.update, google.calendar.cancel | calendar capability with calendar.events.owned | Create, update, and cancel standalone events on the primary calendar. Validate IANA timezone and UTC offsets, check for conflicts, and apply optional popup reminders. Update and cancel use an ETag precondition. Read back the event or its cancelled state. Calendar writes request no attendee notifications. |
| google.gmail.draft.create, google.gmail.draft.update | gmail_drafts capability with gmail.compose | Create or replace a draft with approved recipients, subject, text, and optional attachments. Read back raw MIME and verify the action marker, recipients, body, and attachment hashes. |
| google.gmail.send, google.gmail.reply | gmail_send capability with gmail.send and an existing same-account Gmail read grant | Send approved MIME from the verified Google identity. Replies validate the original sender or Reply-To, subject and thread before sending. Observe the message in Sent, with the approved content and attachments. |
| google.gmail.search | Existing gmail.readonly grant | Return up to 20 matching message IDs and indicate if more are available. The receipt records a bounded read snapshot. |
| google.gmail.organize | gmail_organize capability with gmail.modify | Add and remove approved existing labels, including inbox, starred, unread and important. Read back current labels. |
| google.drive.folder, google.drive.upload, google.drive.document, google.drive.update | drive capability with drive.file | Create folders, upload approved workspace bytes, import text into a Google Docs document, rename or move owned files, and replace binary content. Observe file ID, action marker, and applicable parent, name, MIME type, size, SHA-256 or exported document text. |
| productivity.prepare | None | Save a local meeting brief, deadline or routine schedule, report, document-organization brief, or email and Calendar preparation. Return bounded event specifications and optional suggested email text. |

Gmail attachments reference a goal-scoped artifact path and SHA-256. Up to three attachments share a 128 KiB limit. Drive uploads accept up to 512 KiB. Changed or missing bytes fail before egress. Gmail read and write scopes are documented by Google. Drive file grants apply to items the app can access. [Gmail scopes](https://developers.google.com/workspace/gmail/api/auth/scopes) · [Calendar scopes](https://developers.google.com/workspace/calendar/api/auth) · [Drive file API](https://developers.google.com/workspace/drive/api/reference/rest/v3/files)

## Local setup and explicit opt-in

1. Use the existing [backend setup](SETUP.md), [execution tool setup](EXECUTION_TOOLS.md), and a disposable application database. Set AURA_TOOL_WORKSPACE_DB for local briefs, Drive files and Gmail attachments. No new schema migration is required.
2. Configure a valid Fernet INTEGRATION_TOKEN_KEY and the existing Google client and callback settings. Keep AURA_GOOGLE_WRITES_ENABLED unset or false for local fixture runs. To enable live write authorization later, explicitly set AURA_GOOGLE_WRITES_ENABLED to true in both the API and worker process environments.
3. Request a capability with authenticated POST /api/integrations/google/write/connect. The body contains the capability and authorized set to true. Review the Google consent screen. AURA requests identity and only the named capability's scope. It stores the associated encrypted grant separately from the existing read-only grant. An unexpected scope, missing explicit write grant, or mismatched account is rejected. Use GET /api/integrations/google/write to check which capabilities are connected and DELETE /api/integrations/google/write/{capability} to revoke a capability locally. Local revocation blocks queued actions before a Google request. For provider-side revocation, review the app connection in the Google account.
4. Discover schemas with GET /api/v1/external-actions/tools. Submit a UUID request_id, owned goal_id, tool, and arguments to POST /api/v1/external-actions/tools. Review the normalized payload. Confirm via the existing transition endpoint with its revision, fingerprint and consent version. Inspect the action record and verification endpoint after the worker runs.

For a controlled end-to-end example, use productivity.prepare with purpose routine and two occurrences. Confirm the local brief, review an individual schedule entry as a Calendar event preview, then approve that action. Create a Drive folder and upload the brief using the artifact path and hash from the local receipt. To prepare a separate Gmail draft, review the recipient, subject, body and the same attachment reference before approval. Each transition is independently approved. The mocked demonstration uses the same routes and worker.

## Dispatch, cancellation and reconciliation

The existing outbox checks tenant, goal, linked workflow status, capability grant and fingerprint. The worker claims by compare-and-swap. Before each Google mutation it records the lookup plan durably and checks cancellation and authorization again. Once a request is in flight, cancellation cannot withdraw it. Provider confirmation and verification are distinct audit events.

Explicit quota rejections can retry up to three attempts with exponential delay and the provider's Retry-After, subject to approval expiry. A timeout, connection failure, unexpected provider response, or lost acknowledgement after requesting a write remains unknown. Transport rules reject redirects and skip ambient proxy settings. Google calls use fixed HTTPS API origins. [Calendar error handling](https://developers.google.com/workspace/calendar/api/guides/errors) · [Gmail error handling](https://developers.google.com/workspace/gmail/api/guides/handle-errors)

An unknown action can be reconciled through the existing reconcile transition. Calendar uses the approved event ID or one derived from the action UUID. Drive searches for its private action marker when the file ID is missing. Gmail uses a stable RFC Message-ID, a bounded draft scan or a Sent search. Reconciliation performs lookup only. Inconclusive lookup leaves the action unknown. Acknowledged provider IDs are persisted before a separate lookup. Verification of a previously verified action checks provider drift independently when Google still grants access.

## Optional live validation

1. Obtain explicit authorization before any live write. Use a dedicated test Google account with no client data and register it as a test user for the OAuth consent screen. Configure the localhost callback and enable only the Workspace APIs needed for the checks. Follow Google OAuth verification requirements for public use of restricted scopes. [Google web-server OAuth setup](https://developers.google.com/identity/protocols/oauth2/web-server)
2. Use a disposable AURA database and isolated workspace. Connect only the capability under test. Start with an unsent draft, a private placeholder event, or a Drive test folder. Review each preview before confirming. For mail delivery, use only the explicitly approved test recipient.
3. Compare the receipt against the provider UI and the verification endpoint. If an action is unknown, reconcile it before considering a replacement. Inspect or remove test objects only with separate authorization. Disconnect local capabilities and disable the environment opt-in when finished.

## Remaining limits

No live Google write was performed for Task 28. Calendar availability is point-in-time and can change after the conflict check. Gmail draft discovery is bounded when Google loses the response. Drive is limited to owned, app-authorized items and supports metadata changes for Docs-native files. The tool does not edit an existing Docs body or manage sharing. Gmail send verification requires a Gmail read grant from the same account. A provider read that fails or returns insufficient evidence cannot resolve an unknown result.

The meeting workflow builds on these registry schemas, per-call approvals, artifact hashes, provider IDs, and reconciliation statuses. See the [workflow preparation and approval contract](TOOL_ORCHESTRATION.md).

## Task 28 validation evidence

On November 26, 2026, the focused suite completed with **52 passed, zero failures, and zero skips in 26.00 seconds** on the disposable PostgreSQL 17/pgvector instance at loopback port 15432. Tests covered the Google execution fixtures, approval races, worker behavior, the shared workspace registry, and OAuth and credential regressions. The main database on port 5433 was never used.

| Mocked demonstration | Observed result |
| --- | --- |
| Local brief to Calendar and Drive | A two-occurrence routine produced a Markdown artifact and two event specifications. The first created a verified Calendar event. The brief was uploaded using its approved SHA-256, moved, and renamed. The original upload verification then reported changed provider state. |
| Local report to Gmail | A rendered report was attached to a draft and to approved mail. The provider fixture supported draft replacement, in-thread reply, search, and label changes. A changed attachment hash prevented dispatch of a separately queued email. |
| Recovery | Lost acknowledgements left Calendar, Gmail, and Drive actions unknown. Provider lookup reconciled them with one mutation attempt per action. A PostgreSQL dispatch race likewise admitted one mutation. |
| Authorization and transport | The suite covered encrypted scope-specific consent, preservation of the read grant, wrong tenant, disabled writes, credential expiry and refresh, provider denial, cancellation, local revocation, rate-limit backoff and expiry, and rejection of redirects. |

From the repository root, set the guarded AURA_TEST_POSTGRES_URL as described in [Local setup](SETUP.md) and run the following.

```powershell
backend/.venv/Scripts/python.exe -m pytest -q backend/tests/workflows/test_google_execution.py backend/tests/workflows/test_execution_tools.py::test_workspace_analysis_and_reports backend/tests/workflows/test_secure_execution.py backend/tests/agents/test_worker_supervision.py backend/tests/test_google_oauth.py backend/tests/test_google_credentials.py backend/tests/test_integration_service.py
```

The command uses controlled Google fixtures and requires no real Google credentials.

## Task 28 changed files

- Execution bridge, local preparation, and durability in backend/app/agents/execution/google_tools.py, backend/app/agents/execution/productivity.py, backend/app/agents/execution/tool_agent.py, and backend/app/agents/execution/outbox.py.
- Provider implementation in backend/app/integrations/google/artifacts.py, backend/app/integrations/google/calendar_actions.py, backend/app/integrations/google/credentials.py, backend/app/integrations/google/drive_actions.py, backend/app/integrations/google/gmail_actions.py, backend/app/integrations/google/grants.py, and backend/app/integrations/google/transport.py.
- API and persistence integration in backend/app/api/routes/external_actions.py, backend/app/api/routes/integrations.py, and backend/app/services/integration_service.py.
- Windows timezone dependency in backend/requirements.txt and controlled tests in backend/tests/workflows/test_google_execution.py.
- Documentation in docs/ARCHITECTURE.md, docs/EXECUTION_TOOLS.md, and docs/GOOGLE_EXECUTION.md.

## Task 29 orchestration

The meeting workflow now selects report, draft, and Calendar tools from a supported goal. It stages the approved report and passes its verified artifact to the Gmail draft. Both provider writes still require their own approval. See [Goal-driven tool orchestration](TOOL_ORCHESTRATION.md).
