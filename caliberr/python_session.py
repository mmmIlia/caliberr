"""An evaluation-scoped PythonTool using one disposable Docker interpreter."""

import os
import selectors
import struct
import subprocess
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from .codec import JSONValue
from .python_tool import PythonTool, _container_command, _remove_container
from .tool_contracts import Tool, ToolCleanupError, ToolResult, ToolStatus

_FRAME = struct.Struct("!4sBII")
_FRAME_STATUS: dict[int, ToolStatus] = {
    0: "ok",
    11: "missing_dependency",
    12: "execution_error",
    14: "output_limit",
}


@dataclass(frozen=True)
class EvaluationPython(PythonTool):
    """Immutable tool definition; file batches open a fresh handle per evaluation."""

    @property
    def description(self) -> str:
        return (
            "Execute Python 3.12.13 with SymPy 1.14.0 and mpmath 1.3.0. Print results. "
            "One isolated interpreter per evaluation; imports, variables and functions persist "
            "between calls in this evaluation only. An exception can leave partial state. "
            "No network, host files, credentials or package installation. Check the exact "
            "student expression and assumptions."
        )

    @contextmanager
    def for_evaluation(self) -> Iterator[Tool]:
        handle = _Session(self)
        try:
            yield handle
        finally:
            handle.close()

    def execute(self, arguments: JSONValue, *, timeout_ms: int) -> ToolResult:
        raise RuntimeError("Open this Python tool for one evaluation before executing")


class _Session:
    def __init__(self, tool: EvaluationPython) -> None:
        self.tool = tool
        self.name = tool.name
        self.description = tool.description
        self.parameters = tool.parameters
        self.container = "caliberr-" + uuid.uuid4().hex
        self.process: subprocess.Popen[bytes] | None = None
        self.closed = False

    def execute(self, arguments: JSONValue, *, timeout_ms: int) -> ToolResult:
        started = time.monotonic()
        status: ToolStatus = "unavailable"
        stdout = stderr = ""
        exit_code = None
        source = self.tool.source(arguments, timeout_ms)
        if source is None:
            status = "invalid_arguments"
        elif not self.closed:
            try:
                if self.process is None:
                    self.process = subprocess.Popen(
                        _container_command(
                            self.tool.image,
                            self.container,
                            "/session.py",
                            str(self.tool.output_bytes),
                            process_limit=1,
                        ),
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                    )
                exit_code, out, err = self._exchange(source, started + timeout_ms / 1000)
                status = _FRAME_STATUS[exit_code]
                stdout, stderr = out.decode("utf-8"), err.decode("utf-8")
            except TimeoutError:
                status = "timeout"
            except UnicodeError:
                status = "invalid_output"
            except ValueError:
                status = "invalid_output"
            except OSError:
                if self.process is not None:
                    exit_code = self.process.poll()
                    if exit_code in {137, 152, -9, -24}:
                        status = "resource_limit"
        if status not in {"ok", "execution_error"}:
            try:
                self.close()
            except ToolCleanupError:
                # The evaluation context observes failed cleanup even after a tool failure.
                status, stderr = "unavailable", "Docker session cleanup failed"
        return ToolResult(
            status,
            stdout,
            stderr,
            exit_code,
            self.tool.image,
            int((time.monotonic() - started) * 1000),
        )

    def _exchange(self, source: bytes, deadline: float) -> tuple[int, bytes, bytes]:
        process = self.process
        assert process and process.stdin and process.stdout and process.stderr
        request = struct.pack("!I", len(source)) + source
        received = bytearray()
        diagnostics = 0
        with selectors.DefaultSelector() as selector:
            for stream, event in (
                (process.stdin, selectors.EVENT_WRITE),
                (process.stdout, selectors.EVENT_READ),
                (process.stderr, selectors.EVENT_READ),
            ):
                os.set_blocking(stream.fileno(), False)
                selector.register(stream, event)
            while (remaining := deadline - time.monotonic()) > 0:
                for key, event in selector.select(remaining):
                    if event == selectors.EVENT_WRITE:
                        request = request[os.write(key.fd, request) :]
                        if not request:
                            selector.unregister(key.fileobj)
                        continue
                    chunk = os.read(key.fd, 4096)
                    if not chunk:
                        selector.unregister(key.fileobj)
                        if key.fileobj == process.stdout:
                            try:
                                process.wait(timeout=min(0.1, max(0.001, remaining)))
                            except subprocess.TimeoutExpired:
                                pass
                            raise OSError("Session ended before a complete reply")
                        continue
                    if key.fileobj == process.stderr:
                        diagnostics += len(chunk)
                        if diagnostics > self.tool.output_bytes:
                            raise ValueError("Oversize session diagnostics")
                        continue
                    received.extend(chunk)
                    if len(received) < _FRAME.size:
                        continue
                    magic, code, out, err = _FRAME.unpack_from(received)
                    size = _FRAME.size + out + err
                    if (
                        magic != b"CBR1"
                        or code not in _FRAME_STATUS
                        or out + err > self.tool.output_bytes
                        or len(received) > size
                        or request
                    ):
                        raise ValueError("Invalid session frame")
                    if len(received) == size:
                        split = _FRAME.size + out
                        return code, bytes(received[_FRAME.size : split]), bytes(received[split:])
        raise TimeoutError()

    def close(self) -> None:
        self.closed = True
        if self.process is None:
            return
        process = self.process
        try:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ToolCleanupError("Could not stop Docker client") from exc
        finally:
            for pipe in (process.stdin, process.stdout, process.stderr):
                if pipe is not None:
                    pipe.close()
            try:
                if not _remove_container(self.container):
                    raise ToolCleanupError("Could not remove Docker session")
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise ToolCleanupError("Could not remove Docker session") from exc
        self.process = None
