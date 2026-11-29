"""Task 27 acceptance tests. The API suite uses the existing disposable DB fixture."""
import os
import subprocess
from uuid import uuid4

import pytest

from app.agents.execution import network_tools, registry
from app.agents.execution.worker import dispatch_ready
from app.agents.execution.workspace import Workspace
from app.db.session import SessionLocal
from tests.workflows.test_goal_workflow import headers, start_plan
from tests.workflows.test_secure_execution import ROOT, confirm, move


@pytest.fixture
def tool_session(client, tmp_path, monkeypatch):
    monkeypatch.setenv("AURA_TOOL_WORKSPACE_DB", str(tmp_path / "artifacts.sqlite3"))
    auth = headers(client, "execution-tools@example.com")
    payload, _ = start_plan(client, auth)
    return client, auth, payload["goal_id"]


def preview(session, tool, arguments, **extra):
    client, auth, goal = session
    return client.post(f"{ROOT}/tools", headers=auth, json={
        "request_id": str(uuid4()), "goal_id": goal, "tool": tool, "arguments": arguments, **extra,
    })


def run(session, tool, arguments, *, state="verified", background=False):
    client, auth, _ = session
    response = preview(session, tool, arguments)
    assert response.status_code == 201, response.text
    row = confirm(client, auth, response.json())
    if background:
        with SessionLocal() as db:
            assert dispatch_ready(db) == 1
        response = client.get(f"{ROOT}/{row['id']}", headers=auth)
    else:
        response = move(client, auth, row, "dispatch")
    assert response.status_code == 200, response.text
    row = response.json()
    assert row["state"] == state, row
    return row


def test_workspace_analysis_and_reports(tool_session):
    client, auth, _ = tool_session
    catalog = client.get(f"{ROOT}/tools", headers=auth).json()
    assert {entry["id"] for entry in catalog} == set(registry.TOOLS)
    run(tool_session, "directory.create", {"path": "reports"}, background=True)
    data = {"path": "reports/sales.csv", "content": "team,sales\nA,4\nB,8\nC,12\n"}
    created = run(tool_session, "file.create", data, background=True)
    run(tool_session, "file.copy", {"path": data["path"], "destination": "copy.csv"}, background=True)
    run(tool_session, "file.move", {"path": "copy.csv", "destination": "moved.csv"}, background=True)
    rows = run(tool_session, "file.search", {"name_contains": ".csv"}, background=True)["receipt"]["output"]["paths"]
    assert rows == ["moved.csv", "reports/sales.csv"]
    assert run(tool_session, "file.read", {"path": "moved.csv"}, background=True)["receipt"]["output"]["content"] == data["content"]
    analysis = run(tool_session, "data.analyze", {"path": data["path"], "format": "csv", "column": "sales"}, background=True)
    stats = analysis["receipt"]["output"]
    assert (stats["count"], stats["minimum"], stats["maximum"], stats["average"]) == (3, 4, 12, 8)
    report = run(tool_session, "document.generate",
                 {"path": "reports/sales-summary.md", "format": "md", "title": "Sales",
                  "content": f"Rows: {stats['count']}. Mean: {stats['average']}."}, background=True)
    assert report["receipt"]["output"]["artifacts"][0]["media_type"] == "text/markdown"
    print("sales analysis", stats)
    run(tool_session, "file.update", {**data, "content": "team,sales\nD,2"}, background=True)
    assert client.get(f"{ROOT}/{created['id']}/verification", headers=auth).json()["status"] == "changed"


