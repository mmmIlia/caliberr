"""One controlled continuation of the archived rational grading dialogue in Issue #49."""

from __future__ import annotations

import argparse
import os
import time
from dataclasses import replace
from pathlib import Path
from typing import cast

from run import ENDPOINT, MINUTE_TOKENS, PACE_SECONDS, ROOT, selected_manifest, wire_payload

from caliberr.codec import InvalidContract, JSONValue, canonical_json, hash_json, load_json, to_wire
from caliberr.diagnostics import _read, _write
from caliberr.direct import _provider_envelope, bytes_hash
from caliberr.experiment import _FreeGroq, _FreeQuota
from caliberr.experiment_plan import _package
from caliberr.experiment_records import expect
from caliberr.file_batch import _GuardedTool, _prepare, _RecordingProvider
from caliberr.models import (
    AdapterError,
    Candidate,
    EvaluationRequest,
    ModelOutcome,
    ModelPlan,
    Producer,
)
from caliberr.provenance import AnalysisOrigin
from caliberr.python_tool import PythonTool
from caliberr.scoring import evaluate_scored
from caliberr.stage_definitions import STAGE_DEFINITIONS, SUBMIT_EVALUATION
from caliberr.stages import _messages
from caliberr.tool_analysis import (
    Dialogue,
    _dialogue_payload,
    _tool_batch,
    model_outcome,
    tool_definitions,
)

SOURCE = ROOT / "evidence/phase-three-closeout"
WORK = SOURCE / "rational-paired/group-01/work-01"
GRADING = WORK / "grading"
OUTPUT_LIMIT = 1600
PYTHON = "python_execute"


def named_wire(payload: bytes, function: str, names: dict[str, str]) -> bytes:
    body = load_json(payload.decode("utf-8"))
    assert isinstance(body, dict)
    messages = body["messages"]
    assert isinstance(messages, list)
    for message in messages:
        if isinstance(message, dict) and message.get("role") == "tool":
            call_id = message["tool_call_id"]
            assert isinstance(call_id, str)
            message["name"] = names[call_id]
    body["tool_choice"] = {"type": "function", "function": {"name": function}}
    return canonical_json(body).encode("utf-8")


class NamedTransport:
    id = "groq"

    def __init__(
        self,
        recorder: _RecordingProvider,
        quota: _FreeQuota,
        output: Path,
        tool: _GuardedTool,
        names: dict[str, str],
        previous_code: str,
        first_hash: str,
    ) -> None:
        self.recorder = recorder
        self.quota = quota
        self.output = output
        self.tool = tool
        self.names = names
        self.previous_code = previous_code
        self.first_hash = first_hash

    @property
    def origin(self) -> AnalysisOrigin:
        return self.recorder.origin

    def complete(self, payload: bytes, *, timeout_ms: int) -> bytes:
        ordinal = len(self.quota.attempts) + 1
        function = PYTHON if ordinal == 1 else SUBMIT_EVALUATION.name
        body = load_json(payload.decode("utf-8"))
        assert isinstance(body, dict)
        body["reasoning_effort"] = "low"
        wire = named_wire(canonical_json(body).encode(), function, self.names)
        if ordinal == 1:
            expect(
                bytes_hash(wire) == self.first_hash, "First wire differs from the frozen history"
            )
        estimated = (len(wire) + 2) // 3 + 256 + OUTPUT_LIMIT
        if estimated > MINUTE_TOKENS or estimated > self.quota.tokens_left:
            _write(
                self.output / f"admission-{ordinal:02}.json",
                {
                    "estimated_total_tokens": estimated,
                    "reason": "quota_admission",
                    "wire_hash": bytes_hash(wire),
                    "daily_tokens_before_call": self.quota.tokens_left,
                },
            )
            raise AdapterError("Continuation exceeds quota admission")
        now = time.monotonic()
        delay = (
            max(0.0, self.quota.last_sent + PACE_SECONDS + 0.1 - now)
            if self.quota.last_sent is not None
            else 0.0
        )
        if delay + 30 >= timeout_ms / 1000:
            raise AdapterError("Continuation cannot wait for quota within its request deadline")
        self.quota._wait(delay)
        remaining = timeout_ms - int((time.monotonic() - now) * 1000)
        anchor_ms = int(time.time() * 1000)
        anchor_clock = time.monotonic()
        try:
            raw = self.recorder.complete(wire, timeout_ms=remaining)
        finally:
            sent = self.quota.last_sent
            if len(self.quota.attempts) == ordinal and sent is not None:
                _write(
                    self.output / f"pacing-{ordinal:02}.json",
                    {
                        "sent_unix_ms": anchor_ms + int((sent - anchor_clock) * 1000),
                        "wait_ms_before_quota": int(delay * 1000),
                    },
                )
        if self.quota.reason:
            raise AdapterError(self.quota.reason)

        # The stock Dialogue also validates the envelope, call and final candidate. This
        # gate enforces the named function and binds IDs across the archived history.
        envelope = _provider_envelope(raw)
        if not isinstance(envelope, dict):
            raise InvalidContract()
        choices = envelope.get("choices")
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
            raise InvalidContract()
        message = choices[0].get("message")
        if not isinstance(message, dict):
            raise InvalidContract()
        calls = message.get("tool_calls")
        if not isinstance(calls, list) or len(calls) != 1:
            raise InvalidContract()
        ((call_id, name, _, args),) = _tool_batch(
            calls,
            {PYTHON: self.tool} if ordinal == 1 else {},
            function if ordinal == 2 else None,
            set(self.names),
        )
        if ordinal == 1:
            if (
                not isinstance(args, dict)
                or set(args) != {"code"}
                or not isinstance(args["code"], str)
                or not args["code"].strip()
                or len(args["code"].encode("utf-8")) > 32768
                or args["code"].strip() == self.previous_code.strip()
            ):
                raise InvalidContract()
            self.names[call_id] = name
        return raw


