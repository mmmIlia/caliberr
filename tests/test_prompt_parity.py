"""Payload hashes captured before the Issue #42 prompt resource migration."""

import json
import shutil
import tempfile
import unittest
from dataclasses import replace
from functools import partial
from pathlib import Path
from unittest.mock import patch

from caliberr.codec import load_json, request_from_wire
from caliberr.direct import bytes_hash, provider_payload
from caliberr.file_batch import _prepare, run_file_batch
from caliberr.models import ModelPlan
from caliberr.python_tool import PythonTool
from caliberr.tool_analysis import (
    ToolRequest,
    _dialogue_payload,
    _dialogue_start,
    decode_tool_request,
)
from caliberr.tool_contracts import ToolResult
from caliberr.tools_cli import ScriptedDialogue

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "sha256:" + "0" * 64


def snapshot() -> dict[str, list[str]]:
    result = {}

    def record(name: str, payload: bytes) -> None:
        system = json.loads(payload)["messages"][0]["content"].encode("utf-8")
        result[name] = [bytes_hash(system), bytes_hash(payload)]

    historical = ROOT / "examples/direct/experiments/groq-no-spans-2026-11-06"
    for name in ("direct-1", "direct-2-no-spans"):
        historical_request = request_from_wire(
            load_json((historical / f"H-I-sign--{name}/request.json").read_text())
        )
        record(name, provider_payload(historical_request))
    files = ROOT / "examples/files"
    direct = _prepare(files / "manifest.json", None).groups[0]
    request = direct.works[0].request
    assert request is not None
    record("file-direct-1", provider_payload(request, context=direct.message))

    tool = PythonTool(IMAGE)
    legacy = decode_tool_request((ROOT / "examples/tools/cases/L-A1/request.json").read_text())
    prepared = _prepare(files / "manifest-python.json", tool)
    group = prepared.groups[0]
    request = group.works[0].request
    assert request is not None and prepared.budget is not None
    for name, config, context in (
        ("tool-assisted-1", legacy, None),
        ("file-tool-1", ToolRequest(request, prepared.budget), group.message),
    ):
        for enabled in (False, True):
            configured = replace(config, tools_enabled=enabled)
            plan = configured.request.plan
            assert isinstance(plan, ModelPlan)
            messages, tools = _dialogue_start(configured, (tool,), context)
            record(f"{name}/{enabled}", _dialogue_payload(plan, messages, tools, 1024))

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary).resolve()
        source = root / "inputs"
        shutil.copytree(ROOT / "examples/stages", source)
        for enabled in (False, True):
            suffix = "-python" if enabled else ""
            fixture = json.loads((source / f"controlled{suffix}.json").read_bytes())
            replies = next(
                row["responses"]
                for row in fixture["dialogues"]
                if row["submission_id"] == "wrong-value"
            )
            # The terminal is last, so removing its wrapper does not change any request.
            final = json.loads(replies[-1])
            choice = final["choices"][0]
            message = choice["message"]
            message["content"] = message.pop("tool_calls")[0]["function"]["arguments"]
            choice["finish_reason"] = "stop"
            replies[-1] = json.dumps(final, ensure_ascii=False)
            manifest = source / f"manifest{suffix}.json"
            spec = json.loads(manifest.read_bytes())
            spec["groups"][0]["solutions"] = ["slope/solutions/wrong-value.txt"]
            manifest.write_text(json.dumps(spec))
            output = root / f"run{suffix}"
            with (
                patch(
                    "caliberr.file_batch._prepare",
                    partial(_prepare, grading_version="file-grading-1"),
                ),
                patch.object(
                    PythonTool,
                    "execute",
                    side_effect=(
                        ToolResult("ok", "12\n", "", 0, IMAGE, 10),
                        ToolResult("ok", "6\n", "", 0, IMAGE, 11),
                    ),
                ),
            ):
                run_file_batch(
                    manifest,
                    output,
                    sandbox_image=IMAGE if enabled else None,
                    provider_factory=lambda *_: ScriptedDialogue(
                        "controlled", tuple(s.encode() for s in replies)
                    ),
                )
            for path in sorted(output.glob("group-01/work-01/*/*.request.json")):
                record(f"staged/{enabled}/{path.parent.name}/{path.name}", path.read_bytes())
    return result


class PromptParityTests(unittest.TestCase):
    def test_pre_migration_system_and_payload_hashes(self) -> None:
        baseline = json.loads(Path(__file__).with_name("prompt_baseline.json").read_bytes())
        self.assertEqual(snapshot(), baseline["hashes"])
