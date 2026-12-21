"""Reconcile P5 artifacts by running the same dialogue against inert saved receipts."""

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .codec import MAX_JSON_BYTES, InvalidContract, JSONValue, load_json, to_wire
from .diagnostics import _read
from .direct import HTTPProviderError, _provider_envelope, bytes_hash
from .file_batch import Group, Work
from .models import AdapterError, ModelPlan
from .provenance import AnalysisOrigin
from .scoring import DemoScore, evaluate_scored
from .stages import StageEvaluator, StageKind
from .tool_analysis import ToolEvent, _result_text
from .tool_contracts import Tool, ToolResult


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _bytes(path: Path, limit: int = MAX_JSON_BYTES) -> bytes:
    expect(path.resolve() == path, f"Aliased artifact: {path.name}")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    expect(len(raw) <= limit, f"Oversized artifact: {path.name}")
    return raw


def _usage(raw: bytes | None) -> tuple[int | None, int | None, dict[str, Any]]:
    try:
        envelope = _provider_envelope(raw) if raw is not None else None
    except (InvalidContract, UnicodeError, RecursionError):
        return None, None, {}
    if not isinstance(envelope, dict):
        return None, None, {}
    usage = envelope.get("usage")
    if not isinstance(usage, dict):
        return None, None, envelope
    prompt = usage.get("prompt_tokens")
    completion = usage.get("completion_tokens")
    return (
        prompt if type(prompt) is int and prompt >= 0 else None,
        completion if type(completion) is int and completion >= 0 else None,
        envelope,
    )


@dataclass(frozen=True)
class Receipt:
    path: Path
    payload: bytes
    raw: bytes | None
    meta: dict[str, Any] | None
    envelope: dict[str, Any]

    def summary(self, root: Path) -> dict[str, Any]:
        meta = self.meta or {}
        choices = self.envelope.get("choices")
        choice = (
            choices[0]
            if isinstance(choices, list) and choices and isinstance(choices[0], dict)
            else {}
        )
        message = choice.get("message")
        calls = message.get("tool_calls") if isinstance(message, dict) else None
        return {
            "request": self.path.relative_to(root).as_posix() + ".request.json",
            "response": self.path.relative_to(root).as_posix() + ".response.bin"
            if self.raw is not None
            else None,
            "receipt": self.path.relative_to(root).as_posix() + ".meta.json"
            if self.meta is not None
            else None,
            "requested_output_tokens": _requested(self.payload),
            "prompt_tokens": meta.get("prompt_tokens"),
            "completion_tokens": meta.get("completion_tokens"),
            "elapsed_ms": meta.get("elapsed_ms"),
            "response_received": meta.get("response_received"),
            "status": meta.get("status", "interrupted"),
            "capture_reason": meta.get(
                "capture_reason", "interrupted" if self.meta is None else None
            ),
            "finish_reason": choice.get("finish_reason"),
            "provider_response_id": self.envelope.get("id"),
            "provider_model": self.envelope.get("model"),
            "tool_requests": len(calls) if isinstance(calls, list) else 0,
        }


def _requested(payload: bytes) -> int:
    body = load_json(payload.decode("utf-8"))
    cap = body.get("max_completion_tokens") if isinstance(body, dict) else None
    expect(type(cap) is int and 1 <= cap <= 8192, "Invalid requested token capacity")
    assert type(cap) is int
    return cap


