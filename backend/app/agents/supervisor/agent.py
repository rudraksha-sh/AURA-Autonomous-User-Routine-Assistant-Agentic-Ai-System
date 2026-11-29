from app.agents.supervisor.schemas import Intent


def route_intent(state) -> Intent:
    intent = state["intent"]
    if intent not in ("plan_goal", "simulate", "execute_tools", "advance_tools"):
        raise ValueError("Unsupported workflow intent")
    return intent


def authorize_tool_proposal(operations, permitted_scopes):
    if not set(operations) <= set(permitted_scopes):
        raise PermissionError("Planner selected a tool outside the Supervisor's workflow scope.")
