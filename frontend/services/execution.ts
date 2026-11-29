import { expireAccessToken, getAccessToken } from "@/services/auth-storage";

export type ExecutionMode = "manual" | "semi_autonomous" | "bounded_autonomous";
export type ExecutionBudget = {
  max_actions: number;
  max_retries: number;
  concurrency: number;
  duration_minutes: number;
  artifact_bytes: number;
  sandbox_cpu_seconds: number;
  sandbox_memory_mib: number;
  spending_cents: 0;
};
export type ExecutionStepPlan = {
  key: string;
  depends_on: string[];
  expected_outcome: string;
  primary: { tool: string; arguments: Record<string, unknown>; bindings: Record<string, unknown>; verification: string };
  fallback?: { tool: string; arguments: Record<string, unknown>; verification: string } | null;
};
export type ToolWorkflow = {
  id: string;
  goal_id: number | null;
  status: "planning" | "awaiting_approval" | "approved" | "running" | "paused" | "cancelled" | "rejected" | "completed" | "failed";
  revision: number;
  created_at: string;
  updated_at: string;
  result: {
    tool_plan?: {
      strategy: string; mode: ExecutionMode; budget: ExecutionBudget; fingerprint: string;
      namespace: string; interpretation?: Record<string, unknown>;
      proposal: { steps: ExecutionStepPlan[]; human_tasks?: { title: string; description: string; estimated_minutes: number; priority: string; schedule_day_offset: number }[] };
    };
    tool_runtime?: { deadline: string; grant_id: string | null; outcome: string; steps: Record<string, { status: string; actions: string[]; task_id?: number; classification?: string; schedule_status?: string; scheduled_at?: string; reason?: string; recovery_reason?: string }> };
    tool_feedback?: { verified?: string[]; failed?: string[]; unknown?: string[] };
    trace: { agent: string; outcome: string; at: string }[];
  };
};
export type WorkflowAction = {
  id: string; goal_id: number | null; provider: string; operation: string; state: string; consent: string;
  revision: number; attempts: number; due_at: string; expires_at: string; fingerprint: string;
  consent_version: string; adapter_available: boolean; effect: string;
  payload: { arguments?: Record<string, unknown>; orchestration?: { step?: string; variant?: number } };
  receipt: Record<string, unknown> | null; audit: { event: string; at: string }[];
};
export type ExecutionTool = {
  id: string; description: string; permission: string; risk: string; approval: string;
  timeout_seconds: number; output_bytes: number; version: number; verification_evidence: string;
  workflow_eligible: boolean; configured: boolean;
  validation_status: "local_runtime" | "mock_validated" | "disabled" | "configuration_dependent";
  input: { type?: string; properties?: Record<string, { type?: string; description?: string; enum?: string[] }>; required?: string[] };
};
export type VerifiedArtifact = {
  action_id: string; index: number; tool: string; path: string; media_type: string; size: number;
  sha256: string; created_at: string; verification: "verified"; filename?: string; version?: number;
};
export type AIStatus = {
  provider: "openrouter" | "ollama" | "deterministic"; configured: boolean; fallback_available: boolean;
  mode?: "ollama" | "disabled" | "deterministic"; available?: boolean; local_models?: string[];
  selected_model?: string; fallback_active?: boolean; error_code?: string;
};
export type AutonomyGrantView = {
  id: string; goal_id: number | null; operation: string; status: string; runs_remaining: number;
  task_limit: number; expires_at: string;
};

export class ExecutionApiError extends Error {
  constructor(message: string, public readonly status: number) { super(message); this.name = "ExecutionApiError"; }
}

