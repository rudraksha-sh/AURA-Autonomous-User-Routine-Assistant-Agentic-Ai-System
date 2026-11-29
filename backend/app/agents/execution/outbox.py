"""Single-action outbox with compare-and-swap claims and conservative recovery."""
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents.context.agent import load_goal
from app.agents.execution import adapters
from app.agents.replanning.agent import goal_version
from app.models.external_action import ExternalAction
from app.models.workflow import WorkflowRun
from app.agents.execution import google_tools, registry, tool_agent
from app.agents.verification.agent import verify_orchestrated_action
from app.integrations.google.transport import RateLimited, Rejected
from app.workflows import tool_runtime

MAX_ATTEMPTS = 3
PROVIDER_TIMEOUT = 5
LEASE = timedelta(seconds=60)


def now():
    return datetime.now(timezone.utc)


def _utc(value):
    return value.replace(tzinfo=value.tzinfo or timezone.utc)


def _digest(values):
    return hashlib.sha256(json.dumps(values, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _scope(row):
    return f"owner:{row.user_id}/goal:{row.goal_id}"


def _audit(outcome):
    return {"event": outcome, "at": now().isoformat()}


def _query(user_id, action_id):
    return select(ExternalAction).where(ExternalAction.id == action_id, ExternalAction.user_id == user_id)


def owned(db: Session, user_id: int, action_id: str) -> ExternalAction:
    row = db.scalar(_query(user_id, action_id).execution_options(populate_existing=True))
    if row is None:
        raise LookupError("External action not found.")
    return row


def _change(db, row, revision, event, **changes):
    result = db.execute(update(ExternalAction).where(
        ExternalAction.id == row.id, ExternalAction.user_id == row.user_id, ExternalAction.revision == revision,
    ).values(revision=revision + 1, audit=[*row.audit, _audit(event)], **changes))
    if result.rowcount != 1:
        raise ValueError("External action changed. Refresh before retrying.")


def preview(db, user_id, request_id, goal_id, start_at, duration):
    payload = {"start_at": start_at.astimezone(timezone.utc).isoformat(), "duration_minutes": duration}
    return _preview(db, user_id, request_id, goal_id, adapters.PROVIDER, adapters.OPERATION, payload)


def tool_workflow(db, user_id, run_id, *, lock=False):
    query = select(WorkflowRun).where(WorkflowRun.id == run_id, WorkflowRun.user_id == user_id)
    run = db.scalar((query.with_for_update() if lock else query).execution_options(populate_existing=True))
    if run is None:
        raise LookupError("Workflow not found.")
    return run


def _check_tool_workflow(db, user_id, goal_id, run_id, *, lock=False):
    run = tool_workflow(db, user_id, run_id, lock=lock)
    if run.goal_id != goal_id:
        raise PermissionError("Workflow and tool goal do not match.")
    if run.status in ("paused", "cancelled", "failed", "rejected"):
        raise PermissionError("The linked workflow is unavailable for execution.")
    return run


def preview_tool(db, user_id, request_id, goal_id, operation, arguments, workflow_run_id=None):
    payload = tool_agent.tool_payload(operation, arguments)
    if operation in google_tools.OPERATIONS:
        payload["google_grants"] = google_tools.scope_binding(db, user_id, operation)
    if workflow_run_id:
        run = _check_tool_workflow(db, user_id, goal_id, workflow_run_id)
        if "tool_plan" in run.result:
            raise PermissionError("Tool workflow actions must originate from the approved plan.")
        payload["workflow_run_id"] = workflow_run_id
    return _preview(db, user_id, request_id, goal_id, registry.PROVIDER, operation, payload)


def required_consent_version(row):
    return registry.CONSENT_VERSION if row.provider == registry.PROVIDER else adapters.CONSENT_VERSION


def available(provider, operation):
    if provider == registry.PROVIDER:
        return operation in registry.TOOLS
    return adapters.get_adapter(provider, operation) is not None


def _preview(db, user_id, request_id, goal_id, provider, operation, payload):
    goal = load_goal(db, user_id, goal_id).goal
    fingerprint = _digest([user_id, goal_id, provider, operation, payload])
    row = ExternalAction(
        id=str(uuid4()), user_id=user_id, request_id=request_id, goal_id=goal_id,
        provider=provider, operation=operation, goal_version=goal_version(goal),
        fingerprint=fingerprint, payload=payload, state="preview", consent="off", revision=0,
        attempts=0, due_at=now(), expires_at=now() + timedelta(minutes=15), receipt=None,
        audit=[_audit("previewed")],
    )
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(select(ExternalAction).where(
            ExternalAction.user_id == user_id, ExternalAction.request_id == request_id,
        ))
        if existing is None or existing.fingerprint != fingerprint:
            raise ValueError("This request ID was used for another action.") from None
        return existing
    return row


def stage_workflow_action(db, run, action_id, operation, payload, expires_at, *, automatic, due_at=None):
    """Insert a deterministic outbox action in the workflow ledger transaction."""
    row = ExternalAction(
        id=action_id, request_id=action_id, user_id=run.user_id, goal_id=run.goal_id,
        provider=registry.PROVIDER, operation=operation, goal_version=run.result["tool_plan"]["goal_version"],
        fingerprint=_digest([run.user_id, run.goal_id, registry.PROVIDER, operation, payload]),
        payload=payload, state="queued" if automatic else "preview", consent="active" if automatic else "off",
        revision=0, attempts=0, due_at=due_at or now(), expires_at=expires_at, receipt=None,
        audit=[_audit("workflow_grant" if automatic else "previewed")],
    )
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        raise ValueError("Workflow action ID conflicts with an existing action.") from None
    return row


def _authorize(db, row, *, lock=False, claim=False):
    if row.goal_id is None or _utc(row.expires_at) <= now():
        raise PermissionError("External action scope or approval has expired.")
    if row.provider == registry.PROVIDER:
        workflow_run_id = row.payload.get("workflow_run_id")
        if "orchestration" in row.payload:
            run = tool_workflow(db, row.user_id, workflow_run_id, lock=lock)
            expected = tool_runtime.authorization(db, run, row, lock=lock, claim=claim)
        else:
            expected = tool_agent.tool_payload(row.operation, row.payload["arguments"])
            if row.operation in google_tools.OPERATIONS:
                expected["google_grants"] = google_tools.scope_binding(db, row.user_id, row.operation)
            if workflow_run_id:
                _check_tool_workflow(db, row.user_id, row.goal_id, workflow_run_id, lock=lock)
                expected["workflow_run_id"] = workflow_run_id
        if row.payload != expected:
            raise PermissionError("Tool capability changed. Preview this action again.")
    elif (row.provider != adapters.PROVIDER or row.operation != adapters.OPERATION
          or datetime.fromisoformat(row.payload["start_at"]) <= now()):
        raise PermissionError("External action is outside the allowlist or has expired.")
    if row.fingerprint != _digest([row.user_id, row.goal_id, row.provider, row.operation, row.payload]):
        raise PermissionError("External action payload changed.")
    if goal_version(load_goal(db, row.user_id, row.goal_id, lock=lock).goal) != row.goal_version:
        raise ValueError("The goal changed. Preview this action again.")


def transition(db, row, revision, operation, *, consent_version=None, fingerprint=None):
    if row.revision != revision:
        raise ValueError("External action changed. Refresh before retrying.")
    if operation == "confirm":
        if (row.state != "preview" or row.consent != "off" or consent_version != required_consent_version(row)
                or fingerprint != row.fingerprint):
            raise PermissionError("Current action scope and explicit confirmation are required.")
        _authorize(db, row, lock=True)
        _change(db, row, revision, "confirmed", state="queued", consent="active")
    elif operation == "pause" and row.consent == "active" and row.state == "queued":
        _change(db, row, revision, "paused", consent="paused")
    elif operation == "resume" and row.consent == "paused" and row.state == "queued":
        _authorize(db, row, lock=True)
        _change(db, row, revision, "resumed", consent="active")
    elif operation == "revoke" and row.consent != "revoked":
        _change(db, row, revision, "revoked", consent="revoked")
    else:
        raise ValueError("This action cannot make that transition.")
    db.commit()
    return row


def stop(db, user_id):
    # Optimistic claims and stop race on the same rows. Incrementing the revision
    # prevents a stale worker from authorizing another provider write.
    rows = db.scalars(select(ExternalAction).where(
        ExternalAction.user_id == user_id, ExternalAction.consent.in_(("off", "active", "paused")),
        ExternalAction.state.in_(("preview", "queued", "dispatching")),
    ).order_by(ExternalAction.id).with_for_update()).all()
    for row in rows:
        _change(db, row, row.revision, "emergency_stop", consent="revoked")


def _finish(db, user_id, action_id, claimed_revision, outcome, receipt=None, *, retry_after=0):
    row = owned(db, user_id, action_id)
    if row.state != "dispatching":
        return row
    if outcome == "retry":
        outcome = "queued" if row.revision == claimed_revision and row.attempts < MAX_ATTEMPTS else "failed"
    next_due = now() + timedelta(seconds=min(86400, max(2 ** row.attempts, retry_after)))
    if outcome == "queued" and next_due >= _utc(row.expires_at):
        outcome = "failed"
    changes = {"state": outcome}
    if outcome == "queued":
        changes["due_at"] = next_due
    if receipt:
        changes["receipt"] = receipt
    event = "verified_after_revocation" if outcome == "verified" and row.consent == "revoked" else outcome
    _change(db, row, row.revision, event, **changes)
    db.commit()
    return row


def recover_stale_leases(db: Session, limit: int = 100) -> int:
    """Mark expired dispatch leases uncertain so they require provider lookup."""
    expired = db.scalars(select(ExternalAction).where(
        ExternalAction.state == "dispatching",
        ExternalAction.due_at <= now(),
    ).order_by(ExternalAction.due_at, ExternalAction.id).limit(max(1, min(limit, 500)))
      .with_for_update(skip_locked=True)).all()
    for row in expired:
        _change(db, row, row.revision, "lease_expired", state="unknown")
    db.commit()
    return len(expired)


def _validated_receipt(result, expected):
    if (not isinstance(result, adapters.ProviderReceipt) or result.fingerprint != expected
            or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}", result.identifier)):
        return None
    return {"provider_id": result.identifier, "fingerprint": expected, "observed_at": now().isoformat()}


def dispatch(db, row, revision, *, retire_invalid=False):
    if revision != row.revision or row.state != "queued" or row.consent != "active":
        raise ValueError("External action is not available for dispatch.")
    if _utc(row.due_at) > now():
        raise ValueError("Retry backoff is still active.")
    try:
        _authorize(db, row, lock=True, claim=True)
    except tool_runtime.DispatchDeferred:
        raise
    except (PermissionError, LookupError, ValueError):
        if not retire_invalid:
            raise
        _change(db, row, revision, "scope_invalid", state="failed", consent="revoked")
        db.commit()
        return row
    adapter = adapters.get_adapter(row.provider, row.operation)
    if adapter is None and row.provider != registry.PROVIDER:
        raise PermissionError("No sandbox provider adapter is available.")
    user_id, action_id = row.user_id, row.id
    claimed_revision = revision + 1
    _change(db, row, revision, "claimed", state="dispatching", attempts=row.attempts + 1, due_at=now() + LEASE)
    db.commit()  # A claim must be durable before any provider call.
    row = owned(db, user_id, action_id)
    if row.revision != claimed_revision or row.consent != "active":
        return _finish(db, user_id, action_id, claimed_revision, "failed")
    try:
        _authorize(db, row)
    except tool_runtime.DispatchDeferred:
        return _defer_claim(db, row, claimed_revision)
    except (PermissionError, LookupError, ValueError):
        return _finish(db, user_id, action_id, claimed_revision, "failed")
    if row.provider == registry.PROVIDER:
        if row.operation in google_tools.OPERATIONS:
            return _dispatch_google(db, row, claimed_revision)
        return _dispatch_tool(db, row, claimed_revision)
    try:
        result = adapter.apply(key=row.id, resource=_scope(row), payload=dict(row.payload),
                               fingerprint=row.fingerprint, timeout_seconds=PROVIDER_TIMEOUT)
        receipt = _validated_receipt(result, row.fingerprint)
    except adapters.NoEffectRetryable:
        return _finish(db, user_id, action_id, claimed_revision, "retry")
    except Exception:
        return _finish(db, user_id, action_id, claimed_revision, "unknown")
    return _finish(db, user_id, action_id, claimed_revision, "verified" if receipt else "unknown", receipt)


def _defer_claim(db, row, claimed_revision):
    if row.revision != claimed_revision or row.state != "dispatching" or row.consent != "active":
        return _finish(db, row.user_id, row.id, claimed_revision, "failed")
    _change(db, row, claimed_revision, "dispatch_deferred", state="queued", attempts=row.attempts - 1,
            due_at=now(), receipt=None)
    db.commit()
    return row


def _dispatch_google(db, row, claimed_revision):
    action_id, user_id, operation = row.id, row.user_id, row.operation
    config = google_tools.OPERATIONS[operation]
    receipt = {"tool": operation, "fingerprint": row.fingerprint, "observed_at": now().isoformat()}
    provider_called = False

    def before_write(plan):
        nonlocal claimed_revision, provider_called
        fresh = owned(db, user_id, action_id)
        if fresh.revision != claimed_revision or fresh.state != "dispatching" or fresh.consent != "active":
            raise PermissionError("The action was cancelled before the provider write.")
        _authorize(db, fresh, lock=True)
        receipt["provider_plan"] = plan
        _change(db, fresh, claimed_revision, "provider_write_prepared", receipt=dict(receipt))
        db.commit()
        claimed_revision += 1
        fresh = owned(db, user_id, action_id)
        if fresh.revision != claimed_revision or fresh.state != "dispatching" or fresh.consent != "active":
            raise PermissionError("The action was cancelled before the provider write.")
        _authorize(db, fresh)
        provider_called = True

    try:
        ctx = google_tools.Context(db, row, before_write)
        spec = config.schema.model_validate(row.payload["arguments"])
        result = registry.require(operation).handler(ctx, spec)
    except RateLimited as exc:
        db.rollback()
        receipt["error"] = "rate_limited"
        receipt.pop("provider_plan", None)  # Google explicitly rejected this attempt.
        return _finish(db, user_id, action_id, claimed_revision, "retry", receipt, retry_after=exc.delay)
    except tool_runtime.DispatchDeferred:
        db.rollback()
        return _defer_claim(db, owned(db, user_id, action_id), claimed_revision)
    except Rejected as exc:
        db.rollback()
        receipt["error"] = f"google_http_{exc.status}"
        return _finish(db, user_id, action_id, claimed_revision, "failed", receipt)
    except Exception as exc:
        db.rollback()
        receipt["error"] = type(exc).__name__
        return _finish(db, user_id, action_id, claimed_revision, "unknown" if provider_called else "failed", receipt)

    if config.observe is None:
        receipt["output"] = google_tools.GoogleOutput.model_validate(result).model_dump(mode="json")
        return _finish(db, user_id, action_id, claimed_revision, "verified", receipt)

    receipt["provider_plan"] = result
    fresh = db.scalar(_query(user_id, action_id).with_for_update().execution_options(populate_existing=True))
    if fresh is None or fresh.state != "dispatching":
        db.rollback()
        return owned(db, user_id, action_id)
    _change(db, fresh, fresh.revision, "provider_acknowledged", receipt=dict(receipt))
    db.commit()
    status = "unknown"
    try:
        observed = google_tools.lookup(db, owned(db, user_id, action_id), receipt)
        if observed:
            receipt["output"] = observed
            receipt["evidence_type"] = "provider_read"
            status = "verified"
    except Exception:
        db.rollback()
    return _finish(db, user_id, action_id, claimed_revision, status, receipt)


def _reconcile_google(db, row, revision):
    action_id, user_id = row.id, row.user_id
    receipt = dict(row.receipt or {})
    try:
        observed = google_tools.lookup(db, row, receipt)
    except Exception:
        db.rollback()
        observed = None
    row = owned(db, user_id, action_id)
    if observed:
        receipt.pop("error", None)
        receipt["provider_plan"] = {**receipt["provider_plan"], "id": observed["provider_id"]}
        receipt.update({"output": observed, "observed_at": now().isoformat(), "evidence_type": "provider_read"})
        _change(db, row, revision, "reconciled", state="verified", receipt=receipt)
    elif row.state == "dispatching":
        _change(db, row, revision, "unknown", state="unknown")
    db.commit()
    return row


def _dispatch_tool(db, row, claimed_revision):
    try:
        result = tool_agent.execute_tool(row)
    except Exception as exc:
        # A remote write can take effect before a timeout or malformed response.
        # Preserve only the category because exception text can carry tenant data.
        tool = registry.require(row.operation)
        expected = isinstance(exc, (ValueError, PermissionError, OSError))
        outcome = "failed" if expected and tool.permission != "network.write" else "unknown"
        receipt = {"tool": row.operation, "fingerprint": row.fingerprint, "error": type(exc).__name__,
                   "observed_at": now().isoformat()}
        return _finish(db, row.user_id, row.id, claimed_revision, outcome, receipt)
    receipt = {"tool": row.operation, "fingerprint": row.fingerprint, "output": result,
               "evidence_type": registry.require(row.operation).evidence,
               "observed_at": now().isoformat()}
    outcome = verify_orchestrated_action(row, receipt)
    if "orchestration" in row.payload and outcome == "changed":
        outcome = "failed"
    return _finish(db, row.user_id, row.id, claimed_revision,
                   outcome if outcome in ("verified", "failed") else "unknown", receipt)


def reconcile(db, row, revision):
    if row.state in ("verified", "failed"):
        return row
    if row.revision != revision or not (row.state == "unknown" or (
        row.state == "dispatching" and _utc(row.due_at) <= now()
    )):
        raise ValueError("External action is not available for reconciliation.")
    if row.provider == registry.PROVIDER and row.operation in google_tools.OPERATIONS:
        return _reconcile_google(db, row, revision)
    if row.provider == registry.PROVIDER and "orchestration" in row.payload:
        reconcile_workflow_artifact(db, row)
        db.commit()
        return row
    adapter = adapters.get_adapter(row.provider, row.operation)
    if adapter is None or row.goal_id is None or row.operation != adapters.OPERATION or row.provider != adapters.PROVIDER:
        raise PermissionError("Provider reconciliation is unavailable.")
    try:
        receipt = _validated_receipt(adapter.lookup(key=row.id, resource=_scope(row), timeout_seconds=PROVIDER_TIMEOUT), row.fingerprint)
    except Exception:
        receipt = None
    if receipt:
        _change(db, row, revision, "reconciled", state="verified", receipt=receipt)
    elif row.state != "unknown":
        _change(db, row, revision, "unknown", state="unknown")
    db.commit()
    return row


def reconcile_workflow_artifact(db, row):
    from app.agents.verification.agent import recover_workflow_artifact

    receipt = recover_workflow_artifact(row)
    if receipt is not None:
        _change(db, row, row.revision, "reconciled", state="verified",
                receipt={**receipt, "observed_at": now().isoformat()})
        return True
    return False


def verify_provider(row, db=None):
    if row.state == "failed":
        return {"status": "failed", "receipt": row.receipt}
    if row.provider == registry.PROVIDER:
        if (row.operation in google_tools.OPERATIONS
                and google_tools.OPERATIONS[row.operation].observe is not None):
            status = "unknown"
            if db is not None and row.state == "verified":
                try:
                    observed = google_tools.lookup(db, row, row.receipt)
                    status = "verified" if observed and observed == row.receipt.get("output") else "changed"
                except Exception:
                    db.rollback()
            return {"status": status, "receipt": row.receipt}
        status = verify_orchestrated_action(row, row.receipt) if row.state == "verified" else "unknown"
        if row.state == "verified" and row.operation in ("http.post", "browser.submit"):
            status = "unverified"
        return {"status": status, "receipt": row.receipt}
    adapter = adapters.get_adapter(row.provider, row.operation)
    if (adapter is None or row.goal_id is None or not row.receipt
            or row.provider != adapters.PROVIDER or row.operation != adapters.OPERATION
            or row.consent == "revoked"):
        return {"status": "unknown", "receipt": row.receipt}
    try:
        observed = adapter.lookup(key=row.id, resource=_scope(row), timeout_seconds=PROVIDER_TIMEOUT)
    except Exception:
        observed = None
    if not isinstance(observed, adapters.ProviderReceipt):
        status = "unknown"
    elif observed.identifier != row.receipt["provider_id"]:
        status = "failed"
    else:
        status = "verified" if observed.fingerprint == row.receipt["fingerprint"] else "changed"
    return {"status": status, "receipt": row.receipt}



def receive_callback(db, *, user_id: int, action_id: str, callback_id: str, fingerprint: str, provider_id: str):
    """Deduplicate an authenticated provider callback against the user/action scope."""
    import re

    row = owned(db, user_id, action_id)
    if row.provider == registry.PROVIDER:
        raise PermissionError("Tool actions do not accept provider callbacks.")
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}", callback_id) or row.fingerprint != fingerprint:
        raise PermissionError("Provider callback is outside the confirmed action scope.")
    event_key = f"callback:{callback_id}"
    if any(item.get("event") == event_key for item in row.audit):
        return row
    if row.state not in ("dispatching", "unknown", "verified"):
        raise ValueError("Provider callback arrived outside an active action.")
    receipt = {"provider_id": provider_id, "fingerprint": fingerprint, "callback_id": callback_id,
               "observed_at": now().isoformat()}
    _change(db, row, row.revision, event_key, state="verified", receipt=receipt)
    db.commit()
    return row


def compensate(db, row, revision: int, adapter):
    """Call an adapter's explicit compensation port after a confirmed effect."""
    if row.revision != revision or row.state != "verified" or not row.receipt:
        raise ValueError("Only a verified action can be compensated.")
    undo = getattr(adapter, "compensate", None)
    if not callable(undo):
        raise PermissionError("This provider does not support compensation.")
    result = undo(key=row.id, resource=_scope(row), receipt=dict(row.receipt), timeout_seconds=PROVIDER_TIMEOUT)
    if result != row.fingerprint:
        raise ValueError("Provider compensation could not be verified.")
    _change(db, row, revision, "compensated", state="failed")
    db.commit()
    return row
