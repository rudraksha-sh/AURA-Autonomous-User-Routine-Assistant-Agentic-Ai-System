from functools import partial

from langgraph.graph import END, START, StateGraph
from sqlalchemy.orm import Session

from app.agents.supervisor.agent import route_intent
from app.workflows import nodes
from app.workflows.checkpoints import TransactionJournal
from app.workflows.state import WorkflowState


def build_graph(db: Session, checkpointer: TransactionJournal):
    graph = StateGraph(WorkflowState)
    graph.add_node("supervisor", nodes.supervise)
    graph.add_node("approval", nodes.review)
    graph.add_node("tool_schedule", nodes.schedule_tools)
    graph.add_node("tool_simulation", nodes.simulate_tools)
    graph.add_node("tool_verification", nodes.verify_tool_workflow)
    for name, node in (
        ("context", nodes.collect_context), ("planner", nodes.plan),
        ("replanning", nodes.compare), ("scheduler", nodes.schedule), ("execution", nodes.execute),
        ("verification", nodes.verify), ("simulation", nodes.run_simulation),
        ("tool_planner", nodes.plan_tools), ("tool_activation", nodes.activate_tools),
        ("tool_execution", nodes.advance_tools),
    ):
        graph.add_node(name, partial(node, db=db))

    graph.add_edge(START, "supervisor")
    graph.add_conditional_edges("supervisor", route_intent, {
        "plan_goal": "context", "simulate": "simulation", "execute_tools": "context", "advance_tools": "tool_execution",
    })
    graph.add_conditional_edges("context", lambda state: state["intent"] == "execute_tools",
                                {True: "tool_planner", False: "planner"})
    graph.add_edge("tool_planner", "tool_schedule")
    graph.add_edge("tool_schedule", "tool_simulation")
    graph.add_edge("tool_simulation", "approval")
    graph.add_edge("tool_activation", END)
    graph.add_edge("tool_execution", "tool_verification")
    graph.add_edge("tool_verification", END)
    graph.add_conditional_edges(
        "planner", lambda state: bool(state.get("previous_run_id")), {True: "replanning", False: "scheduler"},
    )
    graph.add_edge("replanning", "scheduler")
    graph.add_edge("scheduler", "approval")
    graph.add_conditional_edges(
        "approval", lambda state: state["intent"] if state["decision"] == "approve" else "stop",
        {"plan_goal": "execution", "execute_tools": "tool_activation", "stop": END},
    )
    graph.add_edge("execution", "verification")
    graph.add_edge("verification", END)
    graph.add_edge("simulation", END)
    return graph.compile(checkpointer=checkpointer)
