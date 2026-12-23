"""Freeze and run bounded direct and paired diagnostics."""

import argparse
import fcntl
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from caliberr._prompts import prompt_text
from caliberr.codec import InvalidContract, JSONValue, canonical_json, hash_json, load_json, to_wire
from caliberr.criterion_checks import CHECK_CONTRACT, CHECK_GRADING_PROMPT
from caliberr.diagnostics import _read, _write
from caliberr.direct import (
    ChatCompletionsProvider,
    HTTPProviderError,
    _provider_envelope,
    bytes_hash,
)
from caliberr.experiment import _FreeGroq, _FreeQuota, _QuotaStop
from caliberr.experiment_plan import _package
from caliberr.experiment_records import expect
from caliberr.file_batch import PreparedBatch, _prepare, _reply_contains_key, run_file_batch
from caliberr.gemini_native import NativeDialogue, native_envelope
from caliberr.models import AdapterError, ModelPlan
from caliberr.python_tool import PythonTool
from caliberr.scoring import score_levels
from caliberr.stage_definitions import (
    CONTENT_GRADING_VERSIONS,
    CRITERION_GRADING_PROMPT,
    GRADING_PROMPT,
    RECOVERABLE_GRADING_PROMPT,
    RUBRIC_GRADING_PROMPT,
    SESSION_GRADING_PROMPT,
    STRICT_CONTENT_GRADING_PROMPT,
    SUBMIT_EVALUATION,
    criterion_response_format,
)
from caliberr.stages import _messages, stage_plan_artifact, stage_tools
from caliberr.tool_analysis import _dialogue_payload, _tool_allowance, tool_definitions
from caliberr.tool_contracts import Tool, ToolResult

ROOT = Path(__file__).resolve().parent
MANIFEST = ROOT / "inputs/manifest.json"
MODEL = "openai/gpt-oss-20b"
PHASE_THREE_MODEL = "openai/gpt-oss-120b"
ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"
GOLD = ROOT / "gold.json"
STRESS_ROOT = ROOT.parent / "stress-v1"
STRESS_ORDER = tuple(f"work-{number:02}" for number in (4, 10, 3, 7, 5, 1, 11, 9, 6, 12, 2, 8))
QWEN = "qwen/qwen3.8-27b"
RETRY_REQUESTS = 8
RETRY_OUTPUT = 46400
PHASE_TWO = {"rational": "B-prime", "reciprocal": "B-prime", "cutoff": "C", "endpoint-series": "C"}
PHASE_THREE = {
    **PHASE_TWO,
    "trig-angle": "B-prime",
    "waiting-ode": "C",
    "resonance": "B-prime",
    "boundary-mass": "C",
}
B_PRIME_PATH = ROOT / "tool-delegation-1.txt"
B_PRIME_REPAIR_PATH = ROOT / "tool-delegation-2.txt"
ANALYSIS_PROPERTIES: dict[str, JSONValue] = {
    **{
        field: {"type": "array", "items": {"type": "string"}}
        for field in ("observations", "suspected_errors", "assumptions", "possible_checks")
    },
    "limitations": {"type": ["string", "null"]},
}
ANALYSIS_FORMAT: JSONValue = {
    "type": "json_schema",
    "json_schema": {
        "name": "caliberr_analysis",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": ANALYSIS_PROPERTIES,
            "required": list(ANALYSIS_PROPERTIES),
            "additionalProperties": False,
        },
    },
}
MINUTE_TOKENS = 8000
PACE_SECONDS = 61
PHASE_FOUR_ORDER = (
    "rational",
    "cutoff",
    "reciprocal",
    "endpoint-series",
    "resonance",
    "waiting-ode",
    "trig-angle",
    "boundary-mass",
)
PHASE_FOUR_CAPS = {"A": 4800, "B-prime": 9000, "C": 7200}
PHASE_FOUR_MAX_CALLS = 28
PHASE_FOUR_MAX_OUTPUT = 103200

FINAL_PHASE_CAP = 4800
FINAL_FOLLOWUP_RESERVE = 7200
FINAL_PHASE_ROUTES = (("rational", True), ("endpoint-series", False), ("endpoint-series", True))


def wire_payload(
    payload: bytes,
    effort: str | None,
    *,
    delegate: bool = False,
    repair: bool = False,
    phase_three: bool = False,
) -> bytes:
    if effort is None:
        return payload
    body = load_json(payload.decode("utf-8"))
    assert isinstance(body, dict)
    body["reasoning_effort"] = effort
    if delegate or repair:
        messages = body["messages"]
        assert isinstance(messages, list) and isinstance(messages[0], dict)
        prompt = messages[0]["content"]
        assert isinstance(prompt, str)
        if delegate:
            optional = (
                "Use a mathematical tool only if useful. Keep the actual student expression and\n"
            )
            expect(
                optional in prompt and "Computation is optional." in prompt, "Stock prompt changed"
            )
            delegation = B_PRIME_REPAIR_PATH if repair or phase_three else B_PRIME_PATH
            prompt = prompt.replace("Computation is optional.", "").replace(
                optional,
                delegation.read_text(encoding="utf-8") + "Keep the actual student expression and\n",
            )
        if repair:
            if "tools" not in body:
                expect(
                    body.get("response_format") == {"type": "json_object"}, "Expected analysis JSON"
                )
                expect(
                    body["model"] in {MODEL, QWEN},
                    "Strict analysis requires a supported Groq model",
                )
                body["response_format"] = ANALYSIS_FORMAT
                prompt += (
                    "\nWrite separate, short, non-empty notes. Use at most 12 entries per list, "
                    "1024 UTF-8 bytes per entry or limitations string, and 8192 UTF-8 bytes overall. Include at least one note or limitation."
                )
            else:
                prompt += "\nUse plain text or Unicode formulas in rationales instead of raw LaTeX."
        messages[0]["content"] = prompt
    return canonical_json(body).encode()


def content_wire(payload: bytes, effort: str, *, reasoning_format: str | None = None) -> bytes:
    body = load_json(payload.decode("utf-8"))
    assert isinstance(body, dict)
    body["reasoning_effort"] = effort
    if reasoning_format is None:
        body["max_tokens"] = body.pop("max_completion_tokens")
    else:
        body["reasoning_format"] = reasoning_format
    if "tools" not in body:
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": "criterion_decisions",
                "strict": True,
                "schema": SUBMIT_EVALUATION.parameters,
            },
        }
    return canonical_json(body).encode()


@contextmanager
def selected_manifest(settings: dict[str, Any] | None) -> Iterator[Path]:
    if settings is None:
        yield MANIFEST
        return
    work_id = settings.get("stress_work")
    path = STRESS_ROOT / "inputs/manifest.json" if work_id else MANIFEST
    source = _read(path)
    tasks = set(settings["tasks"])
    source["groups"] = [
        group for group in source["groups"] if Path(group["task"]).parent.name in tasks
    ]
    expect(len(source["groups"]) == len(tasks), "Unknown or duplicate task")
    if work_id:
        (group,) = source["groups"]
        group["solutions"] = [path for path in group["solutions"] if Path(path).stem == work_id]
        expect(len(group["solutions"]) == 1, "Unknown or duplicate stress work")
    source["model"]["model"] = settings["model"]
    if settings.get("gemini"):
        source["model"]["provider"] = "gemini"
    cap = settings["cap"]
    configured = settings.get("criterion_stages")
    per_reply = cap // 3 if configured else cap
    if settings.get("phase_four") and settings.get("phase_two"):
        (task,) = settings["tasks"]
        per_reply = cap // (3 if work_id or PHASE_THREE[task] == "B-prime" else 2)
    source["model"]["max_output_tokens"] = per_reply
    phase_three = settings.get("phase_three", False)
    closing = settings.get("close_phase_three", False) or settings.get("phase_four", False)
    rounds = 1
    for group in source["groups"]:
        group["tool_budget"]["max_output_tokens_total"] = cap
        if phase_three:
            group["tool_budget"]["timeout_ms"] = 600000
        if configured:
            group["analysis_contract"] = "criterion-analysis-1"
            group["stages"] = configured
            group["recover_execution_errors"] = True
            rounds = 3
            use_python = any(stage["tools"] for stage in configured)
            group["tool_budget"].update(max_rounds=rounds, max_tool_calls=int(use_python))
            if use_python:
                group["tools"] = [
                    {"name": "python_execute", "version": "1", "config": {"scope": "evaluation"}}
                ]
        elif settings.get("phase_two"):
            task = Path(group["task"]).parent.name
            tools = bool(work_id) or (PHASE_THREE if phase_three else PHASE_TWO)[task] == "B-prime"
            rounds = 3 if closing and tools else 2
            group["tool_budget"].update(
                max_rounds=rounds, max_tool_calls=rounds - 1 if tools else 0
            )
            if not phase_three:
                group["tool_budget"]["timeout_ms"] = 360000
            if tools:
                group["tools"] = [{"name": "python_execute", "version": "1"}]
                if settings.get("python_scope") == "evaluation":
                    group["tools"][0]["config"] = {"scope": "evaluation"}
                    group["recover_execution_errors"] = True
                group["stages"] = [{"kind": "grading", "tools": True}]
                if settings.get("check_contract"):
                    group["check_contract"] = settings["check_contract"]
            else:
                group["stages"] = [{"kind": "analysis", "tools": False}, *group["stages"]]
    if rounds > 1 or phase_three:
        source["timeout_ms"] = 120000
    source["limits"] = {"max_calls": rounds * len(tasks), "max_output_tokens": cap * len(tasks)}
    if material := settings.get("reference_material"):
        (group,) = source["groups"]
        expect(
            bool(work_id) and not group["materials"], "Expected one stress work without materials"
        )
        name = f"witnesses/{work_id}.txt"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            for relative in (group["task"], group["rubric"], *group["solutions"]):
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path.parent / relative, target)
            target = root / name
            target.parent.mkdir()
            shutil.copyfile(ROOT / material, target)
            group["materials"] = [name]
            manifest_path = root / "manifest.json"
            manifest_path.write_bytes(canonical_json(source).encode())
            yield manifest_path
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".json") as manifest:
        manifest.write(canonical_json(source).encode())
        manifest.flush()
        yield Path(manifest.name)


def preflight(
    manifest: Path = MANIFEST,
    settings: dict[str, Any] | None = None,
    *,
    check_minute: bool = True,
    wire_capture: dict[str, bytes] | None = None,
) -> tuple[PreparedBatch, dict[str, Any]]:
    paired = bool(settings and settings.get("phase_two"))
    repair = bool(settings and settings.get("repair"))
    phase_three = bool(settings and settings.get("phase_three"))
    closing = bool(settings and (settings.get("close_phase_three") or settings.get("phase_four")))
    routes = PHASE_THREE if phase_three else PHASE_TWO
    configured = settings.get("criterion_stages") if settings else None
    sandbox = settings.get("image") if settings and (configured or paired) else None
    gemini_config = settings.get("gemini") if settings else None
    gemini = bool(gemini_config)
    native = (
        gemini_config
        if gemini_config and gemini_config.get("wire_protocol") == "generateContent"
        else None
    )
    qwen = settings.get("qwen_content") if settings else None
    content = gemini or bool(qwen)
    grading_version = (
        CHECK_GRADING_PROMPT
        if settings and settings.get("check_contract")
        else CRITERION_GRADING_PROMPT
        if configured
        else SESSION_GRADING_PROMPT
        if settings
        and settings.get("python_scope") == "evaluation"
        and not settings.get("gemini", {}).get("prompt_pilot")
        else native["grading_version"]
        if native
        else qwen.get("grading_version", STRICT_CONTENT_GRADING_PROMPT)
        if qwen
        else STRICT_CONTENT_GRADING_PROMPT
        if content
        else GRADING_PROMPT
    )
    batch = _prepare(
        manifest, PythonTool(sandbox) if sandbox else None, grading_version=grading_version
    )
    work_id = settings.get("stress_work") if settings else None
    gold = _read(gold_path(settings))
    model = settings["model"] if settings else MODEL
    cases = {}
    expect(
        1 <= batch.max_calls <= 8 and 1 <= batch.max_output_tokens <= 65536,
        "Expected a budget of at most 8 calls and 65536 requested output tokens",
    )
    for group in batch.groups:
        task = group.snapshot.bundle.id
        expect(task not in cases, "Expected distinct tasks")
        expect(
            len(group.works) == 1
            and len(group.snapshot.materials)
            == int(bool(settings and settings.get("reference_material"))),
            "Unexpected input population",
        )
        assert group.strategy is not None
        stages = group.strategy.stages
        stage = stages[0]
        (work,) = group.works
        delegate = (
            any(item["tools"] for item in configured)
            if configured
            else paired and (bool(work_id) or routes[task] == "B-prime")
        )
        expected_stages = (
            tuple((item["kind"], item["tools"]) for item in configured)
            if configured
            else (("analysis", False), ("grading", False))
            if paired and not delegate
            else (("grading", delegate),)
        )
        request = work.request
        expect(
            tuple((item.kind, item.tools) for item in stages) == expected_stages
            and stages[-1].prompt_version == grading_version
            and tuple(tool.name for tool in group.tools)
            == (("python_execute",) if delegate else ())
            and sum(item.budget.max_rounds for item in stages)
            == (3 if configured or (closing and delegate) else 2 if paired else 1),
            "Unexpected diagnostic strategy",
        )
        assert request is not None and isinstance(request.plan, ModelPlan)
        expect(
            (request.plan.model.provider, request.plan.model.model)
            == ("gemini" if gemini else "groq", model),
            "Expected the approved provider and model",
        )
        expect(
            group.strategy.budget.max_output_tokens_total
            == request.plan.model.max_output_tokens
            * (
                sum(item.budget.max_rounds for item in stages)
                if settings and settings.get("phase_four")
                else 1
            ),
            "Mismatched output limits",
        )
        cap = _tool_allowance(
            request.plan, stage.budget.max_output_tokens_total, stage.budget.max_rounds
        )
        payload = _dialogue_payload(
            request.plan,
            _messages(request, group.message, stage, []),
            tool_definitions(stage_tools(stage, request, group.tools)),
            cap,
            terminal=SUBMIT_EVALUATION if stage.kind == "grading" and not content else None,
            response_format=criterion_response_format(stage.kind, request) if configured else None,
        )
        wire = (
            NativeDialogue(model, native["effort"], native.get("server_json_schema", True)).request(
                payload
            )
            if native
            else content_wire(
                payload,
                settings["effort"],
                reasoning_format=qwen["reasoning_format"] if qwen else None,
            )
            if settings and content
            else wire_payload(
                payload,
                settings["effort"] if settings else None,
                delegate=delegate,
                repair=repair and paired,
                phase_three=phase_three,
            )
        )
        if wire_capture is not None:
            wire_capture[task] = wire
        estimate = (len(wire) + 2) // 3 + 256
        if settings and model == MODEL and settings["effort"] == "low" and not paired:
            # Anchor to the measured 1828 input tokens for the frozen rational request.
            # Related inputs use the same schema; allow 230 extra tokens and scale
            # increases over the recorded rational payload size conservatively.
            estimate = 1828 + 230 + (max(0, len(wire) - 8412) + 2) // 3
        if settings and repair and not paired and model == QWEN:
            expect(
                settings["estimated_wire_hash"] == bytes_hash(wire),
                "Qwen token estimate must cover this exact wire body",
            )
            estimate = settings["estimated_input_tokens"]
            expect(type(estimate) is int and estimate > 0, "Invalid Qwen input token estimate")
        if check_minute and not content:
            expect(cap + estimate <= MINUTE_TOKENS, f"{task}: exceeds estimated TPM")
        label = gold[task]
        if work_id:
            expect(work.id == work_id, "Unexpected stress work")
            label = label["works"][work_id]
        expect(
            set(label["levels"]) == {item.id for item in group.snapshot.rubric.criteria},
            f"{task}: gold and rubric differ",
        )
        levels = [label["levels"][item.id]["level"] for item in group.snapshot.rubric.criteria]
        scored = score_levels(group.snapshot.rubric, tuple(levels))
        expect(
            scored.total is not None and scored.total == label["total"],
            f"{task}: wrong reference score",
        )
        cases[task] = {
            "submission": work.id,
            "kind": label["diagnostic"] if work_id else label["kind"],
            "criteria": [item.id for item in group.snapshot.rubric.criteria],
            "request_hash": hash_json(to_wire(request)),
            "payload_hash": bytes_hash(payload),
            "payload_bytes": len(payload),
            "max_completion_tokens": cap,
            "daily_reservation": (estimate if closing else len(wire) + 512) + cap,
        }
        if settings:
            cases[task]["wire_hash"] = bytes_hash(wire)
            cases[task]["estimated_input_tokens"] = estimate
        if content:
            messages = _messages(request, group.message, stage, [])
            assert isinstance(messages[0], dict) and isinstance(messages[0]["content"], str)
            if settings and settings.get("python_scope") == "evaluation":
                assert group.tool_profile is not None
                profile = load_json(group.tool_profile)
                assert isinstance(profile, dict)
                cases[task]["tool_profile_hash"] = profile["hash"]
            cases[task].update(
                prompt_hash=bytes_hash(messages[0]["content"].encode()),
                rubric_hash=hash_json(to_wire(group.snapshot.rubric)),
                submission_hash=request.submission.hash,
            )
            if gemini:
                del cases[task]["daily_reservation"]
                cases[task]["estimated_input_tokens"] = len(wire) + 256
            elif qwen:
                cases[task]["daily_reservation"] = estimate + cap
                cases[task]["first_wire_admitted"] = (
                    estimate + cap <= qwen["tpm"]
                    and estimate <= qwen.get("itpm", qwen["tpm"])
                    and cap <= qwen.get("otpm", qwen["tpm"])
                )
        if configured:
            cases[task]["stage_plan"] = stage_plan_artifact(group.strategy)
            tool_profile = load_json(group.tool_profile) if group.tool_profile else None
            assert tool_profile is None or isinstance(tool_profile, dict)
            cases[task]["tool_profile_hash"] = tool_profile["hash"] if tool_profile else None
            cases[task]["schema_hashes"] = {
                item.kind: hash_json(criterion_response_format(item.kind, request))
                for item in stages
            }
        elif paired:
            cases[task]["strategy"] = "B-prime" if work_id else routes[task]
    expect(
        set(cases) == (set(settings["tasks"]) if settings else set(gold)),
        "Gold and scheduled population differ",
    )
    return batch, cases


def closing_reserves(settings: dict[str, Any]) -> dict[str, int]:
    reservations = {}
    for task, paired in FINAL_PHASE_ROUTES:
        route = f"{task}-{'paired' if paired else 'a'}"
        route_settings = {
            **settings,
            "tasks": [task],
            "phase_two": paired,
            "image": settings["closing_image"] if task == "rational" else None,
        }
        with selected_manifest(route_settings) as manifest:
            _, cases = preflight(manifest, route_settings)
        followups = (2 if task == "rational" else 1) if paired else 0
        reservations[route] = cases[task]["daily_reservation"] + followups * FINAL_FOLLOWUP_RESERVE
    return reservations


def reserve_after_success(case: dict[str, Any], next_reserve: int) -> int:
    # A rejected first round has no continuation. Keep the existing unknown-usage
    # reserve for that branch and budget an admitted full response for the other.
    estimated_input: int = case["estimated_input_tokens"]
    requested: int = case["max_completion_tokens"]
    unknown_reserve: int = case["daily_reservation"]
    return max(unknown_reserve, estimated_input + requested + next_reserve)


def gold_path(settings: dict[str, Any] | None) -> Path:
    return STRESS_ROOT / "gold.json" if settings and settings.get("stress_work") else GOLD


