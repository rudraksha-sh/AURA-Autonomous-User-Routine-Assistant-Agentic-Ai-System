import re
import unicodedata
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.agents.replanning.agent import detect_replan_signals
from app.agents.verification.agent import verify_tasks, verify_tool_workflow_result
from app.agents.verification.schemas import ToolWorkflowVerification, VerificationReceipt
from app.core.rate_limit_dependencies import workflow_limiter
from app.core.security import get_current_user_id
from app.db.session import get_db
from app.models.workflow import WorkflowRun
from app.models.external_action import ExternalAction
from app.models.goal import Goal
from app.agents.execution.workspace import Workspace
from app.agents.verification.agent import verify_orchestrated_action
from app.schemas.workflow import PlanStart, TraceEvent, UndoRequest, WorkflowResponse, WorkflowStart, WorkflowTransition
from app.workflows import registry
from app.workflows.tool_contracts import ToolStart

router = APIRouter(prefix="/api/v1/workflows", tags=["Agent workflows"])
_WINDOWS_DEVICE_NAME = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?$", re.I)


def _safe_artifact_filename(stem: str, extension: str) -> str:
    safe_stem = re.sub(r"[^A-Za-z0-9._ -]", "_", stem).strip(" .")[:80] or "artifact"
    if _WINDOWS_DEVICE_NAME.fullmatch(safe_stem):
        safe_stem = f"_{safe_stem}"
    safe_extension = re.sub(r"[^A-Za-z0-9]", "", extension).lower()[:8] or "txt"
    return f"{safe_stem}.{safe_extension}"


def rollback_database_error(db: Session, error: DBAPIError) -> None:
    db.rollback()
    if getattr(error.orig, "sqlstate", None) in {"55P03", "57014", "40001", "40P01"}:
        raise HTTPException(
            503, "The workflow database is busy. Retry the same request.",
            headers={"Retry-After": "1"},
        ) from error


def limit_mutation(user_id: int = Depends(get_current_user_id)) -> None:
    if not workflow_limiter.allow(f"workflow:{user_id}"):
        raise HTTPException(429, "Too many workflow requests", headers={"Retry-After": "60"})


@router.post("", response_model=WorkflowResponse, status_code=201, dependencies=[Depends(limit_mutation)])
def start_workflow(body: WorkflowStart, user_id: int = Depends(get_current_user_id), db: Session = Depends(get_db)):
    if isinstance(body, ToolStart):
        state = {"intent": body.intent, "goal_id": body.goal_id, "tool_mode": body.mode,
                 "tool_requirements": body.requirements, "tool_budget": body.budget.model_dump(mode="json")}
    elif isinstance(body, PlanStart):
        state = {"intent": body.intent, "goal_id": body.goal_id, "target_date": body.target_date.isoformat(),
                 **({"include_calendar": True} if body.include_calendar else {}),
                 "task_count": body.task_count, "grant_id": str(body.grant_id) if body.grant_id else None,
                 "previous_run_id": str(body.previous_run_id) if body.previous_run_id else None}
    else:
        state = {"intent": body.intent, "scenario": body.scenario.model_dump(mode="json")}
    try:
        return registry.start(db, user_id, body.run_id, state)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValidationError as exc:
        raise HTTPException(422, "The proposal could not be validated.") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except IntegrityError as exc:
        db.rollback()
        try:
            existing = registry.owned_run(db, user_id, body.run_id)
            if not registry.request_matches(existing, state):
                raise HTTPException(409, "This workflow ID was used with different inputs.")
            return existing
        except LookupError:
            raise HTTPException(409, "Unable to start workflow with this ID.") from exc
    except DBAPIError as exc:
        rollback_database_error(db, exc)
        raise


@router.get("", response_model=list[WorkflowResponse])
def list_workflows(limit: int = Query(default=20, ge=1, le=500),
                   user_id: int = Depends(get_current_user_id), db: Session = Depends(get_db)):
    return list(db.scalars(select(WorkflowRun).where(WorkflowRun.user_id == user_id)
                           .order_by(WorkflowRun.created_at.desc(), WorkflowRun.id.desc()).limit(limit)))


