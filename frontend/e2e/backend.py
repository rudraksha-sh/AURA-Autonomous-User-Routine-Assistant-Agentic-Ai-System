"""Loopback-only E2E backend with a fresh SQLite database and synthetic providers."""
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Event, Thread
from types import SimpleNamespace
from urllib.parse import urlencode
import sys

from cryptography.fernet import Fernet
from fastapi import HTTPException
from starlette.responses import HTMLResponse
import uvicorn

FRONTEND = "http://127.0.0.1:3100"
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))


def serve(directory):
    os.chdir(directory)
    database_url = "sqlite:///aura-e2e.db"
    test_database = os.getenv("AURA_TEST_POSTGRES_URL")
    if test_database:
        from sqlalchemy import create_engine, text
        from sqlalchemy.engine import make_url
        from uuid import uuid4

        parsed = make_url(test_database)
        allowed_test_port = int(os.getenv("AURA_TEST_POSTGRES_PORT", "15432"))
        if (parsed.drivername != "postgresql+psycopg" or parsed.host != "127.0.0.1"
                or allowed_test_port not in {15432, 15434} or parsed.port != allowed_test_port or parsed.database != "aura_workflow_test"
                or parsed.username != "aura_test" or parsed.query):
            raise RuntimeError("Playwright must use the disposable PostgreSQL database on port 15432.")
        schema = "aura_ui_" + uuid4().hex
        base_engine = create_engine(parsed, hide_parameters=True)
        with base_engine.begin() as connection:
            identity = connection.execute(text("select current_database(), current_user, inet_server_port()")).one()
            if identity != ("aura_workflow_test", "aura_test", 5432):
                raise RuntimeError("Refusing a non-disposable frontend test database.")
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        # SQLAlchemy's __str__ masks passwords. Preserve the validated URL when
        # handing it to the app settings parser in this isolated test process.
        database_url = parsed.set(query={"options": f"-csearch_path={schema},public"}).render_as_string(
            hide_password=False,
        )
        base_engine.dispose()
    os.environ.update(
        ENVIRONMENT="development", DATABASE_URL=database_url,
        JWT_SECRET_KEY="isolated-e2e-signing-key-for-synthetic-sessions", INTEGRATION_TOKEN_KEY=Fernet.generate_key().decode(),
        AI_PROVIDER=os.getenv("AURA_E2E_AI_PROVIDER", "disabled"), OPENROUTER_API_KEY="", EMAIL_PROVIDER="console",
        CONTEXT_MODEL_PATH="", GOOGLE_CLIENT_ID="e2e-client", GOOGLE_CLIENT_SECRET="e2e-secret",
        GOOGLE_REDIRECT_URI=FRONTEND + "/api/integrations/google/callback", FRONTEND_URL=FRONTEND,
        AURA_TOOL_WORKSPACE_DB=str(Path(directory) / "aura-workspace.sqlite3"),
        OLLAMA_URL=os.getenv("AURA_E2E_OLLAMA_URL", "http://127.0.0.1:11435"),
        AURA_GOOGLE_WRITES_ENABLED="false", AURA_TOOL_ENDPOINTS="{}",
    )

    from app.agents.execution.adapters import ADAPTERS
    from app.agents.execution import adapters
    from app.api.routes import integrations
    from app.integrations.google import reads
    from app.integrations.google.oauth import GOOGLE_OAUTH_SCOPES
    from app.main import app
    from app import models
    from app.db.session import Base, engine
    from app.agents.execution.worker import run as run_worker
    from app.services.email_service import ConsoleEmailProvider

    Base.metadata.create_all(bind=engine)

    class SyntheticCalendar:
        def __init__(self):
            self.rows = {}

        def apply(self, *, key, resource, payload, fingerprint, timeout_seconds):
            receipt = adapters.ProviderReceipt(identifier=key, fingerprint=fingerprint)
            self.rows[(key, resource)] = receipt
            return receipt

        def lookup(self, *, key, resource, timeout_seconds):
            return self.rows.get((key, resource))

        def compensate(self, *, key, resource, receipt, timeout_seconds):
            self.rows.pop((key, resource), None)
            return "compensated"

    ADAPTERS[(adapters.PROVIDER, adapters.OPERATION)] = SyntheticCalendar()
    messages = {}

    def capture_email(_, to_email, subject, plain, html):
        if subject == "Verify your AURA email":
            messages[to_email] = re.search(r": (\d{6})", plain)[1]

    ConsoleEmailProvider.send = capture_email

    @app.get("/api/e2e/verification-code")
    def verification_code(email: str):
        code = messages.pop(email, None)
        if code is None:
            raise HTTPException(404)
        return {"code": code}

    @app.get("/api/e2e/google-consent", response_class=HTMLResponse)
    def consent(state: str):
        query = urlencode({"code": "fixture-consent", "state": state})
        return '<main><h1>Mock Google consent</h1><a href="/api/integrations/google/callback?' + query + '">Allow read access</a></main>'

    def exchange(code, scopes=None):
        if code != "fixture-consent":
            raise ValueError("Unexpected mock OAuth code")
        return SimpleNamespace(token="fixture-access", refresh_token="fixture-refresh",
                               expiry=datetime.now(timezone.utc) + timedelta(hours=1),
                               scopes=scopes or GOOGLE_OAUTH_SCOPES)

    def mock_read(method, url, token, **options):
        if url.endswith("/freeBusy"):
            return {"calendars": {"primary": {"busy": []}}}
        raise ValueError("Unexpected mock provider request")

    integrations.build_google_authorization_url = lambda state, scopes: (
        FRONTEND + "/api/e2e/google-consent?" + urlencode({"state": state})
    )
    integrations.exchange_google_code = exchange
    integrations.get_google_user_info = lambda credentials: {"id": "fixture-account"}
    reads._request = mock_read
    reads.revoke = lambda integration: None

    stop_worker = Event()
    worker = Thread(target=run_worker, args=(stop_worker,), kwargs={"poll_seconds": 0.2}, daemon=True)
    worker.start()
    try:
        uvicorn.run(app, host="127.0.0.1", port=8100, access_log=False)
    finally:
        stop_worker.set()
        worker.join(timeout=5)
        ADAPTERS.clear()


if __name__ == "__main__":
    with TemporaryDirectory(prefix="aura-e2e-") as directory:
        try:
            serve(directory)
        finally:
            os.chdir(Path(__file__).resolve().parent)
