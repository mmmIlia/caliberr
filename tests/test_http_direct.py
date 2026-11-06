"""Actual localhost HTTP + installed CLI; the server is explicitly FAKE, no LLM runs."""

import json
import subprocess
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Iterator

from test_direct import CASES, CLI, envelope, fake_content, request_for

from caliberr import encode_json, evaluate
from caliberr.direct import ChatCompletionsProvider, ModelEvaluator
from caliberr.models import EvaluationRequest, ModelPlan, Proposed


class FakeServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, reply: bytes) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.reply = reply
        self.status = 200
        self.delay = 0.0
        self.broken_protocol = False
        self.reject_store = False
        self.requests: list[bytes] = []
        self.user_agents: list[str] = []


class Handler(BaseHTTPRequestHandler):
    server: FakeServer

    def do_POST(self) -> None:
        self.server.requests.append(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.user_agents.append(self.headers.get("User-Agent", ""))
        if self.server.reject_store and "store" in json.loads(self.server.requests[-1]):
            self.send_response(400)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.server.delay:
            time.sleep(self.server.delay)
        if self.server.broken_protocol:
            self.connection.sendall(b"not HTTP\r\n\r\n")
            self.close_connection = True
            return
        self.send_response(self.server.status)
        if self.server.status == 307:
            self.send_header("Location", "/must-not-follow")
        self.send_header("Content-Length", str(len(self.server.reply)))
        self.end_headers()
        try:
            self.wfile.write(self.server.reply)
        except (BrokenPipeError, ConnectionResetError):
            pass  # Expected after the client's wall timeout kills its worker.

    def log_message(self, format: str, *args: object) -> None:
        pass


@contextmanager
def fake_server(reply: bytes) -> Iterator[tuple[FakeServer, str]]:
    server = FakeServer(reply)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, f"http://127.0.0.1:{server.server_port}/v1/chat/completions"
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def http_result(request: EvaluationRequest, endpoint: str) -> Proposed:
    assert isinstance(request.plan, ModelPlan)
    result = evaluate(
        request,
        evaluator=ModelEvaluator(
            request.plan.model,
            ChatCompletionsProvider("fake-http", endpoint, "", allow_network=True),
        ),
    )
    assert isinstance(result, Proposed)
    return result


def cli_result(
    request: EvaluationRequest, endpoint: str, *, allow: bool = True, record: Path | None = None
) -> subprocess.CompletedProcess[bytes]:
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "request.json"
        path.write_text(encode_json(request), encoding="utf-8")
        command = [
            str(CLI),
            "evaluate",
            "--input",
            str(path),
            "--endpoint",
            endpoint,
            "--provider-id",
            "fake-http",
            "--api-key-env",
            "CALIBERR_UNUSED_TEST_KEY",
        ]
        if allow:
            command.append("--allow-network")
        if record is not None:
            command.extend(["--record-dir", str(record)])
        return subprocess.run(command, cwd=directory, capture_output=True, check=False)


class HTTPDirectTests(unittest.TestCase):
    def test_groq_style_server_rejects_store_and_returns_float_usage(self) -> None:
        request = request_for()
        value = json.loads(envelope(fake_content(request)))
        value["usage"] = {
            "prompt_tokens": 100,
            "completion_tokens": 200,
            "queue_time": 0.01,
            "prompt_time": 0.02,
            "completion_time": 0.3,
            "total_time": 0.32,
        }
        # A controlled Groq-shaped response, not a real Groq/model invocation.
        with fake_server(json.dumps(value).encode("utf-8")) as (server, endpoint):
            server.reject_store = True
            result = http_result(request, endpoint)
            self.assertEqual(result.proposal.execution, "ok")
            process = cli_result(request, endpoint)
            self.assertEqual((process.returncode, process.stderr), (0, b""))
            self.assertEqual(process.stdout.decode().strip(), encode_json(result))
            self.assertTrue(all("store" not in json.loads(raw) for raw in server.requests))
            self.assertEqual(server.user_agents, ["caliberr/0.2.0", "caliberr/0.2.0"])

    def test_worker_cannot_import_a_shadow_package_from_cli_working_directory(self) -> None:
        request = request_for()
        with (
            tempfile.TemporaryDirectory() as directory,
            fake_server(envelope(fake_content(request))) as (server, endpoint),
        ):
            root = Path(directory)
            package = root / "caliberr"
            package.mkdir()
            (package / "__init__.py").write_text("", encoding="utf-8")
            (package / "_http.py").write_text(
                "raise SystemExit('shadow package ran')\n", encoding="utf-8"
            )
            source = root / "request.json"
            source.write_text(encode_json(request), encoding="utf-8")
            process = subprocess.run(
                [
                    str(CLI),
                    "evaluate",
                    "--input",
                    str(source),
                    "--endpoint",
                    endpoint,
                    "--provider-id",
                    "fake-http",
                    "--api-key-env",
                    "CALIBERR_UNUSED_TEST_KEY",
                    "--allow-network",
                ],
                cwd=root,
                capture_output=True,
                check=False,
            )
            self.assertEqual((process.returncode, process.stderr), (0, b""))
            self.assertEqual(len(server.requests), 1)

    def test_seven_fake_http_cases_installed_cli_equals_api(self) -> None:
        with fake_server(b"") as (server, endpoint):
            for case in CASES:
                with self.subTest(case=case):
                    request = request_for(case)
                    server.reply = envelope(fake_content(request))
                    result = http_result(request, endpoint)
                    self.assertEqual(result.proposal.execution, "ok")
                    process = cli_result(request, endpoint)
                    self.assertEqual((process.returncode, process.stderr), (0, b""))
                    self.assertEqual(process.stdout.decode().strip(), encode_json(result))
                    payload = json.loads(server.requests[-1])
                    self.assertEqual(
                        json.loads(payload["messages"][1]["content"]),
                        json.loads(encode_json(request)),
                    )
                    self.assertEqual(payload["max_completion_tokens"], 2048)
                    self.assertNotIn("store", payload)
                    self.assertFalse(payload["stream"])
                    self.assertNotIn("tools", payload)
            self.assertEqual(len(server.requests), 2 * len(CASES))

    def test_cli_cannot_call_network_without_explicit_opt_in(self) -> None:
        request = request_for()
        with fake_server(envelope(fake_content(request))) as (server, endpoint):
            process = cli_result(request, endpoint, allow=False)
            self.assertEqual(process.returncode, 3)
            self.assertEqual(
                json.loads(process.stdout)["proposal"]["failures"][0]["code"], "adapter_error"
            )
            self.assertFalse(server.requests)

    def test_real_http_status_redirect_and_bad_protocol_are_typed_failures(self) -> None:
        request = request_for()
        for status, broken in ((503, False), (307, False), (200, True)):
            with (
                self.subTest(status=status, broken=broken),
                fake_server(b"secret response") as (server, endpoint),
            ):
                server.status, server.broken_protocol = status, broken
                result = http_result(request, endpoint)
                self.assertEqual(result.proposal.execution, "technical_failure")
                self.assertEqual(result.proposal.failures[0].code, "adapter_error")
                self.assertIsNone(result.proposal.score)
                self.assertNotIn("secret response", encode_json(result))
                self.assertEqual(len(server.requests), 1)  # No retry or redirect follow.

    def test_real_wall_timeout_and_invalid_utf8_response(self) -> None:
        from dataclasses import replace

        request = request_for()
        assert isinstance(request.plan, ModelPlan)
        raw = json.loads(encode_json(request))
        raw["plan"]["timeout_ms"] = 300
        from test_direct import rehash_request

        short = rehash_request(raw)
        with fake_server(b"{}") as (server, endpoint):
            server.delay = 1.0
            started = time.monotonic()
            result = http_result(short, endpoint)
            self.assertLess(time.monotonic() - started, 2.0)
            self.assertEqual(result.proposal.failures[0].code, "timeout")
            self.assertLessEqual(len(server.requests), 1)
        with fake_server(b"\xff") as (_, endpoint):
            result = http_result(request, endpoint)
            self.assertEqual(result.proposal.failures[0].code, "malformed_reply")
        # Configuration/identity mismatch is stopped before a provider effect.
        with fake_server(b"{}") as (server, endpoint):
            mismatch = evaluate(
                request,
                evaluator=ModelEvaluator(
                    replace(request.plan.model, model="other"),
                    ChatCompletionsProvider("fake-http", endpoint, "", True),
                ),
            )
            assert isinstance(mismatch, Proposed)
            self.assertEqual(mismatch.proposal.execution, "technical_failure")
            self.assertFalse(server.requests)

    def test_smoke_recording_contains_exact_input_and_raw_response_no_key(self) -> None:
        request = request_for()
        raw = envelope(fake_content(request))
        with tempfile.TemporaryDirectory() as directory, fake_server(raw) as (_, endpoint):
            record = Path(directory) / "new-recording"
            process = cli_result(request, endpoint, record=record)
            self.assertEqual(process.returncode, 0)
            self.assertEqual((record / "provider_response.bin").read_bytes(), raw)
            self.assertEqual((record / "request.json").read_text(), encode_json(request))
            self.assertEqual(
                json.loads((record / "result.json").read_bytes()), json.loads(process.stdout)
            )
            self.assertNotIn("api_key", (record / "provider_request.json").read_text())
            # Reuse fails before another call, so stale response files cannot mimic a new run.
            again = cli_result(request, endpoint, record=record)
            self.assertEqual(again.returncode, 1)
            self.assertFalse(again.stdout)

    def test_http_error_original_body_is_recorded_but_not_published_as_proposal_text(self) -> None:
        request = request_for()
        raw = b'{"error":{"message":"synthetic rate limit","code":"rate_limit_exceeded"}}'
        with tempfile.TemporaryDirectory() as directory, fake_server(raw) as (server, endpoint):
            server.status = 429
            record = Path(directory) / "record"
            process = cli_result(request, endpoint, record=record)
            self.assertEqual(process.returncode, 3)
            self.assertEqual((record / "provider_response.bin").read_bytes(), raw)
            self.assertEqual(
                json.loads(process.stdout)["proposal"]["failures"][0]["code"], "adapter_error"
            )
            self.assertNotIn(b"synthetic rate limit", process.stdout + process.stderr)
            self.assertEqual(len(server.requests), 1)


if __name__ == "__main__":
    unittest.main()
