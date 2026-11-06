"""Engineering adapter: UTF-8 files/stdout and exit codes, no grading rules."""

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from .bundles import freeze_bundle
from .codec import MAX_JSON_BYTES, decode_request, encode_json
from .core import evaluate
from .direct import ChatCompletionsProvider, ModelEvaluator
from .models import (
    AssessmentBundle,
    ContractError,
    DirectEvaluator,
    EvaluationRequest,
    EvaluationResult,
    ModelPlan,
    Rejected,
)
from .scripted import ScriptedEvaluator


def main(argv: Sequence[str] | None = None, *, evaluator: DirectEvaluator | None = None) -> int:
    parser = argparse.ArgumentParser(prog="caliberr")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser(
        "evaluate",
        help="Scripted or explicitly configured model hypotheses; never an official grade",
    )
    command.add_argument("--input", required=True)
    command.add_argument("--endpoint")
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
    try:
        result: EvaluationResult | AssessmentBundle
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
                provider = ChatCompletionsProvider(
                    args.provider_id or request.plan.model.provider,
                    args.endpoint or "",
                    os.environ.get(args.api_key_env, ""),
                    bool(args.allow_network and args.provider_id and args.endpoint),
                )

                def record(payload: bytes, raw: bytes | None) -> None:
                    assert target is not None
                    (target / "provider_request.json").write_bytes(payload)
                    if raw is not None:
                        (target / "provider_response.bin").write_bytes(raw)

                selected = ModelEvaluator(
                    request.plan.model, provider, record if target is not None else None
                )
            result = (
                request
                if isinstance(request, Rejected)
                else evaluate(
                    request,
                    evaluator=selected if selected is not None else ScriptedEvaluator(),
                )
            )
            if target is not None:
                (target / "result.json").write_text(encode_json(result), encoding="utf-8")
        output = (encode_json(result) + "\n").encode("utf-8")
        sys.stdout.buffer.write(output)
        if isinstance(result, Rejected):
            print("caliberr: rejected", file=sys.stderr)
            return 2
        if isinstance(result, AssessmentBundle):
            return 0
        if result.proposal.execution == "technical_failure":
            print(
                "caliberr: technical_failure (" + result.proposal.failures[0].code + ")",
                file=sys.stderr,
            )
            return 3
        return 0
    except Exception:
        # Only the process boundary catches program bugs. No traceback/exception text:
        # adapters may have embedded original student text in their exception message.
        print("caliberr: unexpected internal error", file=sys.stderr)
        return 1
