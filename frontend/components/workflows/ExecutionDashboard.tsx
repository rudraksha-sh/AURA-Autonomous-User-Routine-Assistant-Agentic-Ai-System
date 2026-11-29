"use client";

import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { AlertTriangle, ArrowDownToLine, Check, CircleHelp, Clock3, RefreshCw, Shield, Workflow as WorkflowIcon } from "lucide-react";
import Image from "next/image";
import { Header } from "@/components/layout/Header";
import { Sidebar } from "@/components/layout/Sidebar";
import { Button } from "@/components/ui/Button";
import { createGoal } from "@/services/goals";
import {
  downloadWorkflowArtifact, ExecutionApiError, getExecutionAIStatus, getToolWorkflow,
  listExecutionGrants, listExecutionTools, listWorkflowActions, listWorkflowArtifacts,
  listToolWorkflows, startToolWorkflow, transitionExecutionGrant, transitionToolWorkflow,
  transitionWorkflowAction, type AIStatus, type AutonomyGrantView, type ExecutionBudget,
  type ExecutionMode, type ExecutionTool, type VerifiedArtifact, type WorkflowAction, type ToolWorkflow,
} from "@/services/execution";

const card = "rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-700 dark:bg-slate-900 sm:p-6";
const field = "mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 dark:border-slate-600 dark:bg-slate-950 dark:text-slate-100";
const subtle = "text-sm text-slate-600 dark:text-slate-300";
const DEFAULT_BUDGET: ExecutionBudget = { max_actions: 8, max_retries: 1, concurrency: 2,
  duration_minutes: 10, artifact_bytes: 65536, sandbox_cpu_seconds: 12, sandbox_memory_mib: 256, spending_cents: 0 };
const FINAL = new Set(["completed", "failed", "cancelled", "rejected"]);
const REDACT_KEYS = /password|secret|token|authorization|api[_-]?key|credential/i;

function safeJson(value: unknown, key = ""): unknown {
  if (REDACT_KEYS.test(key)) return "[redacted]";
  if (Array.isArray(value)) return value.map((item) => safeJson(item));
  if (value && typeof value === "object") return Object.fromEntries(
    Object.entries(value as Record<string, unknown>).map(([name, item]) => [name, safeJson(item, name)]),
  );
  return value;
}

function statusLabel(value: unknown) {
  const label = typeof value === "string" && value ? value : "unknown";
  const display: Record<string, string> = {
    unknown: "Status unavailable", dynamic: "Goal workflow", dataset_report: "Dataset report",
    browser_report: "Browser research", meeting_preparation: "Meeting preparation",
    file_organization: "File organization", manual: "Manual approval",
    semi_autonomous: "Semi-autonomous", bounded_autonomous: "Bounded-autonomous",
  };
  if (display[label]) return display[label];
  return label.replaceAll("_", " ").replace(/^./, (letter) => letter.toUpperCase());
}

