"""Read saved grading and execution records for the P5 comparison."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .codec import MAX_JSON_BYTES, MAX_MODEL_OUTPUT_TOKENS, InvalidContract, load_json
from .diagnostics import Case, _read
from .direct import _provider_envelope
from .scoring import DemoScore, score_levels
from .stage_definitions import SUBMIT_EVALUATION


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _nonnegative(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _object(path: Path, issues: list[str]) -> dict[str, Any]:
    try:
        value = _read(path)
        if isinstance(value, dict):
            return value
    except (OSError, ValueError, InvalidContract, RecursionError):
        pass
    issues.append(f"{path.name}: unreadable record")
    return {}


def _envelope(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_JSON_BYTES + 1)
        value = _provider_envelope(raw)
    except (OSError, InvalidContract, UnicodeError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _exchange(
    root: Path, directory: Path, stem: str, trace: dict[str, Any], issues: list[str]
) -> dict[str, Any]:
    request = directory / (stem + ".request.json")
    response = directory / (stem + ".response.bin")
    receipt = directory / (stem + ".meta.json")
    payload = _object(request, issues) if request.is_file() else {}
    meta = _object(receipt, issues) if receipt.is_file() else {}
    envelope = _envelope(response) if response.is_file() else {}
    usage = envelope.get("usage")
    usage = usage if isinstance(usage, dict) else {}
    cap = _nonnegative(payload.get("max_completion_tokens"))
    if cap is None or not 1 <= cap <= MAX_MODEL_OUTPUT_TOKENS:
        cap = None
        if request.is_file():
            issues.append(f"{request.name}: missing requested token cap")
    choices = envelope.get("choices")
    choice = (
        choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
    )
    message = choice.get("message")
    calls = message.get("tool_calls") if isinstance(message, dict) else None
    received = meta.get("response_received")
    reason = meta.get("capture_reason")
    if not response.is_file():
        if meta.get("response_saved") is True:
            reason = "missing_response_file"
        elif not meta:
            reason = "interrupted"
    return {
        "request": request.relative_to(root).as_posix() if request.is_file() else None,
        "response": response.relative_to(root).as_posix() if response.is_file() else None,
        "receipt": receipt.relative_to(root).as_posix() if meta else None,
        "requested_output_tokens": cap,
        "prompt_tokens": _nonnegative(meta.get("prompt_tokens", usage.get("prompt_tokens"))),
        "completion_tokens": _nonnegative(
            meta.get("completion_tokens", usage.get("completion_tokens"))
        ),
        "elapsed_ms": _nonnegative(meta.get("elapsed_ms")),
        "response_received": received
        if type(received) is bool
        else (True if response.is_file() else None),
        "status": meta.get("status", "interrupted"),
        "capture_reason": reason,
        "finish_reason": choice.get("finish_reason"),
        "provider_response_id": envelope.get("id"),
        "provider_model": envelope.get("model"),
        "tool_requests": sum(
            isinstance(call, dict)
            and isinstance(call.get("function"), dict)
            and call["function"].get("name") != SUBMIT_EVALUATION.name
            for call in calls
        )
        if isinstance(calls, list)
        else 0,
        "trace_capture": trace.get("capture"),
    }


@dataclass
class WorkRecords:
    score: DemoScore | None = None
    decisions: list[dict[str, Any]] = field(default_factory=list)
    stages: list[dict[str, Any]] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)


def read_grading(records: WorkRecords, saved: dict[str, Any], case: Case, status: str) -> None:
    """Use the accepted levels in report.json; never infer a grade from raw replies."""
    scored = saved["analysis"]
    if status in ("technical_failure", "input_rejected"):
        expect(scored["scoring"] is None, "Failed attempt has scoring")
        return
    expect(status in ("complete", "partial"), "Unknown grading status")
    decisions = scored["analysis"]["proposal"]["decisions"]
    expect(
        isinstance(decisions, list) and len(decisions) == len(case.rubric.criteria),
        "Missing decisions",
    )
    levels = []
    for decision, criterion in zip(decisions, case.rubric.criteria, strict=True):
        level = decision["level_id"]
        expect(
            decision["criterion_id"] == criterion.id
            and (level is None or level in {item.id for item in criterion.levels})
            and isinstance(decision["rationale"], str)
            and (
                decision["unresolved_reason"] is None
                or isinstance(decision["unresolved_reason"], str)
            ),
            "Invalid saved criterion decision",
        )
        levels.append(level)
    score = score_levels(case.rubric, tuple(levels))
    expect(
        isinstance(scored["scoring"], dict) and score.completeness == status,
        "Missing or inconsistent scoring",
    )
    records.score, records.decisions = score, decisions


def read_execution(
    root: Path, work: Path, stage_plan: dict[str, Any], saved: dict[str, Any] | None
) -> WorkRecords:
    records = WorkRecords()
    stages = saved.get("stages", []) if saved is not None else []
    if not isinstance(stages, list) or not all(isinstance(s, dict) for s in stages):
        records.issues.append("report.json: unreadable stages")
        stages = []
    by_kind = {s["kind"]: s for s in stages if isinstance(s.get("kind"), str)}
    for stage in stage_plan["stages"]:
        kind = stage["kind"]
        directory = work / kind
        run = by_kind.get(kind, {})
        if not directory.is_dir() and not run:
            continue
        history = run.get("exchanges", [])
        traces = (
            {
                f"exchange-{i:02}": row
                for i, row in enumerate(history, start=1)
                if isinstance(row, dict)
            }
            if isinstance(history, list)
            else {}
        )
        stems = {
            path.name.split(".", 1)[0]
            for pattern in (
                "exchange-*.request.json",
                "exchange-*.meta.json",
                "exchange-*.response.bin",
            )
            for path in directory.glob(pattern)
        }
        exchanges = [
            _exchange(root, directory, stem, traces.get(stem, {}), records.issues)
            for stem in sorted(stems)
        ]
        tools = []
        for path in sorted(directory.glob("tool-*.json")):
            event = _object(path, records.issues)
            result = event.get("result")
            if (
                all(isinstance(event.get(name), str) for name in ("call_id", "name", "arguments"))
                and isinstance(result, dict)
                and isinstance(result.get("status"), str)
                and isinstance(result.get("stdout"), str)
                and _nonnegative(result.get("elapsed_ms")) is not None
            ):
                tools.append(event)
            elif event:
                records.issues.append(f"{path.name}: unreadable tool event")
        observations = None
        if isinstance(run.get("observations_json"), str):
            try:
                observations = load_json(run["observations_json"])
            except InvalidContract:
                records.issues.append(f"{kind}: unreadable saved observations")
        records.stages.append(
            {
                "kind": kind,
                "prompt_version": stage["prompt_version"],
                "elapsed_ms": _nonnegative(run.get("elapsed_ms")),
                "failure": run.get("failure") if run else "incomplete",
                "exchanges": exchanges,
                "tools": tools,
                "observations": observations,
            }
        )
    return records
