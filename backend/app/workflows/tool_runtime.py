"""Durable execution ledger for the existing workflow graph and outbox."""
from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID, uuid4, uuid5
from zoneinfo import ZoneInfo

from sqlalchemy import select, update

from app.agents.context.agent import load_goal
from app.agents.execution import registry
from app.agents.memory.agent import check_memory_versions, execution_feedback
from app.agents.replanning.agent import goal_version, tool_recovery
from app.agents.verification.agent import verify_orchestrated_action
from app.models.autonomy import AutonomyGrant
from app.models.external_action import ExternalAction
from app.models.workflow import WorkflowRun
from app.models.task import Task
from app.models.planning import DailySchedule, ScheduleEntry
from app.models.goal import Goal
from app.workflows import tool_plan
from app.workflows.tool_contracts import Budget, ToolPlan

GRANT_OPERATION = "tools.execute"
CONSENT_VERSION = "tool-plan-grant-v1"
ACTIVE = ("approved", "running")
FINAL_STEP = {"verified", "failed", "blocked"}


class DispatchDeferred(PermissionError):
    """A current pause can be resumed without discarding the queued action."""


def now():
    return datetime.now(timezone.utc)


def digest(plan):
    from app.agents.execution.outbox import _digest
    return _digest({key: value for key, value in plan.items() if key != "fingerprint"})


