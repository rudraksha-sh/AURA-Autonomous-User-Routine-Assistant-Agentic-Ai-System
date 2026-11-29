"""Controlled provider contract tests using the real approval and worker path."""
import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from cryptography.fernet import Fernet
from pydantic import SecretStr
import pytest

from app.agents.execution import google_tools, outbox
from app.agents.execution.worker import dispatch_ready
from app.api.routes import integrations
from app.core.config import settings
from app.db.session import SessionLocal
from app.integrations.google import calendar_actions, grants
from app.integrations.google.transport import Ambiguous, RateLimited, Rejected
from app.services.integration_service import get_google_integration, upsert_google_integration
from tests.workflows.test_execution_tools import preview, run, tool_session
from tests.workflows.test_goal_workflow import headers, start_plan
from tests.workflows.test_secure_execution import ROOT, confirm, move, set_due

EVENT = {"title": "Quarterly review", "start": "2030-01-10T09:00:00+05:30",
         "end": "2030-01-10T09:30:00+05:30", "timezone": "Asia/Kolkata", "reminder_minutes": 15}
MAIL = {"to": ["writer@example.com"], "subject": "Review", "text": "See the approved report."}
INTEGRATIONS = "/api/integrations/google"


class GoogleFixture:
    def __init__(self):
        self.records = {}
        self.calls = []
        self.failure = None
        self.lose_response = False
        self.before_read = None

    def __call__(self, service, token, method, path, **kwargs):
        assert token.startswith("synthetic-")
        self.calls.append((service, token, method, path))
        if service == "identity":
            return {"id": "account1", "email": "aura@example.com", "verified_email": True}
        if service == "calendar":
            return self.calendar(method, path, **kwargs)
        if service == "gmail":
            return self.gmail(method, path, **kwargs)
        return self.drive(method, path, **kwargs)

    def mutation(self, callback):
        if self.failure:
            raise self.failure
        result = callback()
        if self.lose_response:
            self.lose_response = False
            raise Ambiguous()
        return result

    def calendar(self, method, path, **kwargs):
        root = calendar_actions.EVENTS
        key = path.rsplit("/", 1)[-1]
        if method == "GET":
            if self.before_read:
                callback, self.before_read = self.before_read, None
                callback()
            if path == root:
                return {"items": [record for record in self.records.values() if "start" in record and "end" in record]}
            if key not in self.records:
                raise Rejected(410)
            return deepcopy(self.records[key])
        body = kwargs.get("body", {})
        key = body.get("id", key)

        def apply():
            if method == "DELETE":
                assert kwargs["headers"]["If-Match"] == '"v1"'
                del self.records[key]
                return {}
            self.records[key] = {"id": key, "etag": '"v1"', "status": "confirmed", **body}
            return self.records[key]

        return self.mutation(apply)

    def gmail(self, method, path, **kwargs):
        base, _, key = path[1:].partition("/")
        if method == "GET":
            if path == "/drafts" or path == "/messages":
                return {base: [{"id": k.split("/")[1]} for k in self.records if k.startswith(base + "/")]}
            if key == "original":
                return {"id": key, "threadId": "thread1", "payload": {"headers": [
                    {"name": "From", "value": "Writer <writer@example.com>"}, {"name": "Subject", "value": "Review"},
                    {"name": "Message-ID", "value": "<original@example.com>"}]}}
            if path[1:] not in self.records:
                raise Rejected(404)
            return deepcopy(self.records[path[1:]])
        body = kwargs["body"]

        def apply():
            if key.endswith("/modify"):
                record = self.records[path[1:].removesuffix("/modify")]
                record["labelIds"] = sorted((set(record["labelIds"]) | set(body["addLabelIds"])) - set(body["removeLabelIds"]))
                return record
            if base == "drafts":
                identifier = key or "draft1"
                result = {"id": identifier, "message": body["message"]}
            else:
                identifier = "sent1"
                result = {"id": identifier, "labelIds": ["SENT"], **body}
            self.records[f"{base}/{identifier}"] = result
            return result

        return self.mutation(apply)

    def drive(self, method, path, **kwargs):
        key = path.split("/")[2] if path.count("/") >= 2 else None
        if method == "GET":
            if key == "root":
                return {"id": "root1", "ownedByMe": True, "trashed": False,
                        "mimeType": "application/vnd.google-apps.folder", "capabilities": {"canAddChildren": True}}
            if path.endswith("/export"):
                return self.records[key]["export"]
            if key:
                return deepcopy(self.records[key])
            marker = kwargs["params"]["q"].split("value='")[1].split("'")[0]
            return {"files": [{"id": key} for key, item in self.records.items()
                              if item.get("appProperties", {}).get("auraAction") == marker]}
        metadata = kwargs.get("body", {})
        content = kwargs.get("content")

        def apply():
            import hashlib
            if content:
                boundary = content.split(b"\r\n", 1)[0]
                parts = content.split(boundary)
                metadata.update(json.loads(parts[1].split(b"\r\n\r\n", 1)[1]))
                data = parts[2].split(b"\r\n\r\n", 1)[1][:-2]
                if metadata.get("mimeType", "").endswith(".document"):
                    metadata["export"] = data.decode()
                else:
                    metadata.update({"sha256Checksum": hashlib.sha256(data).hexdigest(),
                                     "size": str(len(data))})
            identifier = key or f"file{len(self.records) + 1}"
            record = self.records.setdefault(identifier, {
                "id": identifier, "ownedByMe": True, "trashed": False,
                "capabilities": {"canAddChildren": True, "canEdit": True},
            })
            record.update(metadata)
            if "addParents" in kwargs["params"]:
                record["parents"] = [kwargs["params"]["addParents"]]
            return {"id": identifier}

        return self.mutation(apply)


