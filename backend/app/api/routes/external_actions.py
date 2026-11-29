from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue
from sqlalchemy.orm import Session

from app.agents.execution import adapters, outbox, registry
from app.api.routes.workflows import limit_mutation
from app.core.security import get_current_user_id
from app.db.session import get_db
from app.models.external_action import ExternalAction

router = APIRouter(prefix="/api/v1/external-actions", tags=["External actions"])
mutations = [Depends(limit_mutation)]


class ActionPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    goal_id: int = Field(gt=0, le=2_147_483_647)
    provider: Literal["sandbox_calendar"]
    operation: Literal["calendar.hold.create"]
    start_at: AwareDatetime
    duration_minutes: int = Field(ge=5, le=120)


class ToolPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    goal_id: int = Field(gt=0, le=2_147_483_647)
    tool: str = Field(pattern=r"^[a-z][a-z0-9_.]{1,39}$")
    arguments: dict[str, JsonValue]
    workflow_run_id: UUID | None = None


class ActionTransition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: Literal["confirm", "pause", "resume", "revoke", "dispatch", "reconcile"]
    revision: int = Field(ge=0)
    consent_version: str | None = Field(default=None, max_length=32)
    fingerprint: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


def _view(row):
    tool = registry.TOOLS.get(row.operation) if row.provider == registry.PROVIDER else None
    return {
        "id": row.id, "goal_id": row.goal_id, "provider": row.provider, "operation": row.operation,
        "payload": row.payload, "state": row.state, "consent": row.consent, "revision": row.revision,
        "attempts": row.attempts, "due_at": outbox._utc(row.due_at),
        "expires_at": outbox._utc(row.expires_at), "fingerprint": row.fingerprint,
        "adapter_available": outbox.available(row.provider, row.operation),
        "consent_version": outbox.required_consent_version(row), "receipt": row.receipt, "audit": row.audit,
        "effect": tool.description if tool else "Create one synthetic calendar hold for this goal after confirmation and dispatch.",
    }


def _handle(operation):
    try:
        return _view(operation())
    except LookupError:
        raise HTTPException(404, "External action or goal not found.") from None
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None


@router.post("", status_code=201, dependencies=mutations)
def preview(body: ActionPreview, user_id: int = Depends(get_current_user_id), db: Session = Depends(get_db)):
    return _handle(lambda: outbox.preview(db, user_id, str(body.request_id), body.goal_id,
                                            body.start_at, body.duration_minutes))


@router.get("")
def list_actions(workflow_run_id: UUID | None = None, user_id: int = Depends(get_current_user_id),
                 db: Session = Depends(get_db)):
    query = select(ExternalAction).where(ExternalAction.user_id == user_id)
    if workflow_run_id:
        run_id = str(workflow_run_id)
        try:
            outbox.tool_workflow(db, user_id, run_id)
        except LookupError:
            raise HTTPException(404, "Workflow not found.") from None
        query = query.where(ExternalAction.payload["workflow_run_id"].as_string() == run_id)
    rows = db.scalars(query.order_by(ExternalAction.expires_at.desc(), ExternalAction.id).limit(20))
    return [_view(row) for row in rows]


@router.get("/tools")
def list_tools(_user_id: int = Depends(get_current_user_id)):
    from app.workflows.tool_plan import capability_catalog
    catalog = capability_catalog()
    return [{**tool.metadata(), "workflow_eligible": catalog[key]["workflow_eligible"],
             "configured": catalog[key].get("configured", True)}
            for key, tool in registry.TOOLS.items()]


@router.post("/tools", status_code=201, dependencies=mutations)
def preview_tool(body: ToolPreview, user_id: int = Depends(get_current_user_id), db: Session = Depends(get_db)):
    return _handle(lambda: outbox.preview_tool(db, user_id, str(body.request_id), body.goal_id,
                                                 body.tool, body.arguments,
                                                 str(body.workflow_run_id) if body.workflow_run_id else None))


@router.get("/{action_id}")
def view(action_id: UUID, user_id: int = Depends(get_current_user_id), db: Session = Depends(get_db)):
    return _handle(lambda: outbox.owned(db, user_id, str(action_id)))


@router.post("/{action_id}/transition", dependencies=mutations)
def transition(action_id: UUID, body: ActionTransition, user_id: int = Depends(get_current_user_id),
               db: Session = Depends(get_db)):
    def apply():
        row = outbox.owned(db, user_id, str(action_id))
        if body.operation == "dispatch":
            return outbox.dispatch(db, row, body.revision)
        if body.operation == "reconcile":
            return outbox.reconcile(db, row, body.revision)
        return outbox.transition(db, row, body.revision, body.operation, consent_version=body.consent_version,
                                 fingerprint=body.fingerprint)

    return _handle(apply)


@router.get("/{action_id}/verification", dependencies=mutations)
def verify(action_id: UUID, user_id: int = Depends(get_current_user_id), db: Session = Depends(get_db)):
    try:
        row = outbox.owned(db, user_id, str(action_id))
    except LookupError:
        raise HTTPException(404, "External action not found.") from None
    return outbox.verify_provider(row, db)