def _create_lifecycle_tasks_and_schedule(db, state, plan, schema, goal, deadline):
    """Persist task/action associations and user-local schedule blocks atomically."""
    from app.services.daily_planner_service import get_preferences

    preferences = get_preferences(db, state["user_id"])
    zone = ZoneInfo(preferences.timezone_name)
    explicitly_scheduled = bool(plan.get("execution_not_before"))
    requested = datetime.fromisoformat(plan["execution_not_before"]) if explicitly_scheduled else now()
    if requested.tzinfo is None or requested.utcoffset() is None:
        raise ValueError("The requested execution time must include a timezone.")
    requested = max(requested.astimezone(timezone.utc), now()).astimezone(zone)
    tasks = []
    for step in (step for layer in tool_plan.ordered(schema) for step in layer):
        classification = "ai_executable" if _automatic(plan, step.primary) else "approval_required"
        tasks.append((step.key, Task(
            goal_id=state["goal_id"],
            title=(step.expected_outcome or f"Complete {step.key.replace('_', ' ')}")[:255],
            description=step.expected_outcome or f"Run the approved {step.primary.tool} action and verify its result.",
            notes=f"AURA lifecycle classification={classification}; workflow={state['run_id']}; step={step.key}",
            status="pending", priority=goal.priority, estimated_minutes=1,
            deadline=goal.deadline, position=len(tasks) + 1,
        ), classification, 0))
    for human in schema.human_tasks:
        tasks.append((None, Task(
            goal_id=state["goal_id"], title=human.title, description=human.description,
            notes=f"AURA lifecycle classification=human_required; workflow={state['run_id']}",
            status="pending", priority=human.priority, estimated_minutes=human.estimated_minutes,
            deadline=goal.deadline, position=len(tasks) + 1,
        ), "human_required", human.schedule_day_offset))
    if not tasks:
        raise ValueError("The lifecycle plan contains no executable or human tasks.")
    has_human_tasks = bool(schema.human_tasks)
    for _, task, _, _ in tasks:
        db.add(task)
    db.flush()

    runtime_steps = {}
    cursor_date = requested.date()
    cursor = datetime.combine(cursor_date, requested.timetz().replace(tzinfo=None), tzinfo=zone)
    earliest = datetime.combine(cursor_date, preferences.workday_start, tzinfo=zone)
    latest = datetime.combine(cursor_date, preferences.workday_end, tzinfo=zone)
    cursor = max(cursor, earliest)
    if has_human_tasks and cursor > latest:
        cursor_date += timedelta(days=1)
        day_index = 1
        cursor = datetime.combine(cursor_date, preferences.workday_start, tzinfo=zone)
        earliest = cursor
        latest = datetime.combine(cursor_date, preferences.workday_end, tzinfo=zone)
    daily_used = 0
    day_index = 0
    schedule_rows = {}
    workflow_dispatch_at = None
    while has_human_tasks and db.scalar(select(DailySchedule.id).where(
            DailySchedule.user_id == state["user_id"], DailySchedule.target_date == cursor_date)):
        if explicitly_scheduled:
            raise ValueError("The requested goal schedule date already has a saved schedule.")
        cursor_date += timedelta(days=1)
        day_index += 1
        if day_index > 30:
            raise ValueError("No free schedule date was found within 30 days.")
        cursor = datetime.combine(cursor_date, preferences.workday_start, tzinfo=zone)
        latest = datetime.combine(cursor_date, preferences.workday_end, tzinfo=zone)
    human_anchor_date = cursor_date
    human_day_shift = 0
    for key, task, classification, day_offset in tasks:
        if key is not None:
            start_at = requested
            end_at = start_at + timedelta(minutes=1)
            schedule_rows.setdefault(start_at.date(), []).append((task, start_at, end_at, 1))
            if workflow_dispatch_at is None:
                workflow_dispatch_at = start_at.astimezone(timezone.utc).isoformat()
            workflow_start = datetime.fromisoformat(workflow_dispatch_at)
            classification_value = (
                "scheduled_for_future_execution"
                if explicitly_scheduled and workflow_start > now() + timedelta(seconds=5) else classification
            )
            runtime_steps[key] = {
                "task_id": task.id, "classification": classification,
                "schedule_status": classification_value,
                "scheduled_at": workflow_dispatch_at,
                "task_scheduled_at": start_at.astimezone(timezone.utc).isoformat(),
            }
            continue
        requested_day = human_anchor_date + timedelta(days=day_offset + human_day_shift)
        target_day = max(cursor_date, requested_day)
        if target_day > cursor_date:
            cursor_date = target_day
            cursor = datetime.combine(cursor_date, preferences.workday_start, tzinfo=zone)
            latest = datetime.combine(cursor_date, preferences.workday_end, tzinfo=zone)
            daily_used = 0
            while db.scalar(select(DailySchedule.id).where(
                    DailySchedule.user_id == state["user_id"], DailySchedule.target_date == cursor_date)):
                cursor_date += timedelta(days=1)
                day_index += 1
                if day_index > 30:
                    raise ValueError("No free schedule date was found within 30 days.")
                human_day_shift = max(human_day_shift, (cursor_date - human_anchor_date).days - day_offset)
                cursor = datetime.combine(cursor_date, preferences.workday_start, tzinfo=zone)
                latest = datetime.combine(cursor_date, preferences.workday_end, tzinfo=zone)
        duration = task.estimated_minutes or preferences.preferred_session_minutes
        if daily_used + duration > preferences.daily_capacity_minutes or cursor + timedelta(minutes=duration) > latest:
            cursor_date += timedelta(days=1)
            day_index += 1
            if day_index > 30:
                raise ValueError("The goal tasks do not fit within the next 30 schedule days.")
            human_day_shift = max(human_day_shift, (cursor_date - human_anchor_date).days - day_offset)
            cursor = datetime.combine(cursor_date, preferences.workday_start, tzinfo=zone)
            latest = datetime.combine(cursor_date, preferences.workday_end, tzinfo=zone)
            daily_used = 0
            while db.scalar(select(DailySchedule.id).where(
                    DailySchedule.user_id == state["user_id"], DailySchedule.target_date == cursor_date)):
                cursor_date += timedelta(days=1)
                day_index += 1
                if day_index > 30:
                    raise ValueError("No free schedule date was found within 30 days.")
                cursor = datetime.combine(cursor_date, preferences.workday_start, tzinfo=zone)
                latest = datetime.combine(cursor_date, preferences.workday_end, tzinfo=zone)
        if task.deadline and cursor + timedelta(minutes=duration) > task.deadline.replace(
                tzinfo=task.deadline.tzinfo or timezone.utc).astimezone(zone):
            raise ValueError("A generated task cannot fit before the goal deadline.")
        start_at = cursor
        end_at = start_at + timedelta(minutes=duration)
        schedule_rows.setdefault(cursor_date, []).append((task, start_at, end_at, duration))
        cursor = end_at + timedelta(minutes=preferences.break_minutes)
        daily_used += duration

    schedule_ids = {}
    for target_date, entries in schedule_rows.items():
        schedule_key = str(uuid5(UUID(state["run_id"]), f"goal-lifecycle-schedule:{target_date.isoformat()}"))
        schedule = DailySchedule(
            user_id=state["user_id"], target_date=target_date, timezone_name=preferences.timezone_name,
            status="approved", capacity_minutes=preferences.daily_capacity_minutes,
            idempotency_key=schedule_key,
        )
        db.add(schedule)
        db.flush()
        schedule_ids[target_date.isoformat()] = schedule.id
        for segment, (task, start_at, end_at, duration) in enumerate(entries, start=1):
            db.add(ScheduleEntry(
                schedule_id=schedule.id, task_id=task.id, segment_index=segment,
                start_at=start_at, end_at=end_at, duration_minutes=duration,
                explanation="Automatically scheduled from the approved goal workflow.",
            ))
    return runtime_steps, {"schedule_ids": schedule_ids, "human_task_ids": [task.id for key, task, _, _ in tasks if key is None]}


