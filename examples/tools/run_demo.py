"""Installed API/CLI + three-arm OFFLINE diagnostic. No model API/network calls.

Every new-prompt reply is authored, unbound SCRIPTED input. Only the direct baseline
uses original, matched local Groq records. This is an executable mechanism experiment,
NOT an empirical measurement of model rescue/harm/accuracy.
"""

import argparse
import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

from caliberr.codec import canonical_json, decode_request, encode_json
from caliberr.demo import limit_demo_rubric
from caliberr.direct import ModelEvaluator
from caliberr.models import EvaluationRequest, ModelPlan, Proposed
from caliberr.python_tool import PythonTool
from caliberr.replay import RecordedProvider
from caliberr.scoring import evaluate_scored
from caliberr.tool_analysis import decode_tool_request, evaluate_tools
from caliberr.tools_cli import ScriptedDialogue

HERE = Path(__file__).resolve().parent
RECORDS = HERE.parent / "direct/experiments/groq-no-spans-2026-11-06"


def levels(value: Any) -> list[str | None]:
    return [d["level_id"] for d in value["analysis"]["analysis"]["proposal"]["decisions"]]


def run(image: str, output: Path) -> None:
    output.mkdir(parents=True, exist_ok=False)
    tool = PythonTool(image)
    # Every launch is a fresh container. "cold" means first measured launch with image
    # already built/cached; Docker VM boot/image pull are NOT included in these timings.
    overhead = [
        tool.execute({"code": "import sympy; print(sympy.__version__)"}, timeout_ms=8000)
        for _ in range(3)
    ]
    assert all(r.status == "ok" for r in overhead)
    rows = []
    for path in sorted((HERE / "cases").iterdir()):
        if not path.is_dir():
            continue
        config = decode_tool_request((path / "request.json").read_text(encoding="utf-8"))
        assert isinstance(config.request.plan, ModelPlan)
        raw = json.loads((path / "dialogue.json").read_text(encoding="utf-8"))["responses"]
        responses = tuple(s.encode("utf-8") for s in raw)
        rubric = limit_demo_rubric() if path.name == "L-A1" else None
        enabled = evaluate_tools(
            config,
            provider=ScriptedDialogue(config.request.plan.model.provider, responses),
            tools=(tool,),
            demo_rubric=rubric,
        )
        assert enabled.failure is None
        assert (
            sum(json.loads(e.payload)["max_completion_tokens"] for e in enabled.exchanges)
            <= config.budget.max_output_tokens_total
        )
        if path.name.endswith("-sequential"):
            assert len(enabled.exchanges) == 3 and len(enabled.tools) == 2
            assert [json.loads(e.payload)["max_completion_tokens"] for e in enabled.exchanges] == [
                2048,
                2048,
                2048,
            ]
        assert (
            "".join(e.result.stdout for e in enabled.tools)
            == (path / "expected_stdout.txt").read_text()
        )
        disabled_config = replace(config, tools_enabled=False)
        # Deliberately controlled same-final response. Not a second real inference.
        disabled = evaluate_tools(
            disabled_config,
            provider=ScriptedDialogue(config.request.plan.model.provider, (responses[-1],)),
            tools=(tool,),
            demo_rubric=rubric,
        )
        assert disabled.tools == () and disabled.failure is None
        target = output / path.name
        target.mkdir()
        (target / "enabled.json").write_text(encode_json(enabled), encoding="utf-8")
        (target / "disabled.json").write_text(encode_json(disabled), encoding="utf-8")
        cli = subprocess.run(
            [
                sys.executable,
                "-I",
                "-m",
                "caliberr.tools_cli",
                "--input",
                str(path / "request.json"),
                "--scripted-dialogue",
                str(path / "dialogue.json"),
                "--sandbox-image",
                image,
                *(["--demo-scoring"] if path.name == "L-A1" else []),
            ],
            capture_output=True,
            timeout=30,
        )
        assert cli.returncode == 0, cli.stderr
        cli_value = json.loads(cli.stdout)
        api_value = json.loads(encode_json(enabled))
        assert levels(cli_value) == levels(api_value)
        assert [e["result"]["stdout"] for e in cli_value["tools"]] == [
            e.result.stdout for e in enabled.tools
        ]
        assert cli_value["analysis"]["scoring"] == api_value["analysis"]["scoring"]
        assert (
            cli_value["analysis"]["analysis"]["proposal"]["decisions"]
            == api_value["analysis"]["analysis"]["proposal"]["decisions"]
        )
        (target / "cli.json").write_bytes(cli.stdout)
        baseline: Any = None
        basecase = path.name.removesuffix("-sequential")
        baseline_path = RECORDS / f"{basecase}--direct-2-no-spans"
        if path.name == "L-A1":
            baseline_path = HERE.parent / "direct/experiments/groq-closeout-2026-11-06/API-correct"
        if baseline_path.is_dir():
            request = decode_request((baseline_path / "request.json").read_text(encoding="utf-8"))
            assert isinstance(request, EvaluationRequest) and isinstance(request.plan, ModelPlan)
            assert (
                request.bundle == config.request.bundle
                and request.submission == config.request.submission
            )
            baseline = evaluate_scored(
                request,
                evaluator=ModelEvaluator(
                    request.plan.model,
                    RecordedProvider(
                        request.plan.model.provider, baseline_path / "provider_response.bin"
                    ),
                ),
            )
            assert isinstance(baseline.analysis, Proposed)
            assert baseline.analysis.proposal.execution == "ok"
            assert baseline.analysis_origin.binding == "matched"
            (target / "historical_direct.json").write_text(encode_json(baseline), encoding="utf-8")
        rows.append(
            {
                "case": path.name,
                "historical_direct_levels": [
                    d.level_id for d in baseline.analysis.proposal.decisions
                ]
                if baseline
                else None,
                "historical_origin": "matched_local_record" if baseline else "unavailable_new_case",
                "new_prompt_disabled_levels": levels(json.loads(encode_json(disabled))),
                "new_prompt_enabled_levels": levels(api_value),
                "new_prompt_origin": "authored_unbound_scripted_not_model_inference",
                "provider_exchanges": len(enabled.exchanges),
                "actual_network_calls": 0,
                "reported_new_model_tokens": None,
                "actual_tool_calls": len(enabled.tools),
                "tool_elapsed_ms": sum(e.result.elapsed_ms for e in enabled.tools),
                "tool_stdout": [e.result.stdout for e in enabled.tools],
                "requested_output_tokens": [
                    json.loads(e.payload)["max_completion_tokens"] for e in enabled.exchanges
                ],
                "trace_bytes_used": len(
                    canonical_json(
                        {"exchanges": api_value["exchanges"], "tools": api_value["tools"]}
                    ).encode("utf-8")
                ),
                "elapsed_ms": enabled.elapsed_ms,
                "mathematical_verification": "not_established",
                "expert_diagnostic": "known_false_acceptance_due_to_wrong_transcription"
                if path.name == "transcription"
                else "see human oracle and rationale, not expert gold",
            }
        )
    summary = {
        "kind": "offline_tool_diagnostic",
        "image": image,
        "cases": rows,
        "first_cached_image_launch_ms": overhead[0].elapsed_ms,
        "warm_fresh_container_launch_ms": [r.elapsed_ms for r in overhead[1:]],
        "cold_vm_boot_or_image_pull_ms": None,
        "new_provider_cost": "0 (no network inference)",
        "new_provider_tokens": None,
        "empirical_model_rescue": None,
        "empirical_model_harm": None,
        "accuracy": None,
        "mae": None,
        "limitations": "Historical baseline vs authored scripted replies cannot estimate model improvement. New tools-disabled replies deliberately equal tools-enabled finals. Prompt, provenance and budgets differ; no causal attribution. One deliberately false transcription acceptance remains. No teacher gold or live Groq authorization.",
    }
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--sandbox-image", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.sandbox_image, args.output)