def _receipt(path: Path, origin: AnalysisOrigin, allow_incomplete: bool) -> Receipt:
    payload = _bytes(path.with_suffix(".request.json"))
    _requested(payload)
    response = path.with_suffix(".response.bin")
    raw = _bytes(response) if response.exists() else None
    prompt, completion, envelope = _usage(raw)
    receipt_file = path.with_suffix(".meta.json")
    if not receipt_file.exists():
        expect(allow_incomplete, "Missing provider receipt for a completed work")
        return Receipt(path, payload, raw, None, envelope)
    meta = _read(receipt_file)
    expect(
        type(meta) is dict
        and meta.get("payload_hash") == bytes_hash(payload)
        and meta.get("response_saved") is (raw is not None)
        and meta.get("origin") == to_wire(origin)
        and (meta.get("prompt_tokens"), meta.get("completion_tokens")) == (prompt, completion)
        and type(meta.get("elapsed_ms")) is int
        and meta["elapsed_ms"] >= 0
        and type(meta.get("timeout_ms")) is int
        and meta["timeout_ms"] > 0,
        "Invalid provider receipt, hash, usage or provenance",
    )
    status = meta["status"]
    expect(
        isinstance(status, str)
        and (status in {"ok", "timeout", "error"} or status.startswith("http_")),
        "Unknown transport receipt status",
    )
    if raw is not None:
        expect(
            meta["response_hash"] == bytes_hash(raw)
            and meta["response_received"] is True
            and meta["capture_reason"] is None
            and (status == "ok" or status.startswith("http_")),
            "Changed raw response or transport status",
        )
    else:
        reason = meta["capture_reason"]
        received = meta["response_received"]
        if reason == "oversize":
            expect(
                received is True and isinstance(meta["response_hash"], str),
                "Missing oversized response hash",
            )
        else:
            expect(meta["response_hash"] is None, "Undeclared missing raw response")
        expect(
            (reason == "credential_redacted" and received is True and status != "ok")
            or (reason == "transport_timeout" and received is False and status == "timeout")
            or (reason == "transport_error" and received is False and status == "error")
            or (reason == "non_bytes_reply" and received is False and status == "ok")
            or (reason == "oversize" and (status == "ok" or status.startswith("http_"))),
            "Inconsistent response capture state",
        )
    return Receipt(path, payload, raw, meta, envelope)


def _numbered(directory: Path, prefix: str, suffix: str) -> list[Path]:
    paths = sorted(directory.glob(f"{prefix}-*{suffix}"))
    expect(
        [p.name for p in paths] == [f"{prefix}-{i:02}{suffix}" for i in range(1, len(paths) + 1)],
        f"Missing or unexpected numbered {prefix} artifact",
    )
    return paths


def _result(value: Any) -> ToolResult:
    if type(value) is not dict or set(value) != set(ToolResult.__dataclass_fields__):
        raise ValueError("Invalid tool result fields")
    result = ToolResult(**value)
    _result_text(result)
    return result


@dataclass
class StageArchive:
    path: Path
    exchanges: list[Receipt]
    events: list[dict[str, Any]]


def _stage(path: Path, origin: AnalysisOrigin, incomplete: bool) -> StageArchive:
    requests = _numbered(path, "exchange", ".request.json")
    replies = list(path.glob("exchange-*.response.bin")) + list(path.glob("exchange-*.meta.json"))
    expected = {p.name.split(".")[0] for p in requests}
    expect(all(p.name.split(".")[0] in expected for p in replies), "Orphan exchange receipt")
    exchanges = [_receipt(p.with_name(p.name.split(".")[0]), origin, incomplete) for p in requests]
    events = []
    for p in _numbered(path, "tool", ".json"):
        _bytes(p)
        event = _read(p)
        expect(
            isinstance(event, dict)
            and set(event) == {"call_id", "name", "arguments", "result"}
            and all(type(event[k]) is str for k in ("call_id", "name", "arguments")),
            "Malformed tool event receipt",
        )
        _result(event["result"])
        events.append(event)
    return StageArchive(path, exchanges, events)


class AuditStop(Exception):
    """Execution reached a boundary without a replayable receipt."""


@dataclass
class Playback:
    id: str
    origin: AnalysisOrigin
    archive: StageArchive
    failure: str | None
    timeout_ms: int
    position: int = 0
    event_position: int = 0

    def complete(self, payload: bytes, *, timeout_ms: int) -> bytes:
        if self.position == len(self.archive.exchanges):
            raise AuditStop()
        exchange = self.archive.exchanges[self.position]
        self.position += 1
        expect(payload == exchange.payload, "Changed stage payload or dialogue history")
        meta = exchange.meta
        if meta is None:
            raise AuditStop()
        expect(meta["timeout_ms"] <= self.timeout_ms, "Exchange timeout exceeds the plan")
        if meta["status"] == "timeout":
            raise TimeoutError()
        if meta["status"].startswith("http_"):
            suffix = meta["status"][5:]
            raise HTTPProviderError(
                int(suffix) if suffix.isdecimal() else None, exchange.raw or b""
            )
        if meta["status"] == "error":
            raise AdapterError()
        if exchange.raw is None:
            raise AuditStop()
        if self.position == len(self.archive.exchanges) and self.failure in (
            "dialogue_timeout",
            "dialogue_budget",
        ):
            # The original clock is not replayable. Preserve its reply, but do not
            # let a late response turn a recorded failed attempt into a score.
            if self.event_position == len(self.archive.events):
                raise AuditStop()
        return exchange.raw

    def execute(self, name: str, arguments: JSONValue) -> ToolResult:
        if self.event_position == len(self.archive.events):
            raise AuditStop()
        receipt = self.archive.events[self.event_position]
        expect(
            name == receipt["name"] and load_json(receipt["arguments"]) == arguments,
            "Tool receipt differs from the actual call",
        )
        result = _result(receipt["result"])
        if (
            result.status == "invalid_output"
            and result.stderr == "No valid tool completion recorded"
        ):
            # Reproduce the invalid completion boundary without the discarded output.
            return replace(result, runtime="")
        return result

    def event(self, event: ToolEvent) -> None:
        expect(
            to_wire(event) == self.archive.events[self.event_position],
            "Changed tool call ID, arguments or result",
        )
        self.event_position += 1


