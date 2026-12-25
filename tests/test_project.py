"""Public project path through controlled responses and a loopback-only fake provider."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterator
from unittest.mock import patch

from caliberr.file_batch import BatchInputError
from caliberr.project import run_project

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples/quickstart"
IMAGE = os.environ.get("CALIBERR_SANDBOX_IMAGE", "")
MODEL = "test-model-v1"


@contextmanager
def server(replies: list[tuple[int, dict[str, Any]]]) -> Iterator[tuple[str, list[Any]]]:
    requests: list[Any] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            incoming = self.rfile.read(int(self.headers["Content-Length"]))
            index = len(requests)
            requests.append(json.loads(incoming))
            status, data = replies[index] if index < len(replies) else (500, {})
            raw = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(raw)))
            if status == 503:
                self.send_header("Retry-After", "0")
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, format: str, *args: object) -> None:
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
        thread = threading.Thread(target=http.serve_forever)
        thread.start()
        try:
            yield f"http://127.0.0.1:{http.server_port}/inference", requests
        finally:
            http.shutdown()
            thread.join()


def part(text: str) -> dict[str, Any]:
    return {"text": text}


def native(*parts: dict[str, Any]) -> dict[str, Any]:
    return {
        "modelVersion": "models/" + MODEL,
        "candidates": [{"finishReason": "STOP", "content": {"role": "model", "parts": parts}}],
        "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 30},
    }


def call(arguments: dict[str, Any], *, name: str = "python_execute") -> dict[str, Any]:
    return {
        "functionCall": {"name": name, "id": "tool-id", "args": arguments},
        "thoughtSignature": "c2ln",
    }


def final(level: str = "full", *, check: str | None = None) -> str:
    decisions: list[dict[str, Any]] = [
        {
            "criterion_id": name,
            "level_id": level,
            "rationale": "Controlled rationale",
            "unresolved_reason": None,
        }
        for name in ("method", "value")
    ]
    if check is not None:
        for index, row in enumerate(decisions):
            row["audit"] = [
                {
                    "claim": "Check the derivative",
                    "student_work": "Uses the power rule",
                    "verdict": "supported",
                    "reference": (
                        {"call": 1, "position": 2 if check == "foreign" else 1}
                        if index == 0
                        else None
                    ),
                    "basis": "Tool output",
                    "applicable": True,
                }
            ]
    return json.dumps({"decisions": decisions})


class ProjectTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        shutil.copytree(DEMO, self.root, dirs_exist_ok=True)
        self.config = self.root / "caliberr.json"

    def save(self, data: dict[str, Any]) -> None:
        self.config.write_text(json.dumps(data), encoding="utf-8")

    def only_slope(self, *, second: bool = False) -> None:
        shutil.rmtree(self.root / "tasks/residue")
        if not second:
            (self.root / "tasks/slope/solutions/b.tex").unlink(missing_ok=True)
            (self.root / "tasks/slope/solutions/b.txt").unlink(missing_ok=True)

    def options(self, endpoint: str, kind: str, strategy: Any = "direct") -> dict[str, Any]:
        return {
            "provider": {
                "kind": kind,
                "model": MODEL,
                "endpoint": endpoint,
                "api_key_env": "CALIBERR_TEST_UNUSED_KEY",
                "reasoning_effort": "low",
            },
            "strategy": strategy,
        }

    def test_installed_cli_and_api_share_controlled_config(self) -> None:
        cli = Path(sys.executable).with_name("caliberr")
        completed = subprocess.run(
            [cli, "run", "--config", "caliberr.json"],
            cwd=self.root,
            capture_output=True,
            check=True,
        )
        self.assertIn(b"1.75/3.75", completed.stdout)
        actual = run_project(self.config, output_dir=self.root / "api")
        self.assertEqual([work.total for work in actual.works], ["4", None, "1.75", "0"])
        self.assertEqual(
            (self.root / "results/summary.json").read_bytes(),
            (self.root / "api/summary.json").read_bytes(),
        )
        with self.assertRaises(BatchInputError):
            run_project(self.config)

    def test_compatible_provider_validates_config_and_records_exact_http_retries(self) -> None:
        self.only_slope(second=True)
        response = {
            "model": MODEL,
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": final("zero")},
                }
            ],
        }
        with server([(503, {"error": "busy"}), (200, response), (429, {"error": "quota"})]) as (
            endpoint,
            requests,
        ):
            config = self.options(endpoint, "openai-compatible")
            config["provider"]["reasoning_effort"] = "mistyped"
            self.save(config)
            with self.assertRaisesRegex(BatchInputError, "reasoning_effort"):
                run_project(self.config, allow_network=True)
            self.assertFalse(requests)
            config["provider"]["reasoning_effort"] = "low"
            config["provider"]["retry_503_delay_ms"] = 1
            self.save(config)
            with self.assertRaises(BatchInputError):
                run_project(self.config)
            result = run_project(self.config, allow_network=True)
        self.assertEqual([row.total for row in result.works], ["0", None])
        self.assertEqual([row.status for row in result.works], ["complete", "technical_failure"])
        self.assertEqual([req["reasoning_effort"] for req in requests], ["low"] * 3)
        self.assertTrue(all(req["model"] == MODEL and "store" not in req for req in requests))
        grading = (result.output / result.works[0].report).parent / "grading"
        wire = [path.read_bytes() for path in sorted(grading.glob("*-send-*.wire.json"))]
        self.assertEqual(len(wire), 2)
        self.assertEqual(wire[0], wire[1])
        self.assertEqual(json.loads(wire[0]), requests[0])

    def test_native_success_records_actual_http_status(self) -> None:
        self.only_slope()
        response = native(part(final()))
        with server([(201, response)]) as (endpoint, requests):
            self.save(self.options(endpoint, "gemini"))
            result = run_project(self.config, allow_network=True)
        self.assertEqual(len(requests), 1)
        self.assertEqual(result.works[0].status, "complete")
        self.assertEqual(result.works[0].total, "3.75")
        receipts = list(result.output.rglob("*-send-*.http.json"))
        self.assertEqual(len(receipts), 1)
        self.assertEqual(json.loads(receipts[0].read_bytes())["status"], 201)

    def test_native_cli_proxy_policy_uses_environment_and_no_proxy(self) -> None:
        self.only_slope()
        cli = Path(sys.executable).with_name("caliberr")
        response = [(200, native(part(final())))]
        with server(response * 2) as (endpoint, direct), server(response) as (proxy, proxied):
            proxy_url = proxy.removesuffix("/inference")
            for policy, no_proxy, output in (
                ("direct", "", "direct-run"),
                ("environment", "", "proxy-run"),
                ("environment", "127.0.0.1", "bypass-run"),
            ):
                config = self.options(endpoint, "gemini")
                config["provider"]["proxy"] = policy
                config["output"] = output
                self.save(config)
                with patch.dict(
                    os.environ,
                    {
                        "http_proxy": proxy_url,
                        "HTTP_PROXY": proxy_url,
                        "no_proxy": no_proxy,
                        "NO_PROXY": no_proxy,
                    },
                ):
                    result = subprocess.run(
                        [cli, "run", "--config", "caliberr.json", "--allow-network"],
                        cwd=self.root,
                        capture_output=True,
                        check=True,
                    )
                self.assertIn(b"3.75/3.75", result.stdout)
            self.assertEqual(len(direct), 2)
            self.assertEqual(len(proxied), 1)
            self.assertTrue(
                all(
                    request["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "LOW"}
                    for request in [*direct, *proxied]
                )
            )

    @unittest.skipUnless(IMAGE, "Explicit Docker image required")
    def test_native_session_recovery_isolation_fatal_limit_and_history(self) -> None:
        self.only_slope(second=True)
        replies = [
            (200, native(call({"code": "x=42\nraise ValueError('ordinary failure')"}))),
            (
                200,
                native(
                    {
                        **call({"code": "print(x+1)"}),
                        "functionCall": {
                            "name": "python_execute",
                            "id": "second-id",
                            "args": {"code": "print(x+1)"},
                        },
                    }
                ),
            ),
            (200, native(part(final()))),
            (200, native(call({"code": "print('x' in globals())"}))),
            (
                200,
                native(
                    {
                        **call({"code": "while True: pass"}),
                        "functionCall": {
                            "name": "python_execute",
                            "id": "second-id",
                            "args": {"code": "while True: pass"},
                        },
                    }
                ),
            ),
        ]
        with server(replies) as (endpoint, requests):
            config = self.options(endpoint, "gemini", "tools")
            config["sandbox_image"] = IMAGE
            self.save(config)
            result = run_project(self.config, allow_network=True)
        self.assertEqual([row.total for row in result.works], ["3.75", None])
        self.assertEqual(len(requests), 5)
        self.assertEqual(
            requests[0]["generationConfig"]["thinkingConfig"], {"thinkingLevel": "LOW"}
        )
        self.assertEqual(requests[1]["contents"][1]["parts"][0]["thoughtSignature"], "c2ln")
        tool_result = requests[1]["contents"][2]["parts"][0]["functionResponse"]
        self.assertEqual(
            (tool_result["id"], tool_result["response"]["status"]), ("tool-id", "execution_error")
        )
        self.assertEqual(
            requests[2]["contents"][-1]["parts"][0]["functionResponse"]["response"]["stdout"],
            "43\n",
        )
        self.assertIn("responseJsonSchema", requests[2]["generationConfig"])
        self.assertEqual(len(requests[3]["contents"]), 1)
        tool_dir = (result.output / result.works[1].report).parent / "grading"
        isolation = json.loads((tool_dir / "tool-01.json").read_bytes())["result"]
        self.assertEqual(isolation["stdout"], "False\n")
        fatal = json.loads((tool_dir / "tool-02.json").read_bytes())["result"]
        self.assertIn(fatal["status"], ("resource_limit", "timeout"))
        self.assertNotEqual(result.works[1].failure, "tool_cleanup_failure")

    @unittest.skipUnless(IMAGE, "Explicit Docker image required")
    def test_public_bcheck_rejects_foreign_reference(self) -> None:
        self.only_slope()
        checks = {
            "checks": [
                {
                    "criterion_id": "method",
                    "claim": "The derivative is 12",
                    "code": "v=12; print(v)",
                },
                {
                    "criterion_id": "value",
                    "claim": "The derivative is positive",
                    "code": "print(v>0)",
                },
            ]
        }
        with server([(200, native(call(checks))), (200, native(part(final(check="foreign"))))]) as (
            endpoint,
            requests,
        ):
            config = self.options(
                endpoint, "gemini", {"mode": "tools", "check_contract": "criterion-checks-1"}
            )
            config["sandbox_image"] = IMAGE
            config["limits"] = {"max_rounds": 2, "max_tool_calls": 1}
            self.save(config)
            result = run_project(self.config, allow_network=True)
        self.assertEqual(result.works[0].status, "technical_failure")
        self.assertIsNone(result.works[0].total)
        schema = requests[-1]["generationConfig"]["responseJsonSchema"]
        self.assertIn("audit", schema["properties"]["decisions"]["items"]["properties"])

    @unittest.skipUnless(IMAGE, "Explicit Docker image required")
    def test_public_catalog_and_staged_native(self) -> None:
        self.only_slope()
        catalog = self.root / "catalog"
        catalog.mkdir()
        (catalog / "square.py").write_text(
            "def run(arguments, config):\n    return {'value': arguments['x']**2}\n"
        )
        (catalog / "tools.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "tools": [
                        {
                            "name": "square",
                            "version": "1",
                            "description": "Square an integer",
                            "source": "square.py",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "x": {"type": "integer", "minimum": -100, "maximum": 100}
                                },
                                "required": ["x"],
                                "additionalProperties": False,
                            },
                        }
                    ],
                }
            )
        )
        observation = json.dumps(
            {
                "observations": ["Confirmed sample"],
                "suspected_errors": [],
                "assumptions": [],
                "possible_checks": [],
                "limitations": None,
            }
        )
        replies = [
            (200, native(call({"x": 3}, name="square"))),
            (200, native(part(observation))),
            (200, native(part(final()))),
        ]
        with server(replies) as (endpoint, requests):
            config = self.options(
                endpoint,
                "gemini",
                {
                    "mode": "staged",
                    "tools": [{"name": "square", "version": "1"}],
                    "stages": [
                        {"kind": "analysis", "tools": True},
                        {"kind": "grading", "tools": False},
                    ],
                },
            )
            config.update(
                sandbox_image=IMAGE,
                tool_catalog="catalog/tools.json",
                limits={"max_rounds": 3, "max_tool_calls": 1},
            )
            self.save(config)
            result = run_project(self.config, allow_network=True)
        self.assertEqual(result.works[0].total, "3.75")
        self.assertIn(
            '"value":9',
            requests[1]["contents"][-1]["parts"][0]["functionResponse"]["response"]["stdout"],
        )
        self.assertEqual(len(requests[2]["contents"]), 1)
        self.assertIn("prior_model_observations", str(requests[2]["contents"]))
