"""Artifact references bind approved workspace bytes to provider uploads."""
import hashlib
from typing import Annotated

from pydantic import Field

from app.agents.execution.registry import ToolModel
from app.agents.execution.workspace_tools import PathValue


class ArtifactReference(ToolModel):
    path: PathValue
    sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


def load(workspace, reference, limit):
    try:
        with workspace.transaction() as db:
            data, media = workspace.get(db, reference.path)
    except FileNotFoundError:
        raise PermissionError("Approved workspace artifact is missing.") from None
    if data is None or len(data) > limit or hashlib.sha256(data).hexdigest() != reference.sha256:
        raise PermissionError("Approved workspace artifact changed or exceeds the operation limit.")
    return data, media