@dataclass(frozen=True)
class SavedTool:
    tool: Tool
    replay: Callable[[str, JSONValue], ToolResult]

    @property
    def name(self) -> str:
        return self.tool.name

    @property
    def description(self) -> str:
        return self.tool.description

    @property
    def parameters(self) -> JSONValue:
        return self.tool.parameters

    def execute(self, arguments: JSONValue, *, timeout_ms: int) -> ToolResult:
        return self.replay(self.name, arguments)


@dataclass
class WorkAudit:
    score: DemoScore | None = None
    decisions: list[dict[str, Any]] = field(default_factory=list)
    stages: list[dict[str, Any]] = field(default_factory=list)
    verified: bool = False


def audit_work(
    root: Path,
    path: Path,
    group: Group,
    work: Work,
    origin: AnalysisOrigin,
    saved: dict[str, Any] | None,
) -> WorkAudit:
    request = work.request
    strategy = group.strategy
    assert request is not None and isinstance(request.plan, ModelPlan) and strategy is not None
    model_plan = request.plan
    if not path.exists():
        expect(saved is None, "Missing completed work directory")
        return WorkAudit()
    expect(path.resolve() == path, "Aliased work directory")
    request_path = path / "request.json"
    if request_path.exists():
        expect(_read(request_path) == to_wire(request), "Changed assessment request")
    else:
        expect(
            saved is None and not any(p.is_dir() for p in path.iterdir()),
            "Missing assessment request",
        )
        return WorkAudit()
    allowed = [stage.kind for stage in strategy.stages]
    directories = {p.name for p in path.iterdir() if p.is_dir()}
    expect(
        directories == set(allowed[: len(directories)]),
        "Unexpected or out-of-order stage directories",
    )
    recorded = saved["stages"] if saved is not None else []
    if saved is not None:
        expect(
            [run["kind"] for run in recorded] == allowed[: len(directories)]
            and len(recorded) == len(directories),
            "Stage report differs from stage directories",
        )
    saved_runs = {run["kind"]: run for run in recorded}
    archives = {
        stage.kind: _stage(path / stage.kind, origin, saved is None)
        for stage in strategy.stages
        if stage.kind in directories
    }
    playback: dict[StageKind, Playback] = {}
    active: Playback | None = None

    def transport(kind: StageKind) -> Playback:
        nonlocal active
        if kind not in archives:
            raise AuditStop()
        active = Playback(
            model_plan.model.provider,
            origin,
            archives[kind],
            saved_runs.get(kind, {}).get("failure"),
            model_plan.timeout_ms,
        )
        playback[kind] = active
        return active

    def tool(name: str, args: JSONValue) -> ToolResult:
        assert active is not None
        return active.execute(name, args)

    def event(kind: StageKind, value: ToolEvent) -> None:
        playback[kind].event(value)

    evaluator = StageEvaluator(
        strategy,
        group.message,
        model_plan.model.provider,
        transport,
        tuple(SavedTool(t, tool) for t in group.tools),
        request.plan,
        record_tool=event,
    )
    scored = None
    interrupted = False
    try:
        scored = evaluate_scored(request, evaluator=evaluator, demo_rubric=group.snapshot.rubric)
    except AuditStop:
        interrupted = True
    expect(
        all(
            kind in playback
            and playback[kind].position == len(a.exchanges)
            and playback[kind].event_position == len(a.events)
            for kind, a in archives.items()
        ),
        "Unconsumed raw exchange or tool receipt",
    )
    result = WorkAudit()
    computed_runs = {run.kind: run for run in evaluator.runs}
    final_status = saved["analysis"]["scoring"] if saved is not None else None
    for stage in strategy.stages:
        archive = archives.get(stage.kind)
        if archive is None:
            continue
        run = saved_runs.get(stage.kind)
        computed = computed_runs.get(stage.kind)
        if run is not None:
            _bind_stage(
                run, archive, computed, stage.prompt_version, stage.budget.max_output_tokens_total
            )
        result.stages.append(
            {
                "kind": stage.kind,
                "prompt_version": stage.prompt_version,
                "elapsed_ms": run["elapsed_ms"] if run else None,
                "failure": run["failure"] if run else "incomplete",
                "exchanges": [
                    {
                        **receipt.summary(root),
                        "trace_capture": run["exchanges"][i]["capture"] if run else None,
                    }
                    for i, receipt in enumerate(archive.exchanges)
                ],
                "tools": archive.events,
                "observations": (
                    load_json(computed.observations_json)
                    if computed is not None and computed.observations_json is not None
                    else None
                ),
            }
        )
    if final_status is not None:
        assert saved is not None
        expect(
            not interrupted
            and scored is not None
            and scored.scoring is not None
            and evaluator.failure is None
            and list(archives) == allowed,
            "Score has no validated final exchange",
        )
        assert scored is not None
        expect(
            to_wire(scored) == saved["analysis"],
            "Saved grading or scoring differs from final reply",
        )
        result.score = scored.scoring
        result.decisions = saved["analysis"]["analysis"]["proposal"]["decisions"]
        result.verified = True
    elif saved is not None:
        expect(saved["failure"] is not None, "Completed report has neither score nor failure")
        expect(
            saved["analysis"]["scoring_reason"] == "technical_failure",
            "Unexpected scoring reason for a failed work",
        )
        expect(
            interrupted or (scored is not None and scored.scoring is None),
            "Report suppresses a replayable grade",
        )
        if not interrupted:
            expect(
                evaluator.failure == saved["failure"] or saved["failure"].endswith(":trace_budget"),
                "Replayed failure differs from saved failure",
            )
    return result


