"use client";

import * as React from "react";
import { Bell, Check, Clock3, ExternalLink, ShieldAlert, X } from "lucide-react";
import Link from "next/link";
import { getPendingApprovalCount, listExecutionTools, listToolWorkflows, listWorkflowActions, transitionToolWorkflow, transitionWorkflowAction, type ExecutionTool, type ToolWorkflow, type WorkflowAction } from "@/services/execution";
import { getGoals } from "@/services/goals";

type Request = { key: string; kind: "plan" | "action"; workflow: ToolWorkflow; action?: WorkflowAction };
const DEFER_KEY = "aura_deferred_approvals";

function deferred(): Record<string, number> {
  try { return JSON.parse(localStorage.getItem(DEFER_KEY) || "{}"); } catch { return {}; }
}
function deferRequest(key: string) {
  const hidden = deferred(); hidden[key] = Date.now() + 60 * 60 * 1000;
  localStorage.setItem(DEFER_KEY, JSON.stringify(hidden));
}

export function ApprovalCenter() {
  const [requests, setRequests] = React.useState<Request[]>([]);
  const [pendingCount, setPendingCount] = React.useState(0);
  const [selected, setSelected] = React.useState<Request | null>(null);
  const [drawer, setDrawer] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState("");
  const [tools, setTools] = React.useState<ExecutionTool[]>([]);
  const [goalTitles, setGoalTitles] = React.useState<Record<number, string>>({});
  const refreshing = React.useRef(false);
  const dialogRef = React.useRef<HTMLElement>(null);
  const approvalButtonRef = React.useRef<HTMLButtonElement>(null);
  const returnFocusRef = React.useRef<HTMLElement | null>(null);

  const refresh = React.useCallback(async (signal?: AbortSignal) => {
    if (refreshing.current || document.visibilityState !== "visible") return;
    refreshing.current = true;
    try {
      const [workflows, count] = await Promise.all([
        listToolWorkflows(signal, 200), getPendingApprovalCount(signal),
      ]);
      setPendingCount(count.count);
      const candidates = workflows.filter((item) => ["awaiting_approval", "approved", "running"].includes(item.status));
      const actionGroups = await Promise.all(candidates.map((workflow) => listWorkflowActions(workflow.id, signal).catch(() => [])));
      const pending: Request[] = [];
      for (const workflow of candidates) {
        if (workflow.status === "awaiting_approval" && workflow.result.tool_plan) pending.push({ key: `plan:${workflow.id}:${workflow.revision}`, kind: "plan", workflow });
        for (const action of actionGroups[candidates.indexOf(workflow)] || []) {
          if (action.state === "preview" && action.consent === "off") pending.push({ key: `action:${action.id}:${action.revision}`, kind: "action", workflow, action });
        }
      }
      pending.sort((left, right) => Date.parse(left.workflow.created_at) - Date.parse(right.workflow.created_at)
        || left.key.localeCompare(right.key));
      setRequests(pending);
      const hidden = deferred();
      for (const key of Object.keys(hidden)) if (hidden[key] <= Date.now()) delete hidden[key];
      localStorage.setItem(DEFER_KEY, JSON.stringify(hidden));
      setSelected((current) => {
        if (current && pending.some((item) => item.key === current.key)) return current;
        return pending.find((item) => !hidden[item.key]) ?? null;
      });
    } catch (failure) {
      if (!(failure instanceof DOMException && failure.name === "AbortError")) setError(failure instanceof Error ? failure.message : "Approvals are temporarily unavailable.");
    } finally { refreshing.current = false; }
  }, []);

  React.useEffect(() => {
    const controller = new AbortController();
    const initial = window.setTimeout(() => {
      void listExecutionTools(controller.signal).then(setTools).catch(() => {});
      void getGoals().then((goals) => setGoalTitles(Object.fromEntries(goals.map((goal) => [goal.id, goal.title])))).catch(() => {});
    }, 0);
    return () => { controller.abort(); window.clearTimeout(initial); };
  }, []);

  React.useEffect(() => {
    const controller = new AbortController();
    const initial = window.setTimeout(() => void refresh(controller.signal), 0);
    const timer = window.setInterval(() => void refresh(controller.signal), 20_000);
    const visibility = () => { if (document.visibilityState === "visible") void refresh(controller.signal); };
    window.addEventListener("focus", visibility);
    document.addEventListener("visibilitychange", visibility);
    return () => { controller.abort(); window.clearTimeout(initial); window.clearInterval(timer); window.removeEventListener("focus", visibility); document.removeEventListener("visibilitychange", visibility); };
  }, [refresh]);

  React.useEffect(() => {
    if (!selected) {
      const target = returnFocusRef.current;
      returnFocusRef.current = null;
      if (target?.isConnected) target.focus();
      else approvalButtonRef.current?.focus();
      return;
    }
    if (!returnFocusRef.current) {
      const active = document.activeElement;
      returnFocusRef.current = active instanceof HTMLElement && active !== document.body
        ? active : approvalButtonRef.current;
    }
    const firstFocusable = dialogRef.current?.querySelector<HTMLElement>("button:not(:disabled), a[href], [tabindex]:not([tabindex='-1'])");
    firstFocusable?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") { deferRequest(selected.key); setSelected(null); return; }
      if (event.key === "Tab" && dialogRef.current) {
        const controls = Array.from(dialogRef.current.querySelectorAll<HTMLElement>("button:not(:disabled), a[href], [tabindex]:not([tabindex='-1'])"));
        if (!controls.length) return;
        const first = controls[0], last = controls[controls.length - 1];
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [selected]);

  async function decide(decision: "approve" | "reject" | "defer") {
    if (!selected || busy) return;
    if (decision === "defer") {
      deferRequest(selected.key);
      setSelected(null); return;
    }
    setBusy(true); setError("");
    try {
      if (selected.kind === "plan") await transitionToolWorkflow(selected.workflow, decision === "approve" ? "approve" : "reject");
      else if (selected.action) await transitionWorkflowAction(selected.action, decision === "approve" ? "confirm" : "revoke");
      setSelected(null);
      await refresh();
    } catch (failure) { setError(failure instanceof Error ? failure.message : "The decision could not be saved."); }
    finally { setBusy(false); }
  }

  const current = selected;
  return <>
    <button ref={approvalButtonRef} type="button" aria-label={`Approvals${pendingCount ? `, ${pendingCount} pending` : ""}`} title="Approvals" onClick={() => setDrawer((open) => !open)} className="aura-focus relative inline-flex size-10 items-center justify-center rounded-xl text-slate-600 transition hover:bg-white/60 dark:text-slate-300 dark:hover:bg-white/10">
      <Bell className="size-5" aria-hidden="true" />{pendingCount > 0 && <span className="absolute -right-0.5 -top-0.5 grid min-h-5 min-w-5 place-items-center rounded-full bg-rose-600 px-1 text-[10px] font-bold text-white">{pendingCount > 9 ? "9+" : pendingCount}</span>}
    </button>
    {drawer && <div className="aura-glass-elevated absolute right-4 top-16 z-40 w-[min(24rem,calc(100vw-2rem))] rounded-2xl p-4" role="region" aria-label="Approval inbox">
      <div className="flex items-center justify-between"><h2 className="font-semibold">Approval inbox</h2><button className="aura-focus rounded-lg p-1" onClick={() => setDrawer(false)} aria-label="Close approvals"><X className="size-4" /></button></div>
      {error && <p role="alert" className="mt-2 text-sm text-rose-700 dark:text-rose-300">{error}</p>}
      {requests.length === 0 ? <p className="mt-3 text-sm text-slate-600 dark:text-slate-300">{pendingCount ? "Pending requests are still loading. Refresh shortly." : "No pending approvals."}</p> : <><ul className="mt-3 divide-y divide-slate-200/70 dark:divide-white/10">{requests.map((item) => <li key={item.key} className="py-3"><p className="text-sm font-medium">{item.workflow.goal_id ? goalTitles[item.workflow.goal_id] ?? `Goal ${item.workflow.goal_id}` : item.action?.effect || "Plan review required"}</p><p className="mt-1 text-xs text-slate-500">{item.kind === "plan" ? "Plan approval" : `${item.action?.provider} · ${item.action?.operation}`}</p><div className="mt-2 flex items-center gap-3"><button className="text-sm font-semibold text-teal-800 underline dark:text-teal-200" onClick={() => { const active = document.activeElement; returnFocusRef.current = active instanceof HTMLElement ? active : approvalButtonRef.current; setSelected(item); setDrawer(false); }}>Review request</button>{item.workflow.goal_id && <Link className="inline-flex items-center gap-1 text-xs text-slate-500 underline" href={`/goals/${item.workflow.goal_id}`}>Open goal <ExternalLink className="size-3" /></Link>}</div></li>)}</ul>{pendingCount > requests.length && <p className="mt-3 text-xs text-slate-500">Showing {requests.length} of {pendingCount} pending requests.</p>}</>}
    </div>}
    {current && <div className="fixed inset-0 z-[100] grid place-items-center bg-slate-950/55 p-4 backdrop-blur-[3px]" onMouseDown={(event) => { if (event.target === event.currentTarget) { deferRequest(current.key); setSelected(null); } }}>
      <section ref={dialogRef} role="dialog" aria-modal="true" aria-labelledby="approval-title" aria-describedby="approval-description" className="aura-glass-elevated w-full max-w-2xl rounded-[26px] p-5 sm:p-7">
        <div className="flex items-start justify-between gap-4"><div className="flex items-start gap-3"><span className="grid size-11 shrink-0 place-items-center rounded-2xl bg-amber-100 text-amber-800 dark:bg-amber-300/15 dark:text-amber-200"><ShieldAlert className="size-5" /></span><div><p className="text-xs font-semibold uppercase tracking-[.14em] text-amber-800 dark:text-amber-200">Authorization required</p><h2 id="approval-title" className="mt-1 text-xl font-semibold">{current.kind === "plan" ? "Review execution plan" : "Review action request"}</h2></div></div><button className="aura-focus rounded-xl p-2" aria-label="Review later" title="Review later" onClick={() => { deferRequest(current.key); setSelected(null); }}><X className="size-5" /></button></div>
        <div id="approval-description" className="mt-5 rounded-2xl bg-white/55 p-4 dark:bg-slate-950/30">
          <p className="text-xs text-slate-500">Goal</p><p className="mt-1 font-semibold">{current.workflow.goal_id ? goalTitles[current.workflow.goal_id] ?? `Goal ${current.workflow.goal_id}` : current.action?.effect || "Unlinked request"}</p>
          <p className="mt-4 text-xs text-slate-500">{current.kind === "plan" ? "Proposed outcome" : "Requested action"}</p><p className="mt-1 text-sm">{current.action?.effect || current.workflow.result.tool_plan?.proposal.steps.map((step) => step.expected_outcome).join(" → ") || "AURA proposes a validated, bounded workflow."}</p>
          {current.kind === "plan" && <ol className="mt-3 space-y-2">{current.workflow.result.tool_plan?.proposal.steps.map((step, index) => { const tool = tools.find((item) => item.id === step.primary.tool); return <li key={step.key} className="flex items-start gap-2 text-sm"><span className="grid size-5 shrink-0 place-items-center rounded-full bg-teal-700 text-xs font-semibold text-white dark:bg-teal-300 dark:text-slate-950">{index + 1}</span><span>{step.expected_outcome} <span className="text-xs text-slate-500">· {tool?.description ?? step.primary.tool}{step.depends_on.length ? ` · after ${step.depends_on.join(", ")}` : ""}</span></span></li>;})}</ol>}
          <details className="mt-4"><summary className="aura-focus cursor-pointer text-sm font-medium">Permission and technical details</summary><div className="mt-2 grid gap-2 text-xs text-slate-600 dark:text-slate-300"><p>Mode: {current.workflow.result.tool_plan?.mode ?? "manual"} · Approval applies only to this {current.kind} request.</p>{current.workflow.result.tool_plan?.proposal.steps.map((step) => {const tool=tools.find((item)=>item.id===step.primary.tool);const resource=typeof step.primary.arguments.path==="string"?step.primary.arguments.path:null;return <p key={`${step.key}-scope`}>{step.primary.tool}: {tool?.permission??"permission metadata unavailable"} · {tool?.risk??"risk metadata unavailable"} risk{resource?` · Resource: ${resource}`:""}{/^(google\.|http\.|browser\.submit)/.test(step.primary.tool)?" · This action may transfer data to an external provider.":""}</p>;})}{current.action && <p>Provider: {current.action.provider} · Operation: {current.action.operation} · Due: {new Date(current.action.due_at).toLocaleString()}</p>}<p>Configured spend budget: {current.workflow.result.tool_plan?.budget.spending_cents===0?"0 cents":"see workflow budget"}; this does not establish third-party charges. Expiration: {current.action ? new Date(current.action.expires_at).toLocaleString() : "Current workflow authorization policy"}</p></div></details>
        </div>
        {error && <p role="alert" className="mt-3 text-sm text-rose-700 dark:text-rose-300">{error}</p>}
        <div className="mt-5 flex flex-wrap items-center justify-between gap-3"><button type="button" disabled={busy} onClick={() => void decide("defer")} className="aura-focus inline-flex items-center gap-2 rounded-xl px-3 py-2 text-sm font-medium text-slate-600 hover:bg-white/60 disabled:opacity-50 dark:text-slate-300"><Clock3 className="size-4" />Review later</button><div className="flex flex-wrap gap-2"><button type="button" disabled={busy} onClick={() => void decide("reject")} className="aura-focus rounded-xl border border-rose-300/70 px-4 py-2.5 text-sm font-semibold text-rose-800 hover:bg-rose-50 disabled:opacity-50 dark:text-rose-200 dark:hover:bg-rose-950/40">Reject</button><button type="button" disabled={busy} onClick={() => void decide("approve")} className="aura-focus inline-flex items-center gap-2 rounded-xl bg-teal-800 px-4 py-2.5 text-sm font-semibold text-white hover:bg-teal-900 disabled:opacity-50 dark:bg-teal-300 dark:text-slate-950 dark:hover:bg-teal-200">{busy ? "Saving…" : current.kind === "plan" ? "Approve plan" : "Approve once"}<Check className="size-4" /></button></div></div>
      </section>
    </div>}
  </>;
}