@pytest.fixture
def google(tool_session, monkeypatch):
    monkeypatch.setenv("AURA_GOOGLE_WRITES_ENABLED", "true")
    monkeypatch.setattr(settings, "integration_token_key", SecretStr(Fernet.generate_key().decode()))
    fake = GoogleFixture()
    monkeypatch.setattr(google_tools, "request", fake)
    client, auth, _ = tool_session
    user_id = int(client.get("/api/auth/me", headers=auth).json()["id"])
    with SessionLocal() as db:
        for capability in (*grants.CAPABILITIES, "gmail_read"):
            scopes = grants.scopes_for(capability) if capability != "gmail_read" else (
                "openid", grants.SCOPE + "userinfo.email", grants.SCOPE + "gmail.readonly")
            upsert_google_integration(db, user_id=user_id, provider=grants.provider(capability),
                                      provider_account_id="account1", access_token="synthetic-" + capability,
                                      refresh_token="refresh-" + capability, scopes=" ".join(scopes),
                                      token_expiry=datetime.now(timezone.utc) + timedelta(hours=1))
    return tool_session, fake, user_id


def verify(session, action):
    client, auth, _ = session
    return client.get(f"{ROOT}/{action['id']}/verification", headers=auth).json()["status"]


def test_calendar_lifecycle_and_conflict(google):
    session, fake, _ = google
    assert preview(session, "google.calendar.create", {**EVENT, "timezone": "UTC"}).status_code == 409
    created = run(session, "google.calendar.create", EVENT, background=True)
    assert verify(session, created) == "verified"
    identifier = created["receipt"]["output"]["provider_id"]
    run(session, "google.calendar.create", EVENT, state="failed", background=True)
    run(session, "google.calendar.update", {**EVENT, "event_id": identifier, "title": "Updated agenda"}, background=True)
    cancelled = run(session, "google.calendar.cancel", {"event_id": identifier}, background=True)
    assert verify(session, cancelled) == "verified"
    assert [item[2] for item in fake.calls if item[2] != "GET"] == ["POST", "PATCH", "DELETE"]


