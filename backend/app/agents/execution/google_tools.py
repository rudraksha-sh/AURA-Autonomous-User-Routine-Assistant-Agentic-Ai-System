"""Execution registry bridge for Google operations and provider observations."""
from dataclasses import dataclass
import re
import time
from typing import Annotated, Callable

from pydantic import Field

from app.agents.execution.registry import Output, Tool, register
from app.agents.execution.workspace import Workspace
from app.integrations.google import calendar_actions as calendar, drive_actions as drive, gmail_actions as gmail, grants
from app.integrations.google.transport import Ambiguous, request


class GoogleOutput(Output):
    provider_id: str | None = None
    items: Annotated[list[str], Field(max_length=20)] = Field(default_factory=list)
    partial: bool = False


@dataclass(frozen=True)
class Operation:
    capability: str
    description: str
    schema: type
    execute: Callable
    observe: Callable | None

    @property
    def reads_mail(self):
        return self.capability == "gmail_send"


OPERATIONS = {
    "google.calendar.create": Operation("calendar", "Create a conflict-checked primary calendar event.", calendar.EventSpec, calendar.execute, calendar.observe),
    "google.calendar.update": Operation("calendar", "Update an owned primary calendar event.", calendar.UpdateEvent, calendar.execute, calendar.observe),
    "google.calendar.cancel": Operation("calendar", "Cancel an owned primary calendar event.", calendar.CancelEvent, calendar.execute, calendar.observe),
    "google.gmail.draft.create": Operation("gmail_drafts", "Create a Gmail draft.", gmail.Message, gmail.execute, gmail.observe),
    "google.gmail.draft.update": Operation("gmail_drafts", "Replace an approved Gmail draft.", gmail.DraftUpdate, gmail.execute, gmail.observe),
    "google.gmail.send": Operation("gmail_send", "Send an approved email.", gmail.Message, gmail.execute, gmail.observe),
    "google.gmail.reply": Operation("gmail_send", "Send an approved reply within an existing Gmail thread.", gmail.Reply, gmail.execute, gmail.observe),
    "google.gmail.search": Operation("gmail_read", "Find up to 20 Gmail message IDs using a read grant.", gmail.Search, gmail.execute, None),
    "google.gmail.organize": Operation("gmail_organize", "Apply approved Gmail label changes.", gmail.Organize, gmail.execute, gmail.observe),
    "google.drive.folder": Operation("drive", "Create a folder in the authorized account's Drive.", drive.Parent, drive.execute, drive.observe),
    "google.drive.upload": Operation("drive", "Upload approved workspace bytes to Drive.", drive.Upload, drive.execute, drive.observe),
    "google.drive.document": Operation("drive", "Create a Google Docs document from approved text.", drive.Document, drive.execute, drive.observe),
    "google.drive.update": Operation("drive", "Rename, move or replace authorized Drive files.", drive.Update, drive.execute, drive.observe),
}


def scope_binding(db, user_id, operation):
    config = OPERATIONS[operation]
    primary = grants.grant(db, user_id, config.capability)
    result = {"primary": grants.binding(primary)}
    if config.reads_mail:
        result["read"] = grants.binding(grants.grant(db, user_id, "gmail_read", account=primary.provider_account_id))
    return result


class Context:
    def __init__(self, db, row, before_write=None):
        self.row = row
        self.operation = row.operation
        self.key = row.id
        self.workspace = Workspace(row.user_id, row.goal_id)
        self.before_write = before_write
        self.deadline = time.monotonic() + 22
        self.plan = None
        if scope_binding(db, row.user_id, row.operation) != row.payload.get("google_grants"):
            raise PermissionError("The approved Google grant changed.")
        config = OPERATIONS[self.operation]
        primary = grants.grant(db, row.user_id, config.capability)
        self.account_id = primary.provider_account_id
        self.token = grants.credential(db, primary)
        self.read_token = None
        if config.reads_mail:
            read = grants.grant(db, row.user_id, "gmail_read", account=primary.provider_account_id)
            self.read_token = grants.credential(db, read)
        db.commit()  # Persist refreshes before issuing provider operations.

    @staticmethod
    def identifier(value):
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
            raise Ambiguous()
        return value

    def call(self, service, method, path, *, read_grant=False, **kwargs):
        return request(service, self.read_token if read_grant else self.token, method, path,
                       deadline=self.deadline, **kwargs)

    def write(self, plan, service, method, path, **kwargs):
        if self.plan is not None or self.before_write is None:
            raise RuntimeError("A Google execution can issue only one approved write.")
        self.before_write(plan)
        self.plan = plan
        return self.call(service, method, path, **kwargs)


def lookup(db, row, receipt):
    operation = OPERATIONS[row.operation]
    if operation.observe is None or not receipt or "provider_plan" not in receipt or receipt.get("fingerprint") != row.fingerprint:
        return None
    ctx = Context(db, row)
    spec = operation.schema.model_validate(row.payload["arguments"])
    result = operation.observe(ctx, spec, receipt["provider_plan"])
    if result is None:
        return None
    return GoogleOutput(provider_id=ctx.identifier(result)).model_dump(mode="json")


def register_builtins():
    for identifier, config in OPERATIONS.items():
        writing = config.observe is not None
        register(Tool(identifier, config.description, "network.write" if writing else "network.read",
                      "high" if writing else "medium", config.schema, GoogleOutput, config.execute, timeout=28,
                      evidence="provider_read" if writing else "receipt"))