def activate(db, state):
    plan = state["tool_plan"]
    goal = load_goal(db, state["user_id"], state["goal_id"], lock=True).goal
    if goal_version(goal) != plan["goal_version"]:
        raise ValueError("The goal changed after tool planning.")
    check_memory_versions(db, state["user_id"], plan["memory_versions"])
    schema = ToolPlan.model_validate(plan["proposal"])
    if tool_plan.validate(db, state["user_id"], schema, plan["namespace"]) != plan["policies"]:
        raise PermissionError("Tool capabilities changed since preview.")
    budget = Budget.model_validate(plan["budget"])
    scheduled_start = datetime.fromisoformat(plan["execution_not_before"]) if plan.get("execution_not_before") else now()
    if scheduled_start.tzinfo is None or scheduled_start.utcoffset() is None:
        raise ValueError("The requested execution time must include a timezone.")
    deadline = max(now(), scheduled_start.astimezone(timezone.utc)) + timedelta(minutes=budget.duration_minutes)
    if goal.deadline:
        goal_deadline = goal.deadline.replace(tzinfo=timezone.utc) if goal.deadline.tzinfo is None else goal.deadline
        deadline = min(deadline, goal_deadline.astimezone(timezone.utc))
    if deadline <= now():
        raise PermissionError("The goal deadline has passed.")
    grant_id = None
    if plan["mode"] != "manual":
        grant_id = str(uuid4())
        db.add(AutonomyGrant(
            id=grant_id, user_id=state["user_id"], goal_id=state["goal_id"], operation=GRANT_OPERATION,
            consent_version=CONSENT_VERSION, task_limit=max(3, min(8, budget.max_actions)),
            runs_remaining=1, status="active", expires_at=deadline,
        ))
    task_links, schedule_metadata = _create_lifecycle_tasks_and_schedule(
        db, state, plan, schema, goal, deadline,
    )
    ledger = {
        "deadline": deadline.isoformat(), "grant_id": grant_id, "outcome": "pending",
        "steps": {step.key: {"status": "pending", "actions": [], **task_links[step.key]}
                  for step in schema.steps},
        "task_schedule": schedule_metadata,
    }
    return {"tool_runtime": ledger, "status": "approved"}


def _grant(db, run, runtime, *, lock=False):
    grant_id = runtime["grant_id"]
    if not grant_id:
        if run.result["tool_plan"]["mode"] != "manual":
            raise PermissionError("A workflow grant is required.")
        return
    statement = select(AutonomyGrant).where(
        AutonomyGrant.id == grant_id, AutonomyGrant.user_id == run.user_id, AutonomyGrant.goal_id == run.goal_id,
        AutonomyGrant.operation == GRANT_OPERATION, AutonomyGrant.consent_version == CONSENT_VERSION,
    ).execution_options(populate_existing=True)
    grant = db.scalar(statement.with_for_update(read=True) if lock else statement)
    if grant is None or grant.status == "revoked" or grant.runs_remaining != 1:
        raise PermissionError("The workflow grant was revoked.")
    if grant.expires_at.replace(tzinfo=grant.expires_at.tzinfo or timezone.utc) <= now():
        raise PermissionError("The workflow grant expired.")
    if grant.status == "paused":
        raise DispatchDeferred("The workflow grant is paused.")