def test_gmail_drafts_send_reply_search_and_labels(google):
    session, fake, _ = google
    source = run(session, "document.generate", {
        "path": "brief.md", "format": "md", "title": "Meeting", "content": "Agenda and metrics",
    }, background=True)["receipt"]["output"]["artifacts"][0]
    attachment = {"path": source["path"], "sha256": source["sha256"]}
    run(session, "google.gmail.draft.create", {**MAIL, "attachments": [attachment]}, background=True)
    run(session, "google.gmail.draft.update", {**MAIL, "draft_id": "draft1", "text": "Updated"},
        background=True)
    sent = run(session, "google.gmail.send", {**MAIL, "attachments": [attachment]}, background=True)
    assert sent["receipt"]["output"]["provider_id"] == "sent1"
    run(session, "google.gmail.reply", {**MAIL, "subject": "Re: Review", "original_message_id": "original"},
        background=True)
    result = run(session, "google.gmail.search", {"query": "in:sent"}, background=True)
    assert result["receipt"]["output"]["items"] == ["sent1"]
    run(session, "google.gmail.organize", {"message_id": "sent1", "add": ["STARRED"]}, background=True)
    assert fake.records["messages/sent1"]["threadId"] == "thread1"
    assert "STARRED" in fake.records["messages/sent1"]["labelIds"]


def test_drive_and_productivity_brief(google):
    session, fake, _ = google
    briefing = run(session, "productivity.prepare", {
        "destination": "brief.md", "purpose": "routine", "title": "Weekly follow-up",
        "notes": "Review progress and deadlines.", "start": EVENT["start"], "timezone": EVENT["timezone"],
        "interval_days": 7, "occurrences": 2,
    }, background=True)["receipt"]["output"]
    assert len(briefing["schedule"]) == 2
    scheduled = run(session, "google.calendar.create", briefing["schedule"][0], background=True)
    assert scheduled["receipt"]["output"]["provider_id"]
    folder = run(session, "google.drive.folder", {"name": "AURA reports"}, background=True)
    parent = folder["receipt"]["output"]["provider_id"]
    file = briefing["artifacts"][0]
    uploaded = run(session, "google.drive.upload", {"name": "Brief", "parent_id": parent,
                   "artifact": {"path": file["path"], "sha256": file["sha256"]}}, background=True)
    identifier = uploaded["receipt"]["output"]["provider_id"]
    run(session, "google.drive.document", {"name": "Agenda", "text": "Meeting agenda"}, background=True)
    run(session, "google.drive.update", {"file_id": identifier, "name": "Reviewed brief", "parent_id": "root"},
        background=True)
    assert verify(session, uploaded) == "changed"
    assert fake.records[identifier]["parents"] == ["root1"]


def test_ambiguous_write_never_replays_and_reconciles(google):
    session, fake, _ = google
    client, auth, _ = session
    fake.lose_response = True
    action = run(session, "google.gmail.send", MAIL, state="unknown")
    assert move(client, auth, action, "dispatch").status_code == 409
    status = move(client, auth, action, "reconcile")
    assert status.status_code == 200
    assert status.json()["state"] == "verified"
    assert status.json()["receipt"]["output"]["provider_id"] == "sent1"
    assert sum(item[2] == "POST" for item in fake.calls) == 1


@pytest.mark.parametrize(("tool", "arguments"), [
    ("google.calendar.create", EVENT), ("google.drive.folder", {"name": "Recovered folder"}),
])
def test_provider_specific_reconciliation(google, tool, arguments):
    session, fake, _ = google
    client, auth, _ = session
    fake.lose_response = True
    action = run(session, tool, arguments, state="unknown")
    assert verify(session, action) == "unknown"
    reconciled = move(client, auth, action, "reconcile").json()
    assert reconciled["state"] == "verified"
    assert verify(session, reconciled) == "verified"
    assert sum(item[2] == "POST" for item in fake.calls) == 1


