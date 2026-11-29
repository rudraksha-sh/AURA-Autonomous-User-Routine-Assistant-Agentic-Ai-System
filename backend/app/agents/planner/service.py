import logging
from typing import Protocol

from langchain_core.messages import HumanMessage, SystemMessage, convert_to_openai_messages
from openai import OpenAI
from pydantic import BaseModel, Field

from app.agents.planner.prompts import SYSTEM_PROMPT, build_goal_prompt
from app.agents.planner.ollama import LocalAIError, OllamaClient
from app.core.config import settings
from app.models.goal import Goal
from app.schemas.ai import AIProviderStatus, GoalPlan, PlannedTask
from app.services.planner_service import generate_goal_plan as generate_rule_goal_plan


logger = logging.getLogger("aura.planner")


class ProviderGoalPlan(BaseModel):
    """Provider output schema kept separate from AURA's response metadata."""

    title: str = Field(min_length=1, max_length=255)
    description: str | None = None
    priority: str = Field(default="medium", max_length=20)
    tasks: list[PlannedTask] = Field(min_length=1, max_length=50)


class GoalPlannerProvider(Protocol):
    name: str

    def generate(self, user_goal: str) -> ProviderGoalPlan: ...


class OpenRouterGoalPlanner:
    name = "openrouter"

    def __init__(self) -> None:
        self.client = OpenAI(
            base_url="https://openrouter.ai/api/v1",
            api_key=settings.openrouter_api_key,
            timeout=settings.ai_timeout_seconds,
            max_retries=0,
        )

    def generate(self, user_goal: str) -> ProviderGoalPlan:
        response = self.client.chat.completions.create(
            model=settings.ai_model,
            messages=convert_to_openai_messages([
                SystemMessage(content=SYSTEM_PROMPT),
                HumanMessage(content=(
                    build_goal_prompt(user_goal)
                    + "\nReturn a valid JSON object matching this structure: "
                    + '{"title":"...", "description":"...", "priority":"medium", '
                    + '"tasks":[{"title":"...", "description":"...", '
                    + '"priority":"medium", "estimated_minutes":30, '
                    + '"position":1, "deadline_offset_days":1}]}'
                )),
            ]),
            response_format={"type": "json_object"},
        )
        content = response.choices[0].message.content
        if not content:
            raise ValueError("AI provider returned an empty response")
        return ProviderGoalPlan.model_validate_json(content)

class OllamaGoalPlanner:
    name = "ollama"

    def generate(self, user_goal: str) -> ProviderGoalPlan:
        from app.agents.context.retrieval import CREDENTIAL

        if CREDENTIAL.search(user_goal):
            raise LocalAIError("invalid_output")
        messages = [SystemMessage(content=SYSTEM_PROMPT), HumanMessage(content=build_goal_prompt(user_goal))]
        candidate = OllamaClient(settings).complete(messages, ProviderGoalPlan.model_json_schema())
        return ProviderGoalPlan.model_validate_json(candidate.content)


def provider_status(*, probe=False) -> AIProviderStatus:
    if settings.ai_provider == "ollama":
        values = {"provider": "ollama", "mode": "ollama", "configured": False}
        try:
            client = OllamaClient(settings)
            values.update(configured=True, selected_model=client.model)
            if probe:
                models = client.models()
                ready = client.model in models
                values.update(local_models=models, available=ready, fallback_active=not ready)
                if not ready:
                    values["error_code"] = "model_missing"
        except LocalAIError as exc:
            values.update(available=False, fallback_active=True, error_code=exc.code, local_models=[])
        return AIProviderStatus(**values)
    if settings.ai_provider in ("disabled", "deterministic"):
        return AIProviderStatus(provider="deterministic", configured=False, mode=settings.ai_provider,
                                available=False, fallback_active=True)
    configured = settings.ai_provider == "openrouter" and bool(settings.openrouter_api_key.strip())
    return AIProviderStatus(
        provider="openrouter" if settings.ai_provider == "openrouter" else "deterministic",
        configured=configured,
    )


def _load_provider() -> GoalPlannerProvider | None:
    if settings.ai_provider == "ollama":
        return OllamaGoalPlanner()
    if not provider_status().configured:
        return None
    return OpenRouterGoalPlanner()


def _rule_based_plan(user_goal: str) -> GoalPlan:
    # This uses fixed templates; it does not interpret arbitrary natural language.
    title = user_goal.strip()[:255]
    goal = Goal(id=0, title=title, description=None, status="active", priority="medium")
    proposal = generate_rule_goal_plan(goal, task_count=5)
    return GoalPlan(
        title=title,
        description="A deterministic template plan. The request was not interpreted by a language model.",
        priority="medium",
        tasks=[PlannedTask(
            title=task.title,
            description=task.description,
            priority=task.priority,
            estimated_minutes=task.estimated_minutes,
            position=task.position,
        ) for task in proposal.tasks],
        generation_mode="rule_based",
    )


def generate_goal_plan(user_goal: str, *, use_ai: bool = True) -> GoalPlan:
    try:
        provider = _load_provider() if use_ai else None
        if provider is None:
            return _rule_based_plan(user_goal)
        plan = provider.generate(user_goal)
        return GoalPlan(**plan.model_dump(), generation_mode=getattr(provider, "name", "openrouter"))
    except Exception as exc:
        # Keep provider exceptions and possible credential details out of API responses/logs.
        logger.warning("Planner provider failed (%s); using deterministic templates", type(exc).__name__)
        return _rule_based_plan(user_goal)