async function request<T>(path: string, body?: unknown, method = "GET", signal?: AbortSignal): Promise<T> {
  const token = getAccessToken();
  if (!token) { expireAccessToken(); throw new ExecutionApiError("Authentication required.", 401); }
  let response: Response;
  try {
    response = await fetch(path, { method, signal, cache: "no-store",
      headers: { Authorization: `Bearer ${token}`, ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }) });
  } catch {
    if (signal?.aborted) throw new DOMException("Request aborted", "AbortError");
    throw new ExecutionApiError("Could not reach AURA. Check your connection and retry.", 0);
  }
  if (response.status === 401) expireAccessToken();
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    const detail = payload?.detail ?? payload?.message ?? `Request failed (${response.status}).`;
    throw new ExecutionApiError(String(detail), response.status);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export const listToolWorkflows = (signal?: AbortSignal, limit = 20) => request<ToolWorkflow[]>(`/api/v1/workflows?limit=${Math.max(1, Math.min(500, Math.floor(limit)))}`, undefined, "GET", signal);
export const getPendingApprovalCount = (signal?: AbortSignal) => request<{ count: number }>("/api/v1/workflows/pending-approval-count", undefined, "GET", signal);
export const getToolWorkflow = (id: string, signal?: AbortSignal) => request<ToolWorkflow>(`/api/v1/workflows/${id}`, undefined, "GET", signal);
export const startToolWorkflow = (input: { run_id: string; goal_id: number; mode: ExecutionMode; requirements: Record<string, unknown>; budget: ExecutionBudget }) =>
  request<ToolWorkflow>("/api/v1/workflows", { intent: "execute_tools", ...input }, "POST");
export const transitionToolWorkflow = (workflow: ToolWorkflow, operation: "approve" | "reject" | "pause" | "resume" | "cancel") =>
  request<ToolWorkflow>(`/api/v1/workflows/${workflow.id}/transition`, {
    operation, revision: workflow.revision,
    ...(operation === "approve" ? { plan_fingerprint: workflow.result.tool_plan?.fingerprint } : {}),
  }, "POST");
export const listWorkflowActions = (workflowId: string, signal?: AbortSignal) =>
  request<WorkflowAction[]>(`/api/v1/external-actions?workflow_run_id=${encodeURIComponent(workflowId)}`, undefined, "GET", signal);
export const transitionWorkflowAction = (action: WorkflowAction, operation: "confirm" | "revoke" | "reconcile") =>
  request<WorkflowAction>(`/api/v1/external-actions/${action.id}/transition`, {
    operation, revision: action.revision,
    ...(operation === "confirm" ? { consent_version: action.consent_version, fingerprint: action.fingerprint } : {}),
  }, "POST");
export const listExecutionTools = (signal?: AbortSignal) => request<ExecutionTool[]>("/api/v1/external-actions/tools", undefined, "GET", signal);
export const getExecutionAIStatus = (signal?: AbortSignal) => request<AIStatus>("/api/ai/status", undefined, "GET", signal);
export const listExecutionGrants = (signal?: AbortSignal) => request<AutonomyGrantView[]>("/api/v1/autonomy/grants", undefined, "GET", signal);
export const transitionExecutionGrant = (id: string, operation: "pause" | "resume" | "revoke") =>
  request<AutonomyGrantView>(`/api/v1/autonomy/grants/${id}/transition`, { operation }, "POST");
export const listWorkflowArtifacts = (id: string, signal?: AbortSignal) =>
  request<VerifiedArtifact[]>(`/api/v1/workflows/${id}/artifacts`, undefined, "GET", signal);
export async function downloadWorkflowArtifact(workflowId: string, artifact: VerifiedArtifact): Promise<Blob> {
  const token = getAccessToken();
  if (!token) { expireAccessToken(); throw new ExecutionApiError("Authentication required.", 401); }
  const response = await fetch(`/api/v1/workflows/${workflowId}/artifacts/${artifact.action_id}/${artifact.index}`, {
    headers: { Authorization: `Bearer ${token}` }, cache: "no-store",
  });
  if (response.status === 401) expireAccessToken();
  if (!response.ok) throw new ExecutionApiError("This verified artifact is no longer available.", response.status);
  return response.blob();
}