def test_rate_limit_and_revocation(google):
    session, fake, _ = google
    client, auth, _ = session
    fake.failure = RateLimited(20)
    queued = run(session, "google.calendar.create", EVENT, state="queued")
    assert queued["attempts"] == 1
    assert queued["receipt"]["error"] == "rate_limited"
    assert move(client, auth, queued, "dispatch").status_code == 409
    set_due(queued)
    fake.failure = None

    def revoke():
        with SessionLocal() as db:
            row = db.get(outbox.ExternalAction, queued["id"])
            outbox.stop(db, row.user_id)
            db.commit()

    fake.before_read = revoke
    result = move(client, auth, queued, "dispatch")
    assert result.status_code == 200 and result.json()["state"] == "failed"
    assert sum(item[2] == "POST" for item in fake.calls) == 1


def test_disabled_expired_and_cross_tenant(google, monkeypatch):
    session, fake, user_id = google
    client, auth, _ = session
    monkeypatch.setenv("AURA_GOOGLE_WRITES_ENABLED", "false")
    assert preview(session, "google.gmail.send", MAIL).status_code == 403
    monkeypatch.setenv("AURA_GOOGLE_WRITES_ENABLED", "true")
    other = headers(client, "other-google@example.com")
    other_goal = start_plan(client, other)[0]["goal_id"]
    assert preview((client, other, other_goal), "google.gmail.send", MAIL).status_code == 403
    with SessionLocal() as db:
        row = get_google_integration(db, user_id, provider=grants.provider("calendar"))
        row.token_expiry = datetime.now(timezone.utc) - timedelta(seconds=10)
        row.refresh_token = None
        db.commit()
    run(session, "google.calendar.create", EVENT, state="failed")
    queued = confirm(client, auth, preview(session, "google.gmail.send", MAIL).json())
    assert client.delete(INTEGRATIONS + "/write/gmail_send", headers=auth).status_code == 204
    assert move(client, auth, queued, "dispatch").status_code == 403
    assert not fake.calls


def test_incremental_oauth_consent_keeps_read_grant(google, monkeypatch):
    session, _, user_id = google
    client, auth, _ = session
    connect = INTEGRATIONS + "/write/connect"
    assert client.post(connect, headers=auth, json={"capability": "drive", "authorized": False}).status_code == 403
    result = client.post(connect, headers=auth, json={"capability": "drive", "authorized": True})
    assert result.status_code == 200
    query = parse_qs(urlparse(result.json()["authorization_url"]).query)
    assert set(query["scope"][0].split()) == set(grants.scopes_for("drive"))
    monkeypatch.setattr(integrations, "exchange_google_code", lambda _code, scopes: SimpleNamespace(
        token="new-drive-token", refresh_token="new-drive-refresh", granted_scopes=scopes,
        expiry=datetime.now(timezone.utc) + timedelta(hours=1)))
    monkeypatch.setattr(integrations, "get_google_user_info", lambda _credentials: {"id": "account1"})
    callback = INTEGRATIONS + "/callback"
    assert client.get(callback, params={"code": "test", "state": query["state"][0]}, follow_redirects=False).status_code == 303
    assert client.get(callback, params={"code": "test", "state": query["state"][0]}).status_code == 400
    with SessionLocal() as db:
        read = get_google_integration(db, user_id)
        assert "gmail.readonly" in read.scopes and "drive.file" not in read.scopes
        written = get_google_integration(db, user_id, provider=grants.provider("drive"))
        assert "drive.file" in written.scopes and written.access_token.startswith("fernet:v1:")


def test_long_rate_limit_and_provider_denial(google):
    session, fake, _ = google
    fake.failure = RateLimited(3600)
    action = run(session, "google.calendar.create", EVENT, state="failed")
    assert action["attempts"] == 1 and action["receipt"]["error"] == "rate_limited"
    fake.failure = Rejected(403)
    denied = run(session, "google.calendar.create", EVENT, state="failed")
    assert denied["receipt"]["error"] == "google_http_403"
    assert sum(item[2] == "POST" for item in fake.calls) == 2