def _actions(db, run, runtime):
    ids = [key for entry in runtime["steps"].values() for key in entry["actions"]]
    if not ids:
        return {}
    rows = db.scalars(select(ExternalAction).where(
        ExternalAction.id.in_(ids), ExternalAction.user_id == run.user_id, ExternalAction.goal_id == run.goal_id,
    ).execution_options(populate_existing=True)).all()
    if len(rows) != len(ids):
        raise PermissionError("Workflow action records are missing.")
    return {row.id: row for row in rows}


def _sync_goal_completion(db, goal_id):
    goal = db.get(Goal, goal_id)
    if goal is None:
        return
    task_rows = list(db.execute(select(Task.status, Task.updated_at).where(Task.goal_id == goal_id)))
    statuses = [status for status, _ in task_rows]
    if statuses and all(status == "completed" for status in statuses):
        latest_task_update = max((stamp.replace(tzinfo=timezone.utc) if stamp.tzinfo is None else stamp)
                                 for _, stamp in task_rows if stamp is not None)
        goal_updated = goal.updated_at.replace(tzinfo=timezone.utc) if goal.updated_at.tzinfo is None else goal.updated_at
        completed_at = max(now(), latest_task_update, goal_updated)
        db.execute(update(Goal).where(Goal.id == goal_id).values(status="completed", updated_at=completed_at))
        db.expire(goal)
    elif goal.status == "completed" and any(status != "completed" for status in statuses):
        db.execute(update(Goal).where(Goal.id == goal_id).values(status="active", updated_at=now()))
        db.expire(goal)


def _retries(runtime, actions):
    return sum(max(0, len(item["actions"]) - 1) for item in runtime["steps"].values()) + sum(
        max(0, action.attempts - 1) for action in actions.values()
    )


def _outputs(step, runtime, actions):
    results = {}
    for key in step.depends_on:
        record = runtime["steps"][key]
        if record["status"] != "verified" or not record["actions"]:
            raise PermissionError("A dependency has not been verified.")
        action = actions[record["actions"][-1]]
        if action.state != "verified" or not action.receipt or not action.receipt.get("output"):
            raise PermissionError("The prerequisite receipt is unavailable.")
        if action.payload["orchestration"]["verification"] != "provider" and (
            verify_orchestrated_action(action, action.receipt) != "verified"
        ):
            raise PermissionError("A prerequisite no longer matches verified state.")
        results[key] = action.receipt["output"]
    return results


def _automatic(plan, action):
    tool = registry.require(action.tool)
    if tool.permission == "network.write" or plan["mode"] == "manual":
        return False
    if plan["mode"] == "semi_autonomous":
        return tool.risk == "low" and tool.permission in ("workspace.read", "workspace.write")
    # The Planner contract pins browser input to a local artifact and Python to the fixed analyzer.
    return True


def authorization(db, run, row, *, lock=False, claim=False):
    plan, runtime = run.result["tool_plan"], run.result["tool_runtime"]
    if run.status == "paused":
        raise DispatchDeferred("The tool workflow is paused.")
    if run.status not in ACTIVE or datetime.fromisoformat(runtime["deadline"]) <= now():
        raise PermissionError("The tool workflow is inactive or expired.")
    _grant(db, run, runtime, lock=lock)
    if plan["fingerprint"] != digest(plan):
        raise PermissionError("Approved workflow plan was altered.")
    marker = row.payload["orchestration"]
    steps = {step.key: step for step in ToolPlan.model_validate(plan["proposal"]).steps}
    step = steps.get(marker["step"])
    variant = marker["variant"]
    if step is None or variant not in (0, 1):
        raise PermissionError("Invalid workflow action reference.")
    action = step.primary if variant == 0 else step.fallback
    record = runtime["steps"][step.key]
    if (action is None or record["actions"][variant:variant + 1] != [row.id]
            or record["actions"][-1] != row.id
            or row.operation != action.tool or marker != _marker(plan, step, variant, action)):
        raise PermissionError("Action is outside the approved workflow.")
    actions = _actions(db, run, runtime)
    if claim and row.attempts and _retries(runtime, actions) >= plan["budget"]["max_retries"]:
        raise PermissionError("Workflow retry budget exhausted.")
    if claim and sum(item.state == "dispatching" for item in actions.values()) >= plan["budget"]["concurrency"]:
        raise DispatchDeferred("Workflow concurrency budget reached.")
    if claim:
        cpu, memory = tool_plan.sandbox_cost(row.operation)
        used_cpu = sum(tool_plan.sandbox_cost(item.operation)[0] * item.attempts for item in actions.values())
        used_memory = sum(tool_plan.sandbox_cost(item.operation)[1] for item in actions.values()
                          if item.state == "dispatching")
        if used_cpu + cpu > plan["budget"]["sandbox_cpu_seconds"]:
            raise PermissionError("Workflow sandbox CPU budget exhausted.")
        if used_memory + memory > plan["budget"]["sandbox_memory_mib"]:
            raise DispatchDeferred("Workflow sandbox memory budget reached.")
    if claim and now() + timedelta(seconds=registry.require(row.operation).timeout) > datetime.fromisoformat(runtime["deadline"]):
        raise PermissionError("Insufficient time remains for this action.")
    expected = tool_plan.prepare_action(db, run.user_id, action, steps, _outputs(step, runtime, actions),
                                        plan["policies"][f"{step.key}:{variant}"])
    return {**expected, "workflow_run_id": run.id, "orchestration": marker}


