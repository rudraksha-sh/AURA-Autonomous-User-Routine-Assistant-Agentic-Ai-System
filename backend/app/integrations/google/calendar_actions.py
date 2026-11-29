"""Typed Calendar operations on the account's primary owned calendar."""
from datetime import datetime, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, model_validator

from app.agents.execution.registry import ToolModel
from app.integrations.google.transport import Ambiguous, Rejected

EVENTS = "/calendars/primary/events"
EventID = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
DateText = Annotated[str, Field(min_length=10, max_length=40)]


def parse_time(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.utcoffset() is None:
        raise ValueError("An explicit UTC offset is required.")
    return dt


class EventSpec(ToolModel):
    title: Annotated[str, Field(min_length=1, max_length=200)]
    description: Annotated[str, Field(max_length=4000)] = ""
    start: DateText
    end: DateText
    timezone: Annotated[str, Field(min_length=1, max_length=80)]
    reminder_minutes: Annotated[int, Field(ge=0, le=40320)] | None = None

    @model_validator(mode="after")
    def time_interval(self):
        start, end = parse_time(self.start), parse_time(self.end)
        try:
            zone = ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Use a valid IANA timezone.") from None
        if not timedelta(0) < end - start <= timedelta(days=7):
            raise ValueError("Event duration must be positive and at most seven days.")
        if any(value.astimezone(zone).utcoffset() != value.utcoffset() for value in (start, end)):
            raise ValueError("The UTC offsets must match the named timezone at both times.")
        return self


class UpdateEvent(EventSpec):
    event_id: EventID


class CancelEvent(ToolModel):
    event_id: EventID


def check_conflicts(ctx, spec, event_id):
    page = ctx.call("calendar", "GET", EVENTS, params={
        "timeMin": spec.start, "timeMax": spec.end, "singleEvents": "true", "maxResults": 100,
        "fields": "nextPageToken,items(id,status,transparency,start,end)",
    })
    items = page.get("items")
    if page.get("nextPageToken") or not isinstance(items, list) or len(items) > 100:
        raise PermissionError("Calendar availability could not be fully checked.")
    for event in items:
        if not isinstance(event, dict) or not event.get("id"):
            raise Ambiguous()
        if event["id"] != event_id and event.get("status") != "cancelled" and event.get("transparency") != "transparent":
            raise PermissionError("The proposed event overlaps another busy event.")


def _etag(value):
    etag = value.get("etag")
    if not isinstance(etag, str) or not etag or len(etag) > 200 or not etag.isascii() or any(ord(char) < 32 for char in etag):
        raise Ambiguous()
    return etag


def execute(ctx, spec):
    action = ctx.operation.rsplit(".", 1)[-1]
    event_id = getattr(spec, "event_id", None) or ctx.key.replace("-", "")
    path = f"{EVENTS}/{event_id}"
    current = None
    if action != "create":
        current = ctx.call("calendar", "GET", path)
        if current.get("id") != event_id or current.get("status") == "cancelled" or current.get("recurrence") or current.get("recurringEventId"):
            raise PermissionError("Only active, standalone owned events may be changed.")
    plan = {"id": event_id}
    headers = {"If-Match": _etag(current)} if current is not None else {}
    if action == "cancel":
        ctx.write(plan, "calendar", "DELETE", path, headers=headers, params={"sendUpdates": "none"})
        return plan
    check_conflicts(ctx, spec, event_id)
    body = {
        "summary": spec.title, "description": spec.description,
        "start": {"dateTime": spec.start, "timeZone": spec.timezone},
        "end": {"dateTime": spec.end, "timeZone": spec.timezone},
        "reminders": {"useDefault": False, "overrides": (
            [{"method": "popup", "minutes": spec.reminder_minutes}] if spec.reminder_minutes is not None else [])},
        "extendedProperties": {"private": {
            **((current or {}).get("extendedProperties", {}).get("private", {})), "auraAction": ctx.key}},
    }
    if action == "create":
        body["id"] = event_id
    ctx.write(plan, "calendar", "POST" if action == "create" else "PATCH", EVENTS if action == "create" else path,
              headers=headers, params={"sendUpdates": "none"}, body=body)
    return plan


def observe(ctx, spec, plan):
    event_id = plan["id"]
    cancelling = ctx.operation.endswith(".cancel")
    try:
        current = ctx.call("calendar", "GET", f"{EVENTS}/{event_id}")
    except Rejected as exc:
        return event_id if cancelling and exc.status in (404, 410) else None
    if current.get("id") != event_id:
        return None
    if cancelling:
        return event_id if current.get("status") == "cancelled" else None
    reminders = current.get("reminders", {})
    overrides = reminders.get("overrides", [])
    expected_overrides = [] if spec.reminder_minutes is None else [{"method": "popup", "minutes": spec.reminder_minutes}]
    if (current.get("status") != "cancelled"
            and current.get("extendedProperties", {}).get("private", {}).get("auraAction") == ctx.key
            and current.get("summary") == spec.title and current.get("description", "") == spec.description
            and parse_time(current["start"]["dateTime"]) == parse_time(spec.start)
            and parse_time(current["end"]["dateTime"]) == parse_time(spec.end)
            and reminders.get("useDefault") is False and overrides == expected_overrides):
        return event_id
    return None