def prepare(
    path: Path,
    commit: str,
    daily: dict[str, int],
    settings: dict[str, Any] | None = None,
    prior: list[dict[str, Any]] | None = None,
    *,
    wire_capture: dict[str, bytes] | None = None,
) -> dict[str, Any]:
    expect(re.fullmatch(r"[a-f0-9]{40}", commit) is not None, "Expected an exact Git commit")
    phase_three = bool(settings and settings.get("phase_three"))
    receipts = prior or []
    initial_daily = daily
    attempts = [attempt for receipt in receipts for attempt in receipt["attempts"]]
    closing = bool(settings and settings.get("close_phase_three"))
    phase_four = bool(settings and settings.get("phase_four"))
    if phase_three and not phase_four:
        assert settings is not None
        for index, receipt in enumerate(receipts):
            expect(
                receipt["phase_three_initial_daily"] == initial_daily
                and receipt["phase_three_cap"] == settings["cap"]
                and receipt["phase_three_prior_ids"] == [p["id"] for p in receipts[:index]]
                and receipt.get("close_phase_three", False) == closing
                and not receipt["stop_reason"],
                "Phase 3 requires the complete quota chain, the same cap and no transport stop",
            )
        daily = {
            "remaining_requests": initial_daily["remaining_requests"] - len(attempts),
            "remaining_tokens": initial_daily["remaining_tokens"]
            - sum(a["charged"] for a in attempts),
        }
    with selected_manifest(settings) as manifest:
        batch, cases = preflight(manifest, settings, wire_capture=wire_capture)
    gemini = bool(settings and settings.get("gemini"))
    admitted_calls = 1 if phase_four else batch.max_calls
    if not gemini:
        expect(
            0 < admitted_calls <= daily["remaining_requests"] <= 100, "Insufficient daily requests"
        )
    # Stress plans describe possible routes. The shared meter admits only the next actual call.
    if not (settings and settings.get("stress_work")):
        expect(
            sum(c["daily_reservation"] for c in cases.values())
            <= daily["remaining_tokens"]
            <= 200000,
            "Insufficient conservative daily token allowance",
        )
    plan: dict[str, Any] = {
        "commit": commit,
        "package": _package(),
        "manifest_hash": batch.manifest_hash,
        "gold_hash": bytes_hash(gold_path(settings).read_bytes()),
        "model": settings["model"] if settings else MODEL,
        "endpoint": ENDPOINT,
        "prompt_version": GRADING_PROMPT,
        "max_calls": batch.max_calls,
        "max_requested_output_tokens": batch.max_output_tokens,
        "daily": daily,
        "limits_per_minute": {"requests": 10, "tokens": MINUTE_TOKENS},
        "min_request_spacing_seconds": PACE_SECONDS,
        "cases": cases,
    }
    if settings:
        paired = bool(settings.get("phase_two"))
        repair = bool(settings.get("repair"))
        if gemini:
            del plan["min_request_spacing_seconds"]
            config = settings["gemini"]
            plan.update(
                endpoint=config["endpoint"],
                prompt_version=CHECK_GRADING_PROMPT
                if settings.get("check_contract")
                else CRITERION_GRADING_PROMPT
                if settings.get("criterion_stages")
                else SESSION_GRADING_PROMPT
                if settings.get("python_scope") == "evaluation" and not config.get("prompt_pilot")
                else config.get("grading_version", STRICT_CONTENT_GRADING_PROMPT),
                limits_per_minute={
                    "requests": config["rpm"],
                    "input_tokens": config["input_tpm"],
                },
                min_request_spacing_ms=(60000 + config["rpm"] - 1) // config["rpm"] + 50,
            )
            del plan["daily"]
        elif config := settings.get("qwen_content"):
            plan.update(
                endpoint=config["endpoint"],
                prompt_version=config.get("grading_version", STRICT_CONTENT_GRADING_PROMPT),
                limits_per_minute={
                    "requests": config["rpm"],
                    "tokens": config["tpm"],
                    **{field: config[field] for field in ("otpm", "itpm") if field in config},
                },
                min_request_spacing_seconds=config["spacing_seconds"],
            )
        elif phase_four:
            if paired:
                plan["delegation_hash"] = bytes_hash(B_PRIME_REPAIR_PATH.read_bytes())
        elif closing:
            step = len(receipts)
            expect(step < len(FINAL_PHASE_ROUTES), "Closing phase already attempted")
            task, expected_paired = FINAL_PHASE_ROUTES[step]
            expect(list(cases) == [task] and paired == expected_paired, "Unexpected closing route")
            expect(
                all(receipt["closing_step"] == index for index, receipt in enumerate(receipts)),
                "Closing phase requires the complete ordered quota chain",
            )
            reserves = closing_reserves(settings)
            future_routes = tuple(reserves)[step + 1 :]
            protected = sum(reserves[name] for name in future_routes)
            total = reserves[tuple(reserves)[step]] + protected
            reserved_calls = (6, 3, 2)[step]
            reserved_output = (14400, 9600, 4800)[step]
            expect(
                reserved_calls + len(attempts) <= 6
                and reserved_output + sum(a["requested"] for a in attempts) <= 14400
                and reserved_calls <= daily["remaining_requests"]
                and total <= daily["remaining_tokens"],
                f"Closing phase needs {total} daily tokens including the reserved later routes",
            )
            if paired:
                plan["delegation_hash"] = bytes_hash(B_PRIME_REPAIR_PATH.read_bytes())
            plan["phase_three_initial_daily"] = initial_daily
            plan["phase_three_prior_ids"] = [receipt["id"] for receipt in receipts]
            plan["closing_step"] = step
            plan["reserved_calls"] = reserved_calls
            plan["reserved_requested_output"] = reserved_output
            plan["closing_reserves"] = reserves
            plan["reserved_daily_tokens"] = total
            plan["protected_daily_tokens"] = protected
        elif phase_three:
            cap = settings["cap"]
            # Reserve the most expensive admissible second exchange. The minute
            # check bounds its wire length, even when the response has no usage.
            second_reservation = 3 * (MINUTE_TOKENS - cap // 2 - 256) + 512 + cap // 2
            if paired:
                reserve_calls, reserve_output = 2, cap
                reserve_daily = reserve_after_success(
                    next(iter(cases.values())), second_reservation
                )
                plan["delegation_hash"] = bytes_hash(B_PRIME_REPAIR_PATH.read_bytes())
            else:
                (task,) = cases
                strategy = PHASE_THREE[task]
                paired_settings = {
                    **settings,
                    "phase_two": True,
                    "image": settings["image"] if strategy == "B-prime" else None,
                }
                with selected_manifest(paired_settings) as paired_manifest:
                    _, paired_cases = preflight(paired_manifest, paired_settings)
                plan["possible_pair"] = paired_cases[task]
                reserve_calls, reserve_output = 3, 2 * cap
                reserve_daily = reserve_after_success(
                    cases[task], reserve_after_success(paired_cases[task], second_reservation)
                )
            expect(
                reserve_calls + len(attempts) <= 12
                and reserve_output + sum(a["requested"] for a in attempts) <= 58000
                and reserve_calls <= daily["remaining_requests"]
                and reserve_daily <= daily["remaining_tokens"],
                f"Phase 3 needs {reserve_calls} calls and a conservative daily reserve of "
                f"{reserve_daily} tokens for this work",
            )
            plan["phase_three_initial_daily"] = initial_daily
            plan["phase_three_prior_ids"] = [receipt["id"] for receipt in receipts]
            plan["reserved_daily_tokens"] = reserve_daily
        elif paired and repair:
            delegation = B_PRIME_REPAIR_PATH
            plan["delegation_hash"] = bytes_hash(delegation.read_bytes())
        elif paired:
            expect(
                (batch.max_calls, batch.max_output_tokens) == (8, 23200)
                and set(cases) == set(PHASE_TWO)
                and settings["model"] == MODEL
                and settings["effort"] == "low"
                and not attempts,
                "Phase 2 requires one plan for exactly four pairs",
            )
            plan["delegation_hash"] = bytes_hash(B_PRIME_PATH.read_bytes())
        if not phase_three:
            expect(
                batch.max_calls + len(attempts) <= RETRY_REQUESTS
                and batch.max_output_tokens + sum(a["requested"] for a in attempts)
                <= (29000 if repair else RETRY_OUTPUT),
                "Continuation would exceed the shared authorization",
            )
        plan["settings"] = settings
        plan["prior_calls"] = len(attempts)
        plan["prior_requested_output"] = sum(a["requested"] for a in attempts)
        plan["not_before_unix"] = (
            max((receipt["finished_unix"] for receipt in prior or []), default=0) + PACE_SECONDS
        )
    plan["id"] = hash_json(plan)
    _write(path, plan)
    return plan


@dataclass(frozen=True)
class DiagnosticGroq(_FreeGroq):
    task: str = ""
    effort: str | None = None
    planned_hash: str = ""
    wire_file: Path | None = None

    def complete(self, payload: bytes, *, timeout_ms: int) -> bytes:
        wire = wire_payload(payload, self.effort)
        expect(bytes_hash(wire) == self.planned_hash, f"{self.task}: outgoing request differs")
        if self.effort is not None:
            assert self.wire_file is not None
            # The stock recorder also keeps the unmodified staged request and its hash.
            with self.wire_file.open("xb") as recorded:
                recorded.write(wire)
        return super().complete(wire, timeout_ms=timeout_ms)


@dataclass(frozen=True)
class PairedGroq(DiagnosticGroq):
    """Keep the original recorder and persist the actual body at the send boundary."""

    repair: bool = False
    phase_three: bool = False
    paired: bool = True
    closing: bool = False
    protected_daily: int = 0
    stress: bool = False

    def complete(self, payload: bytes, *, timeout_ms: int) -> bytes:
        assert self.wire_file is not None and self.quota is not None
        messages = load_json(payload.decode("utf-8"))
        assert isinstance(messages, dict)
        routes = PHASE_THREE if self.phase_three else PHASE_TWO
        delegate = self.paired and (self.stress or routes[self.task] == "B-prime")
        if not delegate:
            stage = "grading" if "tools" in messages else "analysis"
        else:
            stage = "grading"
        directory = self.wire_file.parent / stage
        ordinal = len(list(directory.glob("exchange-*.request.json")))
        stem = directory / f"exchange-{ordinal:02}"
        wire = wire_payload(
            payload,
            self.effort,
            delegate=delegate,
            repair=self.repair,
            phase_three=self.phase_three,
        )
        first = not self.paired or stage == "analysis" or (delegate and ordinal == 1)
        if first:
            expect(bytes_hash(wire) == self.planned_hash, f"{self.task}: initial request differs")
        requested = messages["max_completion_tokens"]
        assert type(requested) is int
        estimate = (len(wire) + 2) // 3 + 256 + requested
        if estimate > MINUTE_TOKENS:
            _write(
                stem.with_suffix(".admission.json"),
                {
                    "reason": "estimated_tpm_exceeded",
                    "estimated_total_tokens": estimate,
                    "wire_hash": bytes_hash(wire),
                },
            )
            raise AdapterError("Request exceeds estimated minute quota")
        if self.closing:
            if not self.paired:
                future = 0
            elif delegate:
                future = 3 - ordinal
            else:
                future = int(stage == "analysis")
            protected = self.protected_daily + future * FINAL_FOLLOWUP_RESERVE
            if estimate + protected > self.quota.tokens_left:
                _write(
                    stem.with_suffix(".admission.json"),
                    {
                        "reason": "reserved_daily_tokens",
                        "estimated_total_tokens": estimate,
                        "protected_tokens": protected,
                        "daily_tokens_before_call": self.quota.tokens_left,
                        "wire_hash": bytes_hash(wire),
                    },
                )
                raise AdapterError("Request would consume the reserve of a possible continuation")
        now = time.monotonic()
        delay = (
            max(0.0, self.quota.last_sent + PACE_SECONDS + (0.1 if self.phase_three else 0) - now)
            if self.quota.last_sent is not None
            else 0
        )
        if delay + 30 >= timeout_ms / 1000:
            _write(stem.with_suffix(".admission.json"), {"reason": "quota_wait_exceeds_deadline"})
            raise AdapterError("Insufficient time for minute quota and HTTP")
        self.quota._wait(delay)
        remaining = timeout_ms - int((time.monotonic() - now) * 1000)

        sent_unix_ms = None

        def send(body: bytes, ms: int) -> bytes:
            nonlocal sent_unix_ms
            with stem.with_suffix(".wire.json").open("xb") as recorded:
                recorded.write(body)
            sent_unix_ms = int(time.time() * 1000)
            return ChatCompletionsProvider.complete(self, body, timeout_ms=ms)

        try:
            return self.quota.complete(send, wire, remaining)
        except AdapterError:
            if self.stress and sent_unix_ms is None:
                _write(
                    stem.with_suffix(".admission.json"),
                    {
                        "reason": self.quota.reason,
                        "estimated_total_tokens": estimate,
                        "daily_tokens_before_call": self.quota.tokens_left,
                        "wire_hash": bytes_hash(wire),
                    },
                )
            raise
        finally:
            pacing = {"wait_ms_before_quota": int(delay * 1000)}
            if self.phase_three and sent_unix_ms is not None:
                pacing["sent_unix_ms"] = sent_unix_ms
            _write(stem.with_suffix(".pacing.json"), pacing)


def native_retry_delays(policy: object) -> tuple[int, int, int]:
    if policy is None:
        return 0, 0, 0
    expect(
        isinstance(policy, dict)
        and not set(policy)
        - {"max_retries", "delay_seconds", "timeout_delay_seconds", "http_503_delay_seconds"}
        and type(policy.get("max_retries")) is int
        and 0 <= policy["max_retries"] <= 2,
        "Invalid native retry policy",
    )
    assert isinstance(policy, dict)
    fallback = policy.get("delay_seconds", 0)
    timeout = policy.get("timeout_delay_seconds", fallback)
    overload = policy.get("http_503_delay_seconds", fallback)
    count = policy["max_retries"]
    expect(
        type(fallback) is int
        and 0 <= fallback <= 180
        and type(timeout) is int
        and 0 <= timeout <= 180
        and type(overload) is int
        and 0 <= overload <= 180
        and (count == 0 or (timeout > 0 and overload > 0)),
        "Native retry delays must be bounded and explicit",
    )
    assert isinstance(timeout, int) and isinstance(overload, int)
    return count, timeout, overload


class GeminiQuota:
    """Free provider quota and experiment-wide logical/physical limits."""

    def __init__(
        self, config: dict[str, Any], remaining_daily: int, prior: list[dict[str, Any]]
    ) -> None:
        self.config = config
        self.retry_delays = native_retry_delays(config.get("native_retry"))
        self.deadline: float | None = None
        self.execution: dict[str, int] | None = None
        self.use_curl = False
        self.saved_work10: tuple[bytes, bytes] | None = None
        self.prefix: SavedPrefix | None = None
        self.recover_once: set[tuple[str, int]] = set()
        self.prior = prior
        self.calls_left = config["max_sends"] - len(prior)
        self.daily_left = remaining_daily
        self.rpm = config["rpm"]
        self.tpm = config["input_tpm"]
        self.wait_ms = 0
        self.reason: str | None = None
        self.attempts: list[dict[str, Any]] = []
        self.rounds = {(entry["route"], entry["round"]) for entry in prior if entry["round"] > 0}
        now, wall = time.monotonic(), time.time()
        self.window = [
            (now - max(0, wall - entry["sent_unix_ms"] / 1000), entry["input_accounted"])
            for entry in prior
            if wall - entry["sent_unix_ms"] / 1000 < 60
        ]
        self.last_sent = max((sent for sent, _ in self.window), default=None)
        self.bad_requests = 0
        self.transport_failures = 0

    def before_work(self) -> None:
        if self.reason:
            raise _QuotaStop(self.reason)

    def time_left(self, timeout_ms: int) -> int:
        if self.deadline is None:
            return timeout_ms
        return min(timeout_ms, int((self.deadline - time.monotonic()) * 1000) - 1250)

    def admit(self, estimate: int, timeout_ms: int) -> int:
        timeout_ms = self.time_left(timeout_ms)
        if timeout_ms < 5000 and self.config.get("pilot_timeout_seconds"):
            self.reason = "Six-minute live pilot deadline exhausted"
        if self.calls_left <= 0 or self.daily_left <= 0:
            self.reason = "Gemini physical or Free daily request allowance exhausted"
        if estimate > self.tpm:
            self.reason = (
                f"Full request exceeds configured Gemini input TPM: "
                f"conservative input reserve {estimate}, limit {self.tpm}"
            )
        if self.reason:
            raise AdapterError(self.reason)
        started = time.monotonic()
        while True:
            now = time.monotonic()
            self.window = [(sent, accounted) for sent, accounted in self.window if now - sent < 60]
            delay = 0.0 if self.last_sent is None else self.last_sent + 60 / self.rpm + 0.05 - now
            if sum(accounted for _, accounted in self.window) + estimate > self.tpm:
                delay = max(delay, self.window[0][0] + 60.05 - now)
            if delay <= 0:
                return timeout_ms - int((now - started) * 1000)
            if (now - started + delay + 30) * 1000 >= timeout_ms:
                self.reason = "Gemini quota wait would exhaust the request deadline"
                raise AdapterError(self.reason)
            time.sleep(delay)
            self.wait_ms += int(delay * 1000)

    def record(self) -> dict[str, Any]:
        return {
            "attempts": self.attempts,
            "wait_ms": self.wait_ms,
            "stop_reason": self.reason,
            "remaining_requests": self.calls_left,
            "remaining_daily_requests": self.daily_left,
            "logical_rounds": len(self.rounds),
        }


_CURL_TIMES = {
    "dns_us": "time_namelookup",
    "connect_us": "time_connect",
    "tls_us": "time_appconnect",
    "first_byte_us": "time_starttransfer",
    "total_us": "time_total",
}


def _curl_receipt(output: bytes, exit_code: int | None) -> dict[str, int | None]:
    fields = output.split()
    status = int(fields[0]) if fields and re.fullmatch(rb"[0-9]{3}", fields[0]) else 0
    receipt: dict[str, int | None] = {"exit_code": exit_code, "http_status": status or None}
    for key, index in zip(_CURL_TIMES, range(1, len(_CURL_TIMES) + 1), strict=True):
        value = fields[index] if index < len(fields) else b""
        if re.fullmatch(rb"[0-9]{1,6}\.[0-9]{6}", value):
            seconds, micros = value.split(b".")
            receipt[key] = int(seconds) * 1_000_000 + int(micros)
        else:
            receipt[key] = None
    return receipt


class NativeHTTPTimeout(TimeoutError):
    def __init__(self, response: bytes) -> None:
        super().__init__("Native HTTP timeout")
        self.response = response


def _retry_after(value: str) -> int:
    if re.fullmatch(r"[0-9]{1,9}", value):
        return int(value)
    try:
        return max(0, int(parsedate_to_datetime(value).timestamp() - time.time()) + 1)
    except (ValueError, OverflowError, TypeError):
        return 0


def _content_curl(
    provider: ChatCompletionsProvider,
    wire: bytes,
    timeout_ms: int,
    limits: Path | None = None,
    *,
    key_header: str = "Authorization: Bearer ",
    receipt: dict[str, Any] | None = None,
    read_retry_after: bool = False,
) -> bytes:
    write_out = "%{http_code}"
    if receipt is not None:
        write_out += "".join(" %{" + timing + "}" for timing in _CURL_TIMES.values())
    # Match the successful direct HTTP/1.1 request. The key goes through stdin.
    with tempfile.TemporaryDirectory() as temporary:
        directory = Path(temporary)
        request = directory / "request.json"
        response = directory / "response.bin"
        headers = directory / "headers"
        request.write_bytes(wire)
        seconds = timeout_ms / 1000
        try:
            result = subprocess.run(
                [
                    "/usr/bin/curl",
                    "--config",
                    "-",
                    "--silent",
                    "--show-error",
                    "--http1.1",
                    "--noproxy",
                    "*",
                    "--connect-timeout",
                    str(min(15, seconds)),
                    "--max-time",
                    str(seconds),
                    "--request",
                    "POST",
                    "-H",
                    "Content-Type: application/json",
                    "--data-binary",
                    "@" + str(request),
                    "--output",
                    str(response),
                    "--max-filesize",
                    "131072",
                    *(
                        ["--dump-header", str(headers)]
                        if limits is not None or read_retry_after
                        else []
                    ),
                    "--write-out",
                    write_out,
                    provider.endpoint,
                ],
                input=f'header = "{key_header}{provider.api_key}"\n'.encode(),
                capture_output=True,
                timeout=seconds + 1,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            if receipt is not None:
                receipt["curl"] = _curl_receipt(exc.output or b"", None)
            if read_retry_after:
                raise NativeHTTPTimeout(
                    response.read_bytes() if response.exists() else b""
                ) from exc
            raise TimeoutError() from exc
        except OSError as exc:
            if receipt is not None:
                receipt["curl"] = _curl_receipt(b"", None)
            raise AdapterError("curl unavailable") from exc
        if receipt is not None:
            receipt["curl"] = _curl_receipt(result.stdout, result.returncode)
        raw = response.read_bytes() if response.exists() else b""
        if read_retry_after and receipt is not None and headers.exists():
            for line in headers.read_text(errors="replace").splitlines():
                name, _, value = line.partition(":")
                if name.lower() == "retry-after":
                    receipt["retry_after_seconds"] = _retry_after(value.strip())
        if limits is not None and headers.exists():
            quota_headers = {}
            for line in headers.read_text(errors="replace").splitlines():
                name, _, value = line.partition(":")
                name, value = name.lower(), value.strip()
                if (
                    name.startswith(("x-ratelimit-limit-", "x-ratelimit-remaining-"))
                    and value.isdigit()
                ):
                    quota_headers[name] = int(value)
            _write(limits, quota_headers)
    if result.returncode == 28:
        if read_retry_after:
            raise NativeHTTPTimeout(raw)
        raise TimeoutError()
    status_text = result.stdout.split(maxsplit=1)[0] if result.stdout.strip() else b""
    status = int(status_text) if status_text.isdigit() else 0
    if result.returncode != 0:
        raise HTTPProviderError(status or None, raw)
    if status != 200:
        raise HTTPProviderError(status or None, raw)
    return raw


def _groq_limit(
    snapshot: dict[str, int], field: str, kind: str, *, split: str | None = None
) -> int | None:
    name = f"x-ratelimit-{field}-"
    keys = (
        [name + kind]
        if split is None
        else [name + split, name + kind + "-" + split.removesuffix("-tokens")]
    )
    present = [snapshot[key] for key in keys if key in snapshot]
    return min(present, default=None)


class _QwenQuota(_FreeQuota):
    groq_itpm: int | None = None
    groq_otpm: int | None = None


@dataclass(frozen=True, kw_only=True)
class QwenContentProvider(_FreeGroq):
    quota: _QwenQuota | None = None
    profile: dict[str, Any]
    grading: Path
    first_hash: str

    def complete(self, payload: bytes, *, timeout_ms: int) -> bytes:
        assert self.quota is not None
        ordinal = len(list(self.grading.glob("exchange-*.request.json")))
        stem = self.grading / f"exchange-{ordinal:02}"
        wire = content_wire(
            payload, self.profile["effort"], reasoning_format=self.profile["reasoning_format"]
        )
        if ordinal == 1:
            expect(bytes_hash(wire) == self.first_hash, "First Qwen wire differs from plan")
        requested = self.profile["output_per_round"]
        body = load_json(wire.decode())
        assert isinstance(body, dict) and body["max_completion_tokens"] == requested
        estimated_input = (len(wire) + 2) // 3 + 256
        reserve = estimated_input + requested
        output_limit = self.profile.get("otpm")
        input_limits = [self.profile["tpm"]]
        configured_input = self.profile.get("itpm")
        if configured_input is not None:
            input_limits.append(configured_input)
        if self.quota.groq_itpm is not None:
            input_limits.append(self.quota.groq_itpm)
        if self.quota.groq_otpm is not None:
            output_limit = min(output_limit or self.quota.groq_otpm, self.quota.groq_otpm)
        exceeded = (
            "output_tpm_exceeded"
            if output_limit is not None and requested > output_limit
            else "estimated_input_tpm_exceeded"
            if estimated_input > min(input_limits)
            else "estimated_tpm_exceeded"
            if reserve > self.profile["tpm"]
            else None
        )
        if exceeded:
            _write(
                stem.with_suffix(".admission.json"),
                {
                    "reason": exceeded,
                    "estimated_input_tokens": estimated_input,
                    "estimated_total_tokens": reserve,
                    "requested_output_tokens": requested,
                    "output_tpm": output_limit,
                    "wire_hash": bytes_hash(wire),
                },
            )
            if exceeded == "output_tpm_exceeded":
                self.quota.reason = "Configured Qwen output cap exceeds the provider OTPM"
            raise AdapterError("Full Qwen request exceeds configured token window")
        if reserve > self.quota.tokens_left or self.quota.calls_left <= 0:
            self.quota.reason = "Free Qwen daily or experiment budget exhausted"
            _write(
                stem.with_suffix(".admission.json"),
                {
                    "reason": self.quota.reason,
                    "estimated_total_tokens": reserve,
                },
            )
            raise AdapterError(self.quota.reason)
        delay = (
            0.0
            if self.quota.last_sent is None
            else max(0.0, self.quota.last_sent + self.profile["spacing_seconds"] - time.monotonic())
        )
        if delay * 1000 + 30000 >= timeout_ms:
            raise TimeoutError()
        self.quota._wait(delay)
        sent = None

        def send(body: bytes, remaining_ms: int) -> bytes:
            nonlocal sent
            stem.with_suffix(".wire.json").write_bytes(body)
            sent = int(time.time() * 1000)
            return _content_curl(self, body, remaining_ms, stem.with_suffix(".limits.json"))

        try:
            return self.quota.complete(send, wire, timeout_ms - int(delay * 1000))
        except HTTPProviderError as exc:
            if exc.status in (None, 503):
                self.quota.reason = None  # The runner counts consecutive transport losses.
            if exc.status in (400, 422):
                raw = exc.response.lower()
                if any(
                    term in raw
                    for term in (
                        b"response_format",
                        b"reasoning_effort",
                        b"reasoning_format",
                        b"model_not_found",
                    )
                ):
                    self.quota.reason = (
                        f"Groq rejected the configured Qwen protocol (HTTP {exc.status})"
                    )
            raise
        except TimeoutError:
            self.quota.reason = None
            raise
        finally:
            _write(
                stem.with_suffix(".pacing.json"),
                {
                    "wait_ms_before_quota": int(delay * 1000),
                    "sent_unix_ms": sent,
                },
            )
            limits = stem.with_suffix(".limits.json")
            if limits.exists():
                snapshot = _read(limits)
                maximum = snapshot.get("x-ratelimit-limit-requests")
                tpm = snapshot.get("x-ratelimit-limit-tokens")
                if (
                    maximum is not None
                    and maximum != self.profile["rpd"]
                    or tpm is not None
                    and tpm != self.profile["tpm"]
                ):
                    self.quota.reason = "Groq response limits differ from the approved Free profile"
                remaining = snapshot.get("x-ratelimit-remaining-requests")
                if remaining is not None:
                    self.quota.calls_left = min(self.quota.calls_left, remaining)
                self.quota.groq_itpm = (
                    _groq_limit(snapshot, "limit", "tokens", split="input-tokens")
                    or self.quota.groq_itpm
                )
                self.quota.groq_otpm = (
                    _groq_limit(snapshot, "limit", "tokens", split="output-tokens")
                    or self.quota.groq_otpm
                )
                daily_tokens = _groq_limit(snapshot, "remaining", "tokens-day")
                if daily_tokens is not None:
                    self.quota.tokens_left = min(self.quota.tokens_left, daily_tokens)
                if self.quota.groq_otpm is not None and requested > self.quota.groq_otpm:
                    self.quota.reason = "Configured Qwen output cap exceeds the provider OTPM"


@dataclass(frozen=True)
class SavedPrefix:
    """The successful first tool exchange and the exact unsatisfied second request."""

    source: Path
    initial: bytes
    reply: bytes
    continuation: bytes
    event: dict[str, Any]


def _saved_prefix(source: Path, case: dict[str, Any], entries: list[dict[str, Any]]) -> SavedPrefix:
    grading = source / "group-01/work-01/grading"
    first, second = grading / "exchange-01", grading / "exchange-02"
    initial = first.with_suffix(".wire.json").read_bytes()
    reply = first.with_suffix(".response.bin").read_bytes()
    continuation = second.with_suffix(".wire.json").read_bytes()
    initial_meta = _read(first.with_suffix(".meta.json"))
    final_meta = _read(second.with_suffix(".meta.json"))
    event = _read(grading / "tool-01.json")
    first_reply = _read(first.with_suffix(".response.bin"))
    message = first_reply["choices"][0]["message"]
    (call,) = message["tool_calls"]
    final_messages = _read(second.with_suffix(".wire.json"))["messages"]
    history_tool = final_messages[-1]
    report = _read(source / "group-01/work-01/report.json")
    expect(
        bytes_hash(initial) == case["wire_hash"] == entries[0]["wire_hash"]
        and initial_meta["response_hash"] == bytes_hash(reply)
        and entries[1]["wire_hash"] == bytes_hash(continuation)
        and bytes_hash(second.with_suffix(".request.json").read_bytes())
        == final_meta["payload_hash"]
        and not final_meta["response_saved"]
        and event["result"]["status"] == "ok"
        and report["result"]["stages"][0]["tools"] == [event]
        and len(final_messages) == 5
        and final_messages[-2] == message
        and call["id"] == event["call_id"] == history_tool["tool_call_id"]
        and call["function"]["name"] == event["name"] == history_tool["name"] == "python_execute"
        and call["function"]["arguments"] == event["arguments"]
        and load_json(history_tool["content"]) == event["result"],
        "Saved B-prime prefix does not match its original response, computation and continuation",
    )
    return SavedPrefix(source, initial, reply, continuation, event)


@dataclass
class _RestoredPython:
    original: Tool
    event: dict[str, Any]
    returned: bool = False

    @property
    def name(self) -> str:
        return self.original.name

    @property
    def description(self) -> str:
        return self.original.description

    @property
    def parameters(self) -> JSONValue:
        return self.original.parameters

    def execute(self, arguments: JSONValue, *, timeout_ms: int) -> ToolResult:
        if self.returned:
            return self.original.execute(arguments, timeout_ms=timeout_ms)
        expect(arguments == load_json(self.event["arguments"]), "Saved Python arguments differ")
        self.returned = True
        return ToolResult(**self.event["result"])


@dataclass(frozen=True, kw_only=True)
class GeminiProvider(ChatCompletionsProvider):
    quota: GeminiQuota
    directory: Path
    initial_hash: str
    effort: str
    route: str

    def complete(self, payload: bytes, *, timeout_ms: int) -> bytes:
        wire = content_wire(payload, self.effort)
        ordinal = len(list(self.directory.glob("exchange-*.request.json")))
        stem = self.directory / f"exchange-{ordinal:02}"
        wire_hash = bytes_hash(wire)
        if ordinal == 1:
            expect(wire_hash == self.initial_hash, "Initial Gemini wire differs from plan")
        saved = self.quota.saved_work10
        if self.route == "work-10-A" and saved is not None:
            expect(ordinal == 1 and wire == saved[0], "External Gemini wire differs from plan")
            stem.with_suffix(".wire.json").write_bytes(wire)
            return saved[1]
        prefix = self.quota.prefix
        if prefix is not None:
            if ordinal == 1:
                expect(wire == prefix.initial, "Saved first B-prime wire differs")
                stem.with_suffix(".wire.json").write_bytes(wire)
                _write(
                    stem.with_suffix(".restored.json"),
                    {
                        "origin": "saved_live_prefix",
                        "response_hash": bytes_hash(prefix.reply),
                        "tool": prefix.event,
                        "source": prefix.source.parent.name,
                    },
                )
                return prefix.reply
            if ordinal == 2:
                expect(wire == prefix.continuation, "Reconstructed B-prime continuation differs")
        key = (self.route, ordinal)
        previous = [entry for entry in self.quota.prior if (entry["route"], entry["round"]) == key]
        one_resend = key in self.quota.recover_once
        last_work04 = (
            self.route == "work-04-A"
            and ordinal == 1
            and len(previous) == 2
            and previous[0]["status"] == "http_503"
            and previous[1]["status"] in {"unknown", "timeout_unknown"}
        )
        expect(
            all(entry["wire_hash"] == wire_hash for entry in previous)
            and (
                one_resend
                or last_work04
                or all(entry["status"] == "http_503" for entry in previous)
            ),
            "Only an authorized identical request may be resent",
        )
        if (
            key not in self.quota.rounds
            and len(self.quota.rounds) >= self.quota.config["max_rounds"]
        ):
            self.quota.reason = "Gemini logical round allowance exhausted"
            raise AdapterError(self.quota.reason)
        estimate = len(wire) + 256
        deadline = time.monotonic() + timeout_ms / 1000
        backoff = self.quota.config["backoff_seconds"]
        next_send = (
            previous[-1]["sent_unix_ms"] / 1000 + backoff[len(previous) - 1]
            if not one_resend and 0 < len(previous) <= len(backoff)
            else 0
        )
        outgoing = load_json(wire.decode())
        assert isinstance(outgoing, dict)
        final_send = len(previous) + 1 if one_resend else len(backoff) + 1
        for number in range(len(previous) + 1, final_send + 1):
            wait = max(0.0, next_send - time.time())
            remaining = int((deadline - time.monotonic()) * 1000)
            try:
                if wait and (wait + 10) * 1000 >= remaining:
                    self.quota.reason = "503 backoff would exhaust the request deadline"
                    raise AdapterError(self.quota.reason)
                if wait:
                    time.sleep(wait)
                    self.quota.wait_ms += int(wait * 1000)
                timeout = self.quota.admit(estimate, int((deadline - time.monotonic()) * 1000))
            except AdapterError:
                _write(
                    stem.with_suffix(".admission.json"),
                    {
                        "reason": self.quota.reason,
                        "input_reserve": estimate,
                    },
                )
                raise
            if not stem.with_suffix(".wire.json").exists():
                stem.with_suffix(".wire.json").write_bytes(wire)
            send = stem.with_name(f"{stem.name}-send-{number:02}")
            receipt: dict[str, Any] = {
                "route": self.route,
                "transport": "curl" if self.quota.use_curl else "urllib",
                "round": ordinal,
                "send": number,
                "wire_hash": wire_hash,
                "status": "unknown",
                "sent_unix_ms": int(time.time() * 1000),
                "requested": outgoing["max_tokens"],
                "input_accounted": estimate,
                "wait_ms": remaining - timeout,
            }
            if one_resend:
                receipt["vpn_recovery"] = True
            # A crash during HTTP leaves an unknown dispatch, conservatively counted.
            with send.with_suffix(".dispatch.json").open("x", encoding="utf-8") as file:
                file.write(canonical_json(receipt) + "\n")
            sent = time.monotonic()
            self.quota.last_sent = sent
            self.quota.calls_left -= 1
            self.quota.daily_left -= 1
            self.quota.rounds.add(key)
            try:
                raw = (
                    _content_curl(self, wire, timeout)
                    if self.quota.use_curl
                    else ChatCompletionsProvider.complete(self, wire, timeout_ms=timeout)
                )
                self.quota.bad_requests = 0
                receipt["status"] = "ok"
                self._account_usage(raw, receipt, estimate)
                return raw
            except HTTPProviderError as exc:
                receipt["status"] = f"http_{exc.status}"
                self.quota.bad_requests = self.quota.bad_requests + 1 if exc.status == 400 else 0
                if exc.status == 503 and not _reply_contains_key(
                    exc.response, self.api_key.encode(), escaped=True
                ):
                    send.with_suffix(".response.bin").write_bytes(exc.response)
                    receipt["response_hash"] = bytes_hash(exc.response)
                    if number < final_send:
                        next_send = time.time() + backoff[number - 1]
                        continue
                if exc.status not in (503, None) and (
                    exc.status != 400 or self.quota.bad_requests >= 2
                ):
                    self.quota.reason = f"Stopped after Gemini returned HTTP {exc.status}"
                raise
            except TimeoutError:
                receipt["status"] = "timeout_unknown"
                raise
            except AdapterError:
                receipt["status"] = "transport_unknown"
                raise
            finally:
                self.quota.window.append((sent, receipt["input_accounted"]))
                receipt["transport_ms"] = int((time.monotonic() - sent) * 1000)
                self.quota.attempts.append(receipt)
                _write(send.with_suffix(".receipt.json"), receipt)
        raise AdapterError("Gemini HTTP 503 retry limit exhausted")

    def _account_usage(self, raw: bytes, receipt: dict[str, Any], estimate: int) -> None:
        try:
            envelope = _provider_envelope(raw)
        except InvalidContract:
            return
        if not isinstance(envelope, dict):
            return
        reported_model = envelope.get("model")
        receipt["reported_model"] = (
            reported_model
            if isinstance(reported_model, str) and self.api_key not in reported_model
            else None
        )
        usage = envelope.get("usage")
        if not isinstance(usage, dict):
            return
        for parent, key in (
            (None, "prompt_tokens"),
            (None, "completion_tokens"),
            ("prompt_tokens_details", "cached_tokens"),
            ("completion_tokens_details", "reasoning_tokens"),
        ):
            details = usage if parent is None else usage.get(parent)
            value = details.get(key) if isinstance(details, dict) else None
            if type(value) is int and value >= 0:
                receipt[key] = value
        if "prompt_tokens" in receipt:
            receipt["input_accounted"] = receipt["prompt_tokens"]
            if receipt["prompt_tokens"] > estimate:
                self.quota.reason = "Gemini input usage exceeded the reserved bound"


@dataclass(frozen=True, kw_only=True)
class GeminiNativeProvider(ChatCompletionsProvider):
    dialogue: NativeDialogue
    quota: GeminiQuota
    directory: Path
    initial_hash: str
    route: str
    stage_kinds: tuple[str, ...] = ()
    stage: str | None = None

    def for_stage(self, kind: str) -> "GeminiNativeProvider":
        if not self.stage_kinds:
            return self
        expect(kind in self.stage_kinds, "Stage differs from the frozen native plan")
        return replace(
            self,
            dialogue=NativeDialogue(
                self.dialogue.model, self.dialogue.effort, self.dialogue.server_json_schema
            ),
            directory=self.directory.parent / kind,
            initial_hash=self.initial_hash if kind == self.stage_kinds[0] else "",
            stage=kind,
        )

    def complete(self, payload: bytes, *, timeout_ms: int) -> bytes:
        ordinal = len(list(self.directory.glob("exchange-*.request.json")))
        stem = self.directory / f"exchange-{ordinal:02}"
        wire = self.dialogue.request(payload)
        wire_hash = bytes_hash(wire)
        estimate = len(wire) + 256
        key = self.api_key.encode()
        round_number = (
            1 + sum(route == self.route for route, _ in self.quota.rounds)
            if self.stage
            else ordinal
        )
        round_id = (self.route, round_number)
        if not self.allow_network or _reply_contains_key(wire, key, escaped=True):
            self.quota.reason = (
                "Native Gemini outbound request failed the credential or network guard"
            )
        if ordinal == 1 and self.initial_hash and wire_hash != self.initial_hash:
            self.quota.reason = "Native Gemini first wire differs from the frozen plan"
        if (
            round_id in self.quota.rounds
            or len(self.quota.rounds) >= self.quota.config["max_rounds"]
        ):
            self.quota.reason = (
                "Native Gemini round already dispatched or logical allowance exhausted"
            )
        max_retries, timeout_delay, overload_delay = self.quota.retry_delays
        deadline = time.monotonic() + timeout_ms / 1000
        http_limit = self.quota.config["http_timeout_ms"]
        requested = _read(stem.with_suffix(".request.json"))["max_completion_tokens"]
        for send in range(1, 2 + max_retries):
            attempt = stem if send == 1 else stem.with_name(f"{stem.name}-send-{send:02}")
            try:
                remaining = self.quota.admit(
                    estimate, timeout_ms if send == 1 else int((deadline - time.monotonic()) * 1000)
                )
            except AdapterError:
                _write(
                    attempt.with_suffix(".admission.json"),
                    {
                        "reason": self.quota.reason,
                        "wire_hash": wire_hash,
                        "input_reserve": estimate,
                    },
                )
                raise
            if max_retries and remaining < http_limit and (send > 1 or self.quota.deadline is None):
                raise TimeoutError("Insufficient time for a full native HTTP attempt")
            attempt.with_suffix(".wire.json").write_bytes(wire)
            try:
                return self._send(
                    attempt,
                    wire,
                    wire_hash,
                    estimate,
                    round_id,
                    ordinal,
                    send,
                    requested,
                    min(remaining, http_limit),
                    max_retries > 0,
                )
            except (HTTPProviderError, TimeoutError) as exc:
                receipt = self.quota.attempts[-1]
                curl = receipt.get("curl", {})
                retryable = (
                    isinstance(exc, HTTPProviderError)
                    and exc.status == 503
                    or (
                        isinstance(exc, TimeoutError)
                        and receipt["status"] == "timeout_unknown"
                        and not curl.get("http_status")
                        and not curl.get("first_byte_us")
                        and "native_response_hash" not in receipt
                    )
                )
                if send > max_retries or not retryable or self.quota.reason:
                    raise
                if min(self.quota.calls_left, self.quota.daily_left) <= 0:
                    self.quota.reason = "Gemini physical or Free daily request allowance exhausted"
                    raise
                delay = max(
                    overload_delay if receipt["status"] == "http_503" else timeout_delay,
                    receipt.get("retry_after_seconds", 0),
                )
                if (
                    time.monotonic() + delay + http_limit / 1000 >= deadline
                    or self.quota.time_left((delay * 1000) + http_limit) < delay * 1000 + http_limit
                ):
                    raise
                print(
                    f"{self.route} round {round_number}: {receipt['status']}; retry in {delay}s",
                    flush=True,
                )
                time.sleep(delay)
                self.quota.wait_ms += delay * 1000
        raise AssertionError("Native retry policy exceeded")

    def _send(
        self,
        stem: Path,
        wire: bytes,
        wire_hash: str,
        estimate: int,
        round_id: tuple[str, int],
        ordinal: int,
        send: int,
        requested: int,
        remaining: int,
        retry_enabled: bool,
    ) -> bytes:
        _, round_number = round_id
        receipt: dict[str, Any] = {
            "route": self.route,
            "round": round_number,
            **({"stage": self.stage, "stage_round": ordinal} if self.stage else {}),
            "send": send,
            "transport": "curl_http1_1_generateContent",
            "status": "unknown",
            "sent_unix_ms": int(time.time() * 1000),
            "wire_hash": wire_hash,
            "input_accounted": estimate,
            "requested": requested,
            "timeout_ms": remaining,
        }
        _write(stem.with_suffix(".dispatch.json"), receipt)
        sent = time.monotonic()
        if self.quota.deadline is None and (
            limit := self.quota.config.get("pilot_timeout_seconds")
        ):
            self.quota.deadline = sent + limit
        self.quota.last_sent = sent
        self.quota.calls_left -= 1
        self.quota.daily_left -= 1
        self.quota.rounds.add(round_id)
        try:
            raw = _content_curl(
                self,
                wire,
                remaining,
                key_header="x-goog-api-key: ",
                receipt=receipt,
                read_retry_after=retry_enabled,
            )
            receipt["http_status"] = 200
            self._retain_native(stem, raw, receipt)
            receipt["status"] = "malformed_response"
            envelope, usage = native_envelope(raw)
            candidates = envelope.get("candidates")
            if (
                isinstance(candidates, list)
                and len(candidates) == 1
                and isinstance(candidates[0], dict)
            ):
                receipt["finish_reason"] = candidates[0].get("finishReason")
            receipt["model_version"] = envelope.get("modelVersion")
            receipt["usage"] = usage
            if "promptTokenCount" in usage:
                receipt["input_accounted"] = usage["promptTokenCount"] + usage.get(
                    "toolUsePromptTokenCount", 0
                )
                if receipt["input_accounted"] > estimate:
                    self.quota.reason = "Native Gemini input usage exceeded the reserved bound"
                    raise AdapterError(self.quota.reason)
            normalized = self.dialogue.response(envelope, usage)
            receipt.update(status="ok", normalized_response_hash=bytes_hash(normalized))
            return normalized
        except HTTPProviderError as exc:
            receipt.update(status=f"http_{exc.status}", http_status=exc.status)
            if exc.status in {400, 401, 403, 404, 429}:
                self.quota.reason = f"Stopped after native Gemini returned HTTP {exc.status}"
            if retry_enabled:
                receipt["usage_unknown"] = True
            if exc.response:
                self._retain_native(stem, exc.response, receipt)
            raise HTTPProviderError(exc.status, b"") from None
        except TimeoutError as exc:
            receipt["status"] = "timeout_unknown"
            if retry_enabled:
                receipt["usage_unknown"] = True
                status = receipt.get("curl", {}).get("http_status")
                if status in {400, 401, 403, 404, 429}:
                    receipt["http_status"] = status
                    self.quota.reason = f"Stopped after native Gemini returned HTTP {status}"
            if isinstance(exc, NativeHTTPTimeout) and exc.response:
                self._retain_native(stem, exc.response, receipt)
            raise
        except AdapterError:
            if receipt["status"] == "unknown":
                receipt["status"] = "transport_unknown"
            raise
        finally:
            self.quota.window.append((sent, receipt["input_accounted"]))
            receipt["transport_ms"] = int((time.monotonic() - sent) * 1000)
            self.quota.attempts.append(receipt)
            _write(stem.with_suffix(".receipt.json"), receipt)

    def _retain_native(self, stem: Path, raw: bytes, receipt: dict[str, Any]) -> None:
        if _reply_contains_key(raw, self.api_key.encode(), escaped=True):
            self.quota.reason = "Gemini reply contained a credential"
            receipt["status"] = "credential_redacted"
            raise AdapterError(self.quota.reason)
        stem.with_suffix(".native-response.bin").write_bytes(raw)
        receipt["native_response_hash"] = bytes_hash(raw)


def run(
    plan: dict[str, Any],
    approved: str,
    output: Path,
    *,
    shared_quota: _FreeQuota | GeminiQuota | None = None,
) -> None:
    expect(plan["id"] == approved, "Use the exact preflight plan ID")
    expect(
        plan["id"] == hash_json({k: v for k, v in plan.items() if k != "id"}),
        "Plan hash differs",
    )
    expect(plan["package"] == _package(), "Installed package differs from the plan")
    with selected_manifest(plan.get("settings")) as manifest:
        run_batch(plan, output, manifest, shared_quota=shared_quota)


def run_batch(
    plan: dict[str, Any],
    output: Path,
    manifest: Path,
    *,
    shared_quota: _FreeQuota | GeminiQuota | None = None,
) -> None:
    settings = plan.get("settings")
    paired = bool(settings and settings.get("phase_two"))
    configured = settings.get("criterion_stages") if settings else None
    sandbox_image = settings["image"] if settings and (configured or paired) else None
    repair = bool(settings and settings.get("repair"))
    phase_three = bool(settings and settings.get("phase_three"))
    closing = bool(settings and settings.get("close_phase_three"))
    phase_four = bool(settings and settings.get("phase_four"))
    gemini = bool(settings and settings.get("gemini"))
    qwen = settings.get("qwen_content") if settings else None
    if paired and not (gemini or qwen):
        delegation = B_PRIME_REPAIR_PATH if repair or phase_three else B_PRIME_PATH
        expect(
            plan["delegation_hash"] == bytes_hash(delegation.read_bytes()), "Instruction differs"
        )
    batch, cases = preflight(manifest, settings)
    expect(
        (batch.manifest_hash, cases, bytes_hash(gold_path(settings).read_bytes()))
        == (plan["manifest_hash"], plan["cases"], plan["gold_hash"]),
        "Corpus or gold differs from the plan",
    )
    expect(
        not output.exists() and not output.with_suffix(".quota.json").exists(), "Already attempted"
    )
    key_var = "GEMINI_API_KEY" if gemini else "GROQ_API_KEY"
    key = os.environ.get(key_var, "")
    expect(bool(key) and all(33 <= ord(c) <= 126 for c in key), f"Missing {key_var}")
    expect(phase_four == (shared_quota is not None), "Phase 4 uses one shared quota")
    quota = shared_quota or _FreeQuota(
        plan["daily"], batch.max_calls, batch.max_output_tokens, cache_aware=closing
    )
    prior_attempts, prior_wait = len(quota.attempts), quota.wait_ms
    groups = {task: i for i, task in enumerate(cases, start=1)}

    def provider(task: str, _: str) -> ChatCompletionsProvider:
        if settings is None:
            assert isinstance(quota, _FreeQuota)
            return _FreeGroq("groq", ENDPOINT, key, True, quota)
        work = output / f"group-{groups[task]:02}/work-01"
        if gemini:
            assert isinstance(quota, GeminiQuota)
            if settings["gemini"].get("wire_protocol") == "generateContent":
                return GeminiNativeProvider(
                    "gemini",
                    plan["endpoint"],
                    key,
                    True,
                    dialogue=NativeDialogue(
                        settings["model"],
                        settings["effort"],
                        settings["gemini"].get("server_json_schema", True),
                    ),
                    route=output.name,
                    quota=quota,
                    directory=work / "grading",
                    initial_hash=cases[task]["wire_hash"],
                    stage_kinds=tuple(stage["kind"] for stage in configured) if configured else (),
                )
            return GeminiProvider(
                "gemini",
                plan["endpoint"],
                key,
                True,
                effort=settings["effort"],
                route=output.name,
                quota=quota,
                directory=work / "grading",
                initial_hash=cases[task]["wire_hash"],
            )
        assert isinstance(quota, _FreeQuota)
        if qwen:
            assert isinstance(quota, _QwenQuota)
            return QwenContentProvider(
                "groq",
                plan["endpoint"],
                key,
                True,
                quota=quota,
                profile=qwen,
                grading=work / "grading",
                first_hash=cases[task]["wire_hash"],
            )
        common = (
            "groq",
            ENDPOINT,
            key,
            True,
            quota,
            task,
            settings["effort"],
            cases[task]["wire_hash"],
            work / "wire.json" if paired or phase_three else work / "grading/exchange-01.wire.json",
        )
        if paired or phase_three:
            return PairedGroq(
                *common,
                repair=repair,
                phase_three=phase_three,
                paired=paired,
                closing=closing,
                protected_daily=plan.get("protected_daily_tokens", 0),
                stress=bool(settings.get("stress_work")),
            )
        return DiagnosticGroq(*common)

    def before_work() -> None:
        if settings is None and len(quota.attempts) == 1 and quota.attempts[0]["status"] != "ok":
            quota.reason = "First substantive request failed at the provider"
        quota.before_work()
        if isinstance(quota, GeminiQuota):
            return
        if quota.last_sent is not None and not paired and not phase_four:
            quota._wait(quota.last_sent + PACE_SECONDS - time.monotonic())
        elif settings and not phase_four:
            quota._wait(plan["not_before_unix"] - time.time())

    phase_three_receipt = {}
    if phase_three and not phase_four:
        assert settings is not None
        phase_three_receipt = {
            "phase_three_initial_daily": plan["phase_three_initial_daily"],
            "phase_three_prior_ids": plan["phase_three_prior_ids"],
            "phase_three_cap": settings["cap"],
        }
    if closing:
        phase_three_receipt.update(
            close_phase_three=True,
            closing_step=plan["closing_step"],
        )
    prefix = quota.prefix if isinstance(quota, GeminiQuota) else None

    def restore_tools(tools: tuple[Tool, ...]) -> tuple[Tool, ...]:
        assert prefix is not None
        (python,) = tools
        expect(python.name == "python_execute", "Saved prefix requires the original Python tool")
        return (_RestoredPython(python, prefix.event),)

    started = time.monotonic()
    try:
        run_file_batch(
            manifest,
            output,
            provider_factory=provider,
            sandbox_image=sandbox_image,
            _expected=batch,
            _before_work=before_work,
            _restore_tools=restore_tools if prefix is not None else None,
            grading_version=plan["prompt_version"],
            _execution_timeouts_ms=(
                (quota.execution["dialogue_timeout_ms"], quota.execution["http_timeout_ms"])
                if isinstance(quota, GeminiQuota) and quota.execution
                else None
            ),
        )
    except _QuotaStop:
        pass
    finally:
        quota_record = quota.record()
        if phase_four:
            quota_record.update(
                attempts=quota.attempts[prior_attempts:], wait_ms=quota.wait_ms - prior_wait
            )
        _write(
            output.with_suffix(".quota.json"),
            {
                "id": plan["id"],
                "wall_ms": int((time.monotonic() - started) * 1000),
                **({"finished_unix": int(time.time()) + 1} if settings else {}),
                **phase_three_receipt,
                **quota_record,
            },
        )


def summarize(plan: dict[str, Any], output: Path) -> dict[str, Any]:
    settings = plan.get("settings")
    work_id = settings.get("stress_work") if settings else None
    path = gold_path(settings)
    gold = _read(path)
    expect(bytes_hash(path.read_bytes()) == plan["gold_hash"], "Gold differs")
    index = _read(output / "index.json")
    expect(index["manifest_hash"] == plan["manifest_hash"], "Manifest differs")
    by_task = {item["task_id"]: item for item in index["results"]}
    rows = []
    for task, case in plan["cases"].items():
        row = by_task.get(task)
        report = _read(output / row["report"]) if row else None
        saved = report["result"]["analysis"] if report and report["result"] else None
        proposal = saved["analysis"].get("proposal", {}) if saved else {}
        decisions = {d["criterion_id"]: d for d in proposal.get("decisions", [])}
        levels = [decisions.get(cid, {}).get("level_id") for cid in case["criteria"]]
        label = gold[task]["works"][work_id] if work_id else gold[task]
        expected = [label["levels"][cid]["level"] for cid in case["criteria"]]
        scoring = saved.get("scoring") if saved else None
        rows.append(
            {
                "task": task,
                "kind": case["kind"],
                "status": row["status"] if row else "missing",
                "expected_total": label["total"],
                **({"submission": work_id} if work_id else {}),
                "total": scoring["total"] if scoring else None,
                "expected_levels": expected,
                "levels": levels,
                "criteria": case["criteria"],
                "rationales": [decisions.get(cid, {}).get("rationale") for cid in case["criteria"]],
                "failure": row.get("failure") if row else None,
                "report": row["report"] if row else None,
            }
        )
    return {"plan_id": plan["id"], "rows": rows, "quota": _read(output.with_suffix(".quota.json"))}


def run_phase_four(
    output: Path,
    commit: str,
    image: str,
    daily: dict[str, int],
    *,
    stress: bool = False,
    works: list[str] | None = None,
    prior_a: Path | None = None,
) -> None:
    expect(not output.exists(), "Phase 4 already attempted")
    expect(
        _package()
        == _read(ROOT / "evidence/phase-three-closeout/rational-paired.plan.json")["package"],
        "Installed package differs from the previous 120B run",
    )
    expect(not works or stress, "Addressed work selection requires stress-v1")
    expect(
        prior_a is None or (stress and works is not None and len(works) == 1),
        "Select one work for --prior-a",
    )
    expect(0 < daily["remaining_requests"] <= 100, "Invalid daily request allowance")
    expect(0 < daily["remaining_tokens"] <= 200000, "Invalid daily token allowance")
    caps = PHASE_FOUR_CAPS
    task_for = (
        {
            Path(solution).stem: Path(group["task"]).parent.name
            for group in _read(STRESS_ROOT / "inputs/manifest.json")["groups"]
            for solution in group["solutions"]
        }
        if stress
        else {task: task for task in PHASE_FOUR_ORDER}
    )
    order = (
        tuple(work for work in STRESS_ORDER if works is None or work in works)
        if stress
        else PHASE_FOUR_ORDER
    )
    output.mkdir()
    plans = {}
    for work in order:
        task = task_for[work]
        paired = "B-prime" if stress else PHASE_THREE[task]
        for arm in ("A", paired):
            settings = {
                "phase_four": True,
                "phase_three": True,
                "phase_two": arm != "A",
                "model": PHASE_THREE_MODEL,
                "effort": "medium",
                "tasks": [task],
                "cap": caps[arm],
                "image": image if arm == "B-prime" else None,
            }
            if stress:
                settings["stress_work"] = work
                with selected_manifest(settings) as manifest:
                    _, cases = preflight(manifest, settings, check_minute=False)
                # Select the largest admissible cap from the actual first wire body.
                rounds = 1 if arm == "A" else 3
                first = cases[task]
                per_reply = min(
                    first["max_completion_tokens"],
                    MINUTE_TOKENS - first["estimated_input_tokens"],
                )
                settings["cap"] = per_reply * rounds
            plans[work, arm] = prepare(output / f"{work}-{arm}.plan.json", commit, daily, settings)

    quota = _FreeQuota(
        daily,
        50 if stress else PHASE_FOUR_MAX_CALLS,
        183600 if stress else PHASE_FOUR_MAX_OUTPUT,
        cache_aware=True,
    )
    records: dict[str, Any] = {}
    started = time.monotonic()
    try:
        for work in order:
            if quota.reason:
                break
            route = "B-prime" if stress else PHASE_THREE[work]
            record: dict[str, Any] = {"paired_route": route, "paired_status": "A_not_complete"}
            records[work] = record
            for arm in ("A", route):
                plan = plans[work, arm]
                attempt = output / f"{work}-{arm}"
                if prior_a and arm == "A":
                    prior_plan = _read(prior_a.with_name(f"{work}-A.plan.json"))
                    summary = _read(prior_a)
                    (case,) = plan["cases"].values()
                    expect(
                        summary["plan_id"] == prior_plan["id"]
                        and prior_plan["cases"] == plan["cases"]
                        and prior_plan["gold_hash"] == plan["gold_hash"]
                        and prior_plan["package"] == plan["package"]
                        and prior_plan["settings"] == plan["settings"]
                        and case["submission"] == work,
                        "Previous A does not identify this frozen request",
                    )
                    (previous,) = summary["rows"]
                    paired_quota = prior_a.with_name(f"{work}-{route}.quota.json")
                    expect(
                        previous["submission"] == work
                        and previous["status"] == "complete"
                        and previous["levels"] != previous["expected_levels"],
                        "Previous A must be complete with a mismatched criterion vector",
                    )
                    expect(
                        not paired_quota.exists() or not _read(paired_quota)["attempts"],
                        "Paired strategy already sent a request for this work",
                    )
                    record["prior_a_plan_id"] = summary["plan_id"]
                else:
                    run(plan, plan["id"], attempt, shared_quota=quota)
                    summary = summarize(plan, attempt)
                    _write(attempt.with_suffix(".summary.json"), summary)
                (row,) = summary["rows"]
                record[arm] = row
                if stress:
                    record[f"{arm}_sent"] = len(summary["quota"]["attempts"])
                if arm == "A":
                    if row["status"] != "complete":
                        break
                    if row["levels"] == row["expected_levels"]:
                        record["paired_status"] = "A_matches_gold"
                        break
                    record["paired_status"] = "stopped" if quota.reason else "attempted"
                    if quota.reason:
                        break
    finally:
        _write(
            output / "experiment.json",
            {
                "commit": commit,
                "order": list(order),
                "caps": caps,
                "initial_daily": daily,
                "wall_ms": int((time.monotonic() - started) * 1000),
                "cases": records,
                **quota.record(),
            },
        )


def _check_plan_hash(plan: dict[str, Any]) -> None:
    expect(
        plan["id"] == hash_json({k: v for k, v in plan.items() if k != "id"}),
        "Frozen plan hash differs",
    )


def _native_baseline_row(root: Path, name: str, plan: dict[str, Any]) -> dict[str, Any]:
    report_root = root / name
    summary = summarize(plan, report_root)
    row: dict[str, Any] = summary["rows"][0]
    saved = _read(root / f"{name}.summary.json")
    expect(
        saved["rows"] == summary["rows"] and saved["quota"] == summary["quota"],
        f"{name}: saved summary differs from the grading report",
    )
    if row["status"] != "complete":
        return row
    report_path = report_root / row["report"]
    report = _read(report_path)
    case = plan["cases"][row["task"]]
    result = report["result"]
    stages = result["stages"]
    scored = result["analysis"]
    proposal = scored["analysis"]["proposal"]
    stage = stages[0]
    request = _read(report_path.with_name("request.json"))
    directory = report_path.parent / "grading"
    first_wire = directory / "exchange-01.wire.json"
    first_request = directory / "exchange-01.request.json"
    expect(
        len(stages) == 1
        and stage["prompt_version"] == plan["prompt_version"]
        and bytes_hash(first_wire.read_bytes()) == case["wire_hash"]
        and bytes_hash(first_request.read_bytes()) == case["payload_hash"]
        and bytes_hash(_read(first_request)["messages"][0]["content"].encode())
        == case["prompt_hash"]
        and hash_json(request) == case["request_hash"] == proposal["trace"]["request_hash"]
        and request["submission"]["hash"] == case["submission_hash"]
        and hash_json(_read(report_path.parent.parent / "context.json")["rubric"])
        == case["rubric_hash"]
        and scored["analysis_origin"] == {"kind": "live_transport", "binding": "not_applicable"},
        f"{name}: baseline grading identity or provenance differs",
    )
    exchanges = stage["exchanges"]
    receipts = summary["quota"]["attempts"]
    expect(len(exchanges) == len(receipts) and bool(receipts), f"{name}: missing live exchange")
    for number, (exchange, receipt) in enumerate(zip(exchanges, receipts, strict=True), start=1):
        stem = directory / f"exchange-{number:02}"
        native = stem.with_suffix(".native-response.bin")
        expect(
            receipt["route"] == name
            and receipt["round"] == number
            and receipt["status"] == "ok"
            and receipt["http_status"] == 200
            and receipt["model_version"] == plan["model"]
            and receipt == _read(stem.with_suffix(".receipt.json"))
            and receipt["wire_hash"] == bytes_hash(stem.with_suffix(".wire.json").read_bytes())
            and receipt["native_response_hash"] == bytes_hash(native.read_bytes())
            and _read(native)["modelVersion"] == plan["model"]
            and receipt["normalized_response_hash"]
            == exchange["response_hash"]
            == bytes_hash(stem.with_suffix(".response.bin").read_bytes())
            and exchange["payload_hash"]
            == bytes_hash(stem.with_suffix(".request.json").read_bytes()),
            f"{name}: live response or receipt differs",
        )
    final = _read(stem.with_suffix(".response.bin"))["choices"][0]
    decisions = load_json(final["message"]["content"])
    expect(
        isinstance(decisions, dict) and isinstance(decisions.get("decisions"), list),
        f"{name}: saved final is invalid",
    )
    expected = [
        {k: v for k, v in decision.items() if k != "evidence_ids"}
        for decision in proposal["decisions"]
    ]
    assert isinstance(decisions, dict)
    expect(
        final["finish_reason"] == "stop" and decisions["decisions"] == expected,
        f"{name}: saved levels differ from the final reply",
    )
    return row


def _baseline_link(root: Path, name: str, row: dict[str, Any], source: str) -> dict[str, Any]:
    report = root / name / row["report"]
    return {
        "source": source,
        "report": str(Path(name) / row["report"]),
        "report_hash": bytes_hash(report.read_bytes()),
        "total": row["total"],
        "levels": row["levels"],
    }


def _native_dispatches(source: Path) -> list[dict[str, Any]]:
    recorded = []
    for path in source.glob("*/group-*/work-*/grading/*.dispatch.json"):
        prefix = path.with_name(path.name.removesuffix(".dispatch.json"))
        dispatch = _read(path)
        receipt = _read(prefix.with_suffix(".receipt.json"))
        expect(
            all(
                receipt[key] == dispatch[key]
                for key in (
                    "route",
                    "round",
                    "send",
                    "sent_unix_ms",
                    "wire_hash",
                    "requested",
                    "timeout_ms",
                )
            )
            and receipt["route"] == path.relative_to(source).parts[0]
            and receipt["wire_hash"] == bytes_hash(prefix.with_suffix(".wire.json").read_bytes()),
            "An original native dispatch differs from its receipt or wire",
        )
        recorded.append(receipt)
    recorded.sort(key=lambda entry: (entry["sent_unix_ms"], entry["route"], entry["round"]))
    return recorded


def _native_session_checkpoint(
    source: Path, baseline_plan: dict[str, Any], profile: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any], int]:
    frozen = _read(source / "plan.json")
    journal = _read(source / "experiment.json")
    _check_plan_hash(frozen)
    expect(
        all(journal.get(key) == value for key, value in frozen.items())
        and frozen["profile"] == profile
        and frozen["baseline_plan"] == baseline_plan["id"]
        and bool(journal["stop_reason"]),
        "Expected a stopped native session experiment with the same profile and baseline",
    )
    attempts = journal["attempts"]
    recorded = _native_dispatches(source)
    started = {entry["route"] for entry in recorded}
    sessions = [f"{work}-B-session" for work in frozen["session_order"]]
    pending = [name for name in sessions if name not in started]
    route_rounds = {(entry["route"], entry["round"]) for entry in recorded}
    expect(
        recorded == attempts
        and len(recorded) == len(route_rounds) == journal["logical_rounds"]
        and set(frozen["plans"]) == set(sessions) | set(frozen["supplement"])
        and started <= set(frozen["plans"])
        and set(frozen["supplement"]) <= started
        and pending == journal["remaining"]
        and all(journal["statuses"].get(name, "not_sent") == "not_sent" for name in pending)
        and all(journal["statuses"].get(name, "not_sent") != "not_sent" for name in started),
        "Invalid native continuation queue or incomplete dispatch journal",
    )
    session_sent = sum(entry["route"] in sessions for entry in recorded)
    absolute = frozen["supplement_call_limit"] + frozen["session_call_limit"]
    budget = min(
        absolute - len(recorded),
        frozen["session_call_limit"] - session_sent,
        profile["max_sends"] - len(recorded),
        profile["max_rounds"] - len(route_rounds),
        3 * len(pending),
    )
    expect(
        0 < budget <= journal["remaining_requests"]
        and len(recorded) - session_sent <= frozen["supplement_call_limit"],
        "Native continuation exceeds the frozen allowances",
    )
    return frozen, journal, budget


def _comparable_witness_wire(wire: bytes) -> dict[str, Any]:
    raw = load_json(wire.decode())
    assert isinstance(raw, dict)
    body: dict[str, Any] = raw
    (user,) = body["contents"]
    original, reference = user["parts"]
    request = load_json(original["text"])
    context = load_json(reference["text"])
    assert isinstance(request, dict) and isinstance(context, dict)
    evaluation = request["plan"]
    assert isinstance(evaluation, dict)
    expect(
        context["kind"] == "reference_materials" and context["context_hash"] == evaluation["id"],
        "Reference material must use the original file contract",
    )
    del evaluation["id"], evaluation["hash"], context["context_hash"], context["materials"]
    original["text"] = canonical_json(request)
    reference["text"] = canonical_json(context)
    return body


def _comparable_grading_wire(
    wire: bytes,
    *,
    compare_model: bool = False,
    compare_prompt: bool = False,
    compare_effort: bool = False,
    server_json_schema: bool = True,
) -> dict[str, Any]:
    body = load_json(wire.decode())
    assert isinstance(body, dict)
    contents = body["contents"]
    assert isinstance(contents, list)
    (user,) = contents
    assert isinstance(user, dict) and isinstance(user["parts"], list)
    original, reference = user["parts"]
    assert isinstance(original, dict) and isinstance(original["text"], str)
    assert isinstance(reference, dict) and isinstance(reference["text"], str)
    request = load_json(original["text"])
    context = load_json(reference["text"])
    assert (
        isinstance(request, dict)
        and isinstance(context, dict)
        and isinstance(request["plan"], dict)
    )
    plan = request["plan"]
    model = plan["model"]
    assert isinstance(model, dict)
    expect(
        context == {"kind": "reference_materials", "context_hash": plan["id"], "materials": []},
        "Prompt comparison requires the unmodified original work and empty reference materials",
    )
    del plan["hash"]
    if compare_model:
        del model["model"]
    generation = body["generationConfig"]
    assert isinstance(generation, dict)
    if compare_effort:
        del generation["thinkingConfig"]
    if compare_prompt:
        del model["prompt_version"], body["systemInstruction"]
        if "tools" in body:
            expect(
                body.pop("toolConfig") == {"functionCallingConfig": {"mode": "AUTO"}},
                "Expected native tool auto mode",
            )
            declarations = body.pop("tools")
            assert isinstance(declarations, list)
            (registry,) = declarations
            assert isinstance(registry, dict) and isinstance(registry["functionDeclarations"], list)
            (tool,) = registry["functionDeclarations"]
            expect(
                isinstance(tool, dict) and tool["name"] == "python_execute",
                "Expected one Python tool",
            )
        elif server_json_schema:
            expect(
                generation.pop("responseMimeType") == "application/json"
                and generation.pop("responseJsonSchema") == SUBMIT_EVALUATION.parameters,
                "Expected strict JSON grading schema",
            )
    if not server_json_schema:
        expect(
            "responseJsonSchema" not in generation and "responseMimeType" not in generation,
            "Expected prompt-only JSON with strict local validation",
        )
    original["text"] = canonical_json(request)
    return body


def _prompt_pilot_selection(
    order: tuple[str, ...], rows: dict[str, Any], max_errors: int | None
) -> tuple[list[str], str | None]:
    wrong: list[str] = []
    correct: list[str] = []
    for work in order:
        row = rows[f"{work}-A"]
        if row["status"] == "complete" and row["total"] is not None and None not in row["levels"]:
            (correct if row["levels"] == row["expected_levels"] else wrong).append(work)
    if not wrong:
        return [], None
    if max_errors is None:
        return wrong, correct[0] if correct else None
    distinct = list(dict.fromkeys(rows[f"{work}-A"]["task"] for work in wrong))
    selected = [
        next(work for work in wrong if rows[f"{work}-A"]["task"] == task)
        for task in distinct[:max_errors]
    ]
    selected.extend([work for work in wrong if work not in selected][: max_errors - len(selected)])
    return selected, correct[0] if correct else None


def _criterion_wire_input(contents: list[JSONValue]) -> JSONValue:
    (message,) = contents
    assert isinstance(message, dict) and isinstance(message["parts"], list)
    original, reference = message["parts"]
    assert isinstance(original, dict) and isinstance(reference, dict)
    assert isinstance(original["text"], str) and isinstance(reference["text"], str)
    request = load_json(original["text"])
    assert isinstance(request, dict)
    return {
        "bundle": request["bundle"],
        "submission": request["submission"],
        "reference": load_json(reference["text"]),
    }


def run_native_gemini(
    output: Path,
    commit: str,
    image: str | None,
    profile: dict[str, Any],
    remaining_daily: int,
    *,
    baseline: Path | None = None,
    resume_from: Path | None = None,
    freeze_only: bool = False,
    approved_plan: Path | None = None,
    partial_from: Path | None = None,
    priority: tuple[str, ...] = (),
    unfinished_from: tuple[Path, Path] | None = None,
    missing: tuple[str, ...] = (),
) -> None:
    criterion_pilot = profile.get("criterion_pilot")
    direct_pilot = profile.get("direct_pilot")
    prompt_pilot = profile.get("prompt_pilot")
    check_pilot = profile.get("check_pilot")
    all_errors = bool(prompt_pilot and prompt_pilot.get("followup") == "B-plus")
    retry = profile.get("native_retry")
    max_retries, timeout_delay, overload_delay = native_retry_delays(retry)
    expect(
        bool(missing) == (unfinished_from is not None),
        "Choose missing routes only for native closeout",
    )
    if all_errors:
        ceiling = len(STRESS_ORDER) * 4
        profile = {**profile, "max_rounds": ceiling, "max_sends": ceiling}
    expect(
        sum(map(bool, (criterion_pilot, direct_pilot, prompt_pilot, check_pilot))) <= 1
        and (
            not (criterion_pilot or direct_pilot or prompt_pilot or check_pilot)
            or (baseline is None and resume_from is None)
        )
        and (image is None) == bool(direct_pilot),
        "Choose a fresh native pilot and a Docker image only for the tool routes",
    )
    endpoint = urlsplit(profile["endpoint"])
    expect(
        endpoint.scheme == "https"
        and endpoint.netloc == "generativelanguage.googleapis.com"
        and endpoint.path == f"/v1beta/models/{profile['model']}:generateContent"
        and not endpoint.query
        and not endpoint.fragment
        and re.fullmatch(r"(?:gemini|gemma)-[a-z0-9][a-z0-9.-]{0,80}", profile["model"]) is not None
        and profile["effort"] in {"minimal", "low", "medium", "high"}
        and type(profile.get("server_json_schema", True)) is bool
        and profile["grading_version"]
        == (
            CHECK_GRADING_PROMPT
            if check_pilot
            else RUBRIC_GRADING_PROMPT
            if all_errors
            else RECOVERABLE_GRADING_PROMPT
        ),
        "Expected the approved native Gemini grading profile",
    )
    expect(
        all(
            type(profile[name]) is int and profile[name] > 0
            for name in (
                "rpm",
                "input_tpm",
                "rpd",
                "max_rounds",
                "max_sends",
                "output_per_round",
                "http_timeout_ms",
                "dialogue_timeout_ms",
            )
        )
        and 0 < remaining_daily <= profile["rpd"]
        and profile["max_rounds"] <= 48
        and profile["max_rounds"] <= profile["max_sends"] <= 60
        and profile["output_per_round"] <= 8192
        and profile["http_timeout_ms"] <= 120000
        and 3 * profile["http_timeout_ms"] < profile["dialogue_timeout_ms"] <= 600000,
        "Invalid native Gemini quota or deadlines",
    )
    expect(
        (
            not all_errors
            or sum(
                (
                    freeze_only,
                    approved_plan is not None,
                    partial_from is not None,
                    unfinished_from is not None,
                )
            )
            == 1
        )
        and ((partial_from is None and unfinished_from is None) or all_errors)
        and bool(priority) == (partial_from is not None),
        "Freeze, approve or explicitly continue one native baseline",
    )
    approved = _read(approved_plan) if approved_plan is not None else None
    if approved:
        expect(all_errors and not freeze_only, "Baseline approval applies to the all-errors pilot")
        _check_plan_hash(approved)
    expect(freeze_only or bool(os.environ.get("GEMINI_API_KEY")), "Missing GEMINI_API_KEY")
    expect(not output.exists(), "Use a fresh directory for this native experiment")
    if partial_from is not None:
        expect(
            partial_from.resolve() not in output.resolve().parents,
            "The continuation needs a separate output directory",
        )
    if unfinished_from:
        expect(
            all(path.resolve() not in output.resolve().parents for path in unfinished_from),
            "The closeout needs a separate output directory",
        )
    output.mkdir()
    pilot = ("work-10", "work-07")
    order = (*pilot, *(work for work in STRESS_ORDER if work not in pilot))
    task_for = {
        Path(solution).stem: Path(group["task"]).parent.name
        for group in _read(STRESS_ROOT / "inputs/manifest.json")["groups"]
        for solution in group["solutions"]
    }
    arms = ("A", "B-prime")
    plans: dict[str, Any] = {}
    original = _read(baseline / "plan.json") if baseline is not None else None
    if original is not None:
        expect(
            original["profile"] == profile and original["corpus_order"] == list(STRESS_ORDER),
            "Native baseline profile or corpus order differs",
        )
        _check_plan_hash(original)

    checkpoint = None
    if resume_from is not None:
        expect(
            original is not None and resume_from.resolve() not in output.resolve().parents,
            "Native continuation requires its original baseline and a separate output directory",
        )
        assert original is not None
        checkpoint = _native_session_checkpoint(resume_from, original, profile)

    def route_plan(
        work: str, arm: str, runtime: str | None, wire_capture: dict[str, bytes] | None = None
    ) -> dict[str, Any]:
        paired = (arm == "B-plus" if prompt_pilot else arm != "A") and not direct_pilot
        settings = {
            "phase_four": True,
            "phase_three": True,
            "phase_two": paired,
            "model": profile["model"],
            "effort": profile["effort"],
            "tasks": [task_for[work]],
            "cap": profile["output_per_round"] * (3 if paired else 1),
            "image": runtime,
            "stress_work": work,
            "gemini": profile,
        }
        if arm in {"B-session", "B-check"} or (prompt_pilot and paired):
            settings["python_scope"] = "evaluation"
        if arm == "B-check":
            settings["check_contract"] = CHECK_CONTRACT
        if prompt_pilot and arm != "A" and not all_errors:
            settings["gemini"] = {**profile, "grading_version": prompt_pilot["grading_version"]}
        if criterion_pilot:
            settings["phase_two"] = False
            settings["cap"] = 3 * profile["output_per_round"]
            settings["criterion_stages"] = criterion_pilot[arm]
        if direct_pilot:
            variant = direct_pilot["arms"][arm]
            settings["effort"] = variant["effort"]
            settings["gemini"] = {**profile, "effort": variant["effort"]}
            if material := variant.get("materials", {}).get(work):
                settings["reference_material"] = material
        return prepare(
            output / f"{work}-{arm}.plan.json", commit, {}, settings, wire_capture=wire_capture
        )

    first_records: dict[str, Any] = {}
    supplement: list[tuple[str, str]] = []
    baseline_wire: dict[str, bytes] = {}
    followup: dict[str, Any] | None = None
    capture: dict[str, bytes]
    partial_plan = None
    partial_journal = None
    if partial_from is not None:
        partial_plan = _read(partial_from / "plan.json")
        partial_journal = _read(partial_from / "experiment.json")
        _check_plan_hash(partial_plan)
        expect(
            all(partial_journal.get(key) == value for key, value in partial_plan.items())
            and partial_plan["profile"] == profile
            and partial_plan["route_order"] == [f"{work}-A" for work in STRESS_ORDER]
            and partial_journal["stop_reason"]
            and partial_journal["followup"] is None,
            "Expected a stopped direct baseline on the same native profile",
        )
    if check_pilot:
        order = tuple(check_pilot["works"])
        expect(
            order == ("work-03", "work-09", "work-07", "work-11")
            and profile["model"] == "gemini-3.5-flash-lite"
            and profile["effort"] == "medium"
            and profile.get("server_json_schema") is True
            and profile["pilot_timeout_seconds"] == 360
            and profile["output_per_round"] == 8192
            and profile["http_timeout_ms"] == 45000
            and profile["max_rounds"] == 12
            and profile["max_sends"] == 24,
            "Invalid criterion checks pilot profile",
        )
        historical = ROOT / "evidence/issue-60-lite-closeout"
        comparison = {
            row["work"]: row for row in _read(historical / "comparison.json")["comparison"]
        }
        sources = {
            "original": historical.parent / "issue-60-native-comparison/lite",
            "continuation": historical.parent / "issue-60-lite-continuation",
            "closeout": historical,
        }
        for work in order:
            capture = {}
            plan = route_plan(work, "B-check", image, capture)
            (case,) = plan["cases"].values()
            (wire,) = capture.values()
            baseline_row = comparison[work]["lite A"]
            source = sources[baseline_row["source"]]
            prior_plan = _read(source / f"{work}-A.plan.json")
            (prior_case,) = prior_plan["cases"].values()
            old_dir = (source / baseline_row["report"]).parent / "grading"
            previous = (old_dir / "exchange-01.wire.json").read_bytes()
            new_body, old_body = load_json(wire.decode()), load_json(previous.decode())
            assert isinstance(new_body, dict) and isinstance(old_body, dict)
            new_contents, old_contents = new_body["contents"], old_body["contents"]
            assert isinstance(new_contents, list) and isinstance(old_contents, list)
            new_submission, old_submission = (
                _criterion_wire_input(contents) for contents in (new_contents, old_contents)
            )
            expect(
                new_submission == old_submission
                and all(case[key] == prior_case[key] for key in ("rubric_hash", "submission_hash"))
                and plan["max_calls"] == 3
                and plan["max_requested_output_tokens"] == 24576,
                f"{work}: criterion checks pilot inputs or call ceiling differ",
            )
            plans[f"{work}-B-check"] = plan
    elif all_errors:
        order = STRESS_ORDER
        expect(
            (len(order) <= remaining_daily or unfinished_from is not None)
            and profile["output_per_round"] == 8192
            and profile["http_timeout_ms"] == 120000,
            "Free allowance must admit all baseline works",
        )
        for work in order:
            capture = {}
            plan = route_plan(work, "A", None, capture)
            (wire,) = capture.values()
            expect(
                plan["max_calls"] == 1 and plan["max_requested_output_tokens"] == 8192,
                f"{work}: expected one-shot baseline",
            )
            _comparable_grading_wire(
                wire, server_json_schema=profile.get("server_json_schema", True)
            )
            if freeze_only:
                (output / f"{work}-A.wire.json").write_bytes(wire)
            baseline_wire[work] = wire
            plans[f"{work}-A"] = plan
    elif prompt_pilot:
        order = STRESS_ORDER
        expect(
            profile["effort"] == "medium"
            and profile["output_per_round"] == 8192
            and profile["http_timeout_ms"] == 120000
            and 12 <= remaining_daily <= profile["max_sends"] == profile["max_rounds"] <= 28
            and prompt_pilot["grading_version"] == RUBRIC_GRADING_PROMPT
            and prompt_pilot["max_errors"] == 3,
            "Invalid bounded prompt comparison profile",
        )
        historical = ROOT / "evidence" / prompt_pilot["baseline"]
        for work in order:
            name = f"{work}-A"
            saved = _read(historical / f"{name}.plan.json")
            expect(
                saved["model"] == prompt_pilot["historical_model"]
                and saved["endpoint"] != profile["endpoint"],
                "Expected historical baseline model",
            )
            first = (
                historical / f"{name}/group-01/work-01/grading/exchange-01.wire.json"
            ).read_bytes()
            expect(
                bytes_hash(first) == next(iter(saved["cases"].values()))["wire_hash"],
                "Historical baseline wire differs",
            )
            capture = {}
            plan = route_plan(work, "A", None, capture)
            (wire,) = capture.values()
            expect(
                _comparable_grading_wire(first, compare_model=True)
                == _comparable_grading_wire(wire, compare_model=True)
                and plan["max_calls"] == 1
                and plan["max_requested_output_tokens"] == 8192,
                f"{name}: expected only a model change",
            )
            baseline_wire[work] = wire
            plans[name] = plan
    elif direct_pilot:
        order = tuple(direct_pilot["works"])
        variants = direct_pilot["arms"]
        names = tuple(variants)
        expect(
            len(order) == len(set(order)) == 4
            and all(work in task_for for work in order)
            and names in {("D0", "D1"), ("D0", "D1", "D2")}
            and len(order) * len(names) == profile["max_rounds"] == profile["max_sends"] <= 12
            and remaining_daily >= profile["max_sends"]
            and profile["output_per_round"] == 8192
            and profile["http_timeout_ms"] == 120000
            and variants["D0"] == {"effort": "medium"}
            and variants["D1"]["effort"] == "medium"
            and set(variants["D1"]["materials"]) == set(order)
            and ("D2" not in variants or variants["D2"] == {"effort": "high"}),
            "Invalid one-shot witness pilot configuration",
        )
        historical = ROOT / "evidence" / direct_pilot["baseline"]
        for index, work in enumerate(order):
            first = (
                historical / f"{work}-A/group-01/work-01/grading/exchange-01.wire.json"
            ).read_bytes()
            expect(first, f"Missing historical direct wire: {work}")
            rotation = index % len(names)
            for arm in (*names[rotation:], *names[:rotation]):
                capture = {}
                plan = route_plan(work, arm, None, capture)
                (wire,) = capture.values()
                if arm == "D0":
                    parity = wire == first
                elif arm == "D1":
                    parity = _comparable_witness_wire(wire) == _comparable_witness_wire(first)
                else:
                    expected = _read(
                        historical / f"{work}-A/group-01/work-01/grading/exchange-01.wire.json"
                    )
                    expected["generationConfig"]["thinkingConfig"] = {"thinkingLevel": "HIGH"}
                    parity = load_json(wire.decode()) == expected
                expect(
                    parity
                    and plan["max_calls"] == 1
                    and plan["max_requested_output_tokens"] == 8192,
                    f"{work}-{arm}: direct wire or one-shot budget differs",
                )
                plans[f"{work}-{arm}"] = plan
    elif criterion_pilot:
        order = tuple(criterion_pilot["works"])
        expect(
            len(order) == len(set(order)) == 6
            and all(work in task_for for work in order)
            and profile["max_rounds"] == profile["max_sends"] == 36,
            "Expected six distinct diagnostic works and a 36-exchange ceiling",
        )
        for index, work in enumerate(order):
            arms_for_work = ("C0", "C1") if index % 2 == 0 else ("C1", "C0")
            for arm in arms_for_work:
                plan = route_plan(work, arm, image if arm == "C1" else None)
                expect(
                    plan["max_calls"] == 3
                    and plan["max_requested_output_tokens"] == 3 * profile["output_per_round"],
                    "Criterion routes must have identical three-exchange budgets",
                )
                plans[f"{work}-{arm}"] = plan
    elif baseline is not None:
        assert original is not None
        prior = _read(baseline / "experiment.json")
        expect(prior["id"] == original["id"], "Baseline journal refers to a different plan")
        order = ("work-10", *(work for work in STRESS_ORDER if work != "work-10"))
        for work in order:
            for arm in arms:
                name = f"{work}-{arm}"
                saved = _read(baseline / f"{name}.plan.json")
                _check_plan_hash(saved)
                expect(saved["id"] == original["plans"][name], "Baseline route ID differs")
                plan = route_plan(work, arm, saved["settings"]["image"])
                expect(
                    all(
                        saved[k] == plan[k]
                        for k in ("manifest_hash", "gold_hash", "cases", "settings")
                    ),
                    f"{name}: baseline differs from the exact frozen route",
                )
                row = _native_baseline_row(baseline, name, plan)
                expect(
                    prior["cases"][name] == row and prior["statuses"][name] == row["status"],
                    f"{name}: historical journal differs from recorded result",
                )
                if row["status"] == "complete":
                    first_records[name] = _baseline_link(baseline, name, row, "first_pass")
                else:
                    supplement.append((work, arm))
                    plans[name] = plan
            plans[f"{work}-B-session"] = route_plan(work, "B-session", image)
        expect(
            len(supplement) == 5
            and sum(plans[f"{w}-{a}"]["max_calls"] for w, a in supplement) <= 9,
            "Supplement must contain only the five authorized gaps",
        )
    else:
        for work in order:
            for arm in arms:
                plans[f"{work}-{arm}"] = route_plan(work, arm, image if arm == "B-prime" else None)
    resumed_rows: dict[str, Any] = {}
    resumed_accepted: dict[str, Any] = {}
    previous_sends: list[dict[str, Any]] = []
    resume_limit = None
    if checkpoint is not None:
        assert resume_from is not None
        saved_plan, journal, resume_limit = checkpoint
        expect(first_records == journal["baseline_accepted"], "Inherited baseline reports differ")
        expect(
            [f"{work}-{arm}" for work, arm in supplement] == saved_plan["supplement"]
            and list(order) == saved_plan["session_order"],
            "Original supplement or session order differs",
        )
        for name, plan in plans.items():
            original_route = _read(resume_from / f"{name}.plan.json")
            _check_plan_hash(original_route)
            expect(
                original_route["id"] == saved_plan["plans"][name]
                and all(
                    original_route[key] == plan[key]
                    for key in (
                        "manifest_hash",
                        "gold_hash",
                        "cases",
                        "settings",
                        "prompt_version",
                        "max_calls",
                        "max_requested_output_tokens",
                    )
                ),
                f"{name}: continuation differs from the original frozen route",
            )
            if name not in journal["remaining"]:
                row = _native_baseline_row(resume_from, name, plan)
                expect(row == journal["cases"][name], f"{name}: inherited result differs")
                resumed_rows[name] = row
                if row["status"] == "complete":
                    resumed_accepted[name] = _baseline_link(resume_from, name, row, "original_run")
        expect(
            {
                name: {**resumed_accepted[name], "source": "supplement"}
                for name in saved_plan["supplement"]
                if name in resumed_accepted
            }
            == journal["supplement_accepted"],
            "Inherited supplement reports differ",
        )
        previous_sends = journal["attempts"]
        plans = {name: plans[name] for name in journal["remaining"]}

    def followup_route(work: str, arm: str) -> dict[str, Any]:
        captured: dict[str, bytes] = {}
        tool_route = arm == "B-plus"
        plan = route_plan(work, arm, image if tool_route else None, captured)
        (wire,) = captured.values()
        settings = {
            "compare_prompt": True,
            "server_json_schema": profile.get("server_json_schema", True),
        }
        expect(
            _comparable_grading_wire(wire, **settings)
            == _comparable_grading_wire(baseline_wire[work], **settings)
            and plan["max_calls"] == (3 if tool_route else 1)
            and plan["max_requested_output_tokens"] == 8192 * plan["max_calls"],
            f"{work}-{arm}: unexpected prompt comparison input",
        )
        return plan

    priority_routes: dict[str, Any] = {}
    if partial_from is not None:
        assert partial_plan is not None and partial_journal is not None
        previous_sends = _native_dispatches(partial_from)
        started_names = [entry["route"] for entry in previous_sends]
        pending = [name for name in plans if name not in started_names]
        expect(
            previous_sends == partial_journal["attempts"]
            and started_names == list(plans)[: len(previous_sends)]
            and len(previous_sends) == len(set(started_names)) == partial_journal["logical_rounds"]
            and pending == partial_journal["remaining"]
            and set(started_names) == set(partial_journal["statuses"])
            and set(started_names) == set(partial_journal["cases"]),
            "Saved dispatches do not match the stopped baseline queue",
        )
        for name, plan in plans.items():
            saved = _read(partial_from / f"{name}.plan.json")
            _check_plan_hash(saved)
            expect(
                saved["id"] == partial_plan["plans"][name]
                and all(
                    saved[key] == plan[key]
                    for key in ("manifest_hash", "gold_hash", "cases", "settings")
                ),
                f"{name}: saved baseline plan differs",
            )
        for receipt in previous_sends:
            name = receipt["route"]
            plan = plans[name]
            expect(
                receipt["round"] == receipt["send"] == 1
                and receipt["wire_hash"] == next(iter(plan["cases"].values()))["wire_hash"],
                f"{name}: original receipt does not match the baseline wire",
            )
            row = _native_baseline_row(partial_from, name, plan)
            expect(
                row == partial_journal["cases"][name]
                and row["status"] == partial_journal["statuses"][name],
                f"{name}: original outcome differs",
            )
            resumed_rows[name] = row
            if row["status"] == "complete":
                resumed_accepted[name] = _baseline_link(partial_from, name, row, "original_run")
        errors, _ = _prompt_pilot_selection(
            tuple(name.removesuffix("-A") for name in started_names), resumed_rows, None
        )
        expect(
            len(priority) == len(set(priority)) and set(priority) == set(errors),
            "Priority must list every original accepted erroneous A once",
        )
        priority_routes = {f"{work}-B-plus": followup_route(work, "B-plus") for work in priority}
        resume_limit = min(
            partial_journal["remaining_requests"],
            profile["max_sends"] - len(previous_sends),
            3 * len(priority_routes) + 4 * len(pending),
        )
        expect(
            resume_limit >= 3 and remaining_daily >= 3,
            "Insufficient Free allowance for the first B+",
        )
        plans = {**priority_routes, **{name: plans[name] for name in pending}}

    closeout: dict[str, Any] | None = None
    if unfinished_from:
        saved_routes: dict[str, tuple[Path, dict[str, Any]]] = {}
        parents: list[dict[str, Any]] = []
        control = None
        original_profile = {k: v for k, v in profile.items() if k != "native_retry"}
        for source in unfinished_from:
            parent = _read(source / "plan.json")
            log = _read(source / "experiment.json")
            _check_plan_hash(parent)
            recorded = _native_dispatches(source)
            expect(
                all(log.get(key) == value for key, value in parent.items())
                and parent["profile"] == original_profile
                and recorded == log["attempts"]
                and len(recorded) + len(previous_sends) == log["logical_rounds"]
                and {receipt["route"] for receipt in recorded} == set(log["cases"]),
                "Expected an unchanged native experiment ledger",
            )
            if parents:
                expect(
                    parent["parent_plan_id"] == parents[-1]["plan_id"]
                    and parent["parent_journal_hash"] == parents[-1]["journal_hash"]
                    and log["prior_attempts"] == previous_sends
                    and parent["experiment"] == parents[-1]["experiment"],
                    "The continuation does not match the baseline ledger",
                )
            parents.append(
                {
                    "plan_id": parent["id"],
                    "experiment": parent["experiment"],
                    "journal_hash": bytes_hash((source / "experiment.json").read_bytes()),
                }
            )
            previous_sends.extend(recorded)
            followup_plans = log.get("followup") or {}
            control = followup_plans.get("control", control)
            saved_ids = {**parent["plans"], **followup_plans.get("plans", {})}
            for name, row in log["cases"].items():
                expect(
                    name not in saved_routes and name in saved_ids,
                    "Duplicate or unplanned saved route",
                )
                saved = _read(source / f"{name}.plan.json")
                _check_plan_hash(saved)
                expect(
                    saved["id"] == saved_ids[name] and row["status"] == log["statuses"][name],
                    f"{name}: saved status or plan differs",
                )
                saved_routes[name] = (source, saved)
                resumed_rows[name] = row
                if row["status"] == "complete":
                    resumed_accepted[name] = _baseline_link(source, name, row, "original_run")
        expect(
            control is not None and f"{control}-B-plus" in resumed_accepted,
            "An existing accepted control is required for this closeout",
        )
        expect(
            len(missing) == len(set(missing))
            and set(missing)
            == {name for name, row in resumed_rows.items() if row["status"] == "technical_failure"},
            "Choose exactly the missing technical outcomes",
        )
        routes: dict[str, Any] = {}
        for name in missing:
            work_id = name.removesuffix("-B-plus").removesuffix("-A")
            tool_route = name.endswith("-B-plus")
            source, saved = saved_routes[name]
            prior_row = _native_baseline_row(source, name, saved)
            expect(prior_row == resumed_rows[name], f"{name}: original technical outcome differs")
            plan = followup_route(work_id, "B-plus") if tool_route else plans[name]
            expect(
                all(
                    plan[key] == saved[key]
                    for key in ("manifest_hash", "gold_hash", "cases", "prompt_version")
                ),
                f"{name}: new attempt changes the original grading input",
            )
            if tool_route:
                a_source, a_saved = saved_routes[f"{work_id}-A"]
                row = _native_baseline_row(a_source, f"{work_id}-A", a_saved)
                expect(
                    row == resumed_rows[f"{work_id}-A"]
                    and row["status"] == "complete"
                    and row["levels"] != row["expected_levels"],
                    f"{name}: no original incorrect A",
                )
            routes[name] = plan
        plans = routes
        resume_limit = profile["max_sends"] - len(previous_sends)
        expect(resume_limit > 0 and remaining_daily > 0, "No remaining Lite request allowance")
        closeout = {
            "parents": parents,
            "attempt_kind": "fresh_attempt_for_technical_failure",
            "control": control,
            "logical_limit": sum(p["max_calls"] for p in plans.values())
            + 3 * sum(name.endswith("-A") for name in plans),
            "continuation_call_limit": resume_limit,
            "original_call_limit": profile["max_sends"],
        }

    frozen: dict[str, Any] = {
        "commit": commit,
        "experiment": (
            checkpoint[0]["experiment"]
            if checkpoint
            else approved["experiment"]
            if approved
            else partial_plan["experiment"]
            if partial_plan
            else closeout["parents"][0]["experiment"]
            if closeout
            else uuid4().hex
        ),
        "profile": profile,
        **(closeout or {}),
        "remaining_daily_at_start": remaining_daily,
        "pilot_order": list(pilot),
        "corpus_order": list(STRESS_ORDER),
        "plans": {name: plan["id"] for name, plan in plans.items()},
        **(
            {"route_order": list(plans)}
            if criterion_pilot or direct_pilot or prompt_pilot or check_pilot
            else {}
        ),
        **(
            {
                "selection_rule": "all_incorrect_A_in_order_then_first_exact_A"
                if all_errors
                else "up_to_three_incorrect_A_distinct_tasks_first_then_first_exact_A",
                "prompt_hashes": {
                    name: bytes_hash(prompt_text(name).encode())
                    for name in (
                        RECOVERABLE_GRADING_PROMPT,
                        RUBRIC_GRADING_PROMPT,
                        RUBRIC_GRADING_PROMPT + "-python",
                    )
                },
            }
            if prompt_pilot
            else {}
        ),
        **(
            {
                "baseline_plan": original["id"],
                "supplement": [f"{work}-{arm}" for work, arm in supplement],
                "session_order": list(order),
                "supplement_call_limit": 9,
                "session_call_limit": 36,
            }
            if original
            else {}
        ),
        **(
            {
                "parent_plan_id": partial_plan["id"],
                "parent_journal_hash": bytes_hash((partial_from / "experiment.json").read_bytes()),
                "continuation_call_limit": resume_limit,
                "original_call_limit": profile["max_sends"],
                "priority_routes": list(priority_routes),
                "backoff_after_503_seconds": 60,
            }
            if partial_from is not None and partial_plan is not None
            else {}
        ),
        **(
            {
                "parent_plan_id": checkpoint[0]["id"],
                "parent_journal_hash": bytes_hash((resume_from / "experiment.json").read_bytes()),
                "continuation_call_limit": resume_limit,
                "original_call_limit": checkpoint[0]["supplement_call_limit"]
                + checkpoint[0]["session_call_limit"],
            }
            if checkpoint is not None and resume_from is not None
            else {}
        ),
    }
    frozen["id"] = hash_json(frozen)
    if approved:
        expect(frozen == approved, "Recomputed baseline differs from the frozen profile")
    _write(output / "plan.json", frozen)
    if freeze_only:
        return
    quota = GeminiQuota(profile, remaining_daily, previous_sends)
    if resume_limit is not None:
        quota.calls_left = min(quota.calls_left, resume_limit)
    elif original is not None:
        quota.calls_left = min(quota.calls_left, 45)
    quota.execution = {name: profile[name] for name in ("dialogue_timeout_ms", "http_timeout_ms")}
    if all_errors:
        quota.execution["http_timeout_ms"] += 61000
    if closeout:
        quota.rounds.clear()
        quota.config = {**profile, "max_rounds": closeout["logical_limit"]}
    if max_retries:
        http_ms = profile["http_timeout_ms"]
        exchange_allowance = (
            (1 + max_retries) * http_ms
            + (max_retries + 1) * max(timeout_delay, overload_delay, 60) * 1000
            + 5000
        )
        rounds_per_route = max(plan["max_calls"] for plan in plans.values())
        route_allowance = rounds_per_route * exchange_allowance + 30000
        if check_pilot:
            route_allowance = min(route_allowance, profile["pilot_timeout_seconds"] * 1000)
        quota.execution = {
            "http_timeout_ms": min(exchange_allowance, route_allowance),
            "dialogue_timeout_ms": route_allowance,
        }
    rows: dict[str, Any] = {}
    statuses: dict[str, str] = {}
    gate: list[dict[str, str]] = []
    supplement_records: dict[str, Any] = {}
    checked: set[str] = set()
    unsupported_high = False
    started = time.monotonic()
    cooldown_until = started
    if partial_from is not None and previous_sends[-1]["status"] == "http_503":
        last = previous_sends[-1]
        elapsed = time.time() - (last["sent_unix_ms"] + last["transport_ms"]) / 1000
        cooldown_until += max(0.0, 60 - elapsed)

    def run_route(name: str) -> None:
        nonlocal unsupported_high, cooldown_until
        if unsupported_high and name.endswith("-D2"):
            statuses[name] = "skipped_unsupported_high"
            return
        if quota.reason or name in rows:
            return
        if check_pilot and quota.time_left(5000) < 5000:
            quota.reason = "Six-minute live pilot deadline exhausted"
            return
        plan = plans[name]
        if all_errors and min(quota.calls_left, quota.daily_left) < plan["max_calls"]:
            quota.reason = (
                f"Remaining allowance cannot cover {name}: needs {plan['max_calls']} sends"
            )
            return
        delay = cooldown_until - time.monotonic()
        if partial_from is not None and delay > 0:
            print(f"Cooling down for {delay:.1f}s after HTTP 503", flush=True)
            time.sleep(delay)
            quota.wait_ms += int(delay * 1000)
        run(plan, plan["id"], output / name, shared_quota=quota)
        summary = summarize(plan, output / name)
        _write(output / f"{name}.summary.json", summary)
        (row,) = summary["rows"]
        rows[name] = row
        sent = summary["quota"]["attempts"]
        statuses[name] = row["status"] if sent else "not_sent"
        if partial_from is not None and sent and sent[-1]["status"] == "http_503":
            cooldown_until = time.monotonic() + 60
        if direct_pilot and name.endswith("-D2") and sent and sent[-1]["status"] == "http_400":
            response = output / name / row["report"]
            raw = response.parent / "grading/exchange-01.native-response.bin"
            if raw.is_file():
                error = raw.read_text(encoding="utf-8", errors="replace").lower()
                if "thinking" in error and any(
                    word in error for word in ("not supported", "unsupported", "not available")
                ):
                    unsupported_high = True
                    quota.reason = None
        final_sends = {entry["round"]: entry for entry in sent}.values() if retry else sent
        for entry in final_sends:
            unavailable = entry["status"] in {
                "http_503",
                "http_None",
                "timeout_unknown",
                "transport_unknown",
            } or entry.get("http_status", 0) in (500, 502, 504)
            quota.transport_failures = quota.transport_failures + 1 if unavailable else 0
            if quota.transport_failures >= 2:
                quota.reason = "Two consecutive native Gemini transport failures"
        if row["report"]:
            report = _read(output / name / row["report"])
            if row["failure"] == "tool_cleanup_failure" or any(
                tool["result"]["status"] in {"missing_dependency", "unavailable", "invalid_output"}
                for stage in (report.get("result") or {}).get("stages", [])
                for tool in stage["tools"]
            ):
                quota.reason = "Native experiment Docker runtime or session protocol failed"
        print(f"{name}: {statuses[name]} {row['total']}", flush=True)

    def pilot_passed() -> bool:
        paired = any(
            all(statuses.get(f"{work}-{arm}") == "complete" for arm in arms) for work in pilot
        )
        if not paired:
            return False
        for work in pilot:
            name = f"{work}-B-prime"
            if name in checked or statuses.get(name) != "complete":
                continue
            report = _read(output / name / rows[name]["report"])
            if not any(
                tool["result"]["status"] == "ok"
                for stage in report["result"]["stages"]
                for tool in stage["tools"]
            ):
                continue
            checked.add(name)
            # The observer checks actual code and result. This annotation is never sent to Gemini.
            print(
                f"Review {name} in {output}. Enter a concrete calculation and result, or press Enter to reject.",
                flush=True,
            )
            try:
                note = input().strip()
            except EOFError:
                quota.reason = "Pilot mathematical relevance was not reviewed"
                return False
            gate.append({"route": name, "observation": note})
            _write(output / "pilot-review.json", gate)
            if note:
                return True
        return False

    try:
        if closeout:
            for name in tuple(plans):
                run_route(name)
                if quota.reason:
                    break
                row = rows[name]
                if (
                    name.endswith("-A")
                    and row["status"] == "complete"
                    and row["total"] is not None
                    and None not in row["levels"]
                    and row["levels"] != row["expected_levels"]
                ):
                    work = name.removesuffix("-A")
                    next_route = f"{work}-B-plus"
                    expect(next_route not in resumed_rows, "This B+ was already attempted")
                    plans[next_route] = followup_route(work, "B-plus")
                    run_route(next_route)
                    if quota.reason:
                        break
            followup = {
                "control": closeout["control"],
                "plans": {
                    name: plan["id"] for name, plan in plans.items() if name.endswith("-B-plus")
                },
            }
        elif partial_from is not None:
            control = None
            for name in tuple(plans):
                run_route(name)
                if quota.reason:
                    break
                if not name.endswith("-A"):
                    continue
                row = rows[name]
                if row["status"] != "complete" or row["total"] is None or None in row["levels"]:
                    continue
                work = name.removesuffix("-A")
                if row["levels"] == row["expected_levels"]:
                    if control is not None:
                        continue
                    control = work
                next_route = f"{work}-B-plus"
                plans[next_route] = followup_route(work, "B-plus")
                run_route(next_route)
                if quota.reason:
                    break
            followup = {
                "control": control,
                "plans": {
                    name: plan["id"] for name, plan in plans.items() if name.endswith("-B-plus")
                },
            }
        elif (
            checkpoint is not None or criterion_pilot or direct_pilot or prompt_pilot or check_pilot
        ):
            for name in plans:
                run_route(name)
                if quota.reason:
                    break
            if prompt_pilot and not quota.reason:
                errors, control = _prompt_pilot_selection(
                    order, rows, None if all_errors else prompt_pilot["max_errors"]
                )
                second: dict[str, Any] = {}
                chosen = [*errors, *([control] if control else [])]
                for index, work in enumerate(chosen):
                    sequence = (
                        ("B-plus",)
                        if all_errors
                        else ("A-plus", "B-plus")
                        if index % 2 == 0
                        else ("B-plus", "A-plus")
                    )
                    for arm in sequence:
                        second[f"{work}-{arm}"] = followup_route(work, arm)
                remaining = min(quota.calls_left, quota.daily_left)
                needed = sum(plan["max_calls"] for plan in second.values())
                if all_errors:
                    quota.calls_left = min(quota.calls_left, needed)
                    quota.config = {**profile, "max_rounds": len(quota.rounds) + needed}
                followup = {
                    "baseline_plan": frozen["id"],
                    "selected_errors": errors,
                    "control": control,
                    "route_order": list(second),
                    "plans": {name: plan["id"] for name, plan in second.items()},
                    "required_sends": needed,
                    "available_sends": remaining,
                    "status": "no_errors"
                    if not errors
                    else "pending_quota"
                    if (not all_errors and needed > remaining) or (all_errors and remaining < 3)
                    else "admitted",
                }
                followup["id"] = hash_json(followup)
                _write(output / "followup.plan.json", followup)
                plans.update(second)
                if followup["status"] == "admitted":
                    for name in second:
                        run_route(name)
                        if quota.reason:
                            break
        elif original is not None:
            for work, arm in supplement:
                name = f"{work}-{arm}"
                run_route(name)
                if statuses.get(name) == "complete":
                    row = _native_baseline_row(output, name, plans[name])
                    supplement_records[name] = _baseline_link(output, name, row, "supplement")
                if quota.reason:
                    break
            quota.calls_left = min(quota.calls_left, 36)
            for work in order:
                if quota.reason:
                    break
                run_route(f"{work}-B-session")
        else:
            for work in pilot:
                run_route(f"{work}-B-prime")
                run_route(f"{work}-A")
                if quota.reason:
                    break
                if pilot_passed():
                    for remaining in STRESS_ORDER:
                        for arm in arms:
                            run_route(f"{remaining}-{arm}")
                        if quota.reason:
                            break
                    break
                if quota.reason:
                    break
            else:
                if not quota.reason:
                    quota.reason = "Pilot ended without a complete pair and a complete B-prime with reviewed relevant Python"
    finally:
        _write(
            output / "experiment.json",
            {
                **frozen,
                "order": list(order),
                "cases": rows,
                "statuses": statuses,
                "pilot_review": gate,
                **({"followup": followup} if prompt_pilot else {}),
                **(
                    {
                        "prior_attempts": previous_sends,
                        "prior_cases": resumed_rows,
                        "prior_accepted": resumed_accepted,
                        "cumulative_sends": len(previous_sends) + len(quota.attempts),
                        "original_budget_remaining": frozen["original_call_limit"]
                        - len(previous_sends)
                        - len(quota.attempts),
                    }
                    if checkpoint is not None or partial_from is not None or closeout is not None
                    else {}
                ),
                **(
                    {"baseline_accepted": first_records, "supplement_accepted": supplement_records}
                    if original
                    else {}
                ),
                "remaining": [
                    name for name in plans if statuses.get(name, "not_sent") == "not_sent"
                ],
                "wall_ms": int((time.monotonic() - started) * 1000),
                **quota.record(),
            },
        )


def run_gemini(
    root: Path,
    commit: str,
    image: str,
    config: dict[str, Any],
    remaining_daily: int,
    *,
    legacy: Path | None = None,
    transport: str = "urllib",
    resume_pairs: bool = False,
) -> None:
    fields = {
        "model",
        "endpoint",
        "effort",
        "rpm",
        "input_tpm",
        "rpd",
        "max_rounds",
        "max_sends",
        "output_per_round",
        "backoff_seconds",
        "http_timeout_ms",
        "dialogue_timeout_ms",
    }
    expect(set(config) == fields, "Unexpected Gemini profile fields")
    endpoint = urlsplit(config["endpoint"])
    expect(
        endpoint.scheme == "https"
        and endpoint.netloc == "generativelanguage.googleapis.com"
        and endpoint.path == "/v1beta/openai/chat/completions"
        and not endpoint.query
        and not endpoint.fragment,
        "Expected Gemini Developer API OpenAI endpoint",
    )
    expect(config["effort"] in {"minimal", "low", "medium", "high"}, "Invalid Gemini effort")
    expect(
        all(
            type(config[field]) is int and config[field] > 0
            for field in ("rpm", "input_tpm", "rpd", "output_per_round", "max_rounds", "max_sends")
        )
        and config["max_rounds"] <= 48
        and config["max_rounds"] <= config["max_sends"] <= 60
        and config["output_per_round"] <= 8192
        and 0 < remaining_daily <= config["rpd"]
        and config["backoff_seconds"] == [30, 60]
        and type(config["http_timeout_ms"]) is int
        and config["http_timeout_ms"] == 300000
        and type(config["dialogue_timeout_ms"]) is int
        and 3 * (config["http_timeout_ms"] + 60000) + 60000
        <= config["dialogue_timeout_ms"]
        <= 3_300_000,
        "Invalid Gemini budgets",
    )
    root.mkdir(exist_ok=True)
    # Disallow concurrent attempts against one physical-send budget.
    with (root / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _run_gemini_attempt(
            root, commit, image, config, remaining_daily, legacy, transport, resume_pairs
        )


def _run_gemini_attempt(
    root: Path,
    commit: str,
    image: str,
    config: dict[str, Any],
    remaining_daily: int,
    legacy: Path | None,
    transport: str,
    resume_pairs: bool,
) -> None:
    execution = {key: config[key] for key in ("http_timeout_ms", "dialogue_timeout_ms")}
    config = {key: value for key, value in config.items() if key not in execution}
    task_for = {
        Path(solution).stem: Path(group["task"]).parent.name
        for group in _read(STRESS_ROOT / "inputs/manifest.json")["groups"]
        for solution in group["solutions"]
    }
    arms = ("A", "B-prime")
    plans = {}
    catalog = root / "plan.json"
    previous_runs = sorted(root.glob("attempt-*"))
    output = root / f"attempt-{len(previous_runs) + 1:02}"
    output.mkdir()
    for work in STRESS_ORDER:
        for index, arm in enumerate(arms):
            name = f"{work}-{arm}"
            settings = {
                "phase_four": True,
                "phase_three": True,
                "phase_two": index == 1,
                "model": config["model"],
                "effort": config["effort"],
                "tasks": [task_for[work]],
                "cap": config["output_per_round"] * (3 if index else 1),
                "image": image if index else None,
                "stress_work": work,
                "gemini": config,
            }
            plans[name] = prepare(output / f"{name}.plan.json", commit, {}, settings)
    frozen: dict[str, Any] = {
        "profile": config,
        "order": list(STRESS_ORDER),
        "routes": {
            name: {key: plan[key] for key in ("cases", "manifest_hash", "gold_hash", "settings")}
            for name, plan in plans.items()
        },
        "package": _package(),
    }
    prior: list[dict[str, Any]] = []
    imported: list[dict[str, Any]] = []
    if catalog.exists():
        saved = _read(catalog)
        expect(legacy is None, "The historical request is already imported")
        imported = saved["imported"]
        expected: dict[str, Any] = {**frozen, "imported": imported, "package": saved["package"]}
        if "experiment" in saved:
            expected["experiment"] = saved["experiment"]
        expect(
            saved == {**expected, "id": hash_json(expected)},
            "Gemini experiment profile or frozen inputs changed",
        )
    else:
        expect(not previous_runs, "Missing frozen Gemini experiment plan")
        if legacy:
            old_plan = _read(legacy / "work-04-A.plan.json")
            old = _read(legacy / "work-04-A.quota.json")
            ((_, case),) = plans["work-04-A"]["cases"].items()
            (old_case,) = old_plan["cases"].values()
            (entry,) = old["attempts"]
            stem = legacy / "work-04-A/group-01/work-01/grading/exchange-01"
            expect(
                old_plan["endpoint"] == config["endpoint"]
                and old_plan["cases"] == {"taylor": old_case}
                and old_plan["gold_hash"] == plans["work-04-A"]["gold_hash"]
                and old_plan["manifest_hash"] == plans["work-04-A"]["manifest_hash"]
                and old_case["wire_hash"]
                == case["wire_hash"]
                == bytes_hash(stem.with_suffix(".wire.json").read_bytes())
                and entry["status"] == "http_503"
                and old["id"] == old_plan["id"]
                and _read(stem.with_suffix(".meta.json"))["response_hash"]
                == bytes_hash(stem.with_suffix(".response.bin").read_bytes()),
                "Historical 503 does not match the frozen Gemini route",
            )
            imported.append(
                {
                    **entry,
                    "route": "work-04-A",
                    "round": 1,
                    "send": 1,
                    "wire_hash": case["wire_hash"],
                    "source_plan": old_plan["id"],
                }
            )
        saved = {**frozen, "imported": imported, "experiment": uuid4().hex}
        saved["id"] = hash_json(saved)
        _write(catalog, saved)
    prior.extend(imported)
    for probe in sorted((root / "diagnostics").glob("*/sent-unix.txt")):
        path = probe.parent
        request = (path / "request.json").read_bytes()
        timing = _read(path / "timing.json")
        raw_path = path / "response.bin"
        envelope = _provider_envelope(raw_path.read_bytes()) if timing["http"] == 200 else {}
        usage = envelope.get("usage", {}) if isinstance(envelope, dict) else {}
        prior.append(
            {
                "route": f"diagnostic-{path.name}",
                "round": 0,
                "send": 1,
                "sent_unix_ms": int(probe.read_text()) * 1000,
                "status": f"http_{timing['http']}",
                "wire_hash": bytes_hash(request),
                "requested": _read(path / "request.json").get("max_tokens", 256),
                "input_accounted": usage.get("prompt_tokens", len(request) + 256),
                **{
                    key: usage[key]
                    for key in ("prompt_tokens", "completion_tokens")
                    if key in usage
                },
            }
        )
    rows: dict[str, Any] = {}
    report_sources: dict[str, Path] = {}
    for previous in previous_runs:
        for path in sorted(previous.rglob("*.dispatch.json")):
            dispatch = _read(path)
            receipt = path.with_name(path.name.replace(".dispatch.json", ".receipt.json"))
            entry = _read(receipt) if receipt.exists() else dispatch
            expect(
                dispatch["wire_hash"]
                == bytes_hash(
                    path.with_name(path.name.split("-send-")[0] + ".wire.json").read_bytes()
                )
                and all(
                    entry[key] == dispatch[key]
                    for key in ("route", "round", "send", "wire_hash", "sent_unix_ms")
                ),
                "Saved dispatch differs from its receipt or wire",
            )
            prior.append(entry)
        for path in sorted(previous.glob("*.summary.json")):
            name = path.name.removesuffix(".summary.json")
            plan = _read(previous / f"{name}.plan.json")
            expect(
                all(
                    plan[key] == plans[name][key]
                    for key in ("cases", "manifest_hash", "gold_hash", "settings")
                )
                and summarize(plan, previous / name) == _read(path),
                "Saved Gemini result differs from the frozen route",
            )
            rows[name] = _read(path)["rows"][0]
            report_sources[name] = previous / name
    direct_exchange = root / "direct-work10"
    saved_work10 = None
    if direct_exchange.exists():
        wire = (direct_exchange / "request.json").read_bytes()
        reply = (direct_exchange / "response.bin").read_bytes()
        timing = _read(direct_exchange / "timing.json")
        case = next(iter(plans["work-10-A"]["cases"].values()))
        expect(
            bytes_hash(wire) == case["wire_hash"]
            and timing["http"] == 200
            and timing["upload_bytes"] == len(wire)
            and int((direct_exchange / "curl-exit.txt").read_text()) == 0,
            "Direct work-10 exchange differs from the frozen request or failed",
        )
        envelope = _provider_envelope(reply)
        expect(isinstance(envelope, dict), "Direct work-10 response is invalid")
        assert isinstance(envelope, dict)
        usage = envelope.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        prior.append(
            {
                "route": "work-10-A",
                "round": 1,
                "send": 2,
                "transport": "direct_curl",
                "wire_hash": bytes_hash(wire),
                "response_hash": bytes_hash(reply),
                "sent_unix_ms": int((direct_exchange / "sent-unix.txt").read_text()) * 1000,
                "status": "ok",
                "requested": case["max_completion_tokens"],
                "input_accounted": usage.get("prompt_tokens", len(wire) + 256),
                "transport_ms": round(float(timing["total"]) * 1000),
                **{
                    key: usage[key]
                    for key in ("prompt_tokens", "completion_tokens")
                    if key in usage
                },
            }
        )
        if rows.get("work-10-A", {}).get("status") != "complete":
            saved_work10 = (wire, reply)
    prior.sort(key=lambda entry: (entry["sent_unix_ms"], entry["send"]))
    quota = GeminiQuota(config, remaining_daily, prior)
    quota.execution = execution
    quota.use_curl = transport == "curl"
    execution_plan = {
        "parent": saved["id"],
        "commit": commit,
        "package": _package(),
        "deadlines_ms": execution,
        "stop_after_transport_failures": 2,
        "transport": transport,
        "pair_every_accepted_a": resume_pairs,
        **(
            {"network_snapshot": "owner reports changed VPN; keep current network route"}
            if resume_pairs
            else {}
        ),
    }
    _write(output / "execution-plan.json", {**execution_plan, "id": hash_json(execution_plan)})
    if saved_work10 is not None:
        plan = plans["work-10-A"]
        quota.saved_work10 = saved_work10
        run(plan, plan["id"], output / "work-10-A", shared_quota=quota)
        quota.saved_work10 = None
        summary = summarize(plan, output / "work-10-A")
        _write(output / "work-10-A.summary.json", summary)
        (accepted,) = summary["rows"]
        expect(accepted["status"] == "complete", "Direct work-10 assessment was not accepted")
        rows["work-10-A"] = accepted
    started = time.monotonic()
    statuses: dict[str, str] = {}
    recovery_order = any(entry["route"] == "work-04-A" for entry in prior) and any(
        entry["round"] == 0 and entry["status"] == "http_200" for entry in prior
    )
    order = (*STRESS_ORDER[1:], STRESS_ORDER[0]) if recovery_order else STRESS_ORDER
    scheduled = [(work, arm) for work in order for arm in arms]
    if resume_pairs:
        priority = [(work, "B-prime") for work in ("work-10", "work-07", "work-11")]
        scheduled = priority + [
            pair
            for pair in [(work, arm) for work in STRESS_ORDER for arm in arms]
            if pair not in priority
        ]
    try:
        for work, arm in scheduled:
            name = f"{work}-{arm}"
            if arm == "B-prime":
                direct = rows.get(f"{work}-A")
                if not direct or direct["status"] != "complete":
                    statuses[name] = "no_complete_A"
                    continue
                if not resume_pairs and direct["levels"] == direct["expected_levels"]:
                    statuses[name] = "A_matches_gold"
                    continue
            route_prior = [entry for entry in prior if entry["route"] == name]
            if name in rows and rows[name]["status"] == "complete":
                statuses[name] = "complete"
                continue
            prefix = None
            recover = (
                resume_pairs
                and route_prior
                and not any(entry.get("vpn_recovery") for entry in route_prior)
            )
            recover_first = (
                recover
                and arm == "A"
                and work in {"work-04", "work-03", "work-09", "work-06"}
                and all(entry["round"] == 1 and entry["status"] != "ok" for entry in route_prior)
            )
            if (
                recover
                and arm == "B-prime"
                and len(route_prior) == 2
                and [(entry["round"], entry["status"]) for entry in route_prior]
                == [(1, "ok"), (2, "timeout_unknown")]
                and name in report_sources
                and rows[name]["failure"] == "grading:provider_timeout"
            ):
                case = next(iter(plans[name]["cases"].values()))
                prefix = _saved_prefix(report_sources[name], case, route_prior)
            recover_work04 = bool(recover_first or prefix)
            if (
                route_prior
                and not recover_work04
                and not (
                    len(route_prior) <= len(config["backoff_seconds"])
                    and all(
                        entry["round"] == 1 and entry["status"] == "http_503"
                        for entry in route_prior
                    )
                )
            ):
                statuses[name] = (
                    "incomplete_dialogue"
                    if arm == "B-prime"
                    and any(entry["status"] == "ok" for entry in route_prior)
                    and (name not in rows or route_prior[-1]["status"] != "ok")
                    else ("unknown_dispatch" if name not in rows else rows[name]["status"])
                )
                continue
            if quota.reason:
                statuses[name] = "not_sent"
                continue
            plan = plans[name]
            quota.prefix = prefix
            if recover_work04:
                quota.recover_once.add((name, 2 if prefix is not None else 1))
            try:
                run(plan, plan["id"], output / name, shared_quota=quota)
            finally:
                quota.prefix = None
            summary = summarize(plan, output / name)
            _write(output / f"{name}.summary.json", summary)
            rows[name] = summary["rows"][0]
            sent = summary["quota"]["attempts"]
            if sent:
                unavailable = sent[-1]["status"] in (
                    "http_503",
                    "http_None",
                    "timeout_unknown",
                    "transport_unknown",
                )
                quota.transport_failures = quota.transport_failures + 1 if unavailable else 0
                if quota.transport_failures >= 2:
                    quota.reason = "Two consecutive grading routes unavailable"
            statuses[name] = (
                "not_sent"
                if not sent
                else "incomplete_dialogue"
                if arm == "B-prime"
                and (sent[-1]["status"] != "ok" or quota.reason is not None)
                and any(item["status"] == "ok" for item in sent)
                else rows[name]["status"]
            )
    finally:
        _write(
            output / "experiment.json",
            {
                "id": saved["id"],
                "commit": commit,
                "order": list(STRESS_ORDER),
                "cases": rows,
                "statuses": statuses,
                "prior_attempts": prior,
                "wall_ms": int((time.monotonic() - started) * 1000),
                **quota.record(),
            },
        )


def run_qwen(
    output: Path,
    commit: str,
    image: str,
    profile: dict[str, Any],
    daily: dict[str, int],
) -> None:
    grading_version = profile.get("grading_version", STRICT_CONTENT_GRADING_PROMPT)
    recover = grading_version == RECOVERABLE_GRADING_PROMPT
    expect(
        grading_version in CONTENT_GRADING_VERSIONS
        and profile["provider"] == "groq"
        and profile["model"] == QWEN
        and profile["endpoint"] == ENDPOINT
        and profile["transport"] == "curl"
        and profile["effort"] in {"none", "low", "medium", "high", "default"}
        and profile["reasoning_format"] in {"hidden", "parsed"}
        and type(profile["output_per_round"]) is int
        and 0 < profile["output_per_round"] <= min(profile["tpm"], 8192)
        and all(
            field not in profile
            or (type(profile[field]) is int and 0 < profile[field] <= profile["tpm"])
            for field in ("otpm", "itpm")
        )
        and profile["output_per_round"] <= profile.get("otpm", profile["tpm"])
        and type(profile["spacing_seconds"]) is int
        and profile["spacing_seconds"] >= 61
        and (profile["rpm"], profile["rpd"], profile["tpm"], profile["tpd"])
        == (10, 100, 8000, 200000)
        and (profile["max_rounds"], profile["max_sends"]) == (48, 60)
        and (profile["pilot_rounds"], profile["pilot_sends"]) == (8, 10)
        and 0 < daily["remaining_requests"] <= profile["rpd"]
        and 0 < daily["remaining_tokens"] <= profile["tpd"],
        "Expected the approved Groq Free Qwen profile and daily allowance",
    )
    expect(not output.exists(), "Use a fresh directory for this independent experiment")
    output.mkdir()
    order = ("work-10", *(work for work in STRESS_ORDER if work != "work-10"))
    task_for = {
        Path(solution).stem: Path(group["task"]).parent.name
        for group in _read(STRESS_ROOT / "inputs/manifest.json")["groups"]
        for solution in group["solutions"]
    }
    plans = {}
    for work in order:
        for arm, rounds in (("A", 1), ("B-prime", 3)):
            name = f"{work}-{arm}"
            settings = {
                "phase_four": True,
                "phase_three": True,
                "phase_two": rounds > 1,
                "model": profile["model"],
                "effort": profile["effort"],
                "tasks": [task_for[work]],
                "cap": profile["output_per_round"] * rounds,
                "image": image if rounds > 1 else None,
                "stress_work": work,
                "qwen_content": profile,
            }
            plans[name] = prepare(output / f"{name}.plan.json", commit, daily, settings)
    experiment: dict[str, Any] = {
        "commit": commit,
        "order": list(order),
        "profile": profile,
        "initial_daily": daily,
        "plans": {name: plan["id"] for name, plan in plans.items()},
    }
    experiment["id"] = hash_json(experiment)
    _write(output / "plan.json", experiment)
    quota = _QwenQuota(
        daily,
        profile["max_rounds"],
        profile["max_rounds"] * profile["output_per_round"],
        cache_aware=True,
    )
    rows: dict[str, Any] = {}
    statuses: dict[str, str] = {}
    gate = None
    gate_reason = None
    pilot_works = 3 if recover else 2
    consecutive_transport_failures = 0
    started = time.monotonic()
    try:
        for work in order:
            if quota.reason:
                break
            if gate is None and work not in order[:pilot_works]:
                quota.reason = (
                    "First three works had neither a complete pair nor a complete B-prime with successful Python"
                    if recover
                    else "Pilot ended without an accepted pair containing a real Python call"
                )
                break
            for arm in ("A", "B-prime"):
                name = f"{work}-{arm}"
                if (
                    not recover
                    and arm == "B-prime"
                    and rows.get(f"{work}-A", {}).get("status") != "complete"
                ):
                    statuses[name] = "no_complete_A"
                    continue
                route = plans[name]
                if quota.reason:
                    break
                if gate is None and not recover:
                    used = len(quota.attempts)
                    if used >= min(profile["pilot_rounds"], profile["pilot_sends"]):
                        quota.reason = "Pilot request ceiling reached"
                        break
                attempts_before = len(quota.attempts)
                run(route, route["id"], output / name, shared_quota=quota)
                summary = summarize(route, output / name)
                _write(output / f"{name}.summary.json", summary)
                (row,) = summary["rows"]
                rows[name] = row
                statuses[name] = row["status"]
                if len(quota.attempts) != attempts_before:
                    unavailable = quota.attempts[-1]["status"] in (
                        "unknown",
                        "http_None",
                        "http_503",
                    )
                    consecutive_transport_failures = (
                        consecutive_transport_failures + 1 if unavailable else 0
                    )
                    if consecutive_transport_failures >= 2:
                        quota.reason = "Two consecutive grading routes unavailable"
                if arm == "B-prime" and row["status"] == "complete" and gate is None:
                    report = _read(output / name / row["report"])
                    python_ok = any(
                        tool["result"]["status"] == "ok"
                        for stage in report["result"]["stages"]
                        for tool in stage["tools"]
                    )
                    pair = rows.get(f"{work}-A", {}).get("status") == "complete"
                    if python_ok or (recover and pair):
                        gate = work
                        gate_reason = (
                            "successful_python"
                            if python_ok
                            else "complete_pair_without_successful_python"
                        )
                        print(f"Pilot passed on {work}: {gate_reason}", flush=True)
                print(f"{name}: {row['status']} {row['total']}", flush=True)
    finally:
        _write(
            output / "experiment.json",
            {
                **experiment,
                "cases": rows,
                "statuses": statuses,
                "pilot_passed_on": gate,
                **({"pilot_gate_reason": gate_reason} if recover else {}),
                "wall_ms": int((time.monotonic() - started) * 1000),
                **quota.record(),
            },
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path)
    actions = parser.add_subparsers(dest="action", required=True)
    phase_four = actions.add_parser("phase4")
    phase_four.add_argument("--commit", required=True)
    phase_four.add_argument("--sandbox-image", required=True)
    phase_four.add_argument("--remaining-requests", type=int, required=True)
    phase_four.add_argument("--remaining-tokens", type=int, required=True)
    phase_four.add_argument("--output", type=Path, required=True)
    phase_four.add_argument("--stress-v1", action="store_true")
    phase_four.add_argument("--work", choices=STRESS_ORDER, nargs="+")
    phase_four.add_argument("--prior-a", type=Path)
    gemini = actions.add_parser("gemini")
    gemini.add_argument("--commit", required=True)
    gemini.add_argument("--sandbox-image")
    gemini.add_argument("--remaining-requests", type=int, required=True)
    gemini.add_argument("--profile", type=Path, required=True)
    gemini.add_argument("--output", type=Path, required=True)
    gemini.add_argument("--import-503", type=Path)
    gemini.add_argument("--transport", choices=("curl", "urllib"), default="urllib")
    gemini.add_argument("--resume-pairs", action="store_true")
    gemini.add_argument("--freeze-only", action="store_true")
    gemini.add_argument("--approved-plan", type=Path)
    gemini.add_argument("--partial-from", type=Path)
    gemini.add_argument("--unfinished-from", type=Path, nargs=2)
    gemini.add_argument("--missing", nargs="+", default=())
    gemini.add_argument("--priority", nargs="+", choices=STRESS_ORDER, default=())
    gemini.add_argument("--resume-from", type=Path, help="Stopped native session experiment")
    gemini.add_argument(
        "--baseline", type=Path, help="Native run supplying prior accepted A/B-prime and gaps"
    )
    qwen = actions.add_parser("qwen-stress")
    qwen.add_argument("--commit", required=True)
    qwen.add_argument("--sandbox-image", required=True)
    qwen.add_argument("--profile", type=Path, required=True)
    qwen.add_argument("--output", type=Path, required=True)
    qwen.add_argument("--remaining-requests", type=int, required=True)
    qwen.add_argument("--remaining-tokens", type=int, required=True)
    freeze = actions.add_parser("prepare")
    freeze.add_argument("--commit", required=True)
    freeze.add_argument("--remaining-requests", type=int, required=True)
    freeze.add_argument("--remaining-tokens", type=int, required=True)
    freeze.add_argument(
        "--profile",
        choices=(
            "gpt-low",
            "qwen",
            "paired",
            "repair-gpt",
            "repair-qwen",
            "repair-qwen-a",
            "phase3-a",
            "phase3-paired",
        ),
    )
    freeze.add_argument("--tasks", choices=tuple(PHASE_THREE), nargs="+")
    freeze.add_argument("--cap", type=int)
    freeze.add_argument("--close-phase-three", action="store_true")
    freeze.add_argument("--sandbox-image")
    freeze.add_argument("--estimated-input-tokens", type=int)
    freeze.add_argument("--estimated-wire-hash")
    freeze.add_argument("--selection", choices=("rational", "remaining"), default="rational")
    freeze.add_argument("--prior-quota", type=Path, action="append", default=[])
    live = actions.add_parser("run")
    live.add_argument("--approve-plan", required=True)
    live.add_argument("--output", type=Path, required=True)
    offline = actions.add_parser("summarize")
    offline.add_argument("--output", type=Path, required=True)
    offline.add_argument("--summary", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "qwen-stress":
        run_qwen(
            args.output,
            args.commit,
            args.sandbox_image,
            _read(args.profile),
            {
                "remaining_requests": args.remaining_requests,
                "remaining_tokens": args.remaining_tokens,
            },
        )
        return
    if args.action == "gemini":
        profile = _read(args.profile)
        if profile.get("wire_protocol") == "generateContent":
            expect(
                not args.import_503 and not args.resume_pairs,
                "Native Gemini accepts --resume-from for a stopped session experiment",
            )
            run_native_gemini(
                args.output,
                args.commit,
                args.sandbox_image,
                profile,
                args.remaining_requests,
                baseline=args.baseline,
                resume_from=args.resume_from,
                freeze_only=args.freeze_only,
                approved_plan=args.approved_plan,
                partial_from=args.partial_from,
                priority=tuple(args.priority),
                unfinished_from=tuple(args.unfinished_from) if args.unfinished_from else None,
                missing=tuple(args.missing),
            )
            return
        expect(
            args.resume_from is None and not args.freeze_only,
            "Freeze and resume require a native Gemini profile",
        )
        expect(bool(args.sandbox_image), "Provide --sandbox-image for Gemini tool routes")
        run_gemini(
            args.output,
            args.commit,
            args.sandbox_image,
            profile,
            args.remaining_requests,
            legacy=args.import_503,
            transport=args.transport,
            resume_pairs=args.resume_pairs,
        )
        return
    if args.action == "phase4":
        run_phase_four(
            args.output,
            args.commit,
            args.sandbox_image,
            {
                "remaining_requests": args.remaining_requests,
                "remaining_tokens": args.remaining_tokens,
            },
            stress=args.stress_v1,
            works=args.work,
            prior_a=args.prior_a,
        )
        return
    if args.plan is None:
        parser.error("--plan is required")
    if args.action == "prepare":
        settings = None
        prior = [_read(path) for path in args.prior_quota]
        if args.profile in {"phase3-a", "phase3-paired"}:
            expect(args.tasks and len(args.tasks) == 1, "Phase 3 freezes one work per plan")
            expect(
                args.cap is not None and 2 <= args.cap <= 5800 and args.cap % 2 == 0,
                "Phase 3 requires an even output cap up to 5800",
            )
            uses_python = PHASE_THREE[args.tasks[0]] == "B-prime"
            if args.close_phase_three:
                expect(
                    args.cap == FINAL_PHASE_CAP and args.sandbox_image,
                    "Closing phase requires cap 4800 and its pinned Python image",
                )
            expect(not uses_python or args.sandbox_image, "A pinned Python sandbox is required")
            settings = {
                "model": PHASE_THREE_MODEL,
                "effort": "low",
                "cap": args.cap,
                "tasks": args.tasks,
                "phase_two": args.profile == "phase3-paired",
                "phase_three": True,
                "image": args.sandbox_image if uses_python else None,
            }
            if args.close_phase_three:
                settings.update(close_phase_three=True, closing_image=args.sandbox_image)
        elif args.profile == "paired":
            expect(args.sandbox_image is not None, "A pinned Python sandbox is required")
            settings = {
                "model": MODEL,
                "effort": "low",
                "cap": 5800,
                "tasks": list(PHASE_TWO),
                "phase_two": True,
                "image": args.sandbox_image,
            }
        elif args.profile in {"repair-gpt", "repair-qwen", "repair-qwen-a"}:
            gpt = args.profile == "repair-gpt"
            paired = args.profile != "repair-qwen-a"
            expect(
                bool(args.tasks)
                and len(set(args.tasks)) == len(args.tasks)
                and set(args.tasks) <= set(PHASE_TWO),
                "Choose distinct phase 2 tasks",
            )
            if not gpt:
                expect(len(args.tasks) == 1, "Qwen fallback runs one work per plan")

            if paired and any(PHASE_TWO[task] == "B-prime" for task in args.tasks):
                expect(args.sandbox_image is not None, "A pinned Python sandbox is required")
            settings = {
                "model": MODEL if gpt else QWEN,
                "effort": "low" if gpt else "none",
                "cap": 5800,
                "tasks": args.tasks,
                "phase_two": paired,
                "image": args.sandbox_image,
                "repair": True,
            }
            if not paired:
                expect(
                    args.estimated_input_tokens is not None
                    and args.estimated_wire_hash is not None,
                    "Qwen direct fallback requires a conservative estimate bound to its wire body",
                )
                settings.update(
                    estimated_input_tokens=args.estimated_input_tokens,
                    estimated_wire_hash=args.estimated_wire_hash,
                )
        elif args.profile:
            source = _read(MANIFEST)
            tasks = [Path(g["task"]).parent.name for g in source["groups"]]
            gpt = args.profile == "gpt-low"
            settings = {
                "model": MODEL if gpt else QWEN,
                "effort": "low" if gpt else None,
                "tasks": ["rational"] if args.selection == "rational" else tasks[1:],
                "cap": 5800 if gpt else 4800,
            }
        expect(len({receipt["id"] for receipt in prior}) == len(prior), "Repeated quota record")
        print(
            prepare(
                args.plan,
                args.commit,
                {
                    "remaining_requests": args.remaining_requests,
                    "remaining_tokens": args.remaining_tokens,
                },
                settings,
                prior,
            )["id"]
        )
    elif args.action == "run":
        run(_read(args.plan), args.approve_plan, args.output)
    else:
        _write(args.summary, summarize(_read(args.plan), args.output))


if __name__ == "__main__":
    main()
