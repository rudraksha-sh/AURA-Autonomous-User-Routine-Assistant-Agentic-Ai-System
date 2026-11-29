
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue


class GoalCreate(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    description: str | None = None
    status: str = Field(default="active", max_length=50)
    priority: str = Field(default="medium", max_length=20)
    deadline: datetime | None = None
    continue_without_asking: bool = False
    idempotency_key: UUID | None = None
    execution_mode: Literal["manual", "semi_autonomous", "bounded_autonomous"] = "manual"
    tool_requirements: dict[str, JsonValue] = Field(default_factory=dict, max_length=10)
    schedule_at: AwareDatetime | None = None


class GoalUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    status: str | None = Field(default=None, max_length=50)
    priority: str | None = Field(default=None, max_length=20)
    deadline: datetime | None = None
    continue_without_asking: bool | None = None


class GoalPlanRetry(BaseModel):
    idempotency_key: UUID
    execution_mode: Literal["manual", "semi_autonomous", "bounded_autonomous"] | None = None
    tool_requirements: dict[str, JsonValue] | None = Field(default=None, max_length=10)
    schedule_at: AwareDatetime | None = None


class GoalResponse(BaseModel):
    id: int
    user_id: int
    title: str
    description: str | None
    status: str
    priority: str
    deadline: datetime | None
    continue_without_asking: bool = False
    execution_workflow_id: str | None = None
    execution_workflow_status: str | None = None
    execution_error_code: str | None = None
    execution_message: str | None = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)
