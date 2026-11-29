"""Contracts for goal requirements, execution budgets, and dependency edges."""
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, JsonValue

from app.agents.execution.registry import ToolModel
from app.agents.execution.workspace_tools import PathValue

Mode = Literal["manual", "semi_autonomous", "bounded_autonomous"]
StepKey = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,29}$")]


class Budget(ToolModel):
    max_actions: int = Field(default=8, ge=1, le=12)
    max_retries: int = Field(default=1, ge=0, le=3)
    concurrency: int = Field(default=2, ge=1, le=3)
    duration_minutes: int = Field(default=10, ge=1, le=30)
    artifact_bytes: int = Field(default=65536, ge=0, le=1048576)
    sandbox_cpu_seconds: int = Field(default=12, ge=0, le=24)
    sandbox_memory_mib: int = Field(default=256, ge=0, le=384)
    spending_cents: Literal[0] = 0


class ToolStart(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intent: Literal["execute_tools"]
    run_id: UUID
    goal_id: int = Field(gt=0)
    mode: Mode = "manual"
    requirements: dict[str, JsonValue] = Field(default_factory=dict, max_length=10)
    budget: Budget = Field(default_factory=Budget)


class DatasetRequirements(ToolModel):
    values: Annotated[list[Annotated[int | float, Field(ge=-1000000, le=1000000)]],
                      Field(min_length=1, max_length=200)]
    report_title: Annotated[str, Field(min_length=1, max_length=120)] = "Dataset analysis"
    report_format: Literal["md", "pdf"] = "md"


class BrowserRequirements(ToolModel):
    html: Annotated[str, Field(min_length=1, max_length=12000)]
    selector: Annotated[str, Field(pattern=r"^#[A-Za-z][A-Za-z0-9_-]{0,79}$")]
    expected_text: Annotated[str, Field(min_length=1, max_length=1024)] | None = None
    report_title: Annotated[str, Field(min_length=1, max_length=120)] = "Page observations"
    report_format: Literal["md", "pdf"] = "md"
    session_input: "SessionInput | None" = None


class SessionInput(ToolModel):
    selector: Annotated[str, Field(pattern=r"^#[A-Za-z][A-Za-z0-9_-]{0,79}$")]
    value: Annotated[str, Field(min_length=1, max_length=1024)]


class MeetingRequirements(ToolModel):
    recipient: EmailStr
    title: Annotated[str, Field(min_length=1, max_length=120, pattern=r"^[^\r\n]+$")]
    notes: Annotated[str, Field(min_length=1, max_length=4000)]
    start: Annotated[str, Field(max_length=40)]
    end: Annotated[str, Field(max_length=40)]
    timezone: Annotated[str, Field(max_length=80)]


class OrganizeRequirements(ToolModel):
    source_path: PathValue
    source_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    filename: Annotated[str, Field(pattern=r"^[A-Za-z0-9_][A-Za-z0-9_. -]{0,79}$")] | None = None


class Binding(ToolModel):
    source: StepKey
    transform: Literal["artifact", "artifact_sha256", "analysis_report", "browser_report", "browser_state", "file_text"]


class Candidate(ToolModel):
    tool: Annotated[str, Field(max_length=40)]
    arguments: dict[str, JsonValue]
    bindings: dict[str, Binding] = Field(default_factory=dict)
    verification: Literal["file", "read", "search", "analysis", "browser", "report", "provider", "stat", "directory", "copy"]
    artifact_bytes: int = Field(default=0, ge=0, le=1048576)


class Step(ToolModel):
    key: StepKey
    depends_on: Annotated[list[StepKey], Field(max_length=8)] = Field(default_factory=list)
    expected_outcome: Annotated[str, Field(max_length=240)] = ""
    primary: Candidate
    fallback: Candidate | None = None


class HumanTask(ToolModel):
    title: Annotated[str, Field(min_length=1, max_length=255)]
    description: Annotated[str, Field(min_length=1, max_length=2000)]
    estimated_minutes: int = Field(default=30, ge=5, le=480)
    priority: Literal["low", "medium", "high"] = "medium"
    schedule_day_offset: int = Field(default=0, ge=0, le=30)


class ToolPlan(ToolModel):
    strategy: Literal["dataset_report", "browser_report", "meeting_preparation", "file_organization", "dynamic"]
    steps: Annotated[list[Step], Field(min_length=1, max_length=8)]
    human_tasks: Annotated[list[HumanTask], Field(max_length=8)] = Field(default_factory=list)