def _marker(plan, step, variant, action):
    return {"plan": plan["fingerprint"], "step": step.key, "variant": variant,
            "verification": action.verification, "artifact_bytes": action.artifact_bytes}


def _stage(db, run, plan, runtime, step, variant, action, steps, actions):
    from app.agents.execution import outbox
    args = tool_plan.prepare_action(db, run.user_id, action, steps, _outputs(step, runtime, actions),
                                    plan["policies"][f"{step.key}:{variant}"])
    payload = {**args, "workflow_run_id": run.id, "orchestration": _marker(plan, step, variant, action)}
    key = str(uuid5(UUID(run.id), f"{step.key}:{variant}"))
    scheduled_at = runtime["steps"].get(step.key, {}).get("scheduled_at")
    staged = outbox.stage_workflow_action(
        db, run, key, action.tool, payload, datetime.fromisoformat(runtime["deadline"]),
        automatic=_automatic(plan, action),
        due_at=max(now(), datetime.fromisoformat(scheduled_at)) if scheduled_at else now(),
    )
    entry = runtime["steps"][step.key]
    entry["actions"].append(staged.id)
    entry["status"] = "queued" if staged.state == "queued" else "awaiting_approval"
    actions[staged.id] = staged


def project(db, run, runtime):
    from app.agents.execution.outbox import reconcile_workflow_artifact

    actions = _actions(db, run, runtime)
    for item in runtime["steps"].values():
        if not item["actions"]:
            continue
        action = actions[item["actions"][-1]]
        contract = action.payload["orchestration"]["verification"]
        if action.state == "unknown" and contract in ("file", "report"):
            reconcile_workflow_artifact(db, action)
        mapped = {
            "preview": "awaiting_approval", "queued": "queued", "dispatching": "running",
            "verified": "verified", "failed": "failed", "unknown": "unknown",
        }[action.state]
        if mapped == "verified" and contract != "provider":
            observed = verify_orchestrated_action(action, action.receipt)
            if observed != "verified":
                mapped = "unknown" if observed == "unknown" else "failed"
                item["reason"] = "postcondition_changed"
        if action.consent == "revoked" and action.state in ("queued", "preview"):
            mapped = "failed"
        item["status"] = mapped
        task_id = item.get("task_id")
        if task_id:
            task = db.get(Task, task_id)
            if task is not None and task.goal_id == run.goal_id:
                if mapped == "verified":
                    task.status = "completed"
                elif mapped in ("running", "unknown", "failed"):
                    task.status = "in_progress"
        if mapped == "failed":
            receipt = action.receipt or {}
            reason = {
                "PermissionError": "authorization_denied",
                "rate_limited": "rate_limited",
                "FileNotFoundError": "resource_missing",
                "ValueError": "invalid_result",
            }.get(receipt.get("error"), "action_failed")
            output = receipt.get("output", {})
            if output.get("termination") == "timeout":
                reason = "timeout"
            elif output.get("exit_code"):
                reason = "nonzero_exit"
            item.setdefault("reason", reason)
    _sync_goal_completion(db, run.goal_id)
    return actions


