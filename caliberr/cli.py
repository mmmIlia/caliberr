"""Engineering adapter: UTF-8 files/stdout and exit codes, no grading rules."""

import argparse
import sys
from collections.abc import Sequence

from .codec import MAX_JSON_BYTES, decode_request, encode_json
from .core import evaluate
from .models import ContractError, DirectEvaluator, EvaluationRequest, EvaluationResult, Rejected
from .scripted import ScriptedEvaluator


def main(argv: Sequence[str] | None = None, *, evaluator: DirectEvaluator | None = None) -> int:
    parser = argparse.ArgumentParser(prog="caliberr")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser(
        "evaluate", help="Offline scripted synthetic proposal (not a grade)"
    )
    command.add_argument("--input", required=True)
    args = parser.parse_args(argv)
    try:
        result: EvaluationResult
        request: EvaluationRequest | Rejected
        try:
            with open(args.input, "rb") as stream:
                data = stream.read(MAX_JSON_BYTES + 1)
            if len(data) > MAX_JSON_BYTES:
                request = Rejected((ContractError("", "invalid_structure"),))
            else:
                request = decode_request(data.decode("utf-8", errors="strict"))
        except (OSError, UnicodeError):
            request = Rejected((ContractError("", "invalid_structure"),))
        result = (
            request
            if isinstance(request, Rejected)
            else evaluate(
                request,
                evaluator=evaluator if evaluator is not None else ScriptedEvaluator(),
            )
        )
        output = (encode_json(result) + "\n").encode("utf-8")
        sys.stdout.buffer.write(output)
        if isinstance(result, Rejected):
            print("caliberr: rejected", file=sys.stderr)
            return 2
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