def run(output: Path, *, preflight_only: bool) -> None:
    source_plan = _read(SOURCE / "rational-paired.plan.json")
    expect(_package() == source_plan["package"], "Installed wheel differs from closeout")
    settings = source_plan["settings"]
    with selected_manifest(settings) as manifest:
        batch = _prepare(manifest, PythonTool(settings["image"]), None)
    expect(batch.manifest_hash == source_plan["manifest_hash"], "Corpus manifest differs")
    (group,) = batch.groups
    (work,) = group.works
    (python_tool,) = group.tools
    assert group.strategy is not None and work.request is not None
    request = work.request
    assert isinstance(request.plan, ModelPlan)
    model = request.plan
    (stage,) = group.strategy.stages
    expect(
        stage.budget.max_rounds == 3
        and stage.budget.max_tool_calls == 2
        and stage.budget.max_output_tokens_total == 4800
        and model.timeout_ms == 120000,
        "Expected the frozen three-round configuration",
    )
    expect(to_wire(request) == _read(WORK / "request.json"), "Evaluation input differs")
    first = (GRADING / "exchange-01.wire.json").read_bytes()
    archived_response = (GRADING / "exchange-01.response.bin").read_bytes()
    archived_wire = (GRADING / "exchange-02.wire.json").read_bytes()
    expect(
        bytes_hash(first) == source_plan["cases"]["rational"]["wire_hash"]
        and bytes_hash(archived_response)
        == _read(GRADING / "exchange-01.meta.json")["response_hash"],
        "Archived first exchange differs",
    )
    regenerated = _dialogue_payload(
        model,
        _messages(request, group.message, stage, []),
        tool_definitions(group.tools),
        OUTPUT_LIMIT,
        terminal=SUBMIT_EVALUATION,
    )
    expect(
        first == wire_payload(regenerated, "low", delegate=True, phase_three=True), "Inputs differ"
    )
    reply = _read(GRADING / "exchange-01.response.bin")
    (choice,) = reply["choices"]
    assistant = choice["message"]
    ((call_id, name, arguments, args),) = _tool_batch(
        assistant["tool_calls"],
        {PYTHON: python_tool},
        None,
        set(),
    )
    receipt = _read(GRADING / "tool-01.json")
    expect(
        reply["model"] == settings["model"]
        and choice["finish_reason"] == "tool_calls"
        and assistant["role"] == "assistant"
        and receipt["call_id"] == call_id
        and receipt["name"] == name
        and receipt["arguments"] == arguments
        and receipt["result"]["status"] == "ok"
        and receipt["result"]["runtime"] == settings["image"],
        "Archived response and tool receipt do not match",
    )
    assert isinstance(args, dict) and isinstance(args["code"], str)
    body = _read(GRADING / "exchange-02.wire.json")
    archived_first = _read(GRADING / "exchange-01.wire.json")
    initial_history = [
        *archived_first["messages"],
        assistant,
        {"role": "tool", "tool_call_id": call_id, "content": canonical_json(receipt["result"])},
    ]
    expect(
        body == {**archived_first, "messages": initial_history}
        and canonical_json(body).encode() == archived_wire,
        "Archived continuation does not preserve the authentic history",
    )
    names = {call_id: name}
    expect(body.pop("reasoning_effort") == "low", "Unexpected reasoning effort")
    first_wire = named_wire(archived_wire, PYTHON, names)
    first_estimate = (len(first_wire) + 2) // 3 + 256 + OUTPUT_LIMIT
    first_receipt = _read(SOURCE / "rational-paired.quota.json")
    last_receipt = _read(SOURCE / "endpoint-series-a.quota.json")
    used = first_receipt["attempts"] + last_receipt["attempts"]
    initial_daily = first_receipt["phase_three_initial_daily"]
    daily = {
        "remaining_requests": initial_daily["remaining_requests"] - len(used),
        "remaining_tokens": initial_daily["remaining_tokens"] - sum(a["charged"] for a in used),
    }
    expect(
        last_receipt["phase_three_prior_ids"] == [first_receipt["id"]]
        and last_receipt["phase_three_initial_daily"] == initial_daily
        and daily["remaining_tokens"] == last_receipt["remaining_tokens"]
        and not first_receipt["stop_reason"]
        and not last_receipt["stop_reason"]
        and time.gmtime(last_receipt["finished_unix"])[:3] == time.gmtime()[:3],
        "Closeout quota chain is missing or belongs to a different accounting window",
    )
    expect(
        daily["remaining_requests"] >= 2
        and first_estimate <= MINUTE_TOKENS
        and daily["remaining_tokens"] >= first_estimate + MINUTE_TOKENS,
        "Insufficient reserve for both requests",
    )
    plan: dict[str, JSONValue] = {
        "package": source_plan["package"],
        "image": settings["image"],
        "original_first_response": bytes_hash(archived_response),
        "original_second_wire": bytes_hash(archived_wire),
        "original_tool_receipt": bytes_hash((GRADING / "tool-01.json").read_bytes()),
        "first_wire": bytes_hash(first_wire),
        "first_estimated_total_tokens": first_estimate,
        "reserved_daily_tokens": first_estimate + MINUTE_TOKENS,
        "quota_sources": [first_receipt["id"], last_receipt["id"]],
        "daily": daily,
        "max_calls": 2,
        "max_requested_output_tokens": 2 * OUTPUT_LIMIT,
    }
    plan["id"] = hash_json(plan)
    if preflight_only:
        print(canonical_json(plan))
        return

    key = os.environ.get("GROQ_API_KEY", "")
    expect(bool(key) and all(33 <= ord(c) <= 126 for c in key), "Missing Groq key")
    output.mkdir()
    _write(output / "plan.json", plan)
    (output / "source-wire.json").write_bytes(archived_wire)
    quota = _FreeQuota(daily, 2, 2 * OUTPUT_LIMIT, cache_aware=True)
    guarded_keys = frozenset({key})
    tool = _GuardedTool(python_tool, guarded_keys)
    provider = _FreeGroq("groq", ENDPOINT, key, True, quota)
    recorder = _RecordingProvider(provider, output, guarded_keys=guarded_keys, staged=True)
    transport = NamedTransport(
        recorder, quota, output, tool, names, args["code"], bytes_hash(first_wire)
    )
    dialogue = Dialogue(transport, (tool,))
    budget = replace(stage.budget, max_rounds=2, max_tool_calls=1, max_output_tokens_total=3200)
    parser = STAGE_DEFINITIONS["grading"].parse
    messages = cast(list[JSONValue], body["messages"])
    started = time.monotonic()
    quota._wait(last_receipt["finished_unix"] + PACE_SECONDS - time.time())

    class ContinuationEvaluator:
        producer = Producer("model", "groq", model.model.model)

        @property
        def origin(self) -> AnalysisOrigin:
            return dialogue.origin

        def __call__(self, request: EvaluationRequest) -> ModelOutcome:
            # Keep the effective system prompt and archived messages intact. Only the
            # transport fills named tool_choice and the names of tool-result messages.
            candidate, failure = dialogue.run(
                model,
                budget,
                messages,
                lambda content: parser(content, request, self.producer),
                stop_on_tool_failure=True,
                terminal=SUBMIT_EVALUATION,
                record_tool=lambda event: _write(output / "tool-02.json", to_wire(event)),
            )
            outcome = model_outcome(
                model,
                dialogue,
                candidate if isinstance(candidate, Candidate) else None,
                failure,
                final_prompt=True,
            )
            if not recorder.calls:
                return outcome
            meta = _read(output / f"exchange-{recorder.calls:02}.meta.json")
            return replace(
                outcome,
                trace=replace(
                    outcome.trace,
                    prompt_hash=meta["payload_hash"],
                    response_hash=meta["response_hash"],
                ),
            )

    try:
        scored = evaluate_scored(
            request, evaluator=ContinuationEvaluator(), demo_rubric=group.snapshot.rubric
        )
        _write(output / "result.json", to_wire(scored))
    finally:
        _write(
            output / "quota.json",
            {
                "id": plan["id"],
                "failure": dialogue.failure,
                "wall_ms": int((time.monotonic() - started) * 1000),
                **quota.record(),
            },
        )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", required=True, type=Path)
    cli.add_argument("--preflight", action="store_true")
    options = cli.parse_args()
    run(options.output, preflight_only=options.preflight)
