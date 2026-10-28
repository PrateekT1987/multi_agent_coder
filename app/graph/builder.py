from langgraph.graph import END, StateGraph

from app.agents.nodes import coder_node, planner_node, rag_node, reviewer_node, tester_node
from app.core.config import settings
from app.graph.state import CodingState


def build_graph():
    graph = StateGraph(CodingState)

    graph.add_node("planner", planner_node)
    graph.add_node("rag", rag_node)
    graph.add_node("coder", coder_node)
    graph.add_node("reviewer", reviewer_node)
    graph.add_node("tester", tester_node)

    graph.set_entry_point("planner")
    graph.add_edge("planner", "rag")
    graph.add_edge("rag", "coder")
    graph.add_edge("coder", "reviewer")

    def route_after_review(state: CodingState):
        # Reviewer runs after every coder pass; decide where to go next
        manifest = state.get("file_manifest", [])
        files_done = len(state.get("files", {})) >= len(manifest)
        fix_queue = state.get("fix_queue") or []
        if state.get("review_passed") and fix_queue:
            return "coder"  # test-failure repairs still pending
        if state.get("review_passed") and files_done and not fix_queue:
            return "tester"
        if (
            state.get("iteration", 0) >= settings.max_iterations * 2
            or state.get("fix_attempts", 0) >= settings.max_iterations
        ):
            return "tester"  # deadman switch: force to test
        return "coder"

    graph.add_conditional_edges("reviewer", route_after_review, {"coder": "coder", "tester": "tester"})

    def route_after_test(state: CodingState):
        # fix_attempts increments on every failure (and an empty fix queue flips
        # status to "failed"), so it alone bounds this loop. The old iteration
        # deadman here discarded pending repairs whenever earlier rounds had
        # burned the budget.
        if state.get("tests_passed"):
            return END
        if state.get("status") == "failed":
            return END
        if state.get("fix_attempts", 0) >= settings.max_iterations:
            return END
        return "coder"

    graph.add_conditional_edges("tester", route_after_test, {"coder": "coder", END: END})

    # For production with Postgres checkpoint:
    # from langgraph.checkpoint.postgres import PostgresSaver
    # from app.core.config import settings
    # checkpointer = PostgresSaver.from_conn_string(settings.postgres_dsn)
    # checkpointer.setup()
    # return graph.compile(checkpointer=checkpointer, interrupt_before=["reviewer"] if you want HITL)

    return graph.compile()


# Singleton
_graph = None


def get_graph():
    global _graph
    if _graph is None:
        _graph = build_graph()
    return _graph
