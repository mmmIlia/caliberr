"""Scripted protocol tests; not measurements of real model mathematical quality."""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from test_direct import ROOT, rehash_request, request_for

from caliberr.codec import InvalidContract, canonical_json, encode_json, to_wire
from caliberr.demo import limit_demo_rubric
from caliberr.models import AdapterError, ModelPlan, Proposed
from caliberr.python_tool import PythonTool
from caliberr.tool_analysis import (
    PROMPT_VERSION,
    ToolBudget,
    ToolRequest,
    decode_tool_request,
    evaluate_tools,
)
from caliberr.tool_contracts import ToolResult
from caliberr.tools_cli import ScriptedDialogue


def config_for(case: str = "L-A1") -> ToolRequest:
    raw = (
        json.loads(
            (
                ROOT
                / "examples/direct/experiments/groq-closeout-2026-11-06/API-correct/request.json"
            ).read_text()
        )
        if case == "L-A1"
        else to_wire(request_for(case))
    )
    assert isinstance(raw, dict)
    plan = raw["plan"]
    assert isinstance(plan, dict) and isinstance(plan["model"], dict)
    plan["model"]["prompt_version"] = PROMPT_VERSION
    plan["model"]["provider"] = "fake-http"
    plan["model"]["model"] = "fake-model-1"
    return ToolRequest(rehash_request(raw))


def reply(
    config: ToolRequest,
    *,
    calls: list[Any] | None = None,
    levels: tuple[str | None, ...] | None = None,
) -> bytes:
    assert isinstance(config.request.plan, ModelPlan)
    message: dict[str, Any] = {"role": "assistant", "content": None}
    if calls is not None:
        message["tool_calls"] = calls
    else:
        levels = levels or tuple("2" for _ in config.request.bundle.criteria)
        message["content"] = json.dumps(
            {
                "decisions": [
                    {
                        "criterion_id": c.id,
                        "level_id": level,
                        "rationale": "SCRIPTED hypothesis",
                        "unresolved_reason": "missing condition" if level is None else None,
                    }
                    for c, level in zip(config.request.bundle.criteria, levels, strict=True)
                ]
            }
        )
    return json.dumps(
        {
            "model": config.request.plan.model.model,
            "choices": [
                {"finish_reason": "tool_calls" if calls is not None else "stop", "message": message}
            ],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20},
        }
    ).encode()


def call(cid: str = "call_1", name: str = "echo", args: str = '{"text":"hello"}') -> dict[str, Any]:
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": args}}


@dataclass
class EchoTool:
    """Different schema/implementation; no changes to loop/Core/scorer needed."""

    name: str = "echo"
    description: str = "Test string echo, not a mathematical checker"
    count: int = 0
    status: str = "ok"

    @property
    def parameters(self) -> Any:
        return {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
            "additionalProperties": False,
        }

    def execute(self, arguments: Any, *, timeout_ms: int) -> ToolResult:
        self.count += 1
        if type(arguments) is not dict or set(arguments) != {"text"}:
            return ToolResult("invalid_arguments", "", "", None, "echo-1", 0)
        return ToolResult(self.status, arguments["text"], "", 0, "echo-1", 0)  # type: ignore[arg-type]


