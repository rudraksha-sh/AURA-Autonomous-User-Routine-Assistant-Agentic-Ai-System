"""Isolated Playwright inspection of controlled HTML and registered read-only pages."""
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import Field, model_validator

from app.agents.execution.network_tools import JsonOutput, SubmitInput, api_call, endpoint_for, fetch
from app.agents.execution.registry import Output, Tool, ToolModel, register
from app.agents.execution.workspace_tools import PathValue
from app.integrations.google.artifacts import ArtifactReference, load


Selector = Annotated[str, Field(min_length=1, max_length=100, pattern=r"^#[A-Za-z][A-Za-z0-9_-]*$")]


class BrowserStep(ToolModel):
    operation: Literal["read", "fill", "click"]
    selector: Selector
    value: Annotated[str, Field(max_length=1024)] = ""
    expected: Annotated[str, Field(max_length=2048)] | None = None


class BrowserContinuation(ToolModel):
    selector: Selector
    value: Annotated[str, Field(max_length=1024)]


class BrowserInput(ToolModel):
    workspace_html: PathValue | None = None
    endpoint: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,39}$")] | None = None
    steps: Annotated[list[BrowserStep], Field(max_length=8)]
    screenshot: PathValue | None = None
    source_artifact: ArtifactReference | None = None
    continuation: BrowserContinuation | None = None

    @model_validator(mode="after")
    def source(self):
        if (self.workspace_html is None) == (self.endpoint is None):
            raise ValueError("Select exactly one browser source.")
        if self.screenshot and not self.screenshot.endswith(".png"):
            raise ValueError("Screenshot path must end in .png.")
        if self.source_artifact and self.source_artifact.path != self.workspace_html:
            raise ValueError("Browser source must match the approved artifact.")
        if self.continuation and not self.source_artifact:
            raise ValueError("Browser continuation requires a pinned local page.")
        return self


class BrowserSubmit(SubmitInput):
    workspace_html: PathValue
    form: Selector
    steps: Annotated[list[BrowserStep], Field(max_length=8)]


class Observation(ToolModel):
    selector: str
    text: str


class BrowserOutput(Output):
    title: str
    observations: list[Observation]


def browser_inspect(workspace, request, *, submission=None):
    from playwright.sync_api import sync_playwright

    if request.continuation and (
        not workspace.workflow_id or not workspace.deadline
        or workspace.deadline.replace(tzinfo=workspace.deadline.tzinfo or UTC) <= datetime.now(UTC)
    ):
        raise PermissionError("Browser continuation is outside its workflow or has expired.")
    if request.endpoint:
        endpoint = endpoint_for(request.endpoint)
        if endpoint.response != "html" or endpoint.credential_env:
            raise PermissionError("Browser source must be registered as public HTML.")
        _, body = fetch(endpoint)
    elif request.source_artifact:
        body, _ = load(workspace, request.source_artifact, 131072)
    else:
        with workspace.transaction() as db:
            body, _ = workspace.get(db, request.workspace_html)
        if body is None or len(body) > 131072:
            raise ValueError("Browser source must be a file with at most 128 KiB.")
    observations = []
    synthetic_url = "https://aura.invalid/document"
    policy = "default-src 'none'; style-src 'unsafe-inline'; form-action 'none'; base-uri 'none'; frame-src 'none'"
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            chromium_sandbox=True, timeout=4000,
            args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND",
                  "--proxy-server=http://127.0.0.1:1", "--proxy-bypass-list=<-loopback>"],
        )
        context = browser.new_context(java_script_enabled=False, service_workers="block",
                                      accept_downloads=False, viewport={"width": 960, "height": 720})
        try:
            page = context.new_page()

            def intercept(route):
                if route.request.url == synthetic_url and route.request.method == "GET" and route.request.is_navigation_request():
                    route.fulfill(body=body, content_type="text/html; charset=utf-8",
                                  headers={"Content-Security-Policy": policy})
                else:
                    route.abort()

            context.route("**/*", intercept)
            context.route_web_socket("**/*", lambda websocket: websocket.close())
            page.goto(synthetic_url, timeout=1500, wait_until="domcontentloaded")
            if request.continuation:
                page.locator(request.continuation.selector).fill(request.continuation.value, timeout=700)
            for step in request.steps:
                element = page.locator(step.selector)
                if step.operation == "fill":
                    element.fill(step.value, timeout=700)
                elif step.operation == "click":
                    # Only local, native controls. Navigation and form submission remain blocked.
                    control = page.locator(f"{step.selector}:is(input[type=checkbox], input[type=radio], summary)")
                    control.click(timeout=700, no_wait_after=True)
                else:
                    value = element.evaluate(
                        "(element) => String(element.value ?? element.innerText ?? '').slice(0, 2048)", timeout=700
                    )
                    if step.expected is not None and value != step.expected:
                        raise ValueError("Browser postcondition did not match.")
                    observations.append(Observation(selector=step.selector, text=value))
            if submission:
                verify_form(page, *submission)
            title = page.title()[:512]
            screenshot = page.screenshot(timeout=1500, animations="disabled") if request.screenshot else None
        finally:
            context.close()
            browser.close()
    result = BrowserOutput(title=title, observations=observations)
    if screenshot is not None:
        with workspace.transaction(write=True) as db:
            result.artifacts.append(workspace.put(db, request.screenshot, screenshot, "image/png"))
    return result


def verify_form(page, request, destination):
    action, method, fields = page.locator(request.form).evaluate(
        """(element) => {
            if (!(element instanceof HTMLFormElement)) return [];
            return [element.action, element.method, Array.from(new FormData(element).entries())];
        }""",
        timeout=700,
    )
    approved = {key: str(value).lower() if isinstance(value, bool) else str(value)
                for key, value in request.fields.items()}
    if action != destination or method != "post" or len(fields) != len(approved) or dict(fields) != approved:
        raise PermissionError("The browser form differs from the approved destination or fields.")


def browser_submit(workspace, request):
    endpoint = endpoint_for(request.endpoint)
    local = BrowserInput(workspace_html=request.workspace_html, steps=request.steps)
    browser_inspect(workspace, local, submission=(request, endpoint.url))
    # The browser stays offline. Only the validated JSON connector can send the approved payload.
    return api_call(workspace, request, submit=True)


def register_builtins():
    register(Tool("browser.inspect", "Inspect registered HTML, interact with local controls, and capture screenshots.",
                  "network.read", "medium", BrowserInput, BrowserOutput, browser_inspect, timeout=28,
                  evidence="browser_observation"))
    register(Tool("browser.submit", "Validate a local form against approved fields and send it as registered JSON.",
                  "network.write", "high", BrowserSubmit, JsonOutput, browser_submit, timeout=30))
