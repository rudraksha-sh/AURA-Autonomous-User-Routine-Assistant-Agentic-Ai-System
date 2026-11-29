import logging
from datetime import date, datetime, timezone

from langgraph.types import interrupt
from sqlalchemy.orm import Session

from app.agents.context.agent import collect_snapshot
from app.agents.context.schemas import PlanningSnapshot
from app.agents.execution.agent import execute_plan
from app.agents.execution.schemas import CREATE_GOAL_TASKS
from app.agents.intelligence.agent import evaluate_capacity
from app.agents.replanning.agent import compare_plans, preview_reconciliation
from app.agents.planner.agent import plan_goal
from app.agents.scheduler.agent import schedule_plan
from app.agents.simulation.agent import simulate
from app.agents.supervisor.agent import route_intent
from app.agents.verification.agent import verify_tasks
from app.schemas.daily_planner import WhatIfRequest
from app.schemas.planner import PlanRequest, PlanResponse
from app.workflows.state import WorkflowState

logger = logging.getLogger("aura.workflow")


def event(state: WorkflowState, agent: str, outcome: str = "completed") -> dict:
    logger.info("workflow_node run_id=%s agent=%s outcome=%s", state["run_id"], agent, outcome)
    return {"trace": [{
        "agent": agent, "outcome": outcome, "at": datetime.now(timezone.utc).isoformat()
    }]}


def supervise(state: WorkflowState) -> dict:
    intent = route_intent(state)
    scopes = [CREATE_GOAL_TASKS] if intent == "plan_goal" else []
    if intent == "execute_tools":
        from app.workflows.tool_plan import capability_catalog
        scopes = sorted(key for key, tool in capability_catalog().items() if tool["workflow_eligible"])
    return {"permitted_scopes": scopes, **event(state, "supervisor")}


def collect_context(state: WorkflowState, db: Session) -> dict:
    snapshot = collect_snapshot(db, state["user_id"], state["goal_id"])
    return {
        "goal_version": snapshot.goal_version,
        "context_snapshot": snapshot.model_dump(mode="json"),
        "evidence": {"source": "aura.goal", "context": snapshot.retrieval.model_dump(mode="json")},
        **event(state, "context"),
    }


def plan(state: WorkflowState, db: Session) -> dict:
    snapshot = PlanningSnapshot.model_validate(state["context_snapshot"])
    proposal = plan_goal(snapshot, PlanRequest(task_count=state["task_count"]))
    return {
        "plan": proposal.model_dump(mode="json"),
        "proposed_actions": [CREATE_GOAL_TASKS],
        **event(state, "planner"),
    }


def compare(state: WorkflowState, db: Session) -> dict:
    comparison = compare_plans(db, state["user_id"], state["goal_id"], state["previous_run_id"], state["plan"])
    reviewed = preview_reconciliation(db, state["user_id"], state["goal_id"], state["previous_run_id"], state["plan"])
    return {
        "reconciliation": reviewed,
        "comparison": {
            **comparison.model_dump(mode="json"),
            "preserved_task_ids": reviewed["preserved"],
            "updated_task_ids": [int(value) for value in reviewed["updates"].values()],
            "deleted_task_ids": [value for value in reviewed["ids"] if str(value) not in reviewed["expected"]],
            "preserved_positions": reviewed["skipped"],
        },
        **event(state, "replanning"),
    }


def schedule(state: WorkflowState, db: Session) -> dict:
    preview = schedule_plan(
        db, state["user_id"], date.fromisoformat(state["target_date"]),
        PlanResponse.model_validate(state["plan"]),
        include_calendar=state.get("include_calendar", False),
        reconciliation=state.get("reconciliation"),
    )
    return {
        "schedule": preview.model_dump(mode="json"),
        "capacity": evaluate_capacity(preview).model_dump(mode="json"),
        **event(state, "scheduler"),
    }


def review(state: WorkflowState) -> dict:
    if state["intent"] == "execute_tools":
        decision = interrupt({"scope": "tools.execute", "goal_id": state["goal_id"],
                              "fingerprint": state["tool_plan"]["fingerprint"]})
        if decision not in ("approve", "reject", "cancel"):
            raise ValueError("Invalid tool plan approval.")
        outcome = {"approve": "approved", "reject": "rejected", "cancel": "cancelled"}[decision]
        return {"decision": decision, "approval_status": outcome, "status": outcome,
                **event(state, "approval", outcome)}
    if state.get("grant_id"):
        return {
            "decision": "approve", "approval_status": "grant_required",
            **event(state, "approval", "grant_required"),
        }
    decision = interrupt({"scope": CREATE_GOAL_TASKS, "goal_id": state["goal_id"]})
    if decision not in ("approve", "reject", "cancel"):
        raise ValueError("Invalid approval decision")
    outcome = {"approve": "approved", "reject": "rejected", "cancel": "cancelled"}[decision]
    return {
        "decision": decision, "approval_status": outcome, "status": outcome,
        **event(state, "approval", outcome),
    }


def execute(state: WorkflowState, db: Session) -> dict:
    snapshots, positions = execute_plan(db, state)
    evidence = {**state["evidence"], "task_ids": [int(value) for value in snapshots], "_task_snapshots": snapshots}
    if positions is not None:
        evidence["_task_positions"] = positions
        evidence["_protected_task_ids"] = state["reconciliation"]["preserved"]
        evidence["reconciled"] = True
    if state.get("grant_id"):
        evidence["grant_id"] = state["grant_id"]
    return {"evidence": evidence, "approval_status": "grant_authorized" if state.get("grant_id") else "approved",
            **event(state, "execution")}


