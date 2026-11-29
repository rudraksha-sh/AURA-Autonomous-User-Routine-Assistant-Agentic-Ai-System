from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.agents.context.retrieval import CREDENTIAL
from app.models.memory import PlanningMemory
from app.models.user import User
from app.agents.memory.schemas import PlanningPreferencesResponse
from app.models.planning import UserPlanningPreference
from app.services.daily_planner_service import get_preferences


def recall_preferences(db: Session, user_id: int) -> PlanningPreferencesResponse:
    return get_preferences(db, user_id)


def forget_preferences(db: Session, user_id: int) -> None:
    stored = db.get(UserPlanningPreference, user_id)
    if stored is not None:
        db.delete(stored)
        db.commit()


def active_memories(user_id: int):
    return select(PlanningMemory).where(
        PlanningMemory.user_id == user_id, PlanningMemory.expires_at > datetime.now(timezone.utc),
    )


def recall_memory_versions(db: Session, user_id: int) -> dict[str, str]:
    results = db.scalars(active_memories(user_id).where(PlanningMemory.use_for_planning.is_(True))
                         .order_by(PlanningMemory.id).limit(20))
    return {item.id: item.version for item in results}


def check_memory_versions(db: Session, user_id: int, versions: dict[str, str]) -> None:
    if versions:
        rows = db.scalars(active_memories(user_id).where(
            PlanningMemory.id.in_(versions), PlanningMemory.use_for_planning.is_(True),
        ).order_by(PlanningMemory.id).with_for_update(read=True))
        if {item.id: item.version for item in rows} != versions:
            raise ValueError("Planning memory changed after preview. Start a new workflow.")


def save_memory(db: Session, user_id: int, memory_id: str, text: str, use_for_planning: bool, days: int):
    if not text.strip() or "\0" in text or CREDENTIAL.search(text):
        raise ValueError("Planning memory must contain text without credentials.")
    db.scalar(select(User.id).where(User.id == user_id).with_for_update(key_share=True))
    db.execute(delete(PlanningMemory).where(
        PlanningMemory.user_id == user_id, PlanningMemory.expires_at <= datetime.now(timezone.utc),
    ))
    records = list(db.scalars(active_memories(user_id).limit(20)))
    memory = next((record for record in records if record.id == memory_id), None)
    if memory is None:
        if len(records) >= 20:
            raise ValueError("Planning memory limit reached.")
        memory = PlanningMemory(id=memory_id, user_id=user_id)
        db.add(memory)
    memory.text = text.strip()
    memory.version = str(uuid4())
    memory.use_for_planning = use_for_planning
    memory.expires_at = datetime.now(timezone.utc) + timedelta(days=days)
    db.commit()
    return memory

def execution_feedback(strategy, steps):
    """Persist execution patterns without including arguments, results, or external text."""
    return {
        "strategy": strategy,
        "verified": sorted(key for key, item in steps.items() if item["status"] == "verified"),
        "failed": sorted(key for key, item in steps.items() if item["status"] in ("failed", "blocked")),
        "failure_categories": {key: item["reason"] for key, item in steps.items()
                               if item["status"] in ("failed", "blocked") and "reason" in item},
        "unknown": sorted(key for key, item in steps.items() if item["status"] == "unknown"),
        "alternatives": sorted(key for key, item in steps.items() if len(item["actions"]) > 1),
        "recovery_categories": {key: item["recovery_reason"] for key, item in steps.items()
                                if "recovery_reason" in item},
    }


def execution_context(db, user_id, goal_id):
    """Use only completed, owner-scoped strategy labels from prior tool runs."""
    from app.models.workflow import WorkflowRun

    records = db.scalars(select(WorkflowRun.result).where(
        WorkflowRun.user_id == user_id, WorkflowRun.goal_id == goal_id,
        WorkflowRun.status == "completed",
    ).order_by(WorkflowRun.updated_at.desc()).limit(5))
    allowed = {"dataset_report", "browser_report", "meeting_preparation", "file_organization", "dynamic"}
    return sorted({strategy for result in records if
                   (strategy := result.get("tool_feedback", {}).get("strategy")) in allowed})
