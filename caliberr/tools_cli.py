"""Explicit experimental CLI, separate from immutable legacy evaluate/replay commands."""

import argparse
import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .codec import MAX_JSON_BYTES, InvalidContract, encode_json, load_json
from .demo import limit_demo_rubric
from .direct import ChatCompletionsProvider, TextProvider
from .models import AdapterError, ModelPlan, Proposed, Rejected
from .python_tool import PythonTool
from .tool_analysis import decode_tool_request, evaluate_tools


@dataclass
class ScriptedDialogue:
    """Unbound, authored test responses. Never matched replay or real model inference."""

    id: str
    responses: tuple[bytes, ...]
    position: int = 0

    def complete(self, payload: bytes, *, timeout_ms: int) -> bytes:
        if self.position >= len(self.responses):
            raise AdapterError()
        raw = self.responses[self.position]
        self.position += 1
        return raw


def read_bounded(path: Path) -> str:
    with path.open("rb") as stream:
        raw = stream.read(MAX_JSON_BYTES + 1)
    if len(raw) > MAX_JSON_BYTES:
        raise InvalidContract()
    return raw.decode("utf-8", errors="strict")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="caliberr-tools")
    parser.add_argument("--input", type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--scripted-dialogue", type=Path, help="Unbound scripted test, no LLM inference"
    )
    source.add_argument("--endpoint", help="Requires separate owner/network/budget permission")
    parser.add_argument(
        "--sandbox-image", help="Trusted built image SHA-256 ID; no tag or automatic pull"
    )
    parser.add_argument("--api-key-env", default="GROQ_API_KEY")
    parser.add_argument("--allow-network", action="store_true")
    parser.add_argument(
        "--demo-scoring", action="store_true", help="Fixed synthetic limit-demo only"
    )
    parser.add_argument("--record-dir", type=Path)
    args = parser.parse_args(argv)
    if args.scripted_dialogue and args.allow_network:
        parser.error("Scripted dialogue cannot enable provider networking")
    if args.endpoint and not args.allow_network:
        parser.error("Endpoint requires explicit --allow-network permission")
    try:
        config = decode_tool_request(read_bounded(args.input))
        assert isinstance(config.request.plan, ModelPlan)
        provider: TextProvider
        if args.scripted_dialogue:
            value = load_json(read_bounded(args.scripted_dialogue))
            if (
                type(value) is not dict
                or set(value) != {"schema_version", "responses"}
                or value["schema_version"] != 1
                or type(value["responses"]) is not list
                or not 1 <= len(value["responses"]) <= 8
                or any(type(v) is not str for v in value["responses"])
            ):
                raise InvalidContract()
            provider = ScriptedDialogue(
                config.request.plan.model.provider,
                tuple(str(v).encode("utf-8") for v in value["responses"]),
            )
        else:
            provider = ChatCompletionsProvider(
                config.request.plan.model.provider,
                args.endpoint,
                os.environ.get(args.api_key_env, ""),
                args.allow_network,
            )
        tools = (PythonTool(args.sandbox_image),) if args.sandbox_image else ()
        if config.tools_enabled and not tools:
            parser.error("Enabled Python tool requires --sandbox-image (no host fallback)")
        if args.record_dir:
            args.record_dir.mkdir(parents=True, exist_ok=False)
            (args.record_dir / "request.json").write_text(encode_json(config), encoding="utf-8")
        result = evaluate_tools(
            config,
            provider=provider,
            tools=tools,
            demo_rubric=limit_demo_rubric() if args.demo_scoring else None,
        )
        output = encode_json(result) + "\n"
        if args.record_dir:
            (args.record_dir / "result.json").write_text(output, encoding="utf-8")
        sys.stdout.buffer.write(output.encode("utf-8"))
        if isinstance(result.analysis.analysis, Rejected):
            return 2
        if isinstance(result.analysis.analysis, Proposed):
            return 3 if result.analysis.analysis.proposal.execution == "technical_failure" else 0
        return 1
    except (InvalidContract, UnicodeError, OSError, ValueError):
        print("caliberr-tools: invalid input or configuration", file=sys.stderr)
        return 2
    except Exception:
        print("caliberr-tools: unexpected internal error", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
