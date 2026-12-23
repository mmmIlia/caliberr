"""Docker CLI adapter: model code enters only an isolated, disposable container.

The local daemon and caller-selected, content-addressed image are trusted. Never
mount host paths, forward caller environment, enable networking or fall back to host
Python. Container security is not a claim of resistance to kernel/daemon exploits.
"""

import os
import re
import selectors
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass

from .codec import JSONValue
from .tool_contracts import ToolResult, ToolStatus


def _remove_container(name: str) -> bool:
    deadline = time.monotonic() + 10
    while (remaining := deadline - time.monotonic()) > 0:
        cleanup = subprocess.run(
            ["docker", "rm", "-f", name], capture_output=True, timeout=remaining, check=False
        )
        if cleanup.returncode == 0 or b"No such container" in cleanup.stderr:
            return True
        # --rm can win the race with forced removal. Confirm that its removal finishes.
        if b"is already in progress" not in cleanup.stderr:
            return False
        time.sleep(min(0.05, remaining))
    return False


def _container_command(
    image: str, name: str, entrypoint: str, *arguments: str, process_limit: int = 32
) -> list[str]:
    return [
        "docker",
        "run",
        "--name",
        name,
        "--pull=never",
        "--rm",
        "-i",
        "--network=none",
        "--ipc=none",
        "--read-only",
        "--user=65534:65534",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        f"--pids-limit={process_limit}",
        "--memory=256m",
        "--memory-swap=256m",
        "--cpus=1",
        "--ulimit=cpu=4:4",
        "--ulimit=nofile=64:64",
        "--ulimit=core=0:0",
        "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=32m,mode=1777",
        "--log-driver=none",
        "--workdir=/tmp",
        "--entrypoint=python",
        image,
        "-I",
        "-B",
        entrypoint,
        *arguments,
    ]


@dataclass(frozen=True)
class PythonTool:
    image: str
    output_bytes: int = 16384

    @property
    def name(self) -> str:
        return "python_execute"

    @property
    def description(self) -> str:
        return (
            "Execute Python 3.12.13 with SymPy 1.14.0 and mpmath 1.3.0. Print results. "
            "Fresh isolated environment per call; no network, host files, credentials, "
            "package installation or persistent state. Check assumptions and the exact "
            "student expression: computation of another expression proves nothing about it."
        )

    @property
    def parameters(self) -> JSONValue:
        return {
            "type": "object",
            "properties": {"code": {"type": "string", "maxLength": 32768}},
            "required": ["code"],
            "additionalProperties": False,
        }

    def __post_init__(self) -> None:
        if type(self.image) is not str or re.fullmatch(r"sha256:[0-9a-f]{64}", self.image) is None:
            raise ValueError("A trusted built image SHA-256 ID is required")
        if type(self.output_bytes) is not int or not 256 <= self.output_bytes <= 65536:
            raise ValueError("Invalid output budget")

    @staticmethod
    def source(arguments: JSONValue, timeout_ms: int) -> bytes | None:
        if (
            type(arguments) is not dict
            or set(arguments) != {"code"}
            or type(arguments["code"]) is not str
            or type(timeout_ms) is not int
            or not 1 <= timeout_ms <= 30000
        ):
            return None
        try:
            source = arguments["code"].encode("utf-8", errors="strict")
        except UnicodeError:
            return None
        return source if 0 < len(source) <= 32768 else None

    def execute(self, arguments: JSONValue, *, timeout_ms: int) -> ToolResult:
        started = time.monotonic()
        status: ToolStatus = "ok"
        output, errors = bytearray(), bytearray()
        exit_code: int | None = None

        def result() -> ToolResult:
            nonlocal status
            try:
                stdout, stderr = output.decode("utf-8"), errors.decode("utf-8")
            except UnicodeError:
                status, stdout, stderr = "invalid_output", "", "Non-UTF-8 output"
            return ToolResult(
                status,
                stdout,
                stderr,
                exit_code,
                self.image,
                int((time.monotonic() - started) * 1000),
            )

        source = self.source(arguments, timeout_ms)
        if source is None:
            status = "invalid_arguments"
            return result()
        name = "caliberr-" + uuid.uuid4().hex
        command = _container_command(self.image, name, "/runner.py")
        process: subprocess.Popen[bytes] | None = None
        # Only Docker connection configuration stays on the HOST. No -e/env-file is used.
        try:
            with tempfile.TemporaryFile() as source_file:
                source_file.write(source)
                source_file.seek(0)
                process = subprocess.Popen(
                    command, stdin=source_file, stdout=subprocess.PIPE, stderr=subprocess.PIPE
                )
            assert process.stdout is not None and process.stderr is not None
            deadline = started + timeout_ms / 1000
            with selectors.DefaultSelector() as selector:
                for stream, buffer in ((process.stdout, output), (process.stderr, errors)):
                    os.set_blocking(stream.fileno(), False)
                    selector.register(stream, selectors.EVENT_READ, buffer)
                while selector.get_map():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        status = "timeout"
                        break
                    for key, _ in selector.select(min(remaining, 0.1)):
                        chunk = os.read(key.fd, 4096)
                        if not chunk:
                            selector.unregister(key.fileobj)
                            continue
                        buffer = key.data
                        room = self.output_bytes - len(output) - len(errors)
                        buffer.extend(chunk[:room])
                        if len(chunk) > room:
                            status = "output_limit"
                            break
                    if status != "ok":
                        break
            if status == "ok":
                try:
                    exit_code = process.wait(timeout=max(0.001, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    status = "timeout"
                else:
                    status = {
                        0: "ok",
                        11: "missing_dependency",
                        12: "execution_error",
                        125: "unavailable",
                        126: "unavailable",
                        127: "unavailable",
                        137: "resource_limit",
                        152: "resource_limit",
                    }.get(exit_code, "execution_error")  # type: ignore[assignment]
        except (OSError, BrokenPipeError):
            status = "unavailable"
        finally:
            # Disconnect attach BEFORE rm: a flooding container can otherwise block
            # daemon teardown while its client's output pipe is no longer drained.
            if process is not None:
                if process.poll() is None:
                    process.kill()
                process.wait()
                for pipe in (process.stdout, process.stderr):
                    if pipe is not None:
                        pipe.close()
            # Killing the CLI alone does NOT kill its container or descendants.
            try:
                if not _remove_container(name):
                    status = "unavailable"
            except (OSError, subprocess.TimeoutExpired):
                status = "unavailable"
        return result()