function artifactName(path: string) {
  const filename = path.split(/[\\/]/).pop() ?? path;
  if (/^(?:values|dataset)\.csv$/i.test(filename.replace(/^run_[a-f0-9]{32}_/i, ""))) return "Dataset CSV";
  if (/report\.(md|pdf)$/i.test(filename.replace(/^run_[a-f0-9]{32}_/i, ""))) {
    return `Analysis report (${filename.toLowerCase().endsWith(".pdf") ? "PDF" : "Markdown"})`;
  }
  if (/study[_-]?plan\.md$/i.test(filename.replace(/^run_[a-f0-9]{32}_/i, ""))) return "Study plan (Markdown)";
  const readable = filename.replace(/^run_[a-f0-9]{32}_/i, "").replace(/[_-]+/g, " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
  return readable || "Generated artifact";
}

function ToolCatalog({ tools, loading }: { tools: ExecutionTool[]; loading: boolean }) {
  const [expanded, setExpanded] = useState(false);
  const groups = useMemo(() => {
    const names: Record<string, string> = { file: "Files and folders", directory: "Files and folders", data: "Analysis and reports",
      document: "Analysis and reports", sandbox: "Sandboxed execution", browser: "Browser", http: "Registered APIs",
      google: "Google Workspace", productivity: "Productivity" };
    const values = new Map<string, ExecutionTool[]>();
    for (const tool of tools) {
      const prefix = tool.id.split(".")[0];
      const group = names[prefix] ?? "Other capabilities";
      values.set(group, [...(values.get(group) ?? []), tool]);
    }
    return [...values.entries()];
  }, [tools]);
  return <section className={card} aria-labelledby="tool-catalog-title">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div><h2 id="tool-catalog-title" className="text-lg font-semibold">Registered tools</h2><p className={subtle}>{loading ? "Loading capability registry…" : `${tools.length} tools · live capability metadata`}</p></div>
      <Button variant="outline" size="sm" aria-expanded={expanded} onClick={() => setExpanded((value) => !value)}>{expanded ? "Hide catalog" : "Browse tools"}</Button>
    </div>
    {expanded && <div className="mt-4 grid gap-4">
      {groups.map(([group, entries]) => <details key={group} open className="rounded-xl border border-slate-200 p-3 dark:border-slate-700">
        <summary className="cursor-pointer font-semibold">{group} ({entries.length})</summary>
        <ul className="mt-3 grid gap-3 md:grid-cols-2">
          {entries.map((tool) => <li key={tool.id} className="rounded-lg bg-slate-50 p-3 text-sm dark:bg-slate-800">
            <div className="flex flex-wrap items-center gap-2"><code className="font-semibold">{tool.id}</code>
              <span className="rounded-full bg-white px-2 py-0.5 text-xs dark:bg-slate-900">{tool.risk} risk</span>
              <span className="rounded-full bg-white px-2 py-0.5 text-xs dark:bg-slate-900">{tool.permission}</span></div>
            <p className="mt-2">{tool.description}</p>
            <p className="mt-2 text-xs text-slate-600 dark:text-slate-300">{tool.configured ? "Configured" : "Disabled / unavailable"} · validation: {(tool.validation_status ?? "configuration_dependent").replaceAll("_", " ")} · {tool.workflow_eligible ? "Available to workflow planner" : "Direct-action only / not planner eligible"} · {tool.timeout_seconds}s limit · {(tool.verification_evidence ?? "unverified").replaceAll("_", " ")} evidence</p>
            {tool.id.startsWith("google.") && <p className="mt-1 text-xs text-amber-800 dark:text-amber-300">Google writes stay disabled by default; provider consent and individual action approval are required.</p>}
          </li>)}
        </ul>
      </details>)}
      <p className="text-xs text-slate-500">Local sandbox and browser status depends on the backend runtime. Google writes are disabled by default and marked mock-validated. This capability catalog reports no live-validated tools.</p>
    </div>}
  </section>;
}

export function ExecutionDashboard({ embedded = false, goalId, initialWorkflowId }: {
  embedded?: boolean; goalId?: number; initialWorkflowId?: string;
}) {
  const ContentContainer = embedded ? "div" : "main";
  const [workflows, setWorkflows] = useState<ToolWorkflow[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [actions, setActions] = useState<WorkflowAction[]>([]);
  const [artifacts, setArtifacts] = useState<VerifiedArtifact[]>([]);
  const [tools, setTools] = useState<ExecutionTool[]>([]);
  const [ai, setAI] = useState<AIStatus | null>(null);
  const [grants, setGrants] = useState<AutonomyGrantView[]>([]);
  const [loading, setLoading] = useState(true);
  const [online, setOnline] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [goalText, setGoalText] = useState("");
  const [requirementsText, setRequirementsText] = useState("{}");
  const [mode, setMode] = useState<ExecutionMode>("manual");
  const [budget, setBudget] = useState(DEFAULT_BUDGET);
  const [budgetExpanded, setBudgetExpanded] = useState(false);
  const [previewText, setPreviewText] = useState("");
  const [artifactPreview, setArtifactPreview] = useState<{ name: string; content: string; url?: string }>();

  const workflow = workflows.find((item) => item.id === selectedId);
  const shouldPoll = Boolean(workflow && !FINAL.has(workflow.status));
  const plan = workflow?.result.tool_plan;
  const runtime = workflow?.result.tool_runtime;
  const steps = plan?.proposal.steps ?? [];
  const grant = runtime?.grant_id ? grants.find((item) => item.id === runtime.grant_id) : undefined;

  const refreshWorkflow = useCallback(async (id: string, signal?: AbortSignal) => {
    const [fresh, nextActions, nextArtifacts] = await Promise.all([
      getToolWorkflow(id, signal), listWorkflowActions(id, signal), listWorkflowArtifacts(id, signal),
    ]);
    setWorkflows((current) => current.map((item) => item.id === id ? fresh : item));
    setActions(nextActions);
    setArtifacts(nextArtifacts);
    setOnline(true);
  }, []);

  useEffect(() => {
    let active = true;
    const stored = typeof window === "undefined" ? "" : sessionStorage.getItem("aura_execution_workflow") ?? "";
    Promise.all([listToolWorkflows(), listExecutionTools(), getExecutionAIStatus(), listExecutionGrants()])
      .then(([runItems, toolItems, aiStatus, grantItems]) => {
        if (!active) return;
        // Recover a queued planning request on the goal detail page before the
        // worker has attached its plan. The global dashboard remains focused.
        const toolRuns = runItems.filter((item) => goalId === undefined
          ? Boolean(item.result.tool_plan)
          : item.goal_id === goalId);
        setWorkflows(toolRuns); setTools(toolItems); setAI(aiStatus); setGrants(grantItems);
        const requested = initialWorkflowId ?? (typeof window === "undefined" ? "" : new URLSearchParams(window.location.search).get("workflow") ?? "");
        const initial = toolRuns.some((item) => item.id === requested) ? requested :
          toolRuns.some((item) => item.id === stored) ? stored : toolRuns[0]?.id ?? "";
        setSelectedId(initial);
      }).catch((reason: unknown) => {
        if (active) setError(reason instanceof Error ? reason.message : "Unable to connect to AURA.");
      }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [goalId, initialWorkflowId]);

  useEffect(() => {
    if (!selectedId) return;
    sessionStorage.setItem("aura_execution_workflow", selectedId);
    const controller = new AbortController();
    const initialRefresh = window.setTimeout(() => {
      void refreshWorkflow(selectedId, controller.signal).catch((reason: unknown) => {
        if (!controller.signal.aborted) setOnline(false);
        if (!controller.signal.aborted && reason instanceof ExecutionApiError && reason.status === 401) setError("Your session expired. Sign in again to continue.");
      });
    }, 0);
    if (shouldPoll) {
      const timer = window.setInterval(() => {
        if (document.visibilityState !== "visible") return;
        void refreshWorkflow(selectedId, controller.signal).catch(() => { if (!controller.signal.aborted) setOnline(false); });
      }, 2000);
      return () => { window.clearTimeout(initialRefresh); controller.abort(); window.clearInterval(timer); };
    }
    return () => { window.clearTimeout(initialRefresh); controller.abort(); };
  }, [selectedId, shouldPoll, refreshWorkflow]);

  async function submitGoal(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError(""); setPreviewText("");
    try {
      const text = goalText.trim();
      if (!text || text.length > 2000) throw new Error("Enter a goal between 1 and 2,000 characters.");
      let requirements: unknown;
      try { requirements = JSON.parse(requirementsText); } catch { throw new Error("Requirements must be valid JSON."); }
      if (!requirements || Array.isArray(requirements) || typeof requirements !== "object") throw new Error("Requirements must be a JSON object.");
      const goal = await createGoal({ title: `Execution: ${text.slice(0, 235)}`, description: text });
      const run = await startToolWorkflow({ run_id: crypto.randomUUID(), goal_id: goal.id, mode,
        requirements: requirements as Record<string, unknown>, budget });
      setWorkflows((current) => [run, ...current]); setSelectedId(run.id);
      setGoalText("");
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : "Unable to prepare this workflow.";
      setError(message);
      setPreviewText(/clarify|missing|ambiguous|provide/i.test(message) ? "AURA needs more information before it can prepare a plan." :
        /unsupported|outside the supported|cannot|could not validate/i.test(message) ? "AURA could not validate this request with the available registered capabilities. No actions were dispatched." : "No workflow was started. Review the request and try again.");
    } finally { setBusy(false); }
  }

  async function transition(operation: "approve" | "reject" | "pause" | "resume" | "cancel") {
    if (!workflow) return;
    const messages: Partial<Record<typeof operation, string>> = {
      approve: "Approve this reviewed plan? Actions will follow the selected execution mode and sensitive external actions still require their own approval.",
      reject: "Reject this proposed plan? No planned actions will be dispatched.",
      cancel: "Cancel this workflow? Queued actions will be stopped. A provider effect already in flight may still complete and must be reconciled.",
    };
    if (messages[operation] && !window.confirm(messages[operation])) return;
    setBusy(true); setError("");
    try {
      let current = workflow;
      let next: ToolWorkflow;
      try {
        next = await transitionToolWorkflow(current, operation);
      } catch (reason) {
        // A worker checkpoint can advance the revision between polling and a
        // pause/resume click. Re-read once, and retry only these idempotent
        // lifecycle transitions against the current persisted revision.
        if (!(reason instanceof ExecutionApiError) || reason.status !== 409 || !["pause", "resume"].includes(operation)) throw reason;
        current = await getToolWorkflow(workflow.id);
        const target = operation === "pause" ? "paused" : "running";
        next = current.status === target ? current : await transitionToolWorkflow(current, operation);
      }
      setWorkflows((current) => current.map((item) => item.id === next.id ? next : item));
      if (operation === "approve") await refreshWorkflow(next.id);
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Workflow update failed. Refresh and retry."); }
    finally { setBusy(false); }
  }

  async function actionTransition(action: WorkflowAction, operation: "confirm" | "revoke" | "reconcile") {
    const effect = action.effect;
    const prompt = operation === "confirm" ? `Approve this individual external action?\n\n${effect}\n\nThis is a separate one-action approval.` :
      operation === "revoke" ? `Revoke authorization for this action?\n\n${effect}\n\nIf the action is already in flight, revocation cannot recall a provider effect.` : "Look up the provider state without resending this action?";
    if (!window.confirm(prompt)) return;
    setBusy(true); setError("");
    try {
      await transitionWorkflowAction(action, operation);
      if (selectedId) await refreshWorkflow(selectedId);
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Action update failed."); }
    finally { setBusy(false); }
  }

  async function grantTransition(operation: "pause" | "resume" | "revoke") {
    if (!grant) return;
    if (operation === "revoke" && !window.confirm("Revoke this workflow's bounded execution grant? No new actions may dispatch.")) return;
    if (operation === "pause" && !window.confirm("Pause this workflow's bounded execution grant?")) return;
    setBusy(true);
    try {
      const updated = await transitionExecutionGrant(grant.id, operation);
      setGrants((current) => current.map((item) => item.id === updated.id ? updated : item));
      if (selectedId) await refreshWorkflow(selectedId);
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Authorization update failed."); }
    finally { setBusy(false); }
  }

  async function download(artifact: VerifiedArtifact) {
    setError("");
    try {
      const blob = await downloadWorkflowArtifact(selectedId, artifact);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a"); link.href = url; link.download = artifact.filename ?? artifact.path.split("/").at(-1) ?? "artifact";
      document.body.append(link); link.click(); link.remove(); window.setTimeout(() => URL.revokeObjectURL(url), 30_000);
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Artifact download failed."); }
  }

  async function preview(artifact: VerifiedArtifact) {
    if (!["text/plain", "text/markdown", "text/csv", "application/json", "image/png"].includes(artifact.media_type)) {
      setError("Safe inline preview is not available for this format. Download the verified artifact instead."); return;
    }
    try {
      const blob = await downloadWorkflowArtifact(selectedId, artifact);
      if (artifact.media_type === "image/png") {
        const url = URL.createObjectURL(blob); setArtifactPreview({ name: artifact.path, content: "", url });
      } else setArtifactPreview({ name: artifact.path, content: await blob.text() });
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Artifact preview failed."); }
  }

  const timeline = [
    ...(workflow?.result.trace ?? []).map((event) => ({ ...event, id: `workflow-${event.at}-${event.agent}`, kind: "workflow" })),
    ...actions.flatMap((action) => action.audit.map((event, index) => ({ agent: action.operation,
      outcome: event.event, at: event.at, id: `${action.id}-${index}`, kind: "action" }))),
  ].sort((left, right) => right.at.localeCompare(left.at)).slice(0, 40);

  return <div className={`${embedded ? "" : "min-h-screen md:flex"} bg-slate-50 text-slate-900 dark:bg-slate-950 dark:text-slate-100`}>
    {!embedded && <Sidebar />}
    <div className="min-w-0 flex-1">{!embedded && <Header userName="User" title="Execution dashboard" />}
      <ContentContainer className={`mx-auto grid w-full max-w-7xl gap-5 ${embedded ? "px-0 py-2 sm:px-0 lg:py-3" : "px-4 py-6 sm:px-6 lg:py-8"}`}>
        <header className="flex flex-wrap items-end justify-between gap-4">
          <div><p className="text-sm font-semibold uppercase tracking-wide text-blue-700 dark:text-blue-300">AURA automation</p>
            <h1 className="mt-1 text-3xl font-bold tracking-tight">{embedded ? "Goal workflow" : "Execution dashboard"}</h1>
            <p className={`mt-2 max-w-3xl ${subtle}`}>{embedded ? "Plan, approvals, execution progress, verification and artifacts for this goal." : "Prepare a natural-language plan, inspect its tools and dependencies, then review and authorize execution."}</p></div>
          <div className={`inline-flex items-center gap-2 rounded-full px-3 py-1.5 text-sm ${online ? "bg-emerald-100 text-emerald-900 dark:bg-emerald-950 dark:text-emerald-200" : "bg-amber-100 text-amber-900 dark:bg-amber-950 dark:text-amber-200"}`} role="status">
            <span className={`size-2 rounded-full ${online ? "bg-emerald-600" : "bg-amber-600"}`} />{online ? "Connected · polling persisted state" : "Offline · reconnecting"}
          </div>
        </header>

        {error && <div role="alert" className="flex items-start gap-2 rounded-xl border border-rose-300 bg-rose-50 p-3 text-sm text-rose-900 dark:border-rose-900 dark:bg-rose-950 dark:text-rose-200"><AlertTriangle className="mt-0.5 size-4 shrink-0" />{error}</div>}
        {previewText && <div role="status" className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100"><CircleHelp className="mr-2 inline size-4" />{previewText}</div>}

        {!embedded && <section className="grid gap-4 xl:grid-cols-[minmax(0,1.3fr)_minmax(18rem,.7fr)]">
          <form onSubmit={submitGoal} className={card} aria-busy={busy}>
            <h2 className="text-lg font-semibold">Start an execution</h2>
            <label className="mt-4 grid gap-1 text-sm font-medium">What should AURA do?
              <textarea className={`${field} min-h-28`} value={goalText} onChange={(event) => setGoalText(event.target.value)} maxLength={2000} required placeholder="Example: Save these notes, read the file back, and create a concise brief." />
            </label>
            <details className="mt-3">
              <summary className="cursor-pointer text-sm font-medium">Typed inputs (JSON, optional)</summary>
              <label className="mt-2 grid gap-1 text-sm">Provide values required by supported tools
                <textarea className={`${field} min-h-24 font-mono`} value={requirementsText} onChange={(event) => setRequirementsText(event.target.value)} spellCheck={false} />
              </label>
            </details>
            <div className="mt-4 grid gap-3 sm:grid-cols-2">
              <label className="grid gap-1 text-sm font-medium">Execution mode
                <select className={field} value={mode} onChange={(event) => setMode(event.target.value as ExecutionMode)}>
                  <option value="manual">Manual · approve each action</option>
                  <option value="semi_autonomous">Semi-autonomous · low-risk actions within grant</option>
                  <option value="bounded_autonomous">Bounded · this reviewed plan and budget only</option>
                </select>
              </label>
              <div className="rounded-lg bg-slate-50 p-3 text-xs leading-5 text-slate-700 dark:bg-slate-800 dark:text-slate-200">
                {mode === "manual" ? "Actions wait for individual approval." : "The workflow creates a one-run, goal-scoped grant after you approve the plan. Sensitive provider actions still wait for separate approval."}
              </div>
            </div>
            <details className="mt-3" open={budgetExpanded} onToggle={(event) => setBudgetExpanded((event.target as HTMLDetailsElement).open)}>
              <summary className="cursor-pointer text-sm font-medium">Execution limits · zero spending</summary>
              <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                {([["max_actions", "Max actions", 1, 12], ["max_retries", "Retries", 0, 3], ["concurrency", "Concurrency", 1, 3], ["duration_minutes", "Deadline (minutes)", 1, 30], ["artifact_bytes", "Artifact bytes", 0, 1048576], ["sandbox_cpu_seconds", "Sandbox CPU seconds", 0, 24], ["sandbox_memory_mib", "Sandbox memory MiB", 0, 384]] as const).map(([key, label, min, max]) =>
                  <label key={key} className="grid gap-1 text-xs font-medium">{label}<input className={field} type="number" min={min} max={max} value={budget[key]} onChange={(event) => setBudget((current) => ({ ...current, [key]: Number(event.target.value) }))} /></label>)}
              </div>
              <p className="mt-2 text-xs text-slate-500">Financial spending is fixed at $0. Changes remain subject to backend limits.</p>
            </details>
            <div className="mt-4 flex flex-wrap items-center gap-3">
              <Button type="submit" disabled={busy || loading || !goalText.trim()}>{busy ? "Preparing…" : "Prepare plan"}</Button>
              <span className="text-xs text-slate-500">Plan generation never dispatches tools.</span>
            </div>
          </form>

          <section className={card} aria-labelledby="ai-health-title">
            <div className="flex items-start justify-between gap-3"><div><h2 id="ai-health-title" className="text-lg font-semibold">Local AI status</h2><p className={subtle}>Authenticated provider health</p></div><Shield className="size-5 text-blue-700" /></div>
            {ai ? <dl className="mt-4 grid gap-3 text-sm">
              <div className="flex justify-between gap-3"><dt>Provider</dt><dd className="font-medium">{ai.provider === "ollama" ? "Ollama (local)" : ai.provider}</dd></div>
              {ai.selected_model && <div className="flex justify-between gap-3"><dt>Selected model</dt><dd className="font-mono">{ai.selected_model}</dd></div>}
              {ai.provider === "ollama" && <div className="flex justify-between gap-3"><dt>Health</dt><dd>{ai.available ? "Available" : "Unavailable"}</dd></div>}
              {ai.local_models && <div><dt>Local models</dt><dd className="mt-1 break-words">{ai.local_models.join(", ") || "None discovered"}</dd></div>}
              <div><dt>Fallback</dt><dd className="mt-1">{ai.fallback_available ? "Deterministic fallback available" : "Unavailable"}{ai.fallback_active ? " · currently active" : ""}</dd></div>
              {ai.error_code && <div className="rounded bg-amber-50 p-2 text-amber-900 dark:bg-amber-950 dark:text-amber-200"><dt>Sanitized status</dt><dd>{ai.error_code}</dd></div>}
              <p className="text-xs text-slate-500">Model selection is server-configured. This screen does not change provider endpoints or secrets.</p>
            </dl> : <p role="status" className={subtle}>Loading AI provider status…</p>}
          </section>
        </section>}

        <ToolCatalog tools={tools} loading={loading} />

        <section className="grid min-w-0 gap-5 xl:grid-cols-[minmax(15rem,.65fr)_minmax(0,1.65fr)]">
          <aside className={`${card} min-w-0`}>
            <div className="flex items-center justify-between gap-2"><h2 className="text-lg font-semibold">Execution history</h2>
              <Button variant="outline" size="sm" disabled={busy || loading} onClick={() => { if (selectedId) void refreshWorkflow(selectedId); }} aria-label="Refresh workflow"> <RefreshCw className="size-4" /> </Button></div>
            {loading ? <p role="status" className="mt-3">Loading workflows…</p> : workflows.length === 0 ? <p className={`mt-3 ${subtle}`}>No execution workflows yet.</p> :
              <ul className="mt-3 grid gap-2">{workflows.map((item) => <li key={item.id}><button type="button" aria-pressed={selectedId === item.id} onClick={() => setSelectedId(item.id)} className="w-full rounded-xl border border-slate-200 p-3 text-left text-sm aria-pressed:border-blue-500 aria-pressed:bg-blue-50 focus-visible:outline-2 focus-visible:outline-blue-600 dark:border-slate-700 dark:aria-pressed:bg-slate-800">
                <span className="block break-all font-mono text-xs">{item.id}</span><span className="mt-1 block font-semibold">{statusLabel(item.status)}</span><span className="mt-1 block text-xs text-slate-500">{new Date(item.created_at).toLocaleString()}</span>
              </button></li>)}</ul>}
          </aside>

          {workflow && !plan && workflow.status === "planning" ? <section className={`${card} grid min-h-48 place-items-center`} role="status"><p className="font-medium">The background worker is preparing this goal plan.</p></section> : null}
          {workflow && !plan && workflow.status === "failed" ? <section className={`${card} border-amber-300`} role="alert"><h3 className="font-semibold">This goal needs clarification or another capability.</h3><p className="mt-2 text-sm">No unsupported action was dispatched. Review the goal and provide missing inputs or keep it as a human task.</p></section> : null}
          {workflow && plan ? <section className={`${card} min-w-0`} aria-busy={busy}>
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div><p className="text-xs font-semibold uppercase tracking-wide text-slate-500">{!plan.strategy || plan.strategy === "unknown" ? "Goal workflow" : statusLabel(plan.strategy)} · {statusLabel(plan.mode ?? "manual")}</p><h2 className="mt-1 break-all text-xl font-semibold">Workflow {workflow.id.slice(0, 8)}</h2><p className={subtle} role="status">{statusLabel(workflow.status)} · updated {new Date(workflow.updated_at).toLocaleTimeString()}</p></div>
              <span className="rounded-full bg-slate-100 px-3 py-1 text-sm dark:bg-slate-800">{steps.filter((item) => runtime?.steps[item.key]?.status === "verified").length}/{steps.length} verified</span>
            </div>

            <div className="mt-4 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
              {[["Action limit", plan.budget.max_actions], ["Retry allowance", plan.budget.max_retries], ["Concurrency limit", plan.budget.concurrency], ["Artifact budget", `${plan.budget.artifact_bytes.toLocaleString()} bytes`]].map(([name, value]) => <div key={name} className="rounded-lg bg-slate-50 p-3 text-xs dark:bg-slate-800"><p className="text-slate-500">{name}</p><p className="mt-1 font-semibold">{value}</p></div>)}
            </div>
            {runtime?.deadline && <p className="mt-3 text-xs text-slate-500">Execution deadline: {new Date(runtime.deadline).toLocaleString()} · $0 spending.</p>}
            {grant && <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm dark:border-amber-800 dark:bg-amber-950"><span>Bounded grant: {statusLabel(grant.status)} · {grant.runs_remaining} run(s) · expires {new Date(grant.expires_at).toLocaleString()}</span><div className="flex gap-2">{grant.status === "active" && <Button size="sm" variant="outline" disabled={busy} onClick={() => void grantTransition("pause")}>Pause grant</Button>}{grant.status === "paused" && <Button size="sm" variant="outline" disabled={busy} onClick={() => void grantTransition("resume")}>Resume grant</Button>}{!["revoked", "expired", "exhausted"].includes(grant.status) && <Button size="sm" variant="destructive" disabled={busy} onClick={() => void grantTransition("revoke")}>Revoke grant</Button>}</div></div>}
            {plan.interpretation && <div className="mt-3 rounded-lg border border-slate-200 p-3 text-xs dark:border-slate-700"><p className="font-semibold">Planning provenance</p><p className="mt-1">{String(plan.interpretation.provider ?? "planner")} · {plan.interpretation.provider === "ollama" ? (plan.interpretation.fallback ? "Ollama failed; deterministic fallback used" : "model proposal validated by backend") : "deterministic planner used; no LLM proposal"}{plan.interpretation.error_code ? ` · ${String(plan.interpretation.error_code)}` : ""}</p></div>}

            <div className="mt-5 flex flex-wrap gap-2">
              {workflow.status === "awaiting_approval" && <>
                <Button disabled={busy} onClick={() => void transition("approve")}>Review and approve plan</Button>
                <Button variant="outline" disabled={busy} onClick={() => void transition("reject")}>Reject plan</Button>
              </>}
              {(workflow.status === "approved" || workflow.status === "running") && <Button variant="outline" disabled={busy} onClick={() => void transition("pause")}>Pause workflow</Button>}
              {workflow.status === "paused" && <Button disabled={busy} onClick={() => void transition("resume")}>Resume workflow</Button>}
              {!FINAL.has(workflow.status) && <Button variant="destructive" disabled={busy} onClick={() => void transition("cancel")}>Cancel workflow</Button>}
              {workflow.status === "running" && <p className="self-center text-xs text-slate-500">Eligible local retries and approved alternatives are handled within the persisted retry budget.</p>}
            </div>

            <section className="mt-6" aria-labelledby="plan-graph-title"><h3 id="plan-graph-title" className="font-semibold">Proposed action graph</h3>
              {workflow.status === "awaiting_approval" && <p className="mt-1 text-xs text-amber-800 dark:text-amber-300">Review tools, inputs, dependencies, permissions and risk before approving. Preview does not dispatch actions.</p>}
              <ol className="mt-3 grid gap-3">{steps.map((step, index) => {
                const live = runtime?.steps[step.key]; const tool = tools.find((candidate) => candidate.id === step.primary.tool);
                return <li key={step.key} className="rounded-xl border border-slate-200 p-3 dark:border-slate-700">
                  <div className="flex flex-wrap items-center justify-between gap-2"><div className="flex items-center gap-2"><span className="flex size-7 items-center justify-center rounded-full bg-blue-100 text-xs font-bold text-blue-900 dark:bg-blue-950 dark:text-blue-100">{index + 1}</span><code className="font-semibold">{step.primary.tool}</code></div><span role="status" className="rounded-full bg-slate-100 px-2 py-1 text-xs dark:bg-slate-800">{statusLabel(live?.status ?? "pending")}</span></div>
                  <p className="mt-2 text-sm">{step.expected_outcome || "Expected result not specified."}</p>
                  <p className="mt-1 text-xs text-slate-500">Action {step.key} · {tool?.permission ?? "permission checked at dispatch"} · {tool?.risk ?? "risk checked at dispatch"} risk · verification: {step.primary.verification}</p>
                  {runtime?.steps[step.key]?.scheduled_at && <p className="mt-1 text-xs text-slate-600 dark:text-slate-300">Scheduled: {new Date(runtime.steps[step.key].scheduled_at!).toLocaleString()} · {statusLabel(runtime.steps[step.key].schedule_status ?? runtime.steps[step.key].classification ?? "ai_executable")}</p>}
                  {step.depends_on.length > 0 && <p className="mt-1 text-xs"><WorkflowIcon className="mr-1 inline size-3" />Depends on: {step.depends_on.join(", ")}</p>}
                  <details className="mt-2"><summary className="cursor-pointer text-xs font-medium">Structured inputs and artifact bindings</summary><pre className="mt-2 max-h-52 overflow-auto rounded bg-slate-50 p-2 text-xs dark:bg-slate-800">{JSON.stringify(safeJson({ arguments: step.primary.arguments, bindings: step.primary.bindings, fallback: step.fallback?.tool ?? null }), null, 2)}</pre></details>
                  {live?.reason && <p className="mt-2 text-xs text-rose-700 dark:text-rose-300">Execution status: {statusLabel(live.reason)}</p>}
                  {live?.recovery_reason && <p className="mt-1 text-xs text-amber-700 dark:text-amber-300">Recovery event: {statusLabel(live.recovery_reason)}</p>}
                </li>;
              })}</ol>
            </section>

            {(plan.proposal.human_tasks?.length ?? 0) > 0 && <section className="mt-5" aria-labelledby="human-task-proposals-title">
              <h3 id="human-task-proposals-title" className="font-semibold">Human activities included in this goal</h3>
              <p className="mt-1 text-xs text-slate-500">These remain user-owned tasks. AURA will not mark them complete automatically.</p>
              <ul className="mt-3 grid gap-2">{plan.proposal.human_tasks?.map((task, index) => <li key={`${task.title}-${index}`} className="rounded-xl border border-slate-200 p-3 dark:border-slate-700">
                <p className="font-medium">{task.title}</p><p className="mt-1 text-sm text-slate-600 dark:text-slate-300">{task.description}</p>
                <p className="mt-1 text-xs text-slate-500">Day {task.schedule_day_offset + 1} · {task.estimated_minutes} min · {statusLabel(task.priority)} priority · human required</p>
              </li>)}</ul>
            </section>}

            <section className="mt-6" aria-labelledby="action-approvals-title"><h3 id="action-approvals-title" className="font-semibold">Action approvals and receipts</h3>
              {actions.length === 0 ? <p className={`mt-2 ${subtle}`}>No action is staged yet. Approval may be required before the worker creates the first outbox action.</p> : <ul className="mt-3 grid gap-3">{actions.map((action) => {
                const marker = action.payload.orchestration?.step;
                const receipt = action.receipt ?? {};
                const output = receipt.output && typeof receipt.output === "object" ? receipt.output as Record<string, unknown> : {};
                const outputArtifacts = Array.isArray(output.artifacts) ? output.artifacts as { path?: string; size?: number; sha256?: string; media_type?: string }[] : [];
                return <li key={action.id} className="rounded-xl border border-slate-200 p-3 dark:border-slate-700">
                  <div className="flex flex-wrap items-center justify-between gap-2"><div><p className="font-semibold">{action.operation}</p><p className="text-xs text-slate-500">{marker ? `Plan action ${marker}` : "External action"} · {action.attempts} attempt(s) · {action.provider}</p></div><span role="status" className="rounded-full bg-slate-100 px-2 py-1 text-xs dark:bg-slate-800">{statusLabel(action.state)} · consent {statusLabel(action.consent)}</span></div>
                  <p className="mt-2 text-sm">{action.effect}</p>
                  <p className="mt-1 break-all font-mono text-[11px] text-slate-500">Receipt: {typeof receipt.provider_id === "string" ? receipt.provider_id : action.fingerprint.slice(0, 16)} · {typeof receipt.evidence_type === "string" ? receipt.evidence_type.replaceAll("_", " ") : "provider receipt"}</p>
                  {outputArtifacts.length > 0 && <p className="mt-1 text-xs text-slate-500">{outputArtifacts.length} artifact receipt{outputArtifacts.length === 1 ? "" : "s"}; verified deliverables are listed below.</p>}
                  <ol className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-xs text-slate-500">{action.audit.map((entry, index) => <li key={`${entry.at}-${index}`}>{statusLabel(entry.event)} · {new Date(entry.at).toLocaleTimeString()}</li>)}</ol>
                  <div className="mt-3 flex flex-wrap gap-2">
                    {action.state === "preview" && action.consent === "off" && <Button size="sm" disabled={busy} onClick={() => void actionTransition(action, "confirm")}>Approve this action</Button>}
                    {["preview", "queued", "dispatching"].includes(action.state) && action.consent !== "revoked" && <Button size="sm" variant="outline" disabled={busy} onClick={() => void actionTransition(action, "revoke")}>{action.state === "preview" ? "Reject action" : "Revoke authorization"}</Button>}
                    {action.state === "unknown" && <Button size="sm" variant="outline" disabled={busy} onClick={() => void actionTransition(action, "reconcile")}>Reconcile · lookup only</Button>}
                    {action.state === "dispatching" && <span className="self-center text-xs text-amber-800 dark:text-amber-300">In flight: cancellation cannot recall a provider effect.</span>}
                  </div>
                </li>;
              })}</ul>}
            </section>

            <section className="mt-6" aria-labelledby="verified-artifacts-title"><h3 id="verified-artifacts-title" className="font-semibold">Verified artifacts</h3>
              {artifacts.length === 0 ? <p className={`mt-2 ${subtle}`}>Artifacts appear here after independent verification.</p> : <ul className="mt-3 grid gap-2 sm:grid-cols-2">{artifacts.map((artifact) => <li key={`${artifact.action_id}-${artifact.index}`} className="rounded-lg border border-emerald-200 p-3 text-sm dark:border-emerald-900">
                <p className="font-semibold">{artifactName(artifact.path)}</p><p className="mt-1 text-xs">{artifact.media_type} · {artifact.size.toLocaleString()} bytes · verified</p>
                <p className="mt-1 text-xs text-slate-500">Created {new Date(artifact.created_at).toLocaleString()}</p>
                <details className="mt-2 text-xs text-slate-500"><summary className="cursor-pointer">Technical details</summary><p className="mt-1 break-all">Path: {artifact.path}</p><p className="mt-1 break-all font-mono">SHA-256 {artifact.sha256}</p><p className="mt-1">Action {artifact.action_id.slice(0, 8)}</p></details>
                <div className="mt-2 flex gap-2"><Button size="sm" variant="outline" onClick={() => void preview(artifact)}>Preview safely</Button><Button size="sm" onClick={() => void download(artifact)}><ArrowDownToLine className="size-4" />Download</Button></div>
              </li>)}</ul>}
              {artifactPreview && <div className="mt-4 rounded-xl border border-slate-300 p-3 dark:border-slate-700"><div className="flex items-center justify-between"><h4 className="font-semibold">Safe preview · {artifactPreview.name}</h4><Button variant="ghost" size="sm" onClick={() => { if (artifactPreview.url) URL.revokeObjectURL(artifactPreview.url); setArtifactPreview(undefined); }}>Close preview</Button></div>{artifactPreview.url ? <Image className="mt-3 max-h-[32rem] max-w-full rounded border object-contain" src={artifactPreview.url} width={1200} height={800} unoptimized alt={`Verified screenshot ${artifactPreview.name}`} /> : <pre className="mt-3 max-h-[32rem] overflow-auto whitespace-pre-wrap break-words rounded bg-slate-50 p-3 text-xs dark:bg-slate-800">{artifactPreview.content}</pre>}</div>}
            </section>

            <section className="mt-6" aria-labelledby="workflow-timeline-title"><h3 id="workflow-timeline-title" className="font-semibold">Execution timeline</h3>
              {timeline.length === 0 ? <p className={`mt-2 ${subtle}`}>No execution events recorded yet.</p> : <ol className="mt-3 max-h-72 space-y-2 overflow-auto border-l-2 border-slate-200 pl-4 dark:border-slate-700">{timeline.map((event) => <li key={event.id} className="relative text-sm"><span className="absolute -left-[1.32rem] top-1.5 size-2 rounded-full bg-blue-500" /><p><span className="font-medium">{event.agent}</span> · {statusLabel(event.outcome)} <span className="text-xs text-slate-500">({event.kind})</span></p><time className="text-xs text-slate-500">{new Date(event.at).toLocaleString()}</time></li>)}</ol>}
            </section>
            <p className="mt-5 rounded-lg bg-amber-50 p-3 text-xs text-amber-950 dark:bg-amber-950 dark:text-amber-100"><Clock3 className="mr-1 inline size-3" />A cancellation prevents new queued actions from starting; it cannot undo or recall an already in-flight external effect. Unknown outcomes stay unknown until a provider lookup resolves them.</p>
          </section> : !workflow ? <section className={`${card} grid min-h-60 place-items-center`}><div className="text-center"><Check className="mx-auto size-8 text-emerald-600" /><p className="mt-2 font-semibold">{embedded ? "No execution workflow is linked to this goal yet" : "Choose a workflow or prepare a goal"}</p><p className={subtle}>Workflow status and artifacts are recovered from the backend after refresh.</p></div></section> : null}
        </section>
      </ContentContainer>
    </div>
  </div>;
}
