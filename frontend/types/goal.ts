
export type GoalStatus = "active" | "completed" | "archived";
export type GoalPriority = "low" | "medium" | "high";

export type Goal = {
  id: number;
  user_id: number;
  title: string;
  description: string | null;
  status: string;
  priority: string;
  deadline: string | null;
  continue_without_asking: boolean;
  execution_workflow_id?: string | null;
  execution_workflow_status?: string | null;
  execution_error_code?: string | null;
  execution_message?: string | null;
  created_at: string;
  updated_at: string;
};

export type CreateGoalInput = {
  title: string;
  description?: string | null;
  status?: string;
  priority?: string;
  deadline?: string | null;
  continue_without_asking?: boolean;
  idempotency_key?: string;
  execution_mode?: "manual" | "semi_autonomous" | "bounded_autonomous";
  tool_requirements?: Record<string, unknown>;
  schedule_at?: string | null;
};

export type UpdateGoalInput = {
  title?: string;
  description?: string | null;
  status?: string;
  priority?: string;
  deadline?: string | null;
  continue_without_asking?: boolean;
};
