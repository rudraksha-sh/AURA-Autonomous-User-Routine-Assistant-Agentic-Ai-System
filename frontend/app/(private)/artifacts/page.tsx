"use client";

import * as React from "react";
import Link from "next/link";
import { Archive, ArrowDownToLine, Search, X } from "lucide-react";
import { Header } from "@/components/layout/Header";
import { Sidebar } from "@/components/layout/Sidebar";
import { downloadWorkflowArtifact, listToolWorkflows, listWorkflowArtifacts, type ToolWorkflow, type VerifiedArtifact } from "@/services/execution";
import { getGoals } from "@/services/goals";

type Row = { workflow: ToolWorkflow; artifact: VerifiedArtifact; goalTitle: string };
const displayName = (path: string, filename?: string) => {
  if (filename) return filename;
  const name = path.split(/[\\/]/).pop()?.replace(/^run_[a-f\d]{32}_/i, "") || "Deliverable";
  if (/^(values|dataset)\.csv$/i.test(name)) return "Dataset.csv";
  if (/report\.(md|pdf)$/i.test(name)) return `Analysis-report.${name.split(".").pop()?.toLowerCase()}`;
  return name.replace(/[_-]+/g, " ");
};
const previewable = (media: string) => /^(text\/(plain|markdown|csv)|application\/(json|xml))$/i.test(media);

