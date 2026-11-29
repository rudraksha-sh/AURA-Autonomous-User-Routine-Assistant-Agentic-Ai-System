import hashlib
import json

from sqlalchemy import case, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.autonomy import AutonomyGrant
from app.models.goal import Goal
from app.models.agent_run import AgentRun
from app.models.workflow import WorkflowRun
from app.schemas.goal import GoalCreate, GoalUpdate


def create_goal(
    db: Session,
    user_id: int,
    goal_data: GoalCreate,
) -> Goal:
    request_hash = hashlib.sha256(json.dumps(
        goal_data.model_dump(mode="json", exclude={"idempotency_key"}),
        sort_keys=True, separators=(",", ":"),
    ).encode()).hexdigest()
    key = str(goal_data.idempotency_key) if goal_data.idempotency_key else None
    if key:
        existing = db.scalar(select(AgentRun).where(
            AgentRun.user_id == user_id, AgentRun.idempotency_key == key,
        ))
        if existing:
            return _goal_for_creation_retry(db, existing, request_hash)

    goal = Goal(
        user_id=user_id,
        title=goal_data.title,
        description=goal_data.description,
        status=goal_data.status,
        priority=goal_data.priority,
        deadline=goal_data.deadline,
        continue_without_asking=goal_data.continue_without_asking,
    )

    db.add(goal)
    try:
        db.flush()
        if key:
            db.add(AgentRun(
                user_id=user_id, goal_id=goal.id, agent_type="goal_creation",
                input=request_hash, output=json.dumps({"goal_id": goal.id, "request_hash": request_hash}),
                status="completed", idempotency_key=key,
            ))
        db.commit()
    except IntegrityError:
        db.rollback()
        if not key:
            raise
        existing = db.scalar(select(AgentRun).where(
            AgentRun.user_id == user_id, AgentRun.idempotency_key == key,
        ))
        if existing:
            return _goal_for_creation_retry(db, existing, request_hash)
        raise
    db.refresh(goal)

    return goal


def _goal_for_creation_retry(db: Session, receipt: AgentRun, request_hash: str) -> Goal:
    try:
        saved = json.loads(receipt.output or "{}")
    except (TypeError, ValueError):
        saved = {}
    if saved.get("request_hash") != request_hash or receipt.input != request_hash:
        raise ValueError("This goal submission key was already used for different content.")
    goal = db.scalar(select(Goal).where(Goal.id == receipt.goal_id, Goal.user_id == receipt.user_id))
    if goal is None:
        raise ValueError("This goal submission was already consumed and the goal is no longer available.")
    return goal


def get_user_goals(
    db: Session,
    user_id: int,
) -> list[Goal]:
    statement = (
        select(Goal)
        .where(Goal.user_id == user_id)
        .order_by(Goal.created_at.asc(), Goal.id.asc())
    )

    return list(db.scalars(statement).all())


def get_goal(
    db: Session,
    user_id: int,
    goal_id: int,
) -> Goal | None:
    statement = select(Goal).where(
        Goal.id == goal_id,
        Goal.user_id == user_id,
    )

    return db.scalar(statement)


def update_goal(
    db: Session,
    goal: Goal,
    goal_data: GoalUpdate,
) -> Goal:
    update_data = goal_data.model_dump(exclude_unset=True)

    for field, value in update_data.items():
        setattr(goal, field, value)

    db.commit()
    db.refresh(goal)

    return goal


def delete_goal(
    db: Session,
    goal: Goal,
) -> None:
    db.execute(update(WorkflowRun).where(WorkflowRun.goal_id == goal.id, WorkflowRun.user_id == goal.user_id)
               .values(goal_id=None, checkpoint=[], revision=WorkflowRun.revision + 1,
                       status=case((WorkflowRun.status.in_(("awaiting_approval", "paused")), "cancelled"),
                                   else_=WorkflowRun.status)))
    db.execute(update(AutonomyGrant).where(AutonomyGrant.goal_id == goal.id, AutonomyGrant.user_id == goal.user_id)
               .values(goal_id=None, status="revoked"))
    db.delete(goal)
    db.commit()
