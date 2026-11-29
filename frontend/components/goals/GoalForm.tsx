
"use client";

import * as React from "react";
import { Plus } from "lucide-react";

type GoalFormProps = {
  onSubmit: (data: {
    title: string;
    description: string | null;
    priority: string;
    continue_without_asking: boolean;
    idempotency_key: string;
    execution_mode: "manual" | "semi_autonomous" | "bounded_autonomous";
    tool_requirements: Record<string, unknown>;
    schedule_at: string | null;
  }) => Promise<void>;
  isSubmitting: boolean;
};

export function GoalForm({
  onSubmit,
  isSubmitting,
}: GoalFormProps) {
  const [title, setTitle] = React.useState("");
  const [titleError, setTitleError] = React.useState<string | null>(null);
  const [description, setDescription] = React.useState("");
  const [priority, setPriority] = React.useState("medium");
  const [continueWithoutAsking, setContinueWithoutAsking] =
    React.useState(false);
  const [executionMode, setExecutionMode] = React.useState<"manual" | "semi_autonomous" | "bounded_autonomous">("manual");
  const [requirementsText, setRequirementsText] = React.useState("{}");
  const [scheduleAt, setScheduleAt] = React.useState("");
  const idempotencyKey = React.useRef<string | null>(null);

  React.useEffect(() => {
    const intent = new URLSearchParams(window.location.search).get("intent");
    if (!intent) return;
    const frame = window.requestAnimationFrame(() => {
      setDescription((current) => current || intent.slice(0, 4000));
    });
    window.history.replaceState(null, "", window.location.pathname);
    return () => window.cancelAnimationFrame(frame);
  }, []);

  async function handleSubmit(
    event: React.FormEvent<HTMLFormElement>
  ) {
    event.preventDefault();

    if (!title.trim()) {
      setTitleError("Enter a goal title.");
      return;
    }

    try {
      let toolRequirements: unknown = {};
      if (continueWithoutAsking) {
        try { toolRequirements = JSON.parse(requirementsText); }
        catch { setTitleError("Execution inputs must be valid JSON."); return; }
        if (!toolRequirements || typeof toolRequirements !== "object" || Array.isArray(toolRequirements)) {
          setTitleError("Execution inputs must be a JSON object."); return;
        }
      }
      idempotencyKey.current ??= crypto.randomUUID();
      await onSubmit({
        title: title.trim(),
        description: description.trim() || null,
        priority,
        continue_without_asking: continueWithoutAsking,
        idempotency_key: idempotencyKey.current,
        execution_mode: executionMode,
        tool_requirements: toolRequirements as Record<string, unknown>,
        schedule_at: scheduleAt ? new Date(scheduleAt).toISOString() : null,
      });
    } catch {
      // Keep entered values available if goal creation fails.
      return;
    }

    setTitle("");
    setTitleError(null);
    setDescription("");
    setPriority("medium");
    setContinueWithoutAsking(false);
    setExecutionMode("manual");
    setRequirementsText("{}");
    setScheduleAt("");
    idempotencyKey.current = null;
  }

  return (
    <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
      <div className="flex items-center gap-2">
        <Plus className="size-5 text-slate-700" />
        <h2 className="text-lg font-semibold text-slate-900">
          Create a goal
        </h2>
      </div>

      <form onSubmit={handleSubmit} className="mt-5 space-y-4">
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
            onChange={(event) => {
              idempotencyKey.current = null;
              setTitle(event.target.value);
              if (event.target.value.trim()) setTitleError(null);
            }}
            placeholder="e.g. Prepare for machine learning exam"
            maxLength={255}
            required
            aria-invalid={titleError ? "true" : "false"}
            aria-describedby={titleError ? "goal-title-error" : undefined}
            className="mt-2 w-full rounded-xl border border-slate-300 px-4 py-3 text-sm outline-none transition focus:border-slate-500 focus:ring-2 focus:ring-slate-200"
          />

          {titleError && (
            <p
              id="goal-title-error"
              role="alert"
              className="mt-2 text-sm text-rose-600"
            >
              {titleError}
            </p>
          )}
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
            onChange={(event) => { idempotencyKey.current = null; setDescription(event.target.value); }}
            placeholder="Describe what you want to accomplish..."
            rows={3}
            className="mt-2 w-full resize-none rounded-xl border border-slate-300 px-4 py-3 text-sm outline-none transition focus:border-slate-500 focus:ring-2 focus:ring-slate-200"
          />
        </div>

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
            onChange={(event) => { idempotencyKey.current = null; setPriority(event.target.value); }}
            className="mt-2 w-full rounded-xl border border-slate-300 bg-white px-4 py-3 text-sm outline-none focus:border-slate-500 focus:ring-2 focus:ring-slate-200 sm:w-48"
          >
            <option value="low">Low</option>
            <option value="medium">Medium</option>
            <option value="high">High</option>
          </select>
        </div>

        <div className="rounded-xl border border-slate-200 bg-slate-50 p-4">
          <label
            htmlFor="continue-without-asking"
            className="flex cursor-pointer items-start gap-3"
          >
            <input
              id="continue-without-asking"
              type="checkbox"
              checked={continueWithoutAsking}
              onChange={(event) => { idempotencyKey.current = null; setContinueWithoutAsking(event.target.checked); }}
              className="mt-1 size-4 shrink-0 rounded border-slate-300 accent-slate-900"
            />

            <span>
              <span className="block text-sm font-semibold text-slate-900">
                Automatically plan, schedule and execute this goal
              </span>
              <span className="mt-1 block text-sm leading-5 text-slate-600">
                AURA will divide your goal into tasks, generate a workflow, schedule activities and execute eligible actions according to your permissions.
              </span>
            </span>
          </label>
          {continueWithoutAsking && <div className="mt-4 grid gap-4 border-t border-slate-200 pt-4">
            <label className="grid gap-1 text-sm font-medium" htmlFor="goal-execution-mode">Execution mode
              <select id="goal-execution-mode" value={executionMode} onChange={(event) => { idempotencyKey.current = null; setExecutionMode(event.target.value as typeof executionMode); }} className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm sm:max-w-md">
                <option value="manual">Manual · approve each action</option>
                <option value="semi_autonomous">Semi-autonomous · low-risk actions within a grant</option>
                <option value="bounded_autonomous">Bounded autonomous · this approved plan and budget</option>
              </select>
            </label>
            <label className="grid gap-1 text-sm font-medium" htmlFor="goal-schedule-at">Optional start time
              <input id="goal-schedule-at" type="datetime-local" step="1" value={scheduleAt} onChange={(event) => { idempotencyKey.current = null; setScheduleAt(event.target.value); }} className="w-full rounded-xl border border-slate-300 px-3 py-2 text-sm sm:max-w-md" />
              <span className="text-xs font-normal text-slate-600">Future-dated actions remain queued until their scheduled time and still require authorization.</span>
            </label>
            <details>
              <summary className="cursor-pointer text-sm font-medium">Structured inputs (JSON, optional)</summary>
              <label className="mt-2 grid gap-1 text-sm font-normal" htmlFor="goal-tool-requirements">Provide values or source details required by registered tools
                <textarea id="goal-tool-requirements" value={requirementsText} onChange={(event) => { idempotencyKey.current = null; setRequirementsText(event.target.value); setTitleError(null); }} spellCheck={false} className="min-h-24 rounded-xl border border-slate-300 px-3 py-2 font-mono text-sm" />
              </label>
            </details>
          </div>}
        </div>

        <button
          type="submit"
          disabled={isSubmitting}
          className="rounded-xl bg-slate-900 px-5 py-3 text-sm font-medium text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {isSubmitting ? "Creating..." : "Create goal"}
        </button>
      </form>
    </section>
  );
}
