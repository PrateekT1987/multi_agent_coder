from typing import Annotated, Literal, TypedDict

from langgraph.graph import add_messages


class FileArtifact(TypedDict):
    path: str
    content: str
    purpose: str


class CodingState(TypedDict):
    # Input
    task: str
    project_name: str

    # Planning
    plan: list[str]
    architecture: str  # e.g., "FastAPI + SQLite + pytest"
    file_manifest: list[FileArtifact]  # planned files

    # Context
    context: str
    retrieved_docs: list[str]

    # Generation
    current_file: FileArtifact | None
    files: dict[str, str]  # path -> content (final output)
    fix_queue: list[FileArtifact]  # files the coder should repair next

    # Quality
    review_feedback: str
    review_passed: bool
    test_results: str
    tests_passed: bool

    # Control
    iteration: int  # total coder passes (scaffold + fixes)
    fix_attempts: int  # test-failure repair rounds
    file_revises: dict[str, int]  # consecutive reviewer REVISEs per file
    status: Literal["planning", "scaffolding", "coding", "reviewing", "testing", "done", "failed"]
    messages: Annotated[list, add_messages]
    logs: list[str]
