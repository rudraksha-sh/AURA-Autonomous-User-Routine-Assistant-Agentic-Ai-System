"""Approved Gmail drafts, delivery, search and label changes."""
import base64
import binascii
from datetime import datetime, timezone
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import format_datetime, getaddresses
from typing import Annotated

from pydantic import EmailStr, Field, TypeAdapter, model_validator

from app.agents.execution.registry import ToolModel
from app.integrations.google import artifacts
from app.integrations.google.transport import Ambiguous, Rejected

Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
Subject = Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[^\r\n]+$")]
Label = Annotated[str, Field(pattern=r"^(Label_[A-Za-z0-9_]+|INBOX|STARRED|UNREAD|IMPORTANT)$", max_length=128)]
MAX_ATTACHMENTS = 131072


class Message(ToolModel):
    to: Annotated[list[EmailStr], Field(min_length=1, max_length=5)]
    subject: Subject
    text: Annotated[str, Field(min_length=1, max_length=12000)]
    attachments: Annotated[list[artifacts.ArtifactReference], Field(max_length=3)] = Field(default_factory=list)


class DraftUpdate(Message):
    draft_id: Identifier


class Reply(Message):
    original_message_id: Identifier


class Search(ToolModel):
    query: Annotated[str, Field(max_length=250)] = ""


class Organize(ToolModel):
    message_id: Identifier
    add: Annotated[list[Label], Field(max_length=10)] = Field(default_factory=list)
    remove: Annotated[list[Label], Field(max_length=10)] = Field(default_factory=list)

    @model_validator(mode="after")
    def labels(self):
        if not (self.add or self.remove) or set(self.add).intersection(self.remove):
            raise ValueError("Provide nonoverlapping label changes.")
        return self


def marker(ctx):
    return f"<{ctx.key}@execution.aura.invalid>"


def attachment_data(ctx, request):
    result = []
    remaining = MAX_ATTACHMENTS
    for reference in request.attachments:
        data, _ = artifacts.load(ctx.workspace, reference, remaining)
        remaining -= len(data)
        result.append((reference.path.rsplit("/", 1)[-1], data))
    return result


def raw_message(ctx, request):
    message = EmailMessage(policy=policy.SMTP)
    profile = ctx.call("identity", "GET", "/userinfo")
    if profile.get("id") != ctx.account_id or profile.get("verified_email") is not True:
        raise PermissionError("Google did not confirm the sender identity.")
    message["From"] = TypeAdapter(EmailStr).validate_python(profile.get("email"))
    message["Date"] = format_datetime(datetime.now(timezone.utc))
    message["To"] = ", ".join(request.to)
    message["Subject"] = request.subject
    message["Message-ID"] = marker(ctx)
    message.set_content(request.text)
    thread = None
    if isinstance(request, Reply):
        original = ctx.call("gmail", "GET", f"/messages/{request.original_message_id}", read_grant=True,
                            params={"format": "metadata", "metadataHeaders": ["Message-ID", "Reply-To", "From", "Subject"]})
        if original.get("id") != request.original_message_id:
            raise PermissionError("Original Gmail message did not match the approved reply.")
        values = {item["name"].lower(): item["value"] for item in original["payload"]["headers"]}
        addresses = {address.casefold() for _, address in getaddresses([values.get("reply-to", values.get("from", ""))])}
        message_id = values.get("message-id", "")
        original_subject = values.get("subject", "")
        if (len(addresses) != 1 or addresses != {address.casefold() for address in request.to}
                or not message_id.startswith("<") or not message_id.endswith(">") or len(message_id) > 255
                or any(ord(char) <= 32 or ord(char) >= 127 for char in message_id)
                or request.subject.casefold().removeprefix("re: ") != original_subject.casefold().removeprefix("re: ")):
            raise PermissionError("The approved reply does not match the original recipient or subject.")
        message["In-Reply-To"] = message_id
        message["References"] = message_id
        thread = ctx.identifier(original["threadId"])
    for filename, data in attachment_data(ctx, request):
        message.add_attachment(data, maintype="application", subtype="octet-stream", filename=filename)
    return {"raw": base64.urlsafe_b64encode(message.as_bytes()).decode(), **({"threadId": thread} if thread else {})}


