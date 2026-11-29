"use client";

import * as React from "react";
import { Check, ShieldAlert, X } from "lucide-react";
import { Header } from "@/components/layout/Header";
import { Sidebar } from "@/components/layout/Sidebar";
import { listToolWorkflows, listWorkflowActions, transitionToolWorkflow, transitionWorkflowAction, type ToolWorkflow, type WorkflowAction } from "@/services/execution";

type Item = { key: string; workflow: ToolWorkflow; action?: WorkflowAction };

export default function ApprovalsPage() {
  const [items, setItems] = React.useState<Item[]>([]);
  const [loading, setLoading] = React.useState(true);
  const [busy, setBusy] = React.useState("");
  const [error, setError] = React.useState("");
  const [reload, setReload] = React.useState(0);
  React.useEffect(() => {
    const controller = new AbortController(); let active = true;
    const load = async () => {
      try {
        const runs = await listToolWorkflows(controller.signal);
        const candidates = runs.filter((run) => ["awaiting_approval", "approved", "running"].includes(run.status)).slice(0, 24);
        const actionSets = await Promise.all(candidates.map((run) => listWorkflowActions(run.id, controller.signal).catch(() => [])));
        const next: Item[] = [];
        candidates.forEach((workflow, index) => {
          if (workflow.status === "awaiting_approval" && workflow.result.tool_plan) next.push({ key: `plan:${workflow.id}`, workflow });
          for (const action of actionSets[index] || []) if (action.state === "preview" && action.consent === "off") next.push({ key: `action:${action.id}`, workflow, action });
        });
        if (active) { setItems(next); setError(""); }
      } catch (failure) { if (active && !(failure instanceof DOMException && failure.name === "AbortError")) setError(failure instanceof Error ? failure.message : "Approval requests are unavailable."); }
      finally { if (active) setLoading(false); }
    };
    void load(); const interval = window.setInterval(() => void load(), 20_000);
    return () => { active = false; controller.abort(); window.clearInterval(interval); };
  }, [reload]);

  async function decide(item: Item, approve: boolean) {
    setBusy(item.key); setError("");
    try {
      if (item.action) await transitionWorkflowAction(item.action, approve ? "confirm" : "revoke");
      else await transitionToolWorkflow(item.workflow, approve ? "approve" : "reject");
      setReload((value) => value + 1);
    } catch (failure) { setError(failure instanceof Error ? failure.message : "The decision could not be saved."); }
    finally { setBusy(""); }
  }

  return <div className="flex min-h-screen flex-col md:flex-row"><Sidebar/><div className="min-w-0 flex-1"><Header userName="Workspace" title="Approvals"/><main className="mx-auto w-full max-w-[1440px] p-4 sm:p-6 lg:p-8"><div className="mb-6 flex flex-wrap items-end justify-between gap-4"><div><p className="text-xs font-semibold uppercase tracking-[.16em] text-amber-800 dark:text-amber-200">Governance inbox</p><h1 className="mt-1 text-3xl font-semibold tracking-tight">Approval requests</h1><p className="mt-2 text-sm text-slate-600 dark:text-slate-300">A decision applies only to the displayed plan or action. It does not grant future blanket access.</p></div><span className="rounded-full bg-white/60 px-3 py-1.5 text-sm font-medium ring-1 ring-slate-900/5 dark:bg-slate-900/50 dark:ring-white/10">{items.length} pending</span></div>{error&&<p role="alert" className="mb-4 rounded-xl bg-rose-50 p-3 text-sm text-rose-800 dark:bg-rose-950/50 dark:text-rose-200">{error}</p>}{loading?<p role="status" className="text-sm text-slate-500">Loading requests…</p>:items.length===0?<section className="aura-glass rounded-[24px] p-8 text-center"><Check className="mx-auto size-8 text-emerald-700 dark:text-emerald-300"/><h2 className="mt-3 font-semibold">No pending decisions</h2><p className="mt-1 text-sm text-slate-600 dark:text-slate-300">New requests will appear here and in the global approval bell.</p></section>:<ul className="grid gap-4 lg:grid-cols-2">{items.map((item)=><li key={item.key} className="aura-glass rounded-[22px] p-5"><div className="flex items-start gap-3"><span className="grid size-10 shrink-0 place-items-center rounded-2xl bg-amber-100 text-amber-800 dark:bg-amber-300/15 dark:text-amber-200"><ShieldAlert className="size-5"/></span><div className="min-w-0 flex-1"><p className="text-xs font-semibold uppercase tracking-wide text-amber-800 dark:text-amber-200">{item.action?"Individual action":"Plan approval"}</p><h2 className="mt-1 font-semibold">{item.workflow.result.tool_plan?.interpretation?.objective as string || `Goal ${item.workflow.goal_id??"unlinked"}`}</h2><p className="mt-2 text-sm leading-5 text-slate-600 dark:text-slate-300">{item.action?.effect || item.workflow.result.tool_plan?.proposal.steps.map((step)=>step.expected_outcome).join(" · ")}</p><p className="mt-2 text-xs text-slate-500">{item.action?`${item.action.provider} · ${item.action.operation} · due ${new Date(item.action.due_at).toLocaleString()}`:`${item.workflow.result.tool_plan?.mode??"manual"} · ${item.workflow.result.tool_plan?.proposal.steps.length??0} proposed actions`}</p><details className="mt-3"><summary className="aura-focus cursor-pointer text-xs font-medium">Review scope and dependencies</summary><ol className="mt-2 space-y-2 text-xs text-slate-600 dark:text-slate-300">{item.workflow.result.tool_plan?.proposal.steps.map((step)=><li key={step.key}><strong>{step.expected_outcome}</strong><span className="ml-2 text-slate-500">{step.primary.tool}{step.depends_on.length?` · depends on ${step.depends_on.join(", ")}`:""}</span></li>)}</ol></details><div className="mt-4 flex items-center justify-end gap-2"><button disabled={busy===item.key} onClick={()=>void decide(item,false)} className="aura-focus inline-flex items-center gap-1 rounded-xl border border-rose-300/70 px-3 py-2 text-sm font-semibold text-rose-800 hover:bg-rose-50 disabled:opacity-50 dark:text-rose-200 dark:hover:bg-rose-950/30"><X className="size-4"/>Reject</button><button disabled={busy===item.key} onClick={()=>void decide(item,true)} className="aura-focus inline-flex items-center gap-1 rounded-xl bg-teal-800 px-3 py-2 text-sm font-semibold text-white hover:bg-teal-900 disabled:opacity-50 dark:bg-teal-300 dark:text-slate-950"><Check className="size-4"/>{busy===item.key?"Saving…":item.action?"Approve once":"Approve plan"}</button></div></div></div></li>)}</ul>}</main></div></div>;
}