@pytest.mark.parametrize(("fmt", "content"), [
    ("txt", "Mean: 8"), ("csv", "metric,value\nmean,8"), ("json", '{"mean":8}'),
    ("md", "Mean: 8"), ("pdf", "Mean: 8"), ("docx", "Mean: 8"),
])
def test_report_formats(tool_session, fmt, content):
    report = run(tool_session, "document.generate",
                 {"path": f"summary.{fmt}", "format": fmt, "title": "Sales", "content": content})
    [artifact] = report["receipt"]["output"]["artifacts"]
    workspace = Workspace(artifact["owner_id"], artifact["goal_id"])
    with workspace.transaction() as db:
        stored, _ = workspace.get(db, artifact["path"])
    if fmt == "pdf":
        assert stored.startswith(b"%PDF")
    elif fmt == "docx":
        assert stored.startswith(b"PK")
    else:
        assert b"8" in stored
    print(fmt, artifact["size"], artifact["sha256"])


def test_approval_input_failure_and_tenant_isolation(tool_session):
    client, auth, goal = tool_session
    other = headers(client, "other-executor@example.com")
    other_goal = start_plan(client, other)[0]["goal_id"]
    assert preview((client, other, goal), "file.read", {"path": "secret.txt"}).status_code == 404
    for path in ("../secret", "x/../secret", "/etc/passwd", "C:/secret", "x\\secret", "x//secret"):
        assert preview(tool_session, "file.read", {"path": path}).status_code == 409
    assert preview(tool_session, "file.create", {"path": "secret.txt", "content": 78}).status_code == 409
    assert preview(tool_session, "unregistered.tool", {}).status_code == 403
    action = preview(tool_session, "file.create", {"path": "secret.txt", "content": "owned"}).json()
    assert move(client, other, action, "confirm").status_code == 404
    assert move(client, auth, action, "dispatch").status_code == 409
    assert move(client, auth, action, "confirm", fingerprint="0" * 64,
                consent_version=action["consent_version"]).status_code == 403
    assert move(client, auth, confirm(client, auth, action), "dispatch").json()["state"] == "verified"
    run((client, other, other_goal), "file.read", {"path": "secret.txt"}, state="failed")
    run(tool_session, "file.read", {"path": "missing.txt"}, state="failed")


def test_registered_api_and_ssrf(tool_session, monkeypatch):
    monkeypatch.setenv("AURA_TOOL_ENDPOINTS", '{"demo":{"url":"https://example.com/data","response":"json_object"},'
                       '"submit":{"url":"https://example.com/submit","response":"json_object","method":"POST",'
                       '"fields":{"quantity":"integer"},"response_fields":{"accepted":"boolean"}}}')
    assert preview(tool_session, "http.get", {"endpoint": "unregistered"}).status_code == 403
    assert preview(tool_session, "http.post", {"endpoint": "submit", "fields": {"quantity": True}}).status_code == 409
    calls = []

    def fake_fetch(endpoint, fields=None):
        calls.append((endpoint.method, endpoint.url, fields))
        return 200, b'{"accepted":true}'

    monkeypatch.setattr(network_tools, "fetch", fake_fetch)
    run(tool_session, "http.get", {"endpoint": "demo"})
    run(tool_session, "http.post", {"endpoint": "submit", "fields": {"quantity": 2}})
    assert calls == [("GET", "https://example.com/data", None),
                     ("POST", "https://example.com/submit", {"quantity": 2})]

    from types import SimpleNamespace
    import dns.resolver
    monkeypatch.setattr(dns.resolver.Resolver, "resolve", lambda *_args, **_kwargs:
                        [SimpleNamespace(address="127.0.0.1")])
    with pytest.raises(PermissionError, match="prohibited"):
        network_tools.resolve_public("example.com")


def test_sandbox_fails_closed(tool_session, monkeypatch):
    monkeypatch.delenv("AURA_TOOL_SANDBOX_IMAGE", raising=False)
    row = run(tool_session, "sandbox.python", {"script": "print('must not run')"}, state="failed")
    assert row["receipt"]["error"] == "PermissionError"


