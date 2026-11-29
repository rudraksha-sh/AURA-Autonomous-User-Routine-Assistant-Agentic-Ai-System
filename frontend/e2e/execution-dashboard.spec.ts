import { expect, test, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import { join } from "node:path";

const password = "Browser-Test#12345";

async function registerAndLogin(page: Page) {
  page.on("pageerror", (error) => console.error("E2E browser error:", error.stack));
  const email = `execution-${randomUUID()}@example.com`;
  await page.goto("/register");
  await page.getByLabel("Name", { exact: true }).fill("Execution dashboard test");
  await page.getByLabel("Email", { exact: true }).fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByLabel(/confirm password/i).fill(password);
  const registration = page.waitForResponse((response) => response.url().endsWith("/api/auth/register") && response.request().method() === "POST");
  await page.getByRole("button", { name: "Create account" }).click();
  expect((await registration).status()).toBe(201);
  const response = await page.request.get("/api/e2e/verification-code", { params: { email } });
  expect(response.ok()).toBe(true);
  const { code } = await response.json() as { code: string };
  await page.getByLabel("Code digit 1").fill(code[0]);
  await page.getByLabel("Code digit 2").pressSequentially(code.slice(1));
  await page.getByRole("button", { name: "Verify email" }).click();
  await expect(page.getByRole("status")).toContainText("Your email is verified");
  await page.goto("/login");
  await expect(page.getByLabel("Email", { exact: true })).toBeVisible();
  await page.getByLabel("Email", { exact: true }).fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("button", { name: "Log out" })).toBeVisible();
  return email;
}

