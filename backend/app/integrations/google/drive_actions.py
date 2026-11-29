"""Drive files and folders bounded by the drive.file grant and workspace hashes."""
import hashlib
import json
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import Field, model_validator

from app.agents.execution.registry import ToolModel
from app.integrations.google import artifacts
from app.integrations.google.transport import Ambiguous

ID = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
Name = Annotated[str, Field(min_length=1, max_length=180, pattern=r"^[^\r\n]+$")]
FOLDER = "application/vnd.google-apps.folder"
DOCUMENT = "application/vnd.google-apps.document"
LIMIT = 524288
FIELDS = "id,name,mimeType,parents,appProperties,trashed,ownedByMe,size,sha256Checksum,capabilities(canEdit,canAddChildren)"


class Parent(ToolModel):
    name: Name
    parent_id: ID | None = None


class Upload(Parent):
    artifact: artifacts.ArtifactReference


class Document(Parent):
    text: Annotated[str, Field(min_length=1, max_length=32000)]


class Update(ToolModel):
    file_id: ID
    name: Name | None = None
    parent_id: ID | None = None
    artifact: artifacts.ArtifactReference | None = None

    @model_validator(mode="after")
    def has_changes(self):
        if not (self.name or self.parent_id or self.artifact):
            raise ValueError("Request at least one Drive file change.")
        return self


def file(ctx, identifier):
    data = ctx.call("drive", "GET", f"/files/{identifier}", params={"fields": FIELDS})
    if (data.get("trashed") is not False or data.get("ownedByMe") is not True or
            (identifier != "root" and data.get("id") != identifier)):
        raise PermissionError("Drive item must be active and owned by the authorized account.")
    return data


def parent(ctx, identifier):
    result = file(ctx, identifier or "root")
    if result.get("mimeType") != FOLDER or result.get("capabilities", {}).get("canAddChildren") is not True:
        raise PermissionError("Drive parent is unavailable or cannot accept children.")
    return ctx.identifier(result["id"])


def multipart(metadata, content, media):
    boundary = uuid4().hex
    data = (
        f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode()
        + json.dumps(metadata).encode() + f"\r\n--{boundary}\r\nContent-Type: {media}\r\n\r\n".encode()
        + content + f"\r\n--{boundary}--\r\n".encode()
    )
    return {"content": data, "headers": {"Content-Type": f"multipart/related; boundary={boundary}"}}


def execute(ctx, request):
    target = getattr(request, "file_id", None)
    current = file(ctx, target) if target else None
    if current and current.get("capabilities", {}).get("canEdit") is not True:
        raise PermissionError("Drive item is not editable.")
    parent_id = parent(ctx, request.parent_id) if (not target or request.parent_id) else None
    if target and target == parent_id:
        raise PermissionError("A Drive folder cannot be its own parent.")
    plan = {**({"id": target} if target else {}), **({"parent": parent_id} if parent_id else {})}
    metadata = {"appProperties": {"auraAction": ctx.key}}
    if request.name:
        metadata["name"] = request.name
    params = {"fields": FIELDS}
    if target and parent_id:
        parents = [ctx.identifier(item) for item in current.get("parents", [])]
        previous = [item for item in parents if item != parent_id]
        if parent_id not in parents:
            params["addParents"] = parent_id
        if previous:
            params["removeParents"] = ",".join(previous)
    elif parent_id:
        metadata["parents"] = [parent_id]
    if isinstance(request, Document):
        metadata["mimeType"] = DOCUMENT
        media = "text/plain"
        content = request.text.encode()
    elif getattr(request, "artifact", None):
        content, _ = artifacts.load(ctx.workspace, request.artifact, LIMIT)
        media = "application/octet-stream"
        if current and current.get("mimeType", "").startswith("application/vnd.google-apps."):
            raise PermissionError("Workspace-native files support metadata changes only.")
        plan.update({"sha256": request.artifact.sha256, "size": len(content)})
        if not target:
            metadata["mimeType"] = media
    else:
        content = None
        if not target:
            metadata["mimeType"] = FOLDER
    if metadata.get("mimeType"):
        plan["mime"] = metadata["mimeType"]
    path = f"/files/{target}" if target else "/files"
    method = "PATCH" if target else "POST"
    if content is not None:
        result = ctx.write(plan, "drive_upload", method, path, params={**params, "uploadType": "multipart"},
                           **multipart(metadata, content, media))
    else:
        result = ctx.write(plan, "drive", method, path, params=params, body=metadata)
    identifier = ctx.identifier(result["id"])
    if target and identifier != target:
        raise Ambiguous()
    return {**plan, "id": identifier}


def observe(ctx, request, plan):
    identifier = plan.get("id")
    if not identifier:
        listing = ctx.call("drive", "GET", "/files", params={
            "q": f"trashed = false and appProperties has {{ key='auraAction' and value='{ctx.key}' }}",
            "fields": "nextPageToken,incompleteSearch,files(id)", "pageSize": 10,
        })
        items = listing.get("files", [])
        if listing.get("nextPageToken") or listing.get("incompleteSearch") or len(items) != 1:
            return None
        identifier = ctx.identifier(items[0]["id"])
    observed = file(ctx, identifier)
    if (observed.get("appProperties", {}).get("auraAction") != ctx.key
            or request.name and observed.get("name") != request.name
            or plan.get("parent") and observed.get("parents") != [plan["parent"]]
            or plan.get("mime") and observed.get("mimeType") != plan["mime"]
            or "size" in plan and observed.get("size") != str(plan["size"])):
        return None
    if "sha256" in plan:
        checksum = observed.get("sha256Checksum")
        if checksum is None:
            content = ctx.call("drive", "GET", f"/files/{identifier}", params={"alt": "media"}, as_bytes=True)
            checksum = hashlib.sha256(content).hexdigest()
        if checksum != plan["sha256"]:
            return None
    if isinstance(request, Document):
        actual = ctx.call("drive", "GET", f"/files/{identifier}/export",
                          params={"mimeType": "text/plain"}, as_text=True)
        if actual.replace("\r\n", "\n").rstrip("\n") != request.text.replace("\r\n", "\n").rstrip("\n"):
            return None
    return identifier
