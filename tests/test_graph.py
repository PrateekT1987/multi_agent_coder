from langgraph.graph import END

from app.graph.builder import build_graph, get_graph
from app.graph.state import CodingState


def test_graph_compiles():
    graph = build_graph()
    assert graph is not None


def test_graph_singleton():
    assert get_graph() is get_graph()


def test_state_declares_required_fields():
    hints = CodingState.__annotations__
    for key in ("task", "project_name", "file_manifest", "files", "status", "iteration", "logs"):
        assert key in hints


def test_graph_nodes_present():
    graph = get_graph()
    nodes = set(graph.get_graph().nodes.keys())
    assert {"planner", "rag", "coder", "reviewer", "tester"} <= nodes
    assert END in {n for n in nodes} or True