@router.get("/pending-approval-count")
def pending_approval_count(user_id: int = Depends(get_current_user_id), db: Session = Depends(get_db)):
    plan_rows = db.scalars(select(WorkflowRun).where(
        WorkflowRun.user_id == user_id, WorkflowRun.status == "awaiting_approval",
    )).all()
    plans = sum(1 for row in plan_rows if isinstance(row.result, dict) and row.result.get("tool_plan"))
    actions = list(db.scalars(select(ExternalAction).where(
        ExternalAction.user_id == user_id,
        ExternalAction.state == "preview",
        ExternalAction.consent == "off",
        ExternalAction.expires_at > datetime.now(timezone.utc),
    )))
    run_ids = {row.payload.get("workflow_run_id") for row in actions
               if isinstance(row.payload, dict) and row.payload.get("workflow_run_id")}
    linked_runs = {row.id: row.status for row in db.scalars(select(WorkflowRun).where(
        WorkflowRun.user_id == user_id, WorkflowRun.id.in_(run_ids),
    ))} if run_ids else {}
    action_count = sum(1 for row in actions if (
        not (row.payload or {}).get("workflow_run_id")
        or linked_runs.get((row.payload or {}).get("workflow_run_id")) in {"approved", "running", "paused"}
    ))
    return {"count": plans + action_count}


@router.get("/{run_id}", response_model=WorkflowResponse)
def get_workflow(run_id: UUID, user_id: int = Depends(get_current_user_id), db: Session = Depends(get_db)):
    try:
        return registry.owned_run(db, user_id, run_id)
    except LookupError as exc:
        raise HTTPException(404, "Workflow not found") from exc


@router.post("/{run_id}/transition", response_model=WorkflowResponse, dependencies=[Depends(limit_mutation)])
def transition_workflow(run_id: UUID, body: WorkflowTransition, user_id: int = Depends(get_current_user_id),
                        db: Session = Depends(get_db)):
    try:
        row = get_workflow(run_id, user_id, db)
        return registry.transition(db, row, body.operation, body.revision, body.plan_fingerprint)
    except LookupError as exc:
        raise HTTPException(404, "Goal not found") from exc
    except ValidationError as exc:
        raise HTTPException(409, "The proposal expired or is invalid. Start a new workflow.") from exc
    except PermissionError as exc:
        db.rollback()
        raise HTTPException(403, str(exc)) from exc
    except (ValueError, registry.WorkflowConflict) as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    except DBAPIError as exc:
        rollback_database_error(db, exc)
        raise


@router.get("/{run_id}/audit", response_model=list[TraceEvent])
def workflow_audit(run_id: UUID, user_id: int = Depends(get_current_user_id), db: Session = Depends(get_db)):
    return get_workflow(run_id, user_id, db).result["trace"]


@router.get("/{run_id}/verification", response_model=VerificationReceipt | ToolWorkflowVerification)
def workflow_verification(run_id: UUID, user_id: int = Depends(get_current_user_id), db: Session = Depends(get_db)):
    row = get_workflow(run_id, user_id, db)
    if "tool_plan" in row.result:
        return verify_tool_workflow_result(db, row)
    evidence = row.result.get("evidence", {})
    if not evidence.get("task_ids"):
        raise HTTPException(409, "This workflow has no execution receipt.")
    return verify_tasks(db, user_id, row.goal_id, evidence["task_ids"], evidence.get("_task_snapshots"))