export default function ArtifactsPage() {
  const [rows, setRows] = React.useState<Row[]>([]);
  const [query, setQuery] = React.useState("");
  const [kind, setKind] = React.useState("all");
  const [sort, setSort] = React.useState("newest");
  const [preview, setPreview] = React.useState<{ title: string; content: string } | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState("");
  const [reload, setReload] = React.useState(0);

  React.useEffect(() => {
    const controller = new AbortController(); let active = true;
    void Promise.all([listToolWorkflows(controller.signal), getGoals()]).then(async ([workflows, goals]) => {
      const goalMap = new Map(goals.map((goal) => [goal.id, goal.title]));
      const result = await Promise.all(workflows.filter((run) => run.status === "completed" && run.goal_id !== null).slice(0, 50).map(async (workflow) => ({ workflow, artifacts: await listWorkflowArtifacts(workflow.id, controller.signal).catch(() => []) })));
      const next = result.flatMap(({workflow,artifacts})=>artifacts.map((artifact)=>({workflow,artifact,goalTitle:goalMap.get(workflow.goal_id!)??"Goal deliverable"})));
      if (active) { setRows(next); setError(""); }
    }).catch((failure: unknown)=>{if(active&&!(failure instanceof DOMException&&failure.name==="AbortError"))setError(failure instanceof Error?failure.message:"Artifacts are unavailable.");}).finally(()=>{if(active)setLoading(false);});
    return ()=>{active=false;controller.abort();};
  },[reload]);

  async function download(row: Row) {
    try { const blob=await downloadWorkflowArtifact(row.workflow.id,row.artifact); const url=URL.createObjectURL(blob); const link=document.createElement("a");link.href=url;link.download=displayName(row.artifact.path,row.artifact.filename);link.click();window.setTimeout(()=>URL.revokeObjectURL(url),1000); }
    catch(failure){setError(failure instanceof Error?failure.message:"Download failed.");}
  }
  async function openPreview(row: Row) {
    if(!previewable(row.artifact.media_type))return;
    try {const blob=await downloadWorkflowArtifact(row.workflow.id,row.artifact);setPreview({title:displayName(row.artifact.path,row.artifact.filename),content:await blob.text()});}
    catch(failure){setError(failure instanceof Error?failure.message:"Preview failed.");}
  }
  const filtered=rows.filter(({artifact,goalTitle})=>`${displayName(artifact.path,artifact.filename)} ${goalTitle} ${artifact.media_type}`.toLowerCase().includes(query.toLowerCase())&&(kind==="all"||artifact.media_type.includes(kind))).sort((a,b)=>sort==="oldest"?a.artifact.created_at.localeCompare(b.artifact.created_at):b.artifact.created_at.localeCompare(a.artifact.created_at));
  return <div className="flex min-h-screen flex-col md:flex-row"><Sidebar/><div className="min-w-0 flex-1"><Header userName="Workspace" title="Artifacts"/><main className="mx-auto w-full max-w-[1440px] p-4 sm:p-6 lg:p-8"><div className="mb-6 flex flex-wrap items-end justify-between gap-4"><div><p className="text-xs font-semibold uppercase tracking-[.16em] text-teal-800 dark:text-teal-300">Verified deliverables</p><h1 className="mt-1 text-3xl font-semibold tracking-tight">Artifacts</h1><p className="mt-2 text-sm text-slate-600 dark:text-slate-300">Only tenant-owned artifacts with a verified workflow outcome are listed.</p></div><button onClick={()=>{setLoading(true);setReload((v)=>v+1);}} className="aura-focus rounded-xl bg-white/60 px-4 py-2.5 text-sm font-semibold ring-1 ring-slate-900/5 dark:bg-slate-900/50 dark:ring-white/10">Refresh</button></div><div className="aura-glass mb-5 flex flex-col gap-3 rounded-2xl p-3 sm:flex-row"><label className="flex min-w-0 flex-1 items-center gap-2 rounded-xl bg-white/70 px-3 dark:bg-slate-950/35"><Search className="size-4 text-slate-500"/><span className="sr-only">Search artifacts</span><input value={query} onChange={(e)=>setQuery(e.target.value)} placeholder="Search files or goals" className="aura-focus min-w-0 flex-1 bg-transparent py-2.5 text-sm outline-none"/></label><label className="sr-only" htmlFor="artifact-kind">File type</label><select id="artifact-kind" value={kind} onChange={(e)=>setKind(e.target.value)} className="aura-focus rounded-xl bg-white/70 px-3 py-2.5 text-sm dark:bg-slate-950/35"><option value="all">All file types</option><option value="text/">Text and reports</option><option value="application/pdf">PDF</option><option value="application/vnd">Office documents</option><option value="image/">Screenshots</option></select><label className="sr-only" htmlFor="artifact-sort">Sort artifacts</label><select id="artifact-sort" value={sort} onChange={(e)=>setSort(e.target.value)} className="aura-focus rounded-xl bg-white/70 px-3 py-2.5 text-sm dark:bg-slate-950/35"><option value="newest">Newest first</option><option value="oldest">Oldest first</option></select></div>{error&&<p role="alert" className="mb-4 rounded-xl bg-rose-50 p-3 text-sm text-rose-800 dark:bg-rose-950/50 dark:text-rose-200">{error}</p>}{loading?<p role="status" className="text-sm text-slate-500">Loading verified artifactsâ€¦</p>:filtered.length===0?<section className="aura-glass rounded-[24px] p-10 text-center"><Archive className="mx-auto size-8 text-slate-400"/><h2 className="mt-3 font-semibold">No matching deliverables</h2><p className="mt-1 text-sm text-slate-600 dark:text-slate-300">Verified artifacts from completed workflows appear here.</p></section>:<ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">{filtered.map((row)=><li key={`${row.workflow.id}:${row.artifact.action_id}:${row.artifact.index}`} className="aura-glass rounded-[22px] p-4 sm:p-5"><div className="flex items-start justify-between gap-3"><div className="min-w-0"><span className="inline-flex rounded-lg bg-teal-100/80 px-2 py-1 text-[11px] font-semibold text-teal-900 dark:bg-teal-300/10 dark:text-teal-200">Verified</span><h2 className="mt-3 break-words font-semibold">{displayName(row.artifact.path,row.artifact.filename)}</h2><p className="mt-1 truncate text-xs text-slate-500">{row.goalTitle}</p></div><span className="grid size-10 shrink-0 place-items-center rounded-xl bg-white/75 text-indigo-700 dark:bg-slate-950/40 dark:text-indigo-300"><Archive className="size-5"/></span></div><div className="mt-4 flex flex-wrap gap-x-3 gap-y-1 text-xs text-slate-500"><span>{row.artifact.media_type}</span><span>{row.artifact.size.toLocaleString()} bytes</span><span>{new Date(row.artifact.created_at).toLocaleString()}</span>{row.artifact.version && <span>v{String(row.artifact.version).padStart(2,"0")}</span>}</div><div className="mt-4 flex items-center justify-between"><Link className="aura-focus rounded text-xs font-semibold text-teal-900 underline dark:text-teal-200" href={`/goals/${row.workflow.goal_id}`}>Open goal</Link><div className="flex gap-2">{previewable(row.artifact.media_type)&&<button onClick={()=>void openPreview(row)} className="aura-focus rounded-lg px-2.5 py-2 text-xs font-semibold hover:bg-white/70 dark:hover:bg-white/10">Preview</button>}<button onClick={()=>void download(row)} className="aura-focus inline-flex items-center gap-1 rounded-lg bg-slate-950 px-3 py-2 text-xs font-semibold text-white dark:bg-teal-300 dark:text-slate-950"><ArrowDownToLine className="size-3.5"/>Download</button></div></div><details className="mt-3 text-[11px] text-slate-500"><summary className="aura-focus cursor-pointer rounded">Technical provenance</summary><p className="mt-2 break-all">Workflow {row.workflow.id} · SHA-256 {row.artifact.sha256} · Action {row.artifact.action_id}</p></details></li>)}</ul>}</main></div>{preview&&<div className="fixed inset-0 z-[90] grid place-items-center bg-slate-950/60 p-4" onMouseDown={(e)=>{if(e.target===e.currentTarget)setPreview(null);}}><section role="dialog" aria-modal="true" aria-labelledby="artifact-preview-title" className="aura-glass-elevated flex max-h-[85vh] w-full max-w-3xl flex-col rounded-[24px] p-5"><div className="flex items-center justify-between gap-3"><h2 id="artifact-preview-title" className="font-semibold">{preview.title}</h2><button onClick={()=>setPreview(null)} aria-label="Close preview" className="aura-focus rounded-lg p-2"><X className="size-4"/></button></div><pre className="mt-4 overflow-auto rounded-xl bg-white/80 p-4 text-xs leading-5 dark:bg-slate-950/65">{preview.content}</pre></section></div>}</div>;
}