def execute(ctx, request):
    action = ctx.operation
    if action.endswith(".search"):
        page = ctx.call("gmail", "GET", "/messages", params={"q": request.query, "maxResults": 20})
        items = page.get("messages", [])
        if not isinstance(items, list) or len(items) > 20:
            raise Ambiguous()
        return {"items": [ctx.identifier(item["id"]) for item in items], "partial": bool(page.get("nextPageToken"))}
    if isinstance(request, Organize):
        plan = {"id": request.message_id}
        path = f"/messages/{request.message_id}"
        current = ctx.call("gmail", "GET", path, params={"format": "minimal"})
        if current.get("id") != request.message_id:
            raise PermissionError("Message is unavailable.")
        ctx.write(plan, "gmail", "POST", path + "/modify",
                  body={"addLabelIds": request.add, "removeLabelIds": request.remove})
        return plan
    raw = raw_message(ctx, request)
    if action.startswith("google.gmail.draft"):
        draft_id = getattr(request, "draft_id", None)
        plan = {"id": draft_id} if draft_id else {}
        if draft_id:
            current = ctx.call("gmail", "GET", f"/drafts/{draft_id}", params={"format": "minimal"})
            if current.get("id") != draft_id:
                raise PermissionError("Draft is unavailable.")
        result = ctx.write(plan, "gmail", "PUT" if draft_id else "POST",
                           f"/drafts/{draft_id}" if draft_id else "/drafts", body={"message": raw})
    else:
        plan = {"thread": raw["threadId"]} if "threadId" in raw else {}
        result = ctx.write(plan, "gmail", "POST", "/messages/send", body=raw)
    return {**plan, "id": ctx.identifier(result["id"])}


def _match_message(ctx, request, payload):
    try:
        encoded = payload["raw"]
        message = BytesParser(policy=policy.default).parsebytes(
            base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
        body = message.get_body(preferencelist=("plain",))
        if body is None:
            return False
        text = body.get_content().replace("\r\n", "\n")
        expected = request.text.replace("\r\n", "\n").replace("\r", "\n")
        expected += "" if expected.endswith("\n") else "\n"
        actual_files = [(part.get_filename(), part.get_payload(decode=True)) for part in message.iter_attachments()]
        references = request.attachments
        import hashlib
        return (message["Message-ID"] == marker(ctx) and str(message["Subject"]) == request.subject
                and {address.casefold() for _, address in getaddresses(message.get_all("To", []))}
                == {address.casefold() for address in request.to} and text == expected
                and len(actual_files) == len(references)
                and all(name == item.path.rsplit("/", 1)[-1] and hashlib.sha256(data).hexdigest() == item.sha256
                        for (name, data), item in zip(actual_files, references)))
    except (ValueError, KeyError, TypeError, AttributeError, binascii.Error):
        return False


def observe(ctx, request, plan):
    identifier = plan.get("id")
    if isinstance(request, Organize):
        data = ctx.call("gmail", "GET", f"/messages/{identifier}", params={"format": "minimal"})
        labels = set(data.get("labelIds", []))
        return identifier if data.get("id") == identifier and set(request.add) <= labels and not set(request.remove) & labels else None
    draft = ctx.operation.startswith("google.gmail.draft")
    collection = "/drafts" if draft else "/messages"
    if identifier:
        candidates = [identifier]
    else:
        params = {"maxResults": 5, **({} if draft else {"q": f"in:sent rfc822msgid:{marker(ctx)[1:-1]}"})}
        listing = ctx.call("gmail", "GET", collection, params=params, read_grant=not draft)
        if listing.get("nextPageToken"):
            return None
        candidates = [ctx.identifier(item["id"]) for item in listing.get("drafts" if draft else "messages", [])]
        if len(candidates) > 5:
            return None
    matches = []
    for candidate in candidates:
        try:
            result = ctx.call("gmail", "GET", f"{collection}/{candidate}", params={"format": "raw"}, read_grant=not draft)
        except Rejected as exc:
            if exc.status == 404:
                continue
            raise
        payload = result.get("message", {}) if draft else result
        if (result.get("id") == candidate and (draft or "SENT" in payload.get("labelIds", []))
                and (not plan.get("thread") or payload.get("threadId") == plan["thread"])
                and _match_message(ctx, request, payload)):
            matches.append(candidate)
    return matches[0] if len(matches) == 1 else None