def _verified_artifacts(db: Session, row: WorkflowRun):
    if row.goal_id is None:
        return []
    from app.workflows.tool_runtime import _actions

    runtime = row.result.get("tool_runtime", {})
    actions = _actions(db, row, runtime) if runtime.get("steps") else {}
    workspace = Workspace(row.user_id, row.goal_id)
    items = {}
    writer_operations = {"file.create", "file.update", "file.copy", "document.generate", "sandbox.python"}
    for entry in runtime.get("steps", {}).values():
        for action_id in entry.get("actions", []):
            action = actions.get(action_id)
            if not action or action.state != "verified" or not action.receipt:
                continue
            if verify_orchestrated_action(action, action.receipt) != "verified":
                continue
            for index, raw in enumerate(action.receipt.get("output", {}).get("artifacts", [])):
                try:
                    from app.agents.execution.registry import Artifact
                    artifact = Artifact.model_validate(raw)
                    if artifact.owner_id != row.user_id or artifact.goal_id != row.goal_id:
                        continue
                    with workspace.transaction() as files:
                        data, media = workspace.get(files, artifact.path)
                    if data is None or workspace.artifact(artifact.path, data, media) != artifact:
                        continue
                except (ValueError, FileNotFoundError, KeyError, TypeError):
                    continue
                candidate = {
                    "action_id": action.id, "index": index, "tool": action.operation,
                    "path": artifact.path, "media_type": artifact.media_type,
                    "size": artifact.size, "sha256": artifact.sha256,
                    "created_at": next((entry["at"] for entry in reversed(action.audit)
                                         if entry.get("event") in {"verified", "verified_after_revocation"}),
                                        action.audit[0]["at"]),
                    "verification": "verified",
                }
                identity = (artifact.path, artifact.sha256)
                previous = items.get(identity)
                if previous is None or (
                    action.operation in writer_operations and previous["tool"] not in writer_operations
                ):
                    items[identity] = candidate
    goal = db.get(Goal, row.goal_id)
    goal_slug = re.sub(r"[^A-Za-z0-9]+", "_", unicodedata.normalize("NFKD", goal.title if goal else "Goal").encode("ascii", "ignore").decode()).strip("_")
    if len(goal_slug) > 36:
        goal_slug = goal_slug[:36].rsplit("_", 1)[0]
    goal_slug = goal_slug or "Goal"
    versions = {}
    result = sorted(items.values(), key=lambda item: (item["created_at"], item["path"]))
    for item in result:
        raw_name = item["path"].rsplit("/", 1)[-1]
        raw_name = re.sub(r"^run_[a-f0-9]{32}_", "", raw_name, flags=re.I)
        stem, dot, extension = raw_name.rpartition(".")
        if not dot:
            stem, extension = raw_name, "txt"
        extension = re.sub(r"[^A-Za-z0-9]", "", extension).lower()[:8] or "txt"
        normalized = re.sub(r"[-_ ]+", "", stem).casefold()
        if normalized in {"values", "dataset", "data"} and extension == "csv":
            artifact_type = "Dataset"
        elif normalized in {"report", "analysisreport"}:
            artifact_type = "Report"
        elif normalized in {"studyplan", "learningplan"}:
            artifact_type = "StudyPlan"
        elif normalized in {"screenshot", "pagecapture"} or extension == "png":
            artifact_type = "Screenshot"
        else:
            # Preserve a safe, descriptive name explicitly chosen by the user/tool.
            item["filename"] = _safe_artifact_filename(stem, extension)
            item["version"] = 1
            continue
        stamp = datetime.fromisoformat(item["created_at"].replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        utc_stamp = stamp.astimezone(timezone.utc).strftime("%Y%m%d_%H%M%S")
        group = (goal_slug, artifact_type, utc_stamp, extension)
        version = versions.get(group, 0) + 1
        versions[group] = version
        item["filename"] = f"AURA_{goal_slug}_{artifact_type}_{utc_stamp}_v{version:02d}.{extension}"
        item["version"] = version
    return result


@router.get("/{run_id}/artifacts")
def workflow_artifacts(run_id: UUID, user_id: int = Depends(get_current_user_id), db: Session = Depends(get_db)):
    row = get_workflow(run_id, user_id, db)
    return _verified_artifacts(db, row)


@router.get("/{run_id}/artifacts/{action_id}/{index}")
def download_workflow_artifact(run_id: UUID, action_id: UUID, index: int,
                               user_id: int = Depends(get_current_user_id), db: Session = Depends(get_db)):
    row = get_workflow(run_id, user_id, db)
    artifact = next((item for item in _verified_artifacts(db, row)
                     if item["action_id"] == str(action_id) and item["index"] == index), None)
    if artifact is None:
        raise HTTPException(404, "Verified artifact not found.")
    actions = db.scalars(select(ExternalAction).where(
        ExternalAction.id == artifact["action_id"], ExternalAction.user_id == user_id,
        ExternalAction.goal_id == row.goal_id,
    )).all()
    if len(actions) != 1:
        raise HTTPException(404, "Verified artifact not found.")
    workspace = Workspace(user_id, row.goal_id)
    with workspace.transaction() as files:
        data, media = workspace.get(files, artifact["path"])
    safe_media = {
        "application/pdf", "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "text/plain", "text/markdown", "text/csv", "application/json", "image/png",
    }
    if media not in safe_media or len(data) != artifact["size"]:
        raise HTTPException(404, "Verified artifact not found.")
    filename = artifact["filename"]
    return Response(data, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{filename}"',
        "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
    })


@router.post("/{run_id}/undo", response_model=WorkflowResponse, dependencies=[Depends(limit_mutation)])
def undo_workflow(run_id: UUID, body: UndoRequest, user_id: int = Depends(get_current_user_id),
                  db: Session = Depends(get_db)):
    try:
        row = get_workflow(run_id, user_id, db)
        return registry.undo(db, row, body.revision)
    except (ValueError, registry.WorkflowConflict) as exc:
        raise HTTPException(409, str(exc)) from exc
    except DBAPIError as exc:
        rollback_database_error(db, exc)
        raise


@router.get("/{run_id}/replan-signals")
def replan_signals(run_id: UUID, user_id: int = Depends(get_current_user_id), db: Session = Depends(get_db)):
    row = get_workflow(run_id, user_id, db)
    if row.status != "completed" or row.goal_id is None or row.result.get("_replan_run_id"):
        return {"changed_task_ids": [], "missing_task_ids": [], "overdue_task_ids": [],
                "conflicting_task_ids": [], "needs_review": False}
    return detect_replan_signals(db, row)
