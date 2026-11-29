"""Typed catalog for explicitly confirmed execution tools."""
import re
from dataclasses import dataclass
from typing import Callable, Literal

from pydantic import BaseModel, ConfigDict, Field


class ToolModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Artifact(ToolModel):
    path: str
    owner_id: int
    goal_id: int
    size: int
    sha256: str
    media_type: str


class Output(ToolModel):
    artifacts: list[Artifact] = Field(default_factory=list)


@dataclass(frozen=True)
class Tool:
    identifier: str
    description: str
    permission: Literal["workspace.read", "workspace.write", "sandbox.execute", "network.read", "network.write"]
    risk: Literal["low", "medium", "high"]
    input: type[ToolModel]
    output: type[Output]
    handler: Callable
    timeout: int = 5
    output_bytes: int = 1_048_576
    version: int = 1
    evidence: Literal["receipt", "workspace_state", "process_result", "browser_observation", "provider_read"] = "receipt"

    def metadata(self):
        return {
            "id": self.identifier, "description": self.description, "permission": self.permission,
            "risk": self.risk, "approval": "explicit", "timeout_seconds": self.timeout,
            "output_bytes": self.output_bytes, "version": self.version,
            "verification_evidence": self.evidence,
            "input": self.input.model_json_schema(), "output": self.output.model_json_schema(),
        }


TOOLS: dict[str, Tool] = {}
PROVIDER = "execution_tools"
CONSENT_VERSION = "execution-tool-v1"


def register(tool: Tool):
    if (not re.fullmatch(r"[a-z][a-z0-9_.]{1,39}", tool.identifier) or tool.identifier in TOOLS
            or not tool.description or not callable(tool.handler)
            or not issubclass(tool.input, ToolModel) or not issubclass(tool.output, Output)
            or tool.permission not in {"workspace.read", "workspace.write", "sandbox.execute", "network.read", "network.write"}
            or tool.risk not in {"low", "medium", "high"} or not 1 <= tool.timeout <= 30
            or tool.evidence not in {"receipt", "workspace_state", "process_result", "browser_observation", "provider_read"}
            or not 1 <= tool.output_bytes <= 1_048_576 or tool.version < 1):
        raise ValueError("Invalid or duplicate execution tool")
    TOOLS[tool.identifier] = tool


def require(identifier: str) -> Tool:
    tool = TOOLS.get(identifier)
    if tool is None:
        raise PermissionError("Execution tool is outside the allowlist.")
    return tool