class ToolAnalysisTests(unittest.TestCase):
    def test_no_tools_roundtrip_and_existing_decimal_scoring(self) -> None:
        config = replace(config_for(), tools_enabled=False)
        tool = EchoTool()
        result = evaluate_tools(
            decode_tool_request(encode_json(config)),
            provider=ScriptedDialogue("fake-http", (reply(config),)),
            tools=(tool,),
            demo_rubric=limit_demo_rubric(),
        )
        self.assertEqual(tool.count, 0)
        self.assertEqual(result.failure, None)
        self.assertEqual(result.analysis.scoring.total, "6")  # type: ignore[union-attr]
        self.assertEqual(result.mathematical_verification, "not_established")
        self.assertEqual(result.analysis.analysis_origin.kind, "injected")
        self.assertNotIn("tools", json.loads(result.exchanges[0].payload))
        self.assertEqual(
            json.loads(json.loads(result.exchanges[0].payload)["messages"][1]["content"]),
            json.loads(encode_json(config)),
        )

    def test_second_schema_multiple_calls_full_context_and_correct_ids(self) -> None:
        config = config_for()
        tool = EchoTool()
        first = reply(config, calls=[call(), call("call_2", args='{"text":"second"}')])
        result = evaluate_tools(
            config, provider=ScriptedDialogue("fake-http", (first, reply(config))), tools=(tool,)
        )
        self.assertIsNone(result.failure)
        self.assertEqual(tool.count, 2)
        before, after = [json.loads(e.payload) for e in result.exchanges]
        self.assertEqual(after["messages"][:2], before["messages"])
        self.assertEqual(after["messages"][2], json.loads(first)["choices"][0]["message"])
        self.assertEqual([m["tool_call_id"] for m in after["messages"][3:]], ["call_1", "call_2"])
        self.assertEqual(json.loads(after["messages"][3]["content"])["stdout"], "hello")
        self.assertEqual(before["tool_choice"], "auto")
        self.assertNotIn("store", before)

    def test_invalid_batch_never_runs_even_first_valid_tool(self) -> None:
        config = config_for()
        for bad in [
            call(cid="bad", name="unknown"),
            call(cid=""),
            call(cid="bad", args="not-json"),
            call(cid="bad", args='{"text":"x","text":"y"}'),
            {"type": "function", "function": {"name": "echo", "arguments": "{}"}},
            call(cid="call_1"),
        ]:
            with self.subTest(bad=bad):
                tool = EchoTool()
                result = evaluate_tools(
                    config,
                    provider=ScriptedDialogue("fake-http", (reply(config, calls=[call(), bad]),)),
                    tools=(tool,),
                )
                self.assertEqual(tool.count, 0)
                self.assertIsNotNone(result.failure)
                self.assertIsNone(result.analysis.scoring)

    def test_bad_final_levels_authority_and_utf8_rejected(self) -> None:
        config = config_for()
        valid = json.loads(reply(config))
        for raw in [b"\xff", b'{"model":NaN}', b"[]", reply(config, levels=("99", "2", "2"))]:
            result = evaluate_tools(config, provider=ScriptedDialogue("fake-http", (raw,)))
            self.assertIsNotNone(result.failure)
            self.assertIsNone(result.analysis.scoring)
        for extra in ("score", "checks", "approval"):
            bad = json.loads(json.dumps(valid))
            content = json.loads(bad["choices"][0]["message"]["content"])
            content[extra] = "forged"
            bad["choices"][0]["message"]["content"] = json.dumps(content)
            result = evaluate_tools(
                config, provider=ScriptedDialogue("fake-http", (json.dumps(bad).encode(),))
            )
            self.assertIsNotNone(result.failure)

    def test_tool_error_reaches_model_but_cannot_be_student_zero(self) -> None:
        config = config_for()
        for status in ("missing_dependency", "timeout", "execution_error", "resource_limit"):
            result = evaluate_tools(
                config,
                tools=(EchoTool(status=status),),
                provider=ScriptedDialogue(
                    "fake-http",
                    (reply(config, calls=[call()]), reply(config, levels=("0", "0", "0"))),
                ),
                demo_rubric=limit_demo_rubric(),
            )
            self.assertEqual(result.failure, "tool_failure_during_dialogue")
            self.assertIsNone(result.analysis.scoring)
            self.assertEqual(result.analysis.scoring_reason, "technical_failure")
            analysis = result.analysis.analysis
            assert isinstance(analysis, Proposed)
            self.assertTrue(all(d.level_id is None for d in analysis.proposal.decisions))
            self.assertIn(status, result.exchanges[1].payload)

    def test_budgets_context_calls_tokens_rounds_and_repeated_ids(self) -> None:
        config = config_for()
        scenarios = [
            (
                replace(config, budget=replace(config.budget, max_rounds=1)),
                "no_final_within_budget",
            ),
            (
                replace(config, budget=replace(config.budget, max_tool_calls=0)),
                "invalid_tool_call_or_final",
            ),
            (
                replace(config, budget=replace(config.budget, max_output_tokens_total=1)),
                "provider_token_budget_violation",
            ),
            (
                replace(config, budget=replace(config.budget, trace_bytes=1024)),
                "context_or_trace_budget",
            ),
            (config, "invalid_tool_call_or_final"),  # same call ID in another round
        ]
        for cfg, expected in scenarios:
            with self.subTest(expected=expected):
                result = evaluate_tools(
                    cfg,
                    tools=(EchoTool(),),
                    provider=ScriptedDialogue(
                        "fake-http", (reply(cfg, calls=[call()]), reply(cfg, calls=[call()]))
                    ),
                )
                self.assertEqual(result.failure, expected)
                self.assertIsNone(result.analysis.scoring)

    def test_provider_errors_timeout_late_reply_and_partial_final(self) -> None:
        config = config_for()
        for exception in (TimeoutError, AdapterError):

            class Broken:
                id = "fake-http"

                def complete(self, payload: bytes, *, timeout_ms: int) -> bytes:
                    raise exception()

            result = evaluate_tools(config, provider=Broken())
            self.assertIsNotNone(result.failure)
            self.assertIsNone(result.analysis.scoring)

        class Late:
            id = "fake-http"

            def complete(self, payload: bytes, *, timeout_ms: int) -> bytes:
                time.sleep(0.01)
                return reply(config)

        cfg = replace(config, budget=replace(config.budget, timeout_ms=1))
        self.assertIsNotNone(evaluate_tools(cfg, provider=Late()).failure)
        result = evaluate_tools(
            config,
            provider=ScriptedDialogue("fake-http", (reply(config, levels=(None, "2", "2")),)),
            demo_rubric=limit_demo_rubric(),
        )
        self.assertIsNone(result.failure)
        self.assertIsNone(result.analysis.scoring.total)  # type: ignore[union-attr]

    def test_stop_with_calls_disabled_tools_and_truncated_final(self) -> None:
        config = config_for()
        raw = json.loads(reply(config, calls=[call()]))
        raw["choices"][0]["finish_reason"] = "stop"
        for cfg, response in [
            (config, json.dumps(raw).encode()),
            (replace(config, tools_enabled=False), reply(config, calls=[call()])),
        ]:
            tool = EchoTool()
            result = evaluate_tools(
                cfg, provider=ScriptedDialogue("fake-http", (response,)), tools=(tool,)
            )
            self.assertIsNotNone(result.failure)
            self.assertEqual(tool.count, 0)
        raw = json.loads(reply(config))
        raw["choices"][0]["finish_reason"] = "length"
        self.assertIsNotNone(
            evaluate_tools(
                config, provider=ScriptedDialogue("fake-http", (json.dumps(raw).encode(),))
            ).failure
        )

    def test_unknown_criterion_and_trace_budget_escape_expansion(self) -> None:
        config = config_for()
        raw = json.loads(reply(config))
        content = json.loads(raw["choices"][0]["message"]["content"])
        content["decisions"][0]["criterion_id"] = "foreign-criterion"
        raw["choices"][0]["message"]["content"] = json.dumps(content)
        result = evaluate_tools(
            config, provider=ScriptedDialogue("fake-http", (json.dumps(raw).encode(),))
        )
        self.assertIsNotNone(result.failure)
        # A valid JSON assistant message with heavily escaped text must not overflow
        # the final report limit or be accepted after silently dropping evidence.
        raw = json.loads(reply(config))
        raw["choices"][0]["message"]["extra"] = "\\" * 50000
        cfg = replace(config, budget=replace(config.budget, trace_bytes=20000))
        result = evaluate_tools(
            cfg, provider=ScriptedDialogue("fake-http", (json.dumps(raw).encode(),))
        )
        self.assertEqual(result.failure, "trace_budget")
        self.assertEqual(result.exchanges[0].capture, "hash_only")
        self.assertIsNone(result.analysis.scoring)
        self.assertLess(len(encode_json(result).encode()), 10000)

    def test_sequential_tools_fit_round_budget_without_trusting_usage(self) -> None:
        raw = to_wire(config_for().request)
        assert isinstance(raw, dict) and isinstance(raw["plan"], dict)
        assert isinstance(raw["plan"]["model"], dict)
        raw["plan"]["model"]["max_output_tokens"] = 4096
        config = ToolRequest(rehash_request(raw))
        for usage in (
            None,
            {"completion_tokens": 0},
            {"completion_tokens": -1},
            {"completion_tokens": False},
            {"completion_tokens": "1"},
            {"completion_tokens": 0.0},
            {"completion_tokens": 20},
        ):
            with self.subTest(usage=usage):
                responses = []
                for response in (
                    reply(config, calls=[call()]),
                    reply(config, calls=[call("call_2")]),
                    reply(config),
                ):
                    value = json.loads(response)
                    value["usage"] = usage
                    responses.append(json.dumps(value).encode())
                tool = EchoTool()
                result = evaluate_tools(
                    config,
                    tools=(tool,),
                    provider=ScriptedDialogue("fake-http", tuple(responses)),
                    demo_rubric=limit_demo_rubric(),
                )
                self.assertIsNone(result.failure)
                self.assertEqual(result.analysis.scoring.total, "6")  # type: ignore[union-attr]
                self.assertEqual(tool.count, 2)
                payloads = [json.loads(e.payload) for e in result.exchanges]
                self.assertEqual([p["max_completion_tokens"] for p in payloads], [2048] * 3)
                self.assertLessEqual(sum(p["max_completion_tokens"] for p in payloads), 8192)
                for before, after in zip(payloads, payloads[1:]):
                    self.assertEqual(
                        after["messages"][: len(before["messages"])], before["messages"]
                    )
                    self.assertEqual(after["messages"][-1]["role"], "tool")
                self.assertEqual([e.call_id for e in result.tools], ["call_1", "call_2"])

    def test_four_rounds_and_later_context_limit_preserve_executed_history(self) -> None:
        raw = to_wire(config_for().request)
        assert isinstance(raw, dict) and isinstance(raw["plan"], dict)
        assert isinstance(raw["plan"]["model"], dict)
        raw["plan"]["model"]["max_output_tokens"] = 4096
        config = ToolRequest(rehash_request(raw))
        tool = EchoTool()
        responses = tuple(reply(config, calls=[call(f"call_{i}")]) for i in range(3)) + (
            reply(config),
        )
        result = evaluate_tools(
            config, provider=ScriptedDialogue("fake-http", responses), tools=(tool,)
        )
        self.assertIsNone(result.failure)
        self.assertEqual(tool.count, 3)
        self.assertEqual(len(result.exchanges), 4)
        self.assertEqual(
            sum(json.loads(e.payload)["max_completion_tokens"] for e in result.exchanges), 8192
        )
        # A later context overflow must retain the preceding actual tool action.
        raw["plan"]["model"]["max_input_bytes"] = 8192
        config = ToolRequest(rehash_request(raw))

        class LargeResult(EchoTool):
            def execute(self, arguments: Any, *, timeout_ms: int) -> ToolResult:
                self.count += 1
                return ToolResult("ok", "x" * 20000, "", 0, "test-large", 0)

        tool = LargeResult()
        provider = ScriptedDialogue("fake-http", (reply(config, calls=[call()]), reply(config)))
        result = evaluate_tools(config, provider=provider, tools=(tool,))
        self.assertEqual(result.failure, "context_or_trace_budget")
        self.assertEqual(provider.position, 1)
        self.assertEqual(tool.count, 1)
        self.assertEqual(len(result.tools), 1)
        self.assertEqual(result.tools[0].result.stdout, "x" * 20000)
        self.assertIsNone(result.analysis.scoring)

    def test_no_usage_cannot_bypass_hard_token_limit_or_run_unusable_tools(self) -> None:
        config = replace(config_for(), budget=ToolBudget(max_rounds=4, max_output_tokens_total=2))
        responses = []
        for i in range(4):
            value = json.loads(reply(config, calls=[call(f"call_{i}")]))
            value.pop("usage")
            responses.append(json.dumps(value).encode())
        tool = EchoTool()
        provider = ScriptedDialogue("fake-http", tuple(responses))
        result = evaluate_tools(config, provider=provider, tools=(tool,))
        self.assertIsNotNone(result.failure)
        self.assertEqual(provider.position, 2)
        self.assertEqual(tool.count, 1)  # No effect after the last affordable exchange.
        self.assertEqual(
            sum(json.loads(e.payload)["max_completion_tokens"] for e in result.exchanges), 2
        )
        self.assertIsNone(result.analysis.scoring)
        config = replace(config_for(), budget=ToolBudget(max_rounds=1))
        tool = EchoTool()
        result = evaluate_tools(
            config,
            tools=(tool,),
            provider=ScriptedDialogue("fake-http", (reply(config, calls=[call()]),)),
        )
        self.assertEqual(result.failure, "no_final_within_budget")
        self.assertEqual(tool.count, 0)

    def test_trace_review_counterexample_prevents_effect_at_7500_bytes(self) -> None:
        path = ROOT / "examples/tools/cases/I-W2"
        config = decode_tool_request((path / "request.json").read_text())
        config = replace(config, budget=replace(config.budget, trace_bytes=7500))
        assert isinstance(config.request.plan, ModelPlan)
        responses = json.loads((path / "dialogue.json").read_text())["responses"]
        tool = EchoTool(name="python_execute")
        provider = ScriptedDialogue(
            config.request.plan.model.provider, tuple(s.encode() for s in responses)
        )
        result = evaluate_tools(config, provider=provider, tools=(tool,))
        self.assertEqual(result.failure, "trace_budget")
        self.assertEqual(len(result.exchanges), 1)
        self.assertEqual(result.exchanges[0].capture, "full")
        self.assertEqual(tool.count, 0)  # This assertion FAILS on the reviewed HEAD.
        self.assertEqual(result.tools, ())
        trace = {"exchanges": to_wire(result.exchanges), "tools": to_wire(result.tools)}
        self.assertLessEqual(len(canonical_json(trace).encode()), config.budget.trace_bytes)

    def test_trace_budget_preserves_executed_first_action_and_blocks_second(self) -> None:
        config = replace(config_for(), budget=ToolBudget(trace_bytes=80000))

        class LargeResult(EchoTool):
            def execute(self, arguments: Any, *, timeout_ms: int) -> ToolResult:
                self.count += 1
                return ToolResult("ok", "x" * 20000, "", 0, "test-large", 0)

        tool = LargeResult()
        result = evaluate_tools(
            config,
            tools=(tool,),
            provider=ScriptedDialogue(
                "fake-http", (reply(config, calls=[call(), call("call_2")]),)
            ),
        )
        self.assertEqual(result.failure, "trace_budget")
        self.assertEqual(tool.count, 1)
        self.assertEqual(len(result.tools), 1)
        self.assertEqual(result.tools[0].call_id, "call_1")
        self.assertEqual(result.tools[0].result.stdout, "x" * 20000)
        trace = {"exchanges": to_wire(result.exchanges), "tools": to_wire(result.tools)}
        self.assertLessEqual(len(canonical_json(trace).encode()), config.budget.trace_bytes)

    def test_invalid_tool_completion_retains_bounded_execution_receipt(self) -> None:
        config = config_for()
        for bad in (
            None,
            ToolResult("ok", "x" * 65536, "", 0, "test", 0),
            ToolResult("ok", "\ud800", "", 0, "test", 0),
        ):

            class BrokenResult(EchoTool):
                def execute(self, arguments: Any, *, timeout_ms: int) -> Any:
                    self.count += 1
                    return bad

            tool = BrokenResult()
            result = evaluate_tools(
                config,
                tools=(tool,),
                provider=ScriptedDialogue("fake-http", (reply(config, calls=[call()]),)),
            )
            self.assertEqual(tool.count, 1)
            self.assertIsNotNone(result.failure)
            self.assertIsNone(result.analysis.scoring)
            self.assertEqual(len(result.tools), 1)
            self.assertEqual(result.tools[0].call_id, "call_1")
            self.assertEqual(result.tools[0].arguments, '{"text":"hello"}')
            self.assertEqual(result.tools[0].result.status, "invalid_output")
            self.assertLess(len(encode_json(result).encode()), config.budget.trace_bytes)

    def test_late_tool_retains_result_and_cannot_produce_grade(self) -> None:
        clock = [0.0]

        class LateTool(EchoTool):
            def execute(self, arguments: Any, *, timeout_ms: int) -> ToolResult:
                clock[0] = 1.0
                return super().execute(arguments, timeout_ms=timeout_ms)

        config = replace(config_for(), budget=ToolBudget(timeout_ms=10))
        provider = ScriptedDialogue("fake-http", (reply(config, calls=[call()]), reply(config)))
        with patch("caliberr.tool_analysis.time.monotonic", side_effect=lambda: clock[0]):
            result = evaluate_tools(config, provider=provider, tools=(LateTool(),))
        self.assertEqual(result.failure, "dialogue_timeout")
        self.assertEqual(provider.position, 1)
        self.assertEqual(result.tools[0].result.stdout, "hello")
        self.assertIsNone(result.analysis.scoring)

    def test_flooding_attach_is_disconnected_before_container_cleanup(self) -> None:
        # Deterministic regression for the real Linux CI flooding failure. No model
        # code or Docker command is executed here; real container coverage is separate.
        stdout_r, stdout_w = os.pipe()
        stderr_r, stderr_w = os.pipe()
        os.write(stdout_w, b"x" * 512)
        os.close(stdout_w)
        os.close(stderr_w)
        process = MagicMock()
        process.stdout = os.fdopen(stdout_r, "rb")
        process.stderr = os.fdopen(stderr_r, "rb")
        state = {"running": True}
        process.poll.side_effect = lambda: None if state["running"] else -9
        process.kill.side_effect = lambda: state.update(running=False)
        process.wait.return_value = -9

        def cleanup(*args: Any, **kwargs: Any) -> Any:
            self.assertFalse(state["running"])
            self.assertTrue(process.stdout.closed)
            self.assertTrue(process.stderr.closed)
            return subprocess.CompletedProcess(args[0], 0, b"", b"")

        with (
            patch("caliberr.python_tool.subprocess.Popen", return_value=process),
            patch("caliberr.python_tool.subprocess.run", side_effect=cleanup),
        ):
            result = PythonTool("sha256:" + "0" * 64, output_bytes=256).execute(
                {"code": "never executed"}, timeout_ms=8000
            )
        self.assertEqual(result.status, "output_limit")
        self.assertEqual(len(result.stdout), 256)

    def test_invalid_api_configuration_before_effects(self) -> None:
        config = config_for()
        for cfg in (
            replace(config, tools_enabled=1),  # type: ignore[arg-type]
            replace(config, budget=ToolBudget(max_rounds=True)),
            replace(config, budget=ToolBudget(timeout_ms=0)),
        ):
            provider = ScriptedDialogue("fake-http", ())
            with self.assertRaises(InvalidContract):
                evaluate_tools(cfg, provider=provider)
            self.assertEqual(provider.position, 0)

    def test_api_cli_semantic_parity_no_tools_and_failure(self) -> None:
        config = replace(config_for(), tools_enabled=False)
        for raw in (reply(config), b"damaged"):
            api = evaluate_tools(config, provider=ScriptedDialogue("fake-http", (raw,)))
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp)
                (path / "input.json").write_text(encode_json(config))
                (path / "dialogue.json").write_text(
                    json.dumps({"schema_version": 1, "responses": [raw.decode()]})
                )
                cli = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "caliberr.tools_cli",
                        "--input",
                        str(path / "input.json"),
                        "--scripted-dialogue",
                        str(path / "dialogue.json"),
                    ],
                    capture_output=True,
                )
            wire = json.loads(cli.stdout)
            self.assertEqual(wire["analysis"], json.loads(encode_json(api.analysis)))
            self.assertEqual(wire["failure"], api.failure)
            self.assertEqual(cli.returncode, 3 if api.failure else 0)
