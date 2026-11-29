
import logging
from datetime import datetime, time, timedelta, timezone
from uuid import uuid4, uuid5, NAMESPACE_URL
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import get_current_user_id
from app.db.session import get_db
from app.models.goal import Goal
from app.models.planning import DailySchedule
from app.models.user import User
from app.schemas.goal import GoalCreate, GoalPlanRetry, GoalResponse, GoalUpdate
from app.models.workflow import WorkflowRun
from app.schemas.planner import PlanSaveRequest, ProposedTask
from app.schemas.daily_planner import ScheduleSaveEntry, ScheduleSaveRequest
from app.services.goal_service import (
    create_goal,
    delete_goal,
    get_goal,
    get_user_goals,
    update_goal,
)
from app.agents.planner.service import generate_goal_plan as generate_ai_goal_plan
from app.services.planner_service import save_goal_plan
from app.services.daily_planner_service import (
    get_preferences,
    preview_daily_schedule,
    save_daily_schedule,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/goals", tags=["Goals"])


def _generate_and_save_tasks(
    db: Session,
    user_id: int,
    goal: Goal,
) -> list:
    user = db.get(User, user_id)
    use_ai = user.use_ai_planning if user else True

    plan = generate_ai_goal_plan(
        f"Goal title: {goal.title}\n"
        f"Goal description: {goal.description or 'Not provided'}",
        use_ai=use_ai,
    )

    current_day = datetime.now(timezone.utc).date()
    due_date = goal.deadline.date() if goal.deadline else None
    if due_date is not None and due_date < current_day:
        due_date = None

    span = max((due_date - current_day).days, 1) if due_date else 0
    proposed_tasks = []

    for index, task in enumerate(plan.tasks[:5], start=1):
        deadline = None

        if due_date:
            day_offset = task.deadline_offset_days
            if day_offset is None:
                day_offset = max(1, round(span * index / 5))

            suggested_day = min(
                current_day + timedelta(days=day_offset),
                due_date,
            )
            if suggested_day <= current_day:
                suggested_day = current_day + timedelta(days=1)

            deadline = datetime.combine(
                suggested_day,
                time(17, 0),
                tzinfo=timezone.utc,
            )

        proposed_tasks.append(
            ProposedTask(
                title=task.title,
                description=task.description,
                priority=task.priority,
                estimated_minutes=max(5, min(task.estimated_minutes, 480)),
                deadline=deadline,
                position=index,
            )
        )

    if len(proposed_tasks) < 3:
        raise RuntimeError("The planner returned fewer than three tasks.")

    saved_tasks = save_goal_plan(
        db,
        user_id=user_id,
        goal_id=goal.id,
        request=PlanSaveRequest(
            idempotency_key=uuid4(),
            tasks=proposed_tasks,
        ),
    )

    if saved_tasks is None:
        raise RuntimeError("The goal could not be found while saving its plan.")

    return saved_tasks


def _schedule_new_tasks(
    db: Session,
    user_id: int,
    task_ids: set[int],
) -> None:
    if not task_ids:
        return

    preferences = get_preferences(db, user_id)
    zone = ZoneInfo(preferences.timezone_name)
    first_day = datetime.now(zone).date()

    # Do not create a second schedule for a date that already has one.
    existing_dates = set(
        db.scalars(
            select(DailySchedule.target_date).where(
                DailySchedule.user_id == user_id,
                DailySchedule.target_date >= first_day,
                DailySchedule.target_date <= first_day + timedelta(days=30),
            )
        ).all()
    )

    target_date = next(
        (
            first_day + timedelta(days=offset)
            for offset in range(31)
            if first_day + timedelta(days=offset) not in existing_dates
        ),
        None,
    )

    if target_date is None:
        raise RuntimeError(
            "No unscheduled date was found in the next 31 days."
        )

    preview = preview_daily_schedule(
        db,
        user_id,
        target_date,
        task_ids=task_ids,
    )

    if not preview.entries:
        # Tasks remain saved and can be scheduled manually later.
        logger.info(
            "No new goal tasks fit on %s for user %s.",
            target_date,
            user_id,
        )
        return

    save_daily_schedule(
        db,
        user_id,
        ScheduleSaveRequest(
            idempotency_key=uuid4(),
            target_date=target_date,
            entries=[
                ScheduleSaveEntry(
                    task_id=entry.task_id,
                    start_at=entry.start_at,
                    duration_minutes=entry.duration_minutes,
                )
                for entry in preview.entries
            ],
        ),
    )


@router.post(
    "",
    response_model=GoalResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_new_goal(
    goal_data: GoalCreate,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    try:
        goal = create_goal(db=db, user_id=user_id, goal_data=goal_data)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    if not goal_data.continue_without_asking:
        return goal
    try:
        from app.workflows import registry as workflow_registry
        from app.workflows.tool_contracts import Budget

        lifecycle_key = goal_data.idempotency_key or uuid4()
        run_id = uuid5(NAMESPACE_URL, f"aura-goal-lifecycle:{user_id}:{lifecycle_key}")
        state = {
            "intent": "execute_tools", "goal_id": goal.id,
            "tool_mode": goal_data.execution_mode,
            "tool_requirements": goal_data.tool_requirements,
            "tool_budget": Budget().model_dump(mode="json"),
            "execution_not_before": goal_data.schedule_at.astimezone(timezone.utc).isoformat()
            if goal_data.schedule_at else None,
        }
        run = workflow_registry.queue_goal_lifecycle(db, user_id, run_id, state)
        return GoalResponse.model_validate(goal).model_copy(update={
            "execution_workflow_id": run.id,
            "execution_workflow_status": run.status,
        })
    except (ValueError, PermissionError, LookupError) as exc:
        logger.exception(
            "Goal lifecycle queue failed for goal %s belonging to user %s (%s)",
            goal.id,
            user_id,
            type(exc).__name__,
        )
        return GoalResponse.model_validate(goal).model_copy(update={
            "execution_error_code": "workflow_not_queued",
        })


@router.get("", response_model=list[GoalResponse])
def list_goals(
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    return get_user_goals(db=db, user_id=user_id)


@router.get("/{goal_id}", response_model=GoalResponse)
def get_single_goal(
    goal_id: int,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    goal = get_goal(db=db, user_id=user_id, goal_id=goal_id)
    if not goal:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Goal not found",
        )
    workflows = db.scalars(select(WorkflowRun).where(
        WorkflowRun.user_id == user_id, WorkflowRun.goal_id == goal_id,
    ).order_by(WorkflowRun.created_at.desc()).limit(20)).all()
    linked = next((row for row in workflows if "tool_plan" in row.result
                   or "goal_lifecycle_request" in row.result), None)
    response = GoalResponse.model_validate(goal)
    if linked is None:
        return response
    return response.model_copy(update={
        "execution_workflow_id": linked.id,
        "execution_workflow_status": linked.status,
        "execution_error_code": linked.result.get("lifecycle_error_code"),
        "execution_message": linked.result.get("lifecycle_message"),
    })


@router.post("/{goal_id}/plan", response_model=GoalResponse, status_code=status.HTTP_202_ACCEPTED)
def retry_goal_planning(
    goal_id: int,
    body: GoalPlanRetry,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    """Retry planning for the existing tenant-owned goal after details are corrected."""
    goal = get_goal(db=db, user_id=user_id, goal_id=goal_id)
    if goal is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Goal not found")
    run_id = uuid5(NAMESPACE_URL, f"aura-goal-lifecycle-retry:{user_id}:{goal_id}:{body.idempotency_key}")
    prior = db.scalars(select(WorkflowRun).where(
        WorkflowRun.user_id == user_id, WorkflowRun.goal_id == goal_id,
    ).order_by(WorkflowRun.created_at.desc(), WorkflowRun.id.desc()).limit(20)).all()
    if any(row.status in {"planning", "awaiting_approval", "approved", "running", "paused"}
           and row.id != str(run_id)
           and ("tool_plan" in row.result or "goal_lifecycle_request" in row.result) for row in prior):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="This goal already has an active plan or execution workflow.")
    previous_request = next((row.result.get("goal_lifecycle_request") for row in prior
                             if isinstance(row.result.get("goal_lifecycle_request"), dict)), {})
    from app.workflows import registry as workflow_registry
    from app.workflows.tool_contracts import Budget

    state = {
        "intent": "execute_tools", "goal_id": goal_id,
        "tool_mode": body.execution_mode or previous_request.get("tool_mode", "manual"),
        "tool_requirements": body.tool_requirements if body.tool_requirements is not None
        else previous_request.get("tool_requirements", {}),
        "tool_budget": previous_request.get("tool_budget", Budget().model_dump(mode="json")),
        "execution_not_before": body.schedule_at.astimezone(timezone.utc).isoformat()
        if body.schedule_at else previous_request.get("execution_not_before"),
    }
    try:
        run = workflow_registry.queue_goal_lifecycle(db, user_id, run_id, state)
    except (ValueError, PermissionError, LookupError) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="AURA could not queue a validated plan retry.") from exc
    return GoalResponse.model_validate(goal).model_copy(update={
        "execution_workflow_id": run.id,
        "execution_workflow_status": run.status,
        "execution_error_code": None,
        "execution_message": None,
    })


@router.patch("/{goal_id}", response_model=GoalResponse)
def update_existing_goal(
    goal_id: int,
    goal_data: GoalUpdate,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    goal = get_goal(db=db, user_id=user_id, goal_id=goal_id)
    if not goal:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Goal not found",
        )
    return update_goal(db=db, goal=goal, goal_data=goal_data)


@router.delete("/{goal_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_existing_goal(
    goal_id: int,
    user_id: int = Depends(get_current_user_id),
    db: Session = Depends(get_db),
):
    goal = get_goal(db=db, user_id=user_id, goal_id=goal_id)
    if not goal:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Goal not found",
        )

    delete_goal(db=db, goal=goal)
    return None