def test_http_transport_pins_tls_and_rejects_redirects(monkeypatch):
    from email.message import Message
    from types import SimpleNamespace

    calls = []

    class FakeConnection:
        def __init__(self, host, *, context, timeout):
            assert context.check_hostname and timeout == 2
            calls.append(("tls", host))
            self.sock = SimpleNamespace(shutdown=lambda _mode: None)

        def connect(self):
            self._create_connection(("example.com", 443), 2, None)

        def request(self, method, path, *, body, headers):
            calls.append((method, path, headers["Authorization"]))

        def getresponse(self):
            headers = Message()
            headers["Location"] = "https://127.0.0.1/redirect"
            return SimpleNamespace(status=302, headers=headers)

        def close(self):
            pass

    monkeypatch.setenv("AURA_TOOL_CREDENTIAL_TEST", "synthetic-token")
    monkeypatch.setattr(network_tools, "resolve_public", lambda _host: "93.184.215.14")
    monkeypatch.setattr(network_tools.http.client, "HTTPSConnection", FakeConnection)
    monkeypatch.setattr(network_tools.socket, "create_connection",
                        lambda address, timeout: calls.append(("socket", address)))
    endpoint = network_tools.Endpoint(url="https://example.com/demo", response="json_object",
                                      credential_env="AURA_TOOL_CREDENTIAL_TEST")
    with pytest.raises(ValueError, match="unsupported status"):
        network_tools.fetch(endpoint)
    assert calls == [("tls", "example.com"), ("socket", ("93.184.215.14", 443)),
                     ("GET", "/demo", "Bearer synthetic-token")]


def test_real_docker_sandbox(tool_session, monkeypatch):
    image = os.getenv("AURA_TASK27_IMAGE")
    if not image:
        pytest.skip("Set AURA_TASK27_IMAGE to a trusted local Docker image ID.")
    monkeypatch.setenv("AURA_TOOL_SANDBOX_IMAGE", image)
    script = """
import os, socket
assert os.getuid() == 65534
assert not os.path.exists('/var/run/docker.sock')
assert not os.path.exists('/host')
try:
    open('/escape', 'w')
except OSError:
    pass
else:
    raise AssertionError('root filesystem was writable')
try:
    socket.create_connection(('192.0.2.1', 80), 0.2)
except OSError:
    pass
else:
    raise AssertionError('unexpected outbound connectivity')
open('/tmp/aura-output', 'wb').write(b'result bytes')
print('sandbox checks passed')
"""
    result = run(tool_session, "sandbox.python", {"script": script, "stdout_artifact": "sandbox.txt", "file_artifact": "generated.bin"})
    assert result["receipt"]["output"]["stdout"] == "sandbox checks passed\n"
    files = {item["path"]: item["size"] for item in result["receipt"]["output"]["artifacts"]}
    assert files == {"sandbox.txt": 22, "generated.bin": 12}
    result = run(tool_session, "sandbox.python",
                 {"script": "import os; open('/tmp/ordinary', 'w').write('data'); "
                            "os.symlink('/tmp/ordinary', '/tmp/aura-output')",
                  "file_artifact": "link.bin"}, state="failed", background=True)
    assert not result["receipt"]["output"]["artifacts"]
    result = run(tool_session, "sandbox.command", {"command": "text.sort", "stdin": "B\nA\n"})
    assert result["receipt"]["output"]["stdout"] == "A\nB\n"
    result = run(tool_session, "sandbox.python", {"script": "import sys; sys.exit(7)"}, state="failed")
    assert result["receipt"]["output"]["exit_code"] == 7
    result = run(tool_session, "sandbox.python", {"script": "import time; time.sleep(60)"}, state="failed")
    assert result["receipt"]["output"]["termination"] == "timeout"
    result = run(tool_session, "sandbox.python", {"script": "while True: print('X' * 1024)"}, state="failed")
    assert result["receipt"]["output"]["termination"] == "output_limit"
    active = subprocess.check_output(["docker", "ps", "-a", "--filter", "name=aura-tool-", "-q"])
    assert not active.strip()


