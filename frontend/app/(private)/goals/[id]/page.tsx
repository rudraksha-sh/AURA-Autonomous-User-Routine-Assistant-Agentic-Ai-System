"use client";

import * as React from "react";
import Link from "next/link";
import { ArrowLeft, Save } from "lucide-react";
import { useParams, useRouter } from "next/navigation";

import { Header } from "@/components/layout/Header";
import { Sidebar } from "@/components/layout/Sidebar";
import { getGoal, retryGoalPlan, updateGoal } from "@/services/goals";
import { getGoalTasks, updateTask } from "@/services/tasks";
import type { Task } from "@/types/task";
import { ExecutionDashboard } from "@/components/workflows/ExecutionDashboard";
import type { Goal } from "@/types/goal";

export default function GoalDetailPage() {
  const params = useParams();
  const router = useRouter();

  const goalId = Number(params.id);

  const [goal, setGoal] = React.useState<Goal | null>(null);
  const [title, setTitle] = React.useState("");
  const [description, setDescription] = React.useState("");
  const [priority, setPriority] = React.useState("medium");
  const [status, setStatus] = React.useState("active");
  const [deadline, setDeadline] = React.useState("");

  const [isLoading, setIsLoading] = React.useState(true);
  const [isSaving, setIsSaving] = React.useState(false);
  const [isRetryingPlan, setIsRetryingPlan] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [success, setSuccess] = React.useState(false);
  const [tasks, setTasks] = React.useState<Task[]>([]);
  const [taskError, setTaskError] = React.useState<string | null>(null);

  React.useEffect(() => {
    let isMounted = true;

    async function loadGoal() {
      if (!Number.isInteger(goalId) || goalId <= 0) {
        setError("Invalid goal.");
        setIsLoading(false);
        return;
      }

      try {
        const data = await getGoal(goalId);

        if (isMounted) {
          setGoal(data);
          setTitle(data.title);
          setDescription(data.description ?? "");
          setPriority(data.priority);
          setStatus(data.status);
          setDeadline(
            data.deadline ? data.deadline.slice(0, 16) : ""
          );
        }
      } catch (err) {
        if (isMounted) {
          setError(
            err instanceof Error ? err.message : "Unable to load goal."
          );
        }
      } finally {
        if (isMounted) {
          setIsLoading(false);
        }
      }
    }

    loadGoal();

    return () => {
      isMounted = false;
    };
  }, [goalId]);

  React.useEffect(() => {
    let active = true;
    const refresh = () => Promise.all([getGoalTasks(goalId), getGoal(goalId)]).then(([items, currentGoal]) => {
      if (active) {
        setTasks(items);
        setGoal(currentGoal);
        if (document.activeElement?.id !== "goal-status") setStatus(currentGoal.status);
        setTaskError(null);
      }
    }).catch((err: unknown) => {
      if (active) setTaskError(err instanceof Error ? err.message : "Unable to load goal tasks.");
    });
    void refresh();
    const timer = window.setInterval(() => { if (document.visibilityState === "visible") void refresh(); }, 3000);
    return () => { active = false; window.clearInterval(timer); };
  }, [goalId]);

  async function handleSave(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();

    if (!goal) {
      return;
    }

    try {
      setIsSaving(true);
      setError(null);
      setSuccess(false);

      const updatedGoal = await updateGoal(goal.id, {
        title: title.trim(),
        description: description.trim() || null,
        priority,
        status,
        deadline: deadline
          ? new Date(deadline).toISOString()
          : null,
      });

      setGoal(updatedGoal);
      setSuccess(true);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Unable to update goal."
      );
    } finally {
      setIsSaving(false);
    }
  }

  async function completeHumanTask(task: Task) {
    try {
      const updated = await updateTask(task.id, { status: "completed" });
      setTasks((current) => current.map((item) => item.id === updated.id ? updated : item));
    } catch (err) {
      setTaskError(err instanceof Error ? err.message : "Unable to update task.");
    }
  }

  async function retryPlanning() {
    if (!goal || isRetryingPlan) return;
    setIsRetryingPlan(true);
    setError(null);
    try {
      const saved = await updateGoal(goal.id, {
        title: title.trim(), description: description.trim() || null, priority,
        deadline: deadline ? new Date(deadline).toISOString() : null,
      });
      const queued = await retryGoalPlan(goal.id, { idempotency_key: crypto.randomUUID() });
      setGoal(queued);
      setTitle(saved.title);
      setDescription(saved.description ?? "");
      setSuccess(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to retry planning.");
    } finally {
      setIsRetryingPlan(false);
    }
  }

  if (isLoading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50">
        <p className="text-sm text-slate-500">
          Loading goal...
        </p>
      </div>
    );
  }

  if (error || !goal) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 px-4">
        <div className="rounded-2xl border border-slate-200 bg-white p-6 text-center shadow-sm">
          <h2 className="text-lg font-semibold text-slate-900">
            Unable to load goal
          </h2>

          <p className="mt-2 text-sm text-slate-500">
            {error ?? "Goal not found."}
          </p>

          <Link
            href="/goals"
            className="mt-5 inline-flex rounded-xl bg-slate-900 px-4 py-2.5 text-sm font-medium text-white hover:bg-slate-800"
          >
            Back to goals
          </Link>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-slate-50 md:flex">
      <Sidebar />

      <div className="min-w-0 flex-1">
        <Header userName="User" title="Edit goal" />

        <main className="mx-auto w-full max-w-4xl px-4 py-8 sm:px-6 sm:py-10 md:px-8">
          <Link
            href="/goals"
            className="inline-flex items-center gap-2 rounded-lg text-sm font-medium text-slate-500 hover:text-slate-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-slate-900 focus-visible:ring-offset-2"
          >
            <ArrowLeft className="size-4" />
            Back to goals
          </Link>

          <div className="mt-6">
            <h1 className="text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">
              Edit goal
            </h1>

            <p className="mt-2 text-sm text-slate-500">
              Update the details AURA uses to manage this goal.
            </p>
            <p className="mt-2 text-sm text-slate-700" role="status">
              Lifecycle status: <span className="font-semibold">{goal.status.replaceAll("_", " ")}</span>
              {" · "}updated {new Date(goal.updated_at).toLocaleString()}
            </p>
          </div>

          {error && (
            <div
              role="alert"
              className="mt-6 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700"
            >
              {error}
            </div>
          )}

          {success && (
            <div
              role="status"
              className="mt-6 rounded-xl border border-green-200 bg-green-50 px-4 py-3 text-sm text-green-700"
            >
              Goal updated successfully.
            </div>
          )}

          {goal.execution_error_code && <div role="status" className="mt-6 rounded-2xl border border-amber-200/80 bg-amber-50/90 px-4 py-4 text-sm text-amber-950 shadow-sm dark:border-amber-300/20 dark:bg-amber-950/50 dark:text-amber-100"><p className="font-semibold">{goal.execution_error_code === "clarification_required" ? "More information is needed" : goal.execution_error_code === "unsupported_goal" ? "This goal needs another capability" : "Planning needs attention"}</p><p className="mt-1">{goal.execution_message ?? "Review the goal details below. No actions were dispatched."}</p>{goal.status !== "completed" && goal.status !== "archived" && <button type="button" disabled={isRetryingPlan || isSaving} onClick={() => void retryPlanning()} className="aura-focus mt-3 rounded-xl bg-amber-900 px-4 py-2 font-semibold text-white disabled:opacity-50 dark:bg-amber-200 dark:text-slate-950">{isRetryingPlan ? "Saving details and retrying…" : "Save details and retry planning"}</button>}</div>}

          <form
            onSubmit={handleSave}
            className="mt-8 space-y-6 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm sm:p-8"
          >
            <div>
              <label
                htmlFor="goal-title"
                className="text-sm font-medium text-slate-700"
              >
                Title
              </label>

              <input
                id="goal-title"
                value={title}
                onChange={(event) => setTitle(event.target.value)}
                maxLength={255}
                required
                className="mt-2 w-full rounded-xl border border-slate-300 px-4 py-3 text-sm outline-none transition focus:border-slate-500 focus:ring-2 focus:ring-slate-200"
              />
            </div>

            <div>
              <label
                htmlFor="goal-description"
                className="text-sm font-medium text-slate-700"
              >
                Description
              </label>

              <textarea
                id="goal-description"
                value={description}
                onChange={(event) => setDescription(event.target.value)}
                rows={5}
                className="mt-2 w-full resize-none rounded-xl border border-slate-300 px-4 py-3 text-sm outline-none transition focus:border-slate-500 focus:ring-2 focus:ring-slate-200"
              />
            </div>

            <div className="grid gap-6 sm:grid-cols-3">
              <div>
                <label
                  htmlFor="goal-priority"
                  className="text-sm font-medium text-slate-700"
                >
                  Priority
                </label>

                <select
                  id="goal-priority"
                  value={priority}
                  onChange={(event) => setPriority(event.target.value)}
                  className="mt-2 w-full rounded-xl border border-slate-300 bg-white px-4 py-3 text-sm outline-none focus:border-slate-500 focus:ring-2 focus:ring-slate-200"
                >
                  <option value="low">Low</option>
                  <option value="medium">Medium</option>
                  <option value="high">High</option>
                </select>
              </div>

              <div>
                <label
                  htmlFor="goal-status"
                  className="text-sm font-medium text-slate-700"
                >
                  Status
                </label>

                <select
                  id="goal-status"
                  value={status}
                  onChange={(event) => setStatus(event.target.value)}
                  className="mt-2 w-full rounded-xl border border-slate-300 bg-white px-4 py-3 text-sm outline-none focus:border-slate-500 focus:ring-2 focus:ring-slate-200"
                >
                  <option value="active">Active</option>
                  <option value="completed">Completed</option>
                  <option value="archived">Archived</option>
                </select>
              </div>

              <div>
                <label
                  htmlFor="goal-deadline"
                  className="text-sm font-medium text-slate-700"
                >
                  Deadline
                </label>

                <input
                  id="goal-deadline"
                  type="datetime-local"
                  value={deadline}
                  onChange={(event) => setDeadline(event.target.value)}
                  className="mt-2 w-full rounded-xl border border-slate-300 px-4 py-3 text-sm outline-none focus:border-slate-500 focus:ring-2 focus:ring-slate-200"
                />
              </div>
            </div>

            <div className="flex justify-end">
              <button
                type="submit"
                disabled={isSaving || !title.trim()}
                className="inline-flex items-center gap-2 rounded-xl bg-slate-900 px-5 py-3 text-sm font-medium text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
              >
                <Save className="size-4" />
                {isSaving ? "Saving..." : "Save changes"}
              </button>
            </div>
          </form>

          <section className="mt-8 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm" aria-labelledby="goal-task-title">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div><h2 id="goal-task-title" className="text-xl font-semibold text-slate-900">Goal tasks</h2>
                <p className="mt-1 text-sm text-slate-600">Human tasks remain open until you complete them. Tool tasks are completed only after independent verification.</p></div>
              {tasks.length > 0 && <span className="rounded-full bg-slate-100 px-3 py-1 text-sm text-slate-700">{tasks.filter((task) => task.status === "completed").length}/{tasks.length} complete</span>}
            </div>
            {taskError && <p role="alert" className="mt-3 text-sm text-rose-700">{taskError}</p>}
            {tasks.length === 0 ? <p className="mt-4 text-sm text-slate-500">Proposed tasks are shown in the workflow preview. Persisted task tracking begins after plan approval.</p> :
              <ol className="mt-4 grid gap-3">{tasks.map((task) => {
                const classification = task.notes?.match(/classification=([a-z_]+)/)?.[1] ?? "human_required";
                return <li key={task.id} className="rounded-xl border border-slate-200 p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2"><h3 className="font-medium text-slate-900">{task.title}</h3><span className="rounded-full bg-slate-100 px-2 py-1 text-xs text-slate-700">{task.status.replaceAll("_", " ")} · {classification.replaceAll("_", " ")}</span></div>
                  {task.description && <p className="mt-2 text-sm text-slate-600">{task.description}</p>}
                  {task.scheduled_at && <p className="mt-1 text-xs text-slate-500">Scheduled: {new Date(task.scheduled_at).toLocaleString()}</p>}
                  {task.deadline && <p className="mt-1 text-xs text-slate-500">Deadline: {new Date(task.deadline).toLocaleString()}</p>}
                  {classification === "human_required" && task.status !== "completed" && <button type="button" onClick={() => void completeHumanTask(task)} className="mt-3 rounded-lg border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-800 hover:bg-slate-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-600">Mark complete</button>}
                </li>;
              })}</ol>}
          </section>

          <section className="mt-8" aria-label="Goal execution workflow">
            <ExecutionDashboard embedded goalId={goal.id} initialWorkflowId={goal.execution_workflow_id ?? undefined} />
          </section>

          <section className="mt-8 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            <h2 className="text-sm font-semibold text-slate-900">
              Goal information
            </h2>

            <dl className="mt-4 grid gap-4 text-sm sm:grid-cols-2">
              <div>
                <dt className="text-slate-500">Goal ID</dt>
                <dd className="mt-1 font-medium text-slate-900">
                  {goal.id}
                </dd>
              </div>

              <div>
                <dt className="text-slate-500">Created</dt>
                <dd className="mt-1 font-medium text-slate-900">
                  {new Date(goal.created_at).toLocaleString()}
                </dd>
              </div>

              <div>
                <dt className="text-slate-500">Last updated</dt>
                <dd className="mt-1 font-medium text-slate-900">
                  {new Date(goal.updated_at).toLocaleString()}
                </dd>
              </div>
            </dl>
          </section>

          <div className="mt-8">
            <button
              type="button"
              onClick={() => router.push("/goals")}
              className="text-sm font-medium text-slate-500 hover:text-slate-900"
            >
              Return to all goals
            </button>
          </div>
        </main>
      </div>
    </div>
  );
}
