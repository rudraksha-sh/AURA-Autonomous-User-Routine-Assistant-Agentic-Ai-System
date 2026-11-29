from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.verification.schemas import VerificationReceipt
from app.models.goal import Goal
from app.models.task import Task
from app.tools.recovery import snapshot_task


def verify_tasks(
    db: Session, user_id: int, goal_id: int | None, task_ids: list[int],
    expected: dict[str, str] | None = None,
) -> VerificationReceipt:
    tasks = list(db.scalars(select(Task).join(Goal, Goal.id == Task.goal_id).where(
        Goal.user_id == user_id, Goal.id == goal_id, Task.id.in_(task_ids),
    ).order_by(Task.id)))
    found = [task.id for task in tasks]
    missing = sorted(set(task_ids) - set(found))
    has_evidence = bool(task_ids and expected and set(expected) == {str(value) for value in task_ids})
    changed = [task.id for task in tasks if snapshot_task(task) != expected[str(task.id)]] if has_evidence else []
    if missing:
        status = "failed"
    elif not has_evidence:
        status = "unknown"
    else:
        status = "changed" if changed else "verified"
    return VerificationReceipt(status=status, task_ids=found, changed_task_ids=changed, missing_task_ids=missing,
                               evidence_version="task-fingerprint-v1" if has_evidence else None)


def verify_tool_receipt(row, receipt):
    from app.agents.execution.registry import require
    from app.agents.execution.workspace import Workspace

    if not receipt or receipt.get("tool") != row.operation or receipt.get("fingerprint") != row.fingerprint:
        return "unknown"
    try:
        result = require(row.operation).output.model_validate(receipt["output"])
        if getattr(result, "termination", "exited") != "exited" or getattr(result, "exit_code", 0) != 0:
            return "failed"
        workspace = Workspace(row.user_id, row.goal_id)
        if result.artifacts:
            with workspace.transaction() as db:
                for artifact in result.artifacts:
                    data, media = workspace.get(db, artifact.path)
                    if data is None or artifact != workspace.artifact(artifact.path, data, media):
                        return "changed"
    except FileNotFoundError:
        return "changed"
    except Exception:
        return "unknown"
    return "verified"

def extract_analysis(output):
    import json
    from app.agents.execution.workspace_tools import AnalysisOutput

    values = json.loads(output["stdout"]) if "stdout" in output else output
    return AnalysisOutput.model_validate(values).model_dump(mode="json")


def verify_orchestrated_action(row, receipt):
    """Compare observable action results to the approved, deterministic contract."""
    import csv
    import hashlib
    import io
    from statistics import mean

    from app.agents.execution.workspace import Workspace
    from app.agents.execution.workspace_tools import Report, render

    status = verify_tool_receipt(row, receipt)
    if status != "verified":
        return status
    contract = row.payload.get("orchestration", {}).get("verification")
    if contract is None:
        return status
    args, output = row.payload["arguments"], receipt["output"]
    workspace = Workspace(row.user_id, row.goal_id)
    try:
        if contract in ("file", "report"):
            expected = args["content"].encode() if contract == "file" else render(Report.model_validate(args))
            with workspace.transaction() as db:
                actual, _ = workspace.get(db, args["path"])
            if actual != expected or len(output["artifacts"]) != 1:
                return "changed"
            if contract == "file" and args["path"].endswith("_dataset.csv"):
                from sqlalchemy.orm import object_session
                from app.models.workflow import WorkflowRun

                session = object_session(row)
                run_id = row.payload.get("workflow_run_id")
                run = session.get(WorkflowRun, run_id) if session is not None and run_id else None
                canonical = (run.result.get("tool_plan", {}).get("canonical_inputs", {})
                             if run is not None else {})
                values = canonical.get("values")
                if not isinstance(values, list) or not values:
                    return "unknown"
                try:
                    observed = [float(item["value"]) for item in csv.DictReader(io.StringIO(actual.decode("utf-8")), strict=True)]
                    intended = [float(value) for value in values]
                except (ValueError, TypeError, KeyError, UnicodeError):
                    return "failed"
                if observed != intended:
                    return "failed"
            return "verified"
        if contract == "read":
            with workspace.transaction() as db:
                data, media = workspace.get(db, args["path"])
            artifacts = output.get("artifacts", [])
            if data is None or not args.get("expected_sha256"):
                return "changed"
            artifact = workspace.artifact(args["path"], data, media).model_dump(mode="json")
            start, end = args.get("offset", 0), args.get("offset", 0) + args.get("length", 131072)
            chunk = data[start:end]
            try:
                content, encoding = chunk.decode(), "utf-8"
            except UnicodeDecodeError:
                import base64
                content, encoding = base64.b64encode(chunk).decode(), "base64"
            return "verified" if (hashlib.sha256(data).hexdigest() == args["expected_sha256"]
                                  and output.get("content") == content and output.get("encoding") == encoding
                                  and artifacts == [artifact]) else "changed"
        if contract == "search":
            with workspace.transaction() as db:
                rows = db.execute(
                    "SELECT path FROM files WHERE owner=? AND goal=? AND instr(lower(path), lower(?)) > 0 ORDER BY path LIMIT 200",
                    (*workspace.scope, args["name_contains"]),
                )
                observed = [row[0] for row in rows]
            return "verified" if output.get("paths") == observed else "changed"
        if contract in ("stat", "directory", "copy"):
            with workspace.transaction() as db:
                data, _ = workspace.get(db, args["destination"] if contract == "copy" else args["path"])
            if contract == "directory":
                return "verified" if data is None else "changed"
            expected_hash = args.get("expected_sha256") or args.get("source_sha256")
            valid = data is not None and bool(expected_hash) and hashlib.sha256(data).hexdigest() == expected_hash
            return "verified" if valid and len(output["artifacts"]) == 1 else "changed"
        if contract == "analysis":
            source = args.get("input_artifact")
            with workspace.transaction() as db:
                data, _ = workspace.get(db, source["path"] if source else args["path"])
            expected_sha = source["sha256"] if source else args.get("source_sha256")
            if not expected_sha or hashlib.sha256(data).hexdigest() != expected_sha:
                return "changed"
            values = [float(item["value"]) for item in csv.DictReader(io.StringIO(data.decode()), strict=True)]
            actual = extract_analysis(output)
            expected = {"count": len(values), "numeric_count": len(values), "minimum": min(values),
                        "maximum": max(values), "average": mean(values), "artifacts": []}
            return "verified" if actual == expected else "failed"
        if contract == "browser":
            reads = [step for step in args["steps"] if step["operation"] == "read"]
            observations = output["observations"]
            valid = len(reads) == len(observations) and all(
                step["selector"] == actual["selector"]
                and (step.get("expected") is None or step["expected"] == actual["text"])
                for step, actual in zip(reads, observations)
            )
            return "verified" if valid and bool(reads) else "failed"
    except FileNotFoundError:
        return "changed"
    except (ValueError, TypeError, KeyError, ArithmeticError):
        return "failed"
    return "unknown"