def test_real_browser(tool_session, monkeypatch):
    playwright = pytest.importorskip("playwright.sync_api")
    from pathlib import Path

    with playwright.sync_playwright() as runtime:
        if not Path(runtime.chromium.executable_path).exists():
            pytest.skip("Install the Playwright Chromium runtime.")
    run(tool_session, "file.create", {"path": "controlled.html", "content": """
        <title>Controlled test page</title><h1 id="heading">Sales dashboard</h1>
        <form action="https://example.com/blocked" method="post">
          <input id="query"><input id="toggle" type="checkbox">
          <button id="submit">Send</button>
        </form><script>document.title = 'Unexpected script';</script>
    """})
    action = run(tool_session, "browser.inspect", {
        "workspace_html": "controlled.html", "screenshot": "controlled.png",
        "steps": [{"operation": "read", "selector": "#heading"},
                  {"operation": "fill", "selector": "#query", "value": "AURA"},
                  {"operation": "click", "selector": "#toggle"},
                  {"operation": "read", "selector": "#query"}],
    })
    result = action["receipt"]["output"]
    assert result["title"] == "Controlled test page"
    assert [item["text"] for item in result["observations"]] == ["Sales dashboard", "AURA"]
    [artifact] = result["artifacts"]
    assert artifact["media_type"] == "image/png" and artifact["size"] > 1000
    print("browser screenshot", artifact["size"], artifact["sha256"])
    run(tool_session, "browser.inspect", {"workspace_html": "controlled.html",
        "steps": [{"operation": "click", "selector": "#submit"}]}, state="unknown")
    monkeypatch.setenv("AURA_TOOL_ENDPOINTS", '{"orders":{"url":"https://example.com/blocked",'
                       '"response":"json_object","method":"POST","fields":{"query":"string"}}}')
    calls = []

    def accept_form(endpoint, fields):
        calls.append((endpoint.url, fields))
        return 201, b'{"accepted":true}'

    monkeypatch.setattr(network_tools, "fetch", accept_form)
    run(tool_session, "file.create", {"path": "approved.html", "content": """
        <form id="order" action="https://example.com/blocked" method="post">
          <input id="query" name="query">
        </form>
    """}, background=True)
    submission = {"workspace_html": "approved.html", "form": "#order", "endpoint": "orders",
                  "fields": {"query": "AURA"},
                  "steps": [{"operation": "fill", "selector": "#query", "value": "Changed"}]}
    run(tool_session, "browser.submit", submission, state="unknown", background=True)
    assert not calls
    submission["steps"][0]["value"] = "AURA"
    run(tool_session, "browser.submit", submission, background=True)
    assert calls == [("https://example.com/blocked", {"query": "AURA"})]


def test_workflow_link_and_cancel(client, tmp_path, monkeypatch):
    monkeypatch.setenv("AURA_TOOL_WORKSPACE_DB", str(tmp_path / "workspace.sqlite3"))
    auth = headers(client, "linked-tool@example.com")
    other = headers(client, "unlinked-tool@example.com")
    plan, run = start_plan(client, auth)
    session = client, auth, plan["goal_id"]
    response = preview(session, "file.create", {"path": "linked.txt", "content": "scoped"},
                       workflow_run_id=run["id"])
    assert response.status_code == 201, response.text
    row = confirm(client, auth, response.json())
    assert row["payload"]["workflow_run_id"] == run["id"]
    listing = client.get(ROOT, headers=auth, params={"workflow_run_id": run["id"]})
    assert [item["id"] for item in listing.json()] == [row["id"]]
    assert client.get(ROOT, headers=other, params={"workflow_run_id": run["id"]}).status_code == 404
    cancelled = client.post(f"/api/v1/workflows/{run['id']}/transition", headers=auth,
                            json={"operation": "cancel", "revision": run["revision"]})
    assert cancelled.status_code == 200, cancelled.text
    assert move(client, auth, row, "dispatch").status_code == 403
    with SessionLocal() as db:
        assert dispatch_ready(db) == 1
    assert client.get(f"{ROOT}/{row['id']}", headers=auth).json()["state"] == "failed"
