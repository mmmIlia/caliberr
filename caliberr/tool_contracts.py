"""Small trusted tool port. Arguments/results are untrusted data, never authority."""

from dataclasses import dataclass
from typing import Literal, Protocol

from .codec import JSONValue

MAX_TOOL_RESULT_BYTES = 65536  # Serialized UTF-8 JSON, including both output streams.

ToolStatus = Literal[
    "ok",
    "invalid_arguments",
    "missing_dependency",
    "execution_error",
    "timeout",
    "output_limit",
    "unavailable",
    "invalid_output",
    "resource_limit",
]


@dataclass(frozen=True)
class ToolResult:
    status: ToolStatus
    stdout: str
    stderr: str
    exit_code: int | None
    runtime: str
    elapsed_ms: int


class Tool(Protocol):
    """Injected implementations are trusted host code, not dynamically loaded plugins.

    Each implementation owns its narrow argument validation and enforces timeout_ms.
    Results must fit MAX_TOOL_RESULT_BYTES. The loop reserves that bound before effects.
    The loop has no knowledge of Python, Docker or any particular parameter schema.
    """

    @property
    def name(self) -> str: ...

    @property
    def description(self) -> str: ...

    @property
    def parameters(self) -> JSONValue: ...

    def execute(self, arguments: JSONValue, *, timeout_ms: int) -> ToolResult: ...