def verify(state: WorkflowState, db: Session) -> dict:
    receipt = verify_tasks(db, state["user_id"], state["goal_id"], state["evidence"]["task_ids"],
                           state["evidence"].get("_task_snapshots"))
    if receipt.status != "verified":
        raise RuntimeError("Local task receipt could not be verified")
    return {
        "status": "completed",
        "evidence": {**state["evidence"], **receipt.model_dump(mode="json")},
        **event(state, "verification", receipt.status),
    }


def run_simulation(state: WorkflowState, db: Session) -> dict:
    result = simulate(db, state["user_id"], WhatIfRequest.model_validate(state["scenario"]))
    return {"simulation": result.model_dump(mode="json"), "status": "completed", **event(state, "simulation")}

def plan_tools(state: WorkflowState, db: Session) -> dict:
    from sqlalchemy import select

    from app.agents.execution.workspace import Workspace
    from app.agents.memory.agent import execution_context
    from app.agents.planner import local_tool_planning, tool_planner
    from app.agents.supervisor.agent import authorize_tool_proposal
    from app.core.config import settings
    from app.integrations.google.artifacts import ArtifactReference, load
    from app.models.user import User
    from app.workflows import tool_plan, tool_runtime

    snapshot = PlanningSnapshot.model_validate(state["context_snapshot"])
    namespace = "run_" + state["run_id"].replace("-", "")
    capabilities = tool_plan.capability_catalog()
    use_ai = settings.ai_provider == "ollama" and db.scalar(
        select(User.use_ai_planning).where(User.id == state["user_id"])
    )
    context = {}
    if use_ai:
        context = {
            "related_source_types": sorted({source.kind for source in snapshot.retrieval.sources}),
            "saved_preference_count": len(snapshot.memory_versions),
            "previous_strategies": execution_context(db, state["user_id"], state["goal_id"]),
        }
    result = local_tool_planning.resolve(
        snapshot.goal.title, snapshot.goal.description, state["tool_requirements"], namespace,
        capabilities, fallback=tool_planner.provider, use_ai=use_ai, context=context,
        validate_plan=lambda proposal: tool_plan.validate(db, state["user_id"], proposal, namespace),
    )
    proposal = result.plan
    authorize_tool_proposal([action.tool for _, _, action in tool_plan.candidates(proposal)],
                            state["permitted_scopes"])
    if proposal.strategy == "file_organization":
        source = proposal.steps[0].primary.arguments
        load(Workspace(state["user_id"], state["goal_id"]),
             ArtifactReference(path=source["path"], sha256=source["expected_sha256"]), 32768)
    policies = tool_plan.validate(db, state["user_id"], proposal, namespace)
    plan = {
        "proposal": proposal.model_dump(mode="json"), "namespace": namespace,
        "mode": state["tool_mode"], "budget": state["tool_budget"], "policies": policies,
        "goal_version": snapshot.goal_version, "memory_versions": snapshot.memory_versions,
        "canonical_inputs": result.canonical_inputs or {},
        "execution_not_before": state.get("execution_not_before"),
        "interpretation": result.diagnostics,
    }
    plan["fingerprint"] = tool_runtime.digest(plan)
    return {"tool_plan": plan, **event(state, "planner")}


def schedule_tools(state: WorkflowState) -> dict:
    from app.workflows.tool_contracts import ToolPlan
    from app.workflows.tool_plan import ordered

    proposal = ToolPlan.model_validate(state["tool_plan"]["proposal"])
    layers = [[step.key for step in layer] for layer in ordered(proposal)]
    return {"tool_schedule": {"layers": layers}, **event(state, "scheduler")}


def simulate_tools(state: WorkflowState) -> dict:
    from app.workflows.tool_contracts import ToolPlan
    from app.workflows.tool_plan import sandbox_cost

    plan = state["tool_plan"]
    proposal = ToolPlan.model_validate(plan["proposal"])
    primary_bytes = sum(step.primary.artifact_bytes for step in proposal.steps)
    costs = [sandbox_cost(step.primary.tool) for step in proposal.steps]
    budget = plan["budget"]
    cpu = sum(cost[0] for cost in costs)
    memory = max(cost[1] for cost in costs)
    return {"tool_simulation": {
        "minimum_actions": len(proposal.steps), "reserved_artifact_bytes": primary_bytes,
        "sandbox_cpu_seconds": cpu, "minimum_sandbox_memory_mib": memory,
        "fits": (len(proposal.steps) <= budget["max_actions"] and primary_bytes <= budget["artifact_bytes"]
                 and cpu <= budget["sandbox_cpu_seconds"] and memory <= budget["sandbox_memory_mib"]),
        "spending_cents": 0,
    }, **event(state, "simulation")}


def activate_tools(state: WorkflowState, db: Session) -> dict:
    from app.workflows import tool_runtime

    if not state["tool_simulation"]["fits"]:
        raise ValueError("The primary plan does not fit the selected execution budget.")
    return {**tool_runtime.activate(db, state), **event(state, "execution", "approved")}


def advance_tools(state: WorkflowState, db: Session) -> dict:
    from app.models.workflow import WorkflowRun
    from app.workflows import tool_runtime

    row = db.get(WorkflowRun, state["run_id"])
    runtime, status, outcome = tool_runtime.advance(db, row)
    previous = row.result["tool_runtime"]["steps"]
    replanned = any(len(item["actions"]) > 1 and len(item["actions"]) > len(previous[key]["actions"])
                    for key, item in runtime["steps"].items())
    trace = event(state, "replanning", "approved_alternative") if replanned else {}
    return {**tool_runtime.summarize(row, runtime, outcome), "status": status, **trace}


def verify_tool_workflow(state: WorkflowState) -> dict:
    # Individual action evidence is independently checked before the ledger advances.
    result = state["tool_runtime"]["outcome"]
    return event(state, "verification" if result != "running" else "execution", result)