def _bind_stage(
    run: dict[str, Any],
    archive: StageArchive,
    computed: Any,
    version: str,
    token_cap: int,
) -> None:
    expect(
        run["prompt_version"] == version
        and type(run["elapsed_ms"]) is int
        and run["elapsed_ms"] >= 0
        and run["tools"] == archive.events
        and len(run["exchanges"]) == len(archive.exchanges)
        and type(run["requested_output_tokens"]) is int
        and sum(_requested(r.payload) for r in archive.exchanges)
        <= run["requested_output_tokens"]
        <= token_cap,
        "Stage trace differs from execution receipts",
    )
    for recorded, receipt in zip(run["exchanges"], archive.exchanges, strict=True):
        expect(
            recorded["payload_hash"] == bytes_hash(receipt.payload), "Changed exchange payload hash"
        )
        if recorded["capture"] == "hash_only":
            expect(run["failure"] is not None, "Successful stage has a hash-only exchange")
            expect(
                recorded["payload"] == "" and recorded["response"] is None,
                "Invalid hash-only trace",
            )
        else:
            expect(
                recorded["capture"] == "full" and recorded["payload"] == receipt.payload.decode(),
                "Changed exchange payload",
            )
        raw = receipt.raw
        meta = receipt.meta
        assert meta is not None
        if meta["status"] == "ok" and raw is not None and len(raw) <= 131072:
            expect(recorded["response_hash"] == bytes_hash(raw), "Changed exchange response hash")
            try:
                content = raw.decode("utf-8")
            except UnicodeError:
                content = None
            if recorded["capture"] == "full":
                expect(recorded["response"] == content, "Changed exchange response")
        else:
            expect(
                recorded["response"] is None and recorded["response_hash"] is None,
                "Unexpected response in stage trace",
            )
        expect(recorded["origin"] == meta["origin"], "Changed stage provenance")
        expect(
            type(recorded["elapsed_ms"]) is int and recorded["elapsed_ms"] >= 0,
            "Invalid exchange timing",
        )
    if run["failure"] is None:
        expect(
            computed is not None
            and run["requested_output_tokens"] == computed.requested_output_tokens,
            "Changed stage token reservation",
        )
    if computed is not None and run["failure"] not in (
        "trace_budget",
        "dialogue_timeout",
        "dialogue_budget",
    ):
        expect(
            run["observations_json"] == computed.observations_json,
            "Saved observations differ from raw intermediate response",
        )
        for actual, expected in zip(run["exchanges"], computed.exchanges):
            expect(
                (actual["prompt_tokens"], actual["completion_tokens"])
                == (expected.prompt_tokens, expected.completion_tokens),
                "Stage usage differs from raw reply",
            )
