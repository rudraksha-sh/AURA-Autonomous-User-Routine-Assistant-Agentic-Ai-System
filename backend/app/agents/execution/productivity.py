"""Build an approved local brief and a bounded schedule for subsequent review."""
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import Field, model_validator

from app.agents.execution.registry import Output, Tool, ToolModel, register
from app.agents.execution.workspace_tools import PathValue
from app.integrations.google.artifacts import ArtifactReference, load
from app.integrations.google.calendar_actions import parse_time


class Brief(ToolModel):
    destination: PathValue
    purpose: Literal["meeting", "deadline", "routine", "report", "document_organization", "email_calendar"]
    title: Annotated[str, Field(min_length=1, max_length=160, pattern=r"^[^\r\n]+$")]
    notes: Annotated[str, Field(max_length=12000)] = ""
    sources: Annotated[list[ArtifactReference], Field(max_length=8)] = Field(default_factory=list)
    start: Annotated[str, Field(max_length=40)] | None = None
    timezone: Annotated[str, Field(max_length=80)] = "UTC"
    occurrences: Annotated[int, Field(ge=1, le=14)] = 1
    interval_days: Annotated[int, Field(ge=1, le=31)] = 1
    duration_minutes: Annotated[int, Field(ge=5, le=480)] = 30
    reminder_minutes: Annotated[int, Field(ge=0, le=40320)] = 15

    @model_validator(mode="after")
    def schedule(self):
        try:
            zone = ZoneInfo(self.timezone)
            if self.start:
                start = parse_time(self.start)
                if start.utcoffset() != start.astimezone(zone).utcoffset():
                    raise ValueError
            elif self.purpose in ("deadline", "routine") or self.occurrences != 1:
                raise ValueError
        except (KeyError, ValueError):
            raise ValueError("Use a valid timezone and an offset-aware start for scheduled briefs.") from None
        if not self.destination.endswith(".md"):
            raise ValueError("Productivity brief paths must end in .md.")
        return self


class ScheduleEntry(ToolModel):
    title: str
    description: str
    start: str
    end: str
    timezone: str
    reminder_minutes: int


class EmailPreparation(ToolModel):
    subject: str
    text: str


class BriefOutput(Output):
    schedule: list[ScheduleEntry]
    suggested_email: EmailPreparation | None = None


def prepare(workspace, request):
    zone = ZoneInfo(request.timezone)
    entries = []
    if request.start:
        first = parse_time(request.start).astimezone(zone)
        for index in range(request.occurrences):
            start = first if index == 0 else (first + timedelta(days=index * request.interval_days)).replace(fold=0)
            if start.astimezone(UTC).astimezone(zone).replace(tzinfo=None) != start.replace(tzinfo=None):
                raise ValueError("A routine occurrence falls in a skipped local time.")
            end = (start.astimezone(UTC) + timedelta(minutes=request.duration_minutes)).astimezone(zone)
            entries.append(ScheduleEntry(title=request.title, description=request.notes[:4000],
                                         start=start.isoformat(), end=end.isoformat(),
                                         timezone=request.timezone, reminder_minutes=request.reminder_minutes))
    total = 131072
    lines = [f"# {request.title}", "", f"Purpose: {request.purpose.replace('_', ' ')}", "", request.notes]
    for entry in entries:
        lines.append(f"- {entry.start} to {entry.end} ({entry.timezone}), reminder {entry.reminder_minutes} min before")
    for source in request.sources:
        content, media = load(workspace, source, total)
        total -= len(content)
        lines.extend(["", f"## {source.path}", f"SHA-256: {source.sha256}"])
        if media and (media.startswith("text/") or media == "application/json"):
            lines.append(content.decode("utf-8"))
    with workspace.transaction(write=True) as db:
        artifact = workspace.put(db, request.destination, "\n".join(lines).encode(), "text/markdown")
    email = None
    if request.purpose in ("meeting", "email_calendar") and request.notes.strip():
        email = EmailPreparation(subject=request.title, text=request.notes)
    return BriefOutput(artifacts=[artifact], schedule=entries, suggested_email=email)


def register_builtins():
    register(Tool("productivity.prepare", "Prepare a local meeting, deadline, routine, report or action brief.",
                  "workspace.write", "low", Brief, BriefOutput, prepare))
