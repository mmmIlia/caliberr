"""Engineering adapter: UTF-8 files/stdout and exit codes, no grading rules."""

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from .bundles import freeze_bundle
from .codec import MAX_JSON_BYTES, decode_request, encode_json
from .core import evaluate
from .demo import limit_demo_rubric
from .direct import ChatCompletionsProvider, ModelEvaluator
from .file_batch import BatchInputError
from .models import (
    AssessmentBundle,
    ContractError,
    DirectEvaluator,
    EvaluationRequest,
    EvaluationResult,
    ModelPlan,
    Rejected,
)
from .project import run_project
from .replay import RecordedProvider, UnboundRecordedProvider
from .scoring import ScoredResult, evaluate_scored
from .scripted import ScriptedEvaluator


def main(argv: Sequence[str] | None = None, *, evaluator: DirectEvaluator | None = None) -> int:
    parser = argparse.ArgumentParser(prog="caliberr")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="Evaluate a local project from one config")
    run.add_argument("--config", type=Path, default=Path("caliberr.json"))
    run.add_argument("--allow-network", action="store_true", help="Explicitly allow model requests")
    command = commands.add_parser(
        "evaluate",
        help="Scripted or explicitly configured model hypotheses; never an official grade",
    )
    command.add_argument("--input", required=True)
    command.add_argument(
        "--demo-scoring",
        action="store_true",
        help="Synthetic test-only points from the fixed limit-demo map; never teacher approval",
    )
    transport = command.add_mutually_exclusive_group()
    transport.add_argument("--endpoint")
    transport.add_argument(
        "--replay-response", type=Path, help="Offline saved response replay; not a new model call"
    )
    transport.add_argument(
        "--unbound-replay-response",
        type=Path,
        help="Unbound test bytes, not a matched historical analysis",
    )
    command.add_argument("--provider-id")
    command.add_argument("--api-key-env", default="CALIBERR_API_KEY")
    command.add_argument("--allow-network", action="store_true")
    command.add_argument(
        "--record-dir", help="Explicit synthetic smoke inputs/raw provider response/result"
    )
    freeze = commands.add_parser(
        "freeze", help="Validate/freeze a draft bundle without approving or scoring"
    )
    freeze.add_argument("--input", required=True)
    args = parser.parse_args(argv)
    if args.command == "run":
        try:
            project = run_project(args.config, allow_network=args.allow_network)
        except BatchInputError as exc:
            print(f"caliberr run: {exc}", file=sys.stderr)
            return 2
        print("Task / submission\tScore\tStatus")
        for work in project.works:
            score = work.total if work.total is not None else "—"
            print(f"{work.task} / {work.submission}\t{score}/{work.maximum}\t{work.status}")
        print(f"Reports: {project.output}")
        return (
            3
            if any(work.status in {"technical_failure", "input_rejected"} for work in project.works)
            else 0
        )
    replay_path = (
        (args.replay_response or args.unbound_replay_response)
        if args.command == "evaluate"
        else None
    )
    if args.command == "evaluate" and args.unbound_replay_response and not args.demo_scoring:
        parser.error("unbound replay requires --demo-scoring for machine-readable v3 origin")
    if replay_path and args.allow_network:
        parser.error("replay cannot enable network")
    try:
        result: EvaluationResult | AssessmentBundle | ScoredResult
        try:
            with open(args.input, "rb") as stream:
                data = stream.read(MAX_JSON_BYTES + 1)
            source: str | Rejected = (
                Rejected((ContractError("", "invalid_structure"),))
                if len(data) > MAX_JSON_BYTES
                else data.decode("utf-8", errors="strict")
            )
        except (OSError, UnicodeError):
            source = Rejected((ContractError("", "invalid_structure"),))
        if isinstance(source, Rejected):
            result = source
        elif args.command == "freeze":
            result = freeze_bundle(source)
        else:
            request = decode_request(source)
            if (
                replay_path
                and isinstance(request, EvaluationRequest)
                and not isinstance(request.plan, ModelPlan)
            ):
                request = Rejected(
                    (ContractError("/plan", "unsupported_plan"),), request.schema_version
                )
            target: Path | None = None
            if args.record_dir and isinstance(request, EvaluationRequest):
                target = Path(args.record_dir)
                # A new recording directory avoids mixing a new timeout with an old reply.
                target.mkdir(parents=True, exist_ok=False)
                (target / "request.json").write_text(encode_json(request), encoding="utf-8")
            selected = evaluator
            if (
                selected is None
                and isinstance(request, EvaluationRequest)
                and isinstance(request.plan, ModelPlan)
            ):
                replay_provider = (
                    UnboundRecordedProvider if args.unbound_replay_response else RecordedProvider
                )
                provider = (
                    replay_provider(args.provider_id or request.plan.model.provider, replay_path)
                    if replay_path
                    else ChatCompletionsProvider(
                        args.provider_id or request.plan.model.provider,
                        args.endpoint or "",
                        os.environ.get(args.api_key_env, ""),
                        bool(args.allow_network and args.provider_id and args.endpoint),
                    )
                )

                def record(payload: bytes, raw: bytes | None) -> None:
                    assert target is not None
                    (target / "provider_request.json").write_bytes(payload)
                    if raw is not None:
                        (target / "provider_response.bin").write_bytes(raw)

                if replay_path:
                    print("caliberr: recorded replay (no model call)", file=sys.stderr)
                selected = ModelEvaluator(
                    request.plan.model, provider, record if target is not None else None
                )
            if isinstance(request, Rejected):
                result = request
            else:
                chosen = selected if selected is not None else ScriptedEvaluator()
                result = (
                    evaluate_scored(request, evaluator=chosen, demo_rubric=limit_demo_rubric())
                    if args.demo_scoring
                    else evaluate(request, evaluator=chosen)
                )
            if target is not None:
                (target / "result.json").write_text(encode_json(result), encoding="utf-8")
        if args.command == "evaluate" and args.demo_scoring and isinstance(result, Rejected):
            result = ScoredResult(result, None, "input_rejected")
        output = (encode_json(result) + "\n").encode("utf-8")
        sys.stdout.buffer.write(output)
        status_result = result.analysis if isinstance(result, ScoredResult) else result
        if isinstance(status_result, Rejected):
            print("caliberr: rejected", file=sys.stderr)
            return 2
        if isinstance(status_result, AssessmentBundle):
            return 0
        if status_result.proposal.execution == "technical_failure":
            print(
                "caliberr: technical_failure (" + status_result.proposal.failures[0].code + ")",
                file=sys.stderr,
            )
            return 3
        return 0
    except Exception:
        # Only the process boundary catches program bugs. No traceback/exception text:
        # adapters may have embedded original student text in their exception message.
        print("caliberr: unexpected internal error", file=sys.stderr)
        return 1