def advance(db, run):
    from copy import deepcopy

    plan = run.result["tool_plan"]
    runtime = deepcopy(run.result["tool_runtime"])
    schema = ToolPlan.model_validate(plan["proposal"])
    steps = {step.key: step for layer in tool_plan.ordered(schema) for step in layer}
    actions = project(db, run, runtime)
    budget = Budget.model_validate(plan["budget"])
    statuses = runtime["steps"]
    halt = None
    try:
        _grant(db, run, runtime, lock=True)
        if plan["fingerprint"] != digest(plan):
            raise PermissionError("Approved workflow plan was altered.")
        if run.goal_id is None or datetime.fromisoformat(runtime["deadline"]) <= now():
            raise PermissionError("Workflow deadline exceeded.")
        if goal_version(load_goal(db, run.user_id, run.goal_id).goal) != plan["goal_version"]:
            raise PermissionError("Goal changed.")
    except DispatchDeferred:
        return runtime, "running", "authorization_paused"
    except (LookupError, PermissionError):
        halt = "authorization_or_deadline"
    if halt:
        for item in statuses.values():
            if item["status"] not in FINAL_STEP | {"running", "unknown"}:
                item.update(status="blocked", reason=halt)
    elif not any(item["status"] == "unknown" for item in statuses.values()):
        used = sum(item["status"] in ("queued", "running", "awaiting_approval") for item in statuses.values())
        reserved = sum(action.payload["orchestration"]["artifact_bytes"] for action in actions.values())
        for key, step in steps.items():
            item = statuses[key]
            variant = len(item["actions"])
            if item["status"] == "failed" and variant == 1:
                previous = actions[item["actions"][0]]
                if tool_recovery(step, previous, _retries(runtime, actions), budget.max_retries,
                                 postcondition_changed=item.get("reason") == "postcondition_changed") != "try_approved_alternative":
                    continue
            elif item["status"] != "pending":
                continue
            dependencies = [statuses[depends]["status"] for depends in step.depends_on]
            if any(value in ("failed", "blocked") for value in dependencies):
                item.update(status="blocked", reason="dependency_failed")
                continue
            if used >= budget.concurrency or any(value != "verified" for value in dependencies):
                continue
            candidate = step.fallback if variant else step.primary
            if len(actions) >= budget.max_actions or reserved + candidate.artifact_bytes > budget.artifact_bytes:
                item.update(status="blocked", reason="execution_budget_exhausted")
                continue
            try:
                _stage(db, run, plan, runtime, step, variant, candidate, steps, actions)
            except (ValueError, LookupError, PermissionError):
                item.update(status="failed", reason="invalid_or_changed_scope")
                continue
            if variant:
                item["recovery_reason"] = item.get("reason", "action_failed")
            item.pop("reason", None)
            used += 1
            reserved += candidate.artifact_bytes

    values = {item["status"] for item in statuses.values()}
    if values == {"verified"}:
        return runtime, "completed", "success"
    if values <= FINAL_STEP:
        return runtime, "failed", "partial" if "verified" in values else "failure"
    return runtime, "running", "unknown" if "unknown" in values else "running"


def summarize(run, runtime, outcome):
    runtime["outcome"] = outcome
    return {
        "tool_runtime": runtime,
        "tool_feedback": execution_feedback(run.result["tool_plan"]["proposal"]["strategy"], runtime["steps"]),
    }


def stop_all(db, user_id):
    runs = db.scalars(select(WorkflowRun).where(
        WorkflowRun.user_id == user_id, WorkflowRun.status.in_((*ACTIVE, "paused", "awaiting_approval")),
        WorkflowRun.result["tool_plan"]["fingerprint"].as_string().is_not(None),
    ).order_by(WorkflowRun.id).with_for_update()).all()
    for run in runs:
        if "tool_plan" not in run.result:
            continue
        run.status = "cancelled"
        run.revision += 1
        run.checkpoint = []
        if "tool_runtime" in run.result:
            run.result = {**run.result, **summarize(run, run.result["tool_runtime"], "cancelled")}
