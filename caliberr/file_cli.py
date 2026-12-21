"""CLI for the local file workflow. Network and controlled fixtures are explicit."""

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from urllib.parse import urlsplit

from .codec import InvalidContract, _array, _obj, _text, encode_json, load_json
from .direct import ChatCompletionsProvider
from .file_batch import BatchInputError, ProviderFactory, read_controlled_input, run_file_batch
from .tools_cli import ScriptedDialogue


def _controlled(path: Path, provider_id: str) -> ProviderFactory:
    responses: dict[tuple[str, str], tuple[bytes, ...]] = {}
    root = _obj(load_json(read_controlled_input(path)), "", "schema_version dialogues")
    if type(root["schema_version"]) is not int or root["schema_version"] != 1:
        raise InvalidContract("/schema_version")
    for item in _array(root["dialogues"], "/dialogues", maximum=64):
        row = _obj(item, "/dialogues", "task_id submission_id responses")
        key = (_text(row["task_id"], "/task_id"), _text(row["submission_id"], "/submission_id"))
        if key in responses:
            raise InvalidContract("/dialogues")
        responses[key] = tuple(
            _text(value, "/responses", empty=True).encode("utf-8")
            for value in _array(row["responses"], "/responses", minimum=1, maximum=8)
        )

    def provider(task: str, submission: str) -> ScriptedDialogue:
        # A missing dialogue becomes an operational failure for this individual work.
        return ScriptedDialogue(provider_id, responses.get((task, submission), ()))

    return provider


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="caliberr-files")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--controlled", type=Path, help="Local authored response dialogues")
    source.add_argument(
        "--endpoint", help="Chat-completions endpoint with separate owner permission"
    )
    parser.add_argument("--allow-network", action="store_true")
    parser.add_argument("--provider-id", required=True, help="Must match manifest model.provider")
    parser.add_argument("--api-key-env", default="CALIBERR_API_KEY")
    parser.add_argument(
        "--tool-catalog", type=Path, help="Local catalog for a tool-assisted manifest"
    )
    parser.add_argument("--sandbox-image", help="Immutable ID of the trusted Python Docker image")
    args = parser.parse_args(argv)
    if args.allow_network != bool(args.endpoint):
        parser.error("--endpoint requires --allow-network, and --controlled forbids it")
    try:
        if args.controlled:
            factory = _controlled(args.controlled, args.provider_id)
        else:
            url = urlsplit(args.endpoint)
            _ = url.port
            key = os.environ.get(args.api_key_env, "")
            if (
                url.scheme != "https"
                or not url.hostname
                or url.username is not None
                or url.password is not None
                or url.query
                or url.fragment
                or not key
                or any(not 33 <= ord(c) <= 126 for c in key)
            ):
                raise BatchInputError(
                    "Expected HTTPS endpoint and a key in the selected environment variable"
                )
            provider = ChatCompletionsProvider(args.provider_id, args.endpoint, key, True)

            def factory(task: str, submission: str) -> ChatCompletionsProvider:
                return provider

        index = run_file_batch(
            args.manifest,
            args.output_dir,
            provider_factory=factory,
            sandbox_image=args.sandbox_image,
            tool_catalog=args.tool_catalog,
        )
        print(encode_json(index))
        return (
            3
            if any(row.status in {"technical_failure", "input_rejected"} for row in index.results)
            else 0
        )
    except BatchInputError as exc:
        print(f"caliberr-files: {exc}", file=sys.stderr)
        return 2
    except (InvalidContract, UnicodeError, OSError, ValueError):
        print(
            "caliberr-files: invalid provider configuration or artifact I/O failed", file=sys.stderr
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
