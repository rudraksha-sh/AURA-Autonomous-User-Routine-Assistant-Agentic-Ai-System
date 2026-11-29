"""Execution Agent entry point for durable, approved registry calls."""
import hashlib
import json
import os

from app.agents.execution import browser_tools, google_tools, network_tools, productivity, sandbox, workspace_tools
from app.agents.execution.registry import require
from app.agents.execution.workspace import Workspace

for builtins in (workspace_tools, sandbox, network_tools, browser_tools, google_tools, productivity):
    builtins.register_builtins()


def tool_payload(operation, arguments):
    tool = require(operation)
    if len(json.dumps(arguments, ensure_ascii=False, allow_nan=False).encode()) > 262144:
        raise ValueError("Tool input exceeds 256 KiB.")
    request = tool.input.model_validate(arguments)
    normalized = request.model_dump(mode="json")
    # New optional inputs must not invalidate pending Task 27 approvals when unused.
    for field in {
        "sandbox.python": ("input_artifact",), "data.analyze": ("source_sha256",),
        "browser.inspect": ("source_artifact", "continuation"),
        "file.stat": ("expected_sha256",), "file.read": ("expected_sha256",),
        "file.copy": ("source_sha256",), "file.move": ("source_sha256",),
    }.get(operation, ()):
        if normalized.get(field) is None:
            normalized.pop(field, None)
    if operation in ("browser.inspect", "browser.submit"):
        for step in normalized["steps"]:
            if step.get("expected") is None:
                step.pop("expected", None)
    payload = {"arguments": normalized, "version": tool.version}
    endpoint = getattr(request, "endpoint", None)
    if endpoint:
        configured = network_tools.authorize_endpoint(operation, request)
        payload["destination"] = configured.url
        payload["endpoint_policy"] = hashlib.sha256(configured.model_dump_json().encode()).hexdigest()
    if tool.permission == "sandbox.execute":
        payload["sandbox_image"] = os.getenv("AURA_TOOL_SANDBOX_IMAGE")
    payload["workspace"] = hashlib.sha256(os.getenv("AURA_TOOL_WORKSPACE_DB", "").encode()).hexdigest()
    return payload


def execute_tool(row):
    """Called by the outbox only after approval and a durable dispatch claim."""
    tool = require(row.operation)
    request = tool.input.model_validate(row.payload["arguments"])
    orchestration = row.payload.get("orchestration")
    workspace = (Workspace(row.user_id, row.goal_id, artifact_limit=orchestration["artifact_bytes"],
                           workflow_id=row.payload["workflow_run_id"], deadline=row.expires_at)
                 if orchestration else Workspace(row.user_id, row.goal_id))
    result = tool.handler(workspace, request)
    validated = tool.output.model_validate(result.model_dump(mode="json"))
    if len(validated.model_dump_json().encode()) > tool.output_bytes:
        raise ValueError("Tool result exceeds its receipt limit.")
    return validated.model_dump(mode="json")