def recover_workflow_artifact(row):
    """Reconstruct evidence from existing bytes without running the tool again."""
    import sqlite3
    from app.agents.execution.workspace import Workspace

    if row.attempts < 1 or row.payload.get("orchestration", {}).get("verification") not in ("file", "report"):
        return None
    workspace = Workspace(row.user_id, row.goal_id)
    path = row.payload["arguments"]["path"]
    try:
        with workspace.transaction() as db:
            data, media = workspace.get(db, path)
        if data is None:
            return None
        receipt = {"tool": row.operation, "fingerprint": row.fingerprint, "evidence_type": "workspace_state",
                   "output": {"artifacts": [workspace.artifact(path, data, media).model_dump(mode="json")]}}
        return receipt if verify_orchestrated_action(row, receipt) == "verified" else None
    except (OSError, ValueError, sqlite3.Error):
        return None


def verify_tool_workflow_result(db, run):
    from app.agents.verification.schemas import ToolStepEvidence, ToolWorkflowVerification
    from app.models.external_action import ExternalAction

    runtime = run.result.get("tool_runtime", {})
    steps = runtime.get("steps", {})
    last_ids = [item["actions"][-1] for item in steps.values() if item["actions"]]
    actions = {item.id: item for item in db.scalars(select(ExternalAction).where(
        ExternalAction.id.in_(last_ids), ExternalAction.user_id == run.user_id, ExternalAction.goal_id == run.goal_id,
    ))}
    result = []
    for key, step in steps.items():
        status = step["status"]
        action_id = step["actions"][-1] if step["actions"] else None
        action = actions.get(action_id)
        evidence_type = None
        if action and action.state == "verified" and action.receipt:
            evidence_type = action.receipt.get("evidence_type")
            if evidence_type != "provider_read":
                status = verify_orchestrated_action(action, action.receipt)
            else:
                status = "verified"
        elif action_id and action is None:
            status = "unknown"
        elif action and status not in ("blocked", "failed"):
            status = {"preview": "awaiting_approval", "dispatching": "running"}.get(action.state, action.state)
        result.append(ToolStepEvidence(step=key, status=status, action_id=action_id, evidence_type=evidence_type))
    outcome = runtime.get("outcome", "pending")
    if run.status == "completed":
        observed = {item.status for item in result}
        if "unknown" in observed:
            outcome = "unknown"
        elif observed != {"verified"}:
            outcome = "partial" if "verified" in observed else "failure"
    elif run.status == "cancelled":
        outcome = "cancelled"
    return ToolWorkflowVerification(status=outcome, steps=result)