test("local LLM plan, persisted execution, verified report download, refresh and tenant isolation", async ({ page, browser }) => {
  test.setTimeout(120_000);
  await registerAndLogin(page);
  await page.goto("/planner/execution");
  await expect(page.getByRole("main").getByRole("heading", { name: "Execution dashboard" })).toBeVisible();
  await expect(page.getByText(/30 tools/)).toBeVisible();
  await expect(page.getByText("Ollama (local)")).toBeVisible();
  await expect(page.getByText(/Deterministic fallback available/i)).toBeVisible();
  await page.keyboard.press("Tab");
  expect(await page.evaluate(() => document.activeElement?.tagName)).not.toBe("BODY");
  await page.getByRole("button", { name: "Browse tools" }).click();
  await expect(page.getByText("google.gmail.send", { exact: true })).toBeVisible();
  await page.getByLabel("What should AURA do?").fill(
    "Create a CSV from supplied values, read it, calculate statistics, and report.",
  );
  await page.getByText("Typed inputs (JSON, optional)").click();
  await page.getByLabel("Provide values required by supported tools").fill(
    JSON.stringify({ values: [4, 8, 12], report_format: "md", report_title: "Quarterly metrics" }),
  );
  await page.getByLabel("Execution mode").selectOption("bounded_autonomous");
  const planned = page.waitForResponse((response) => response.url().endsWith("/api/v1/workflows") && response.request().method() === "POST");
  await page.getByRole("button", { name: "Prepare plan" }).click();
  const planResponse = await planned;
  expect(planResponse.status()).toBe(201);
  const initial = await planResponse.json() as { id: string; goal_id: number; result: { tool_plan: { interpretation: { provider: string; fallback: boolean }; proposal: { steps: { primary: { tool: string }; depends_on: string[] }[] } } } };
  expect(initial.result.tool_plan.interpretation.provider).toBe("ollama");
  expect(initial.result.tool_plan.interpretation.fallback).toBe(false);
  expect(initial.result.tool_plan.proposal.steps.map((step) => step.primary.tool)).toEqual([
    "file.create", "file.read", "data.analyze", "document.generate",
  ]);
  await expect(page.getByRole("status").filter({ hasText: "Awaiting approval" })).toBeVisible();
  await expect(page.getByText(/Depends on:/).first()).toBeVisible();
  const approvalDialog = page.getByRole("dialog", { name: "Review execution plan" });
  await expect(approvalDialog).toBeVisible({ timeout: 30_000 });
  await page.screenshot({ path: join(process.cwd(), "..", "docs", "evidence", "aura-approval-request.png") });
  await approvalDialog.getByRole("button", { name: "Approve plan" }).click();
  await expect(page.getByText("Verified artifacts")).toBeVisible();
  await expect(page.getByRole("status").filter({ hasText: "Completed" })).toBeVisible({ timeout: 45_000 });
  const token = await page.evaluate(() => localStorage.getItem("aura_access_token"));
  expect(token).toBeTruthy();
  const artifactResponse = await page.request.get(`/api/v1/workflows/${initial.id}/artifacts`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  expect(artifactResponse.status()).toBe(200);
  const artifactRows = await artifactResponse.json() as { action_id: string; index: number; path: string; sha256: string; media_type: string; verification: string }[];
  const artifact = artifactRows.find((item) => item.media_type === "text/markdown");
  if (!artifact) throw new Error("Verified Markdown report artifact was not returned");
  expect(artifact.verification).toBe("verified");
  const reportCard = page.locator("li").filter({ hasText: artifact.path });
  await reportCard.getByRole("button", { name: "Preview safely" }).click();
  await expect(page.getByText(/average/i)).toBeVisible();
  const downloadWait = page.waitForEvent("download");
  await reportCard.getByRole("button", { name: "Download" }).click();
  const download = await downloadWait;
  const filePath = await download.path();
  expect(filePath).toBeTruthy();
  expect(await readFile(filePath!, "utf8")).toMatch(/average/i);

  await page.reload();
  await expect(page.getByText(artifact.path, { exact: true })).toBeVisible();
  await expect(page.getByText(/Verified artifacts/)).toBeVisible();

  const other = await browser.newPage({ baseURL: "http://127.0.0.1:3100" });
  try {
    await registerAndLogin(other);
    const otherToken = await other.evaluate(() => localStorage.getItem("aura_access_token"));
    const headers = { Authorization: `Bearer ${otherToken}` };
    expect((await other.request.get(`/api/v1/workflows/${initial.id}/audit`, { headers })).status()).toBe(404);
    expect((await other.request.get(`/api/v1/workflows/${initial.id}/artifacts`, { headers })).status()).toBe(404);
    expect((await other.request.get(`/api/v1/workflows/${initial.id}/artifacts/${artifact.action_id}/${artifact.index}`, { headers })).status()).toBe(404);
  } finally { await other.close(); }
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByRole("main").getByRole("heading", { name: "Execution dashboard" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("approve and reject external effects through the mocked calendar adapter", async ({ page }) => {
  test.setTimeout(60_000);
  await registerAndLogin(page);
  const token = await page.evaluate(() => localStorage.getItem("aura_access_token"));
  const created = await page.request.post("/api/goals", {
    headers: { Authorization: `Bearer ${token}` },
    data: { title: "Mocked provider approval fixture", description: "Controlled local provider test." },
  });
  expect(created.status()).toBe(201);
  const goal = await created.json() as { id: number };
  await page.goto("/planner/workflows");
  await page.getByLabel("Goal", { exact: true }).selectOption(String(goal.id));
  await page.getByRole("button", { name: "View and preview actions" }).click();

  const schedule = async (hour: string) => {
    await page.getByLabel("Hold start (device time)").fill(`2030-01-03T${hour}:00`);
    const preview = page.waitForResponse((response) => response.url().endsWith("/api/v1/external-actions") && response.request().method() === "POST");
    await page.getByRole("button", { name: "Preview hold for selected goal" }).click();
    const result = await preview;
    expect(result.status()).toBe(201);
  };

  await schedule("10:00");
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "Revoke", exact: true }).click();
  await expect(page.getByText(/preview · Consent revoked/i)).toBeVisible();

  await schedule("11:00");
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "Confirm one hold" }).last().click();
  await expect(page.getByText(/queued · Consent active/i)).toBeVisible();
  await expect.poll(async () => {
    await page.getByRole("button", { name: "Refresh actions" }).click();
    return page.getByText(/verified · Consent active/i).count();
  }, { timeout: 15_000 }).toBeGreaterThan(0);
});

test("pause, resume and cancel a workflow without duplicate or unauthorized dispatch", async ({ page }) => {
  test.setTimeout(90_000);
  await registerAndLogin(page);
  await page.goto("/planner/execution");
  await page.getByLabel("What should AURA do?").fill("Create a CSV from supplied values, read it, calculate statistics, and report.");
  await page.getByText("Typed inputs (JSON, optional)").click();
  await page.getByLabel("Provide values required by supported tools").fill(JSON.stringify({ values: [4, 8, 12], report_format: "md", report_title: "Pause fixture" }));
  await page.getByLabel("Execution mode").selectOption("manual");
  const planned = page.waitForResponse((response) => response.url().endsWith("/api/v1/workflows") && response.request().method() === "POST");
  await page.getByRole("button", { name: "Prepare plan" }).click();
  const response = await planned;
  expect(response.status()).toBe(201);
  const run = await response.json() as { id: string };
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "Review and approve plan" }).click();
  await expect(page.getByRole("button", { name: "Pause workflow" })).toBeVisible();
  await page.getByRole("button", { name: "Pause workflow" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Paused" })).toBeVisible();
  const token = await page.evaluate(() => localStorage.getItem("aura_access_token"));
  const headers = { Authorization: `Bearer ${token}` };
  const pausedActions = await page.request.get(`/api/v1/external-actions?workflow_run_id=${run.id}`, { headers });
  expect(pausedActions.ok()).toBe(true);
  const before = await pausedActions.json() as { id: string; state: string }[];
  expect(before.every((action) => !["dispatching", "verified", "unknown"].includes(action.state))).toBe(true);
  await page.getByRole("button", { name: "Resume workflow" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Running" })).toBeVisible();
  const resumedActions = await page.request.get(`/api/v1/external-actions?workflow_run_id=${run.id}`, { headers });
  expect(resumedActions.ok()).toBe(true);
  const after = await resumedActions.json() as { id: string; state: string }[];
  expect(after.length).toBeGreaterThanOrEqual(before.length);
  expect(after.length).toBeLessThanOrEqual(8);
  expect(new Set(after.map((action) => action.id)).size).toBe(after.length);
  expect(after.every((action) => !["dispatching", "verified", "unknown"].includes(action.state))).toBe(true);
  await expect.poll(async () => {
    const current = await page.request.get(`/api/v1/external-actions?workflow_run_id=${run.id}`, { headers });
    const rows = await current.json() as { id: string }[];
    return rows.map((action) => action.id).sort();
  }, { timeout: 5_000 }).toEqual(after.map((action) => action.id).sort());
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "Cancel workflow" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Cancelled" })).toBeVisible();
  const actionResponse = await page.request.get(`/api/v1/external-actions?workflow_run_id=${run.id}`, {
    headers,
  });
  expect(actionResponse.ok()).toBe(true);
  const cancelledActions = await actionResponse.json() as { id: string }[];
  expect(cancelledActions.map((action) => action.id).sort()).toEqual(after.map((action) => action.id).sort());
});

test("goal creation starts the linked lifecycle and completes without a second prompt", async ({ page }) => {
  test.setTimeout(120_000);
  await registerAndLogin(page);
  await page.goto("/goals");
  await page.getByLabel("Title", { exact: true }).fill(
    "Create a CSV dataset containing 15, 25, 35, 45 and 55. Analyze the dataset and generate a Markdown report containing the count, minimum, maximum and average.",
  );
  await page.getByLabel("Automatically plan, schedule and execute this goal").check();
  await page.getByLabel("Execution mode").selectOption("bounded_autonomous");
  const creation = page.waitForResponse((response) => response.url().endsWith("/api/goals") && response.request().method() === "POST");
  await page.getByRole("button", { name: /create goal/i }).click();
  const created = await creation;
  expect(created.status()).toBe(201);
  const goal = await created.json() as { id: number; execution_workflow_id: string; execution_workflow_status: string; created_at: string };
  expect(goal.execution_workflow_status).toBe("planning");
  await expect(page).toHaveURL(new RegExp(`/goals/${goal.id}\\?workflow=`));
  await expect(page.getByRole("heading", { name: "Goal tasks" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Goal workflow" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Review and approve plan" })).toBeVisible({ timeout: 45_000 });
  const token = await page.evaluate(() => localStorage.getItem("aura_access_token"));
  const plannedWorkflow = await page.request.get(`/api/v1/workflows/${goal.execution_workflow_id}`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  expect(plannedWorkflow.status()).toBe(200);
  const workflowState = await plannedWorkflow.json() as { result: { tool_plan: { interpretation: { provider: string; fallback: boolean }; canonical_inputs: { values?: number[] }; proposal: { steps: { key: string; depends_on: string[]; primary: { tool: string } }[] } } } };
  expect(workflowState.result.tool_plan.interpretation.provider).toBe("ollama");
  expect(workflowState.result.tool_plan.interpretation.fallback).toBe(false);
  expect(workflowState.result.tool_plan.canonical_inputs.values).toEqual([15, 25, 35, 45, 55]);
  const proposedSteps = workflowState.result.tool_plan.proposal.steps;
  expect(proposedSteps.map((step) => step.primary.tool)).toEqual([
    "file.create", "file.read", "data.analyze", "document.generate",
  ]);
  expect(proposedSteps[1].depends_on).toContain(proposedSteps[0].key);
  expect(proposedSteps[2].depends_on).toContain(proposedSteps[1].key);
  await expect(page.getByText(/create a csv dataset containing/i)).toHaveCount(0);
  const approval = page.waitForResponse((response) => response.url().includes(`/api/v1/workflows/${goal.execution_workflow_id}/transition`) && response.request().method() === "POST");
  const approvalDialog = page.getByRole("dialog", { name: "Review execution plan" });
  await expect(approvalDialog).toBeVisible({ timeout: 30_000 });
  await page.screenshot({ path: join(process.cwd(), "..", "docs", "evidence", "aura-approval-request.png") });
  await approvalDialog.getByRole("button", { name: "Approve plan" }).click();
  const approvalResponse = await approval;
  const approvalPayload = await approvalResponse.json();
  expect(approvalResponse.status(), JSON.stringify(approvalPayload)).toBe(200);
  expect((approvalPayload as { status: string }).status).toBe("approved");
  await expect(page.getByRole("status").filter({ hasText: "Completed" }).first()).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText(`${proposedSteps.length}/${proposedSteps.length} complete`)).toBeVisible({ timeout: 10_000 });
  const refreshedGoalResponse = await page.request.get(`/api/goals/${goal.id}`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  expect(refreshedGoalResponse.status()).toBe(200);
  const refreshedGoal = await refreshedGoalResponse.json() as { status: string; created_at: string; updated_at: string };
  const finalTaskResponse = await page.request.get(`/api/tasks/goals/${goal.id}/tasks`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  const finalTasks = await finalTaskResponse.json() as { status: string }[];
  expect(refreshedGoal.status, JSON.stringify({ refreshedGoal, taskStatuses: finalTasks.map((task) => task.status) })).toBe("completed");
  expect(Date.parse(refreshedGoal.updated_at)).toBeGreaterThan(Date.parse(goal.created_at));
  await expect(page.getByText(/Lifecycle status:/)).toContainText("completed");
  await expect(page.getByText(/Verified artifacts/)).toBeVisible();
  const artifactResponse = await page.request.get(`/api/v1/workflows/${goal.execution_workflow_id}/artifacts`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  const artifactList = await artifactResponse.json() as { action_id: string; index: number; path: string; sha256: string; media_type: string }[];
  expect(artifactList).toHaveLength(2);
  expect(new Set(artifactList.map((item) => `${item.path}:${item.sha256}`)).size).toBe(2);
  await expect(page.getByText("Dataset CSV", { exact: true })).toBeVisible();
  await expect(page.getByText("Analysis report (Markdown)", { exact: true })).toBeVisible();
  const report = page.getByRole("region", { name: "Verified artifacts" }).locator("li").filter({ hasText: "Analysis report (Markdown)" }).first();
  const reportRecord = artifactList.find((item) => item.media_type === "text/markdown");
  expect(reportRecord).toBeTruthy();
  const downloadedReport = await page.request.get(
    `/api/v1/workflows/${goal.execution_workflow_id}/artifacts/${reportRecord!.action_id}/${reportRecord!.index}`,
    { headers: { Authorization: `Bearer ${token}` } },
  );
  expect(downloadedReport.headers()["content-disposition"]).toMatch(/filename="AURA_.+_Report_\d{8}_\d{6}_v01\.md"/);
  expect(downloadedReport.headers()["content-disposition"]).not.toContain("run_");
  await report.getByRole("button", { name: "Preview safely" }).click();
  await expect(page.getByText(/count: 5/i)).toBeVisible();
  await expect(page.getByText(/minimum: 15\.0/i)).toBeVisible();
  await expect(page.getByText(/maximum: 55\.0/i)).toBeVisible();
  await expect(page.getByText(/average: 35\.0/i)).toBeVisible();
});

test("clarification can be supplied to the same goal and resumed through approval", async ({ page }) => {
  test.setTimeout(150_000);
  await registerAndLogin(page);
  await page.goto("/goals");
  await page.getByLabel("Title", { exact: true }).fill("Analyze my dataset and generate a statistical report.");
  await page.getByLabel("Automatically plan, schedule and execute this goal").check();
  const creation = page.waitForResponse((response) => response.url().endsWith("/api/goals") && response.request().method() === "POST");
  await page.getByRole("button", { name: /create goal/i }).click();
  const created = await creation;
  expect(created.status()).toBe(201);
  const goal = await created.json() as { id: number; execution_workflow_id: string };
  const token = await page.evaluate(() => localStorage.getItem("aura_access_token"));
  const headers = { Authorization: `Bearer ${token}` };
  await expect.poll(async () => {
    const response = await page.request.get(`/api/v1/workflows/${goal.execution_workflow_id}`, { headers });
    return ((await response.json()) as { status: string }).status;
  }, { timeout: 60_000 }).toBe("failed");
  const clarification = await page.request.get(`/api/goals/${goal.id}`, { headers });
  const state = await clarification.json() as { execution_error_code: string; execution_message: string };
  expect(state.execution_error_code).toBe("clarification_required");
  expect(state.execution_message).toMatch(/values|input/i);
  const prePlanTasks = await page.request.get(`/api/tasks/goals/${goal.id}/tasks`, { headers });
  expect(prePlanTasks.status()).toBe(200);
  expect(await prePlanTasks.json()).toEqual([]);
  const pendingActions = await page.request.get(`/api/v1/external-actions?workflow_run_id=${goal.execution_workflow_id}`, { headers });
  expect(pendingActions.status()).toBe(200);
  expect(await pendingActions.json()).toEqual([]);

  await page.goto(`/goals/${goal.id}`);
  await page.getByLabel("Description", { exact: true }).fill('Input data: {"values":[-3,5.5,5.5]}');
  const retry = page.waitForResponse((response) => response.url().endsWith(`/api/goals/${goal.id}/plan`) && response.request().method() === "POST");
  await page.getByRole("button", { name: "Save details and retry planning" }).click();
  const retryResponse = await retry;
  expect(retryResponse.status()).toBe(202);
  const retriedGoal = await retryResponse.json() as { id: number; execution_workflow_id: string };
  expect(retriedGoal.id).toBe(goal.id);
  expect(retriedGoal.execution_workflow_id).not.toBe(goal.execution_workflow_id);
  const planApproval = page.getByRole("dialog", { name: "Review execution plan" });
  await expect(planApproval).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole("button", { name: "Approvals, 1 pending" })).toBeVisible();
  await expect(planApproval.getByText("Analyze my dataset and generate a statistical report.")).toBeVisible();
  await page.goto("/dashboard");
  const globalPlanApproval = page.getByRole("dialog", { name: "Review execution plan" });
  await expect(globalPlanApproval).toBeVisible({ timeout: 30_000 });
  await globalPlanApproval.getByRole("button", { name: "Approve plan" }).click();
  for (let index = 0; index < 3; index += 1) {
    const actionApproval = page.getByRole("dialog", { name: "Review action request" });
    await expect(actionApproval).toBeVisible({ timeout: 30_000 });
    await actionApproval.getByRole("button", { name: "Approve once" }).click();
  }
  await expect.poll(async () => {
    const response = await page.request.get(`/api/v1/workflows/${retriedGoal.execution_workflow_id}`, { headers });
    return ((await response.json()) as { status: string }).status;
  }, { timeout: 60_000 }).toMatch(/^(completed|failed)$/);
  const finalWorkflow = await page.request.get(`/api/v1/workflows/${retriedGoal.execution_workflow_id}`, { headers });
  expect((await finalWorkflow.json() as { status: string }).status).toBe("completed");
  await page.goto(`/goals/${goal.id}`);
  await expect(page.getByRole("status").filter({ hasText: /Lifecycle status: completed/i })).toBeVisible();
  const artifacts = await page.request.get(`/api/v1/workflows/${retriedGoal.execution_workflow_id}/artifacts`, { headers });
  const rows = await artifacts.json() as { action_id: string; index: number; media_type: string; verification: string }[];
  const report = rows.find((item) => item.media_type === "text/markdown");
  expect(report?.verification).toBe("verified");
  const downloaded = await page.request.get(`/api/v1/workflows/${retriedGoal.execution_workflow_id}/artifacts/${report!.action_id}/${report!.index}`, { headers });
  expect(downloaded.status()).toBe(200);
  const text = await downloaded.text();
  expect(text).toContain("Count: 3");
  expect(text).toContain("Minimum: -3.0");
  expect(text).toContain("Maximum: 5.5");
  expect(text).toContain("Average: 2.666");
});

test("goal creation preserves mixed AI and human study work", async ({ page }) => {
  test.setTimeout(120_000);
  await registerAndLogin(page);
  await page.goto("/goals");
  await page.getByLabel("Title", { exact: true }).fill(
    "Prepare a seven-day study schedule, create a study plan document, and leave the studying for me.",
  );
  await page.getByLabel("Automatically plan, schedule and execute this goal").check();
  await page.getByLabel("Execution mode").selectOption("bounded_autonomous");
  const creation = page.waitForResponse((response) =>
    response.url().endsWith("/api/goals") && response.request().method() === "POST");
  await page.getByRole("button", { name: /create goal/i }).click();
  const created = await creation;
  expect(created.status()).toBe(201);
  const goal = await created.json() as { id: number; execution_workflow_id: string };
  await expect(page).toHaveURL(new RegExp(`/goals/${goal.id}\\?workflow=`));
  await expect(page.getByRole("button", { name: "Review and approve plan" })).toBeVisible({ timeout: 60_000 });

  const token = await page.evaluate(() => localStorage.getItem("aura_access_token"));
  expect(token).toBeTruthy();
  const headers = { Authorization: `Bearer ${token}` };
  const planned = await page.request.get(`/api/v1/workflows/${goal.execution_workflow_id}`, { headers });
  expect(planned.status()).toBe(200);
  const workflow = await planned.json() as { result: { tool_plan: { interpretation: { provider: string; fallback: boolean; attempts?: number }; proposal: {
    steps: { primary: { tool: string } }[]; human_tasks: { schedule_day_offset: number }[];
  } } } };
  expect(workflow.result.tool_plan.interpretation.provider,
    JSON.stringify(workflow.result.tool_plan.interpretation)).toBe("ollama");
  expect(workflow.result.tool_plan.interpretation.attempts ?? 0).toBeGreaterThan(0);
  expect(workflow.result.tool_plan.proposal.human_tasks).toHaveLength(7);
  expect(workflow.result.tool_plan.proposal.steps.some((step) =>
    ["document.generate", "file.create"].includes(step.primary.tool))).toBe(true);
  expect(new Set(workflow.result.tool_plan.proposal.human_tasks.map((task) => task.schedule_day_offset)).size).toBe(7);

  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "Review and approve plan" }).click();
  const actionApproval = page.getByRole("dialog", { name: "Review action request" });
  await expect(actionApproval).toBeVisible({ timeout: 30_000 });
  await actionApproval.getByRole("button", { name: "Approve once" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Completed" })).toBeVisible({ timeout: 45_000 });
  const tasksResponse = await page.request.get(`/api/tasks/goals/${goal.id}/tasks`, { headers });
  expect(tasksResponse.status()).toBe(200);
  const tasks = await tasksResponse.json() as { status: string; notes: string | null }[];
  const human = tasks.filter((task) => task.notes?.includes("classification=human_required"));
  const tools = tasks.filter((task) => task.notes?.includes("classification=ai_executable"));
  expect(human).toHaveLength(7);
  expect(human.every((task) => task.status === "pending")).toBe(true);
  expect(tools.length).toBeGreaterThan(0);
  expect(tools.every((task) => task.status === "completed")).toBe(true);
  const artifacts = await page.request.get(`/api/v1/workflows/${goal.execution_workflow_id}/artifacts`, { headers });
  expect(artifacts.status()).toBe(200);
  expect((await artifacts.json() as { verification: string }[]).some((artifact) =>
    artifact.verification === "verified")).toBe(true);
});

test("study activities remain human responsibilities until the user completes them", async ({ page }) => {
  test.setTimeout(120_000);
  await registerAndLogin(page);
  await page.goto("/goals");
  await page.getByLabel("Title", { exact: true }).fill(
    "Prepare a five-day Python programming study schedule with two hours of practice each day. I will complete all activities myself.",
  );
  await page.getByLabel("Automatically plan, schedule and execute this goal").check();
  const creation = page.waitForResponse((response) =>
    response.url().endsWith("/api/goals") && response.request().method() === "POST");
  await page.getByRole("button", { name: /create goal/i }).click();
  const created = await creation;
  expect(created.status()).toBe(201);
  const goal = await created.json() as { id: number; execution_workflow_id: string };
  await expect(page.getByRole("button", { name: "Review and approve plan" })).toBeVisible({ timeout: 60_000 });

  const token = await page.evaluate(() => localStorage.getItem("aura_access_token"));
  const headers = { Authorization: `Bearer ${token}` };
  const planned = await page.request.get(`/api/v1/workflows/${goal.execution_workflow_id}`, { headers });
  const workflow = await planned.json() as { result: { tool_plan: { proposal: {
    steps: { primary: { tool: string } }[]; human_tasks: { schedule_day_offset: number }[];
  } } } };
  expect(workflow.result.tool_plan.proposal.steps.every((step) =>
    ["file.create", "document.generate"].includes(step.primary.tool))).toBe(true);
  expect(workflow.result.tool_plan.proposal.human_tasks).toHaveLength(5);
  expect(new Set(workflow.result.tool_plan.proposal.human_tasks.map((task) => task.schedule_day_offset)).size).toBe(5);

  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "Review and approve plan" }).click();
  const actionApproval = page.getByRole("dialog", { name: "Review action request" });
  await expect(actionApproval).toBeVisible({ timeout: 30_000 });
  await actionApproval.getByRole("button", { name: "Approve once" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Completed" })).toBeVisible({ timeout: 45_000 });
  const tasksResponse = await page.request.get(`/api/tasks/goals/${goal.id}/tasks`, { headers });
  const tasks = await tasksResponse.json() as { status: string; notes: string | null; scheduled_at: string | null }[];
  const human = tasks.filter((task) => task.notes?.includes("classification=human_required"));
  const ai = tasks.filter((task) => task.notes?.includes("classification=ai_executable"));
  expect(human).toHaveLength(5);
  expect(human.every((task) => task.status === "pending" && task.scheduled_at !== null)).toBe(true);
  expect(ai.every((task) => task.status === "completed")).toBe(true);
  await expect(page.getByRole("button", { name: "Mark complete" })).toHaveCount(5);
  for (let index = 0; index < 5; index += 1) {
    await page.getByRole("button", { name: "Mark complete" }).first().click();
  }
  await expect(page.getByRole("status").filter({ hasText: /Lifecycle status: completed/i })).toBeVisible();
});

test("goal description dataset input is preserved in the verified report", async ({ page }) => {
  test.setTimeout(120_000);
  await registerAndLogin(page);
  await page.goto("/goals");
  await page.getByLabel("Title", { exact: true }).fill(
    "Create a CSV from the measurements, calculate statistics, and write a report.",
  );
  await page.getByLabel("Description", { exact: true }).fill(
    'Input data: {"values":[-7.5,0,2.5,2.5,12.5]}',
  );
  await page.getByLabel("Automatically plan, schedule and execute this goal").check();
  await page.getByLabel("Execution mode").selectOption("bounded_autonomous");
  const creation = page.waitForResponse((response) =>
    response.url().endsWith("/api/goals") && response.request().method() === "POST");
  await page.getByRole("button", { name: /create goal/i }).click();
  const created = await creation;
  expect(created.status()).toBe(201);
  const goal = await created.json() as { id: number; execution_workflow_id: string };
  await expect(page.getByRole("button", { name: "Review and approve plan" })).toBeVisible({ timeout: 60_000 });
  const token = await page.evaluate(() => localStorage.getItem("aura_access_token"));
  const headers = { Authorization: `Bearer ${token}` };
  const planned = await page.request.get(`/api/v1/workflows/${goal.execution_workflow_id}`, { headers });
  const workflow = await planned.json() as { result: { tool_plan: { canonical_inputs: { values: number[] } } } };
  expect(workflow.result.tool_plan.canonical_inputs.values).toEqual([-7.5, 0, 2.5, 2.5, 12.5]);
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "Review and approve plan" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Completed" })).toBeVisible({ timeout: 45_000 });
  const artifactResponse = await page.request.get(
    `/api/v1/workflows/${goal.execution_workflow_id}/artifacts`, { headers });
  const artifacts = await artifactResponse.json() as { action_id: string; index: number; media_type: string; verification: string }[];
  const report = artifacts.find((artifact) => artifact.media_type === "text/markdown");
  expect(report?.verification).toBe("verified");
  const download = await page.request.get(
    `/api/v1/workflows/${goal.execution_workflow_id}/artifacts/${report!.action_id}/${report!.index}`, { headers });
  expect(download.status()).toBe(200);
  const content = await download.text();
  expect(content).toContain("Count: 5");
  expect(content).toContain("Minimum: -7.5");
  expect(content).toContain("Maximum: 12.5");
  expect(content).toContain("Average: 2.0");
});

test("future-scheduled goal waits for due time and executes once due", async ({ page }) => {
  test.setTimeout(150_000);
  await registerAndLogin(page);
  await page.goto("/goals");
  await page.getByLabel("Title", { exact: true }).fill(
    "Create a CSV file containing the values 2, 4, 6 and 8. Read the file, calculate the count and average, and generate a Markdown report containing the results.",
  );
  await page.getByLabel("Automatically plan, schedule and execute this goal").check();
  await page.getByLabel("Execution mode").selectOption("bounded_autonomous");
  const localStart = await page.evaluate(() => {
    const value = new Date(Date.now() + 35_000);
    const pad = (part: number) => String(part).padStart(2, "0");
    return `${value.getFullYear()}-${pad(value.getMonth() + 1)}-${pad(value.getDate())}T${pad(value.getHours())}:${pad(value.getMinutes())}:${pad(value.getSeconds())}`;
  });
  await page.getByLabel("Optional start time").fill(localStart);
  const creation = page.waitForResponse((response) =>
    response.url().endsWith("/api/goals") && response.request().method() === "POST");
  await page.getByRole("button", { name: /create goal/i }).click();
  const created = await creation;
  expect(created.status()).toBe(201);
  const goal = await created.json() as { id: number; execution_workflow_id: string };
  await expect(page.getByRole("button", { name: "Review and approve plan" })).toBeVisible({ timeout: 60_000 });
  const token = await page.evaluate(() => localStorage.getItem("aura_access_token"));
  const headers = { Authorization: `Bearer ${token}` };
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "Review and approve plan" }).click();

  let actions: { state: string; due_at: string }[] = [];
  await expect.poll(async () => {
    const response = await page.request.get(
      `/api/v1/external-actions?workflow_run_id=${goal.execution_workflow_id}`, { headers });
    actions = await response.json() as typeof actions;
    return actions.length;
  }, { timeout: 20_000 }).toBeGreaterThan(0);
  const dueAt = Math.min(...actions.map((item) => Date.parse(item.due_at)));
  expect(dueAt).toBeGreaterThan(Date.now());
  expect(actions.every((item) => item.state === "queued")).toBe(true);
  const taskResponse = await page.request.get(`/api/tasks/goals/${goal.id}/tasks`, { headers });
  const tasks = await taskResponse.json() as { scheduled_at: string | null }[];
  expect(tasks.length).toBe(4);
  expect(tasks.every((task) => task.scheduled_at !== null
    && Math.abs(Date.parse(task.scheduled_at) - dueAt) < 1_000),
    JSON.stringify({ dueAt: new Date(dueAt).toISOString(), tasks })).toBe(true);
  await page.waitForTimeout(2_000);
  const beforeDueResponse = await page.request.get(
    `/api/v1/external-actions?workflow_run_id=${goal.execution_workflow_id}`, { headers });
  const beforeDue = await beforeDueResponse.json() as typeof actions;
  expect(beforeDue.every((item) => item.state === "queued")).toBe(true);
  const waitUntilDue = dueAt - Date.now();
  if (waitUntilDue > 0) await page.waitForTimeout(waitUntilDue + 2_000);
  await expect(page.getByRole("status").filter({ hasText: "Completed" })).toBeVisible({ timeout: 60_000 });
  const finalResponse = await page.request.get(
    `/api/v1/external-actions?workflow_run_id=${goal.execution_workflow_id}`, { headers });
  const completedActions = await finalResponse.json() as typeof actions;
  expect(completedActions.length).toBe(4);
  expect(completedActions.every((item) => item.state === "verified")).toBe(true);
});