def test_expired_credential_refresh_and_approved_artifact_drift(google, monkeypatch):
    from app.integrations.google import credentials
    from google.oauth2.credentials import Credentials

    session, _, user_id = google
    client, auth, _ = session
    with SessionLocal() as db:
        row = get_google_integration(db, user_id, provider=grants.provider("calendar"))
        row.token_expiry = datetime.now(timezone.utc) - timedelta(seconds=30)
        db.commit()

    def refresh(instance, _request):
        instance.token = "synthetic-refreshed"
        instance.expiry = datetime.now(timezone.utc) + timedelta(hours=1)

    monkeypatch.setattr(Credentials, "refresh", refresh)
    verified = run(session, "google.calendar.create", EVENT, background=True)
    assert verified["receipt"]["output"]["provider_id"]
    with SessionLocal() as db:
        stored = get_google_integration(db, user_id, provider=grants.provider("calendar"))
        assert credentials.reveal_token(stored.access_token) == "synthetic-refreshed"

    created = run(session, "file.create", {"path": "approved.txt", "content": "reviewed"}, background=True)
    artifact = created["receipt"]["output"]["artifacts"][0]
    mail = {**MAIL, "attachments": [{"path": artifact["path"], "sha256": artifact["sha256"]}]}
    queued = confirm(client, auth, preview(session, "google.gmail.send", mail).json())
    run(session, "file.update", {"path": "approved.txt", "content": "changed"})
    result = move(client, auth, queued, "dispatch").json()
    assert result["state"] == "failed" and result["receipt"]["error"] == "PermissionError"


def test_google_duplicate_dispatch_has_one_effect(google, test_engine):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    if test_engine.dialect.name != "postgresql":
        pytest.skip("Independent PostgreSQL transactions are required.")
    session, fake, _ = google
    client, auth, _ = session
    queued = confirm(client, auth, preview(session, "google.calendar.create", EVENT).json())
    entered, release = Event(), Event()

    def pause_before_write():
        entered.set()
        assert release.wait(8)

    fake.before_read = pause_before_write
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(move, client, auth, queued, "dispatch")
        try:
            assert entered.wait(8)
            assert move(client, auth, queued, "dispatch").status_code == 409
        finally:
            release.set()
        assert first.result(timeout=8).json()["state"] == "verified"
    assert sum(item[2] == "POST" for item in fake.calls) == 1


def test_google_transport_error_classification(monkeypatch):
    import httpx
    from app.integrations.google import transport

    responses = iter([
        httpx.Response(403, json={"error": {"errors": [{"reason": "userRateLimitExceeded"}]}},
                       headers={"Retry-After": "42"}),
        httpx.Response(403, json={"error": {"errors": [{"reason": "domainPolicy"}]}}),
        httpx.Response(302, headers={"Location": "https://example.com/elsewhere"}),
        httpx.Response(500),
    ])
    calls = []

    def respond(request):
        calls.append(request)
        assert request.headers["Authorization"] == "Bearer synthetic"
        assert request.url.host == "www.googleapis.com"
        return next(responses)

    with httpx.Client(transport=httpx.MockTransport(respond), follow_redirects=False) as client:
        def stream(method, url, **kwargs):
            assert not kwargs.pop("trust_env")
            return client.stream(method, url, **kwargs)

        monkeypatch.setattr(transport.httpx, "stream", stream)
        with pytest.raises(RateLimited) as error:
            transport.request("drive", "synthetic", "POST", "/files", body={"name": "test"})
        assert error.value.delay == 42
        with pytest.raises(Rejected) as error:
            transport.request("drive", "synthetic", "POST", "/files")
        assert error.value.status == 403
        for _ in range(2):
            with pytest.raises(Ambiguous):
                transport.request("drive", "synthetic", "POST", "/files")
    assert len(calls) == 4
