"""Versioned bounded model/tool dialogue outside Core and deterministic scoring.

One injected Core adapter can perform several provider exchanges. Legacy plans still
limit Core to one adapter call. V5 adds explicit dialogue budgets and full local trace;
old direct prompts and records are never rewritten or presented as tool experiments.
"""

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Literal, TypeVar, cast

from ._prompts import prompt_text
from .codec import (
    InvalidContract,
    JSONValue,
    candidate_from_wire,
    canonical_json,
    hash_json,
    load_json,
    request_from_wire,
    to_wire,
    validate_request,
)
from .direct import (
    CONTEXT_INSTRUCTIONS,
    FILE_TOOL_PROMPT,
    TextProvider,
    _provider_envelope,
    bytes_hash,
)
from .models import (
    AdapterError,
    Candidate,
    EvaluationRequest,
    FailureCode,
    ModelOutcome,
    ModelPlan,
    ModelTraceProducer,
    Producer,
    Rejected,
)
from .provenance import AnalysisOrigin, origin_of
from .scoring import DemoRubric, ScoredResult, evaluate_scored
from .tool_contracts import MAX_TOOL_RESULT_BYTES, Tool, ToolResult

PROMPT_VERSION = "tool-assisted-1"
Final = TypeVar("Final")
INSTRUCTIONS = prompt_text("tool-assisted-1")


@dataclass(frozen=True)
class ToolBudget:
    max_rounds: int = 4
    max_tool_calls: int = 4
    max_output_tokens_total: int = 8192
    timeout_ms: int = 60000
    tool_timeout_ms: int = 8000
    trace_bytes: int = 524288


@dataclass(frozen=True)
class ToolRequest:
    request: EvaluationRequest
    budget: ToolBudget = field(default_factory=ToolBudget)
    tools_enabled: bool = True
    schema_version: Literal[5] = 5


@dataclass(frozen=True)
class Exchange:
    payload: str
    response: str | None
    payload_hash: str
    response_hash: str | None
    elapsed_ms: int
    prompt_tokens: int | None
    completion_tokens: int | None
    origin: AnalysisOrigin
    capture: Literal["full", "hash_only"] = "full"


@dataclass(frozen=True)
class ToolEvent:
    call_id: str
    name: str
    arguments: str
    result: ToolResult


@dataclass(frozen=True)
class ToolAnalysisResult:
    analysis: ScoredResult
    exchanges: tuple[Exchange, ...]
    tools: tuple[ToolEvent, ...]
    failure: str | None
    elapsed_ms: int
    request_hash: str
    schema_version: Literal[5] = 5
    kind: Literal["tool_analysis_result"] = "tool_analysis_result"
    review: Literal["needs_review"] = "needs_review"
    official_release: Literal[False] = False
    mathematical_verification: Literal["not_established"] = "not_established"
    note: str = (
        "Tool stdout is untrusted computation of model-selected code, not verification "
        "of student claims. Levels remain hypotheses; points, if present, are synthetic. "
        "Nested analysis is a pre-scoring legacy snapshot. No source references."
    )


def validate_tool_request(value: ToolRequest, *, context: str | None = None) -> ToolRequest:
    if type(value) is not ToolRequest or value.schema_version != 5:
        raise InvalidContract()
    base = validate_request(value.request)
    if (
        isinstance(base, Rejected)
        or not isinstance(base.plan, ModelPlan)
        or base.plan.model.prompt_version
        != (FILE_TOOL_PROMPT if context is not None else PROMPT_VERSION)
        or type(value.tools_enabled) is not bool
        or type(value.budget) is not ToolBudget
    ):
        raise InvalidContract()
    validate_tool_budget(value.budget)
    canonical_json(to_wire(value))
    return value


def validate_tool_budget(budget: ToolBudget, *, max_timeout_ms: int = 120000) -> None:
    bounds = {
        "max_rounds": (1, 8),
        "max_tool_calls": (0, 16),
        "max_output_tokens_total": (1, 32768),
        "timeout_ms": (1, max_timeout_ms),
        "tool_timeout_ms": (1, 30000),
        "trace_bytes": (1024, 524288),
    }
    for key, (low, high) in bounds.items():
        item = getattr(budget, key)
        if type(item) is not int or not low <= item <= high:
            raise InvalidContract()


def decode_tool_request(source: str) -> ToolRequest:
    value = load_json(source)
    if (
        type(value) is not dict
        or set(value) != {"schema_version", "request", "budget", "tools_enabled"}
        or type(value["budget"]) is not dict
    ):
        raise InvalidContract()
    b = value["budget"]
    if set(b) != set(ToolBudget.__dataclass_fields__) or value["schema_version"] != 5:
        raise InvalidContract()
    # Construction deliberately does not coerce. The same validator covers API and CLI.
    return validate_tool_request(
        ToolRequest(
            request_from_wire(value["request"]),
            ToolBudget(**cast(dict[str, int], b)),
            cast(bool, value["tools_enabled"]),
        )
    )


def _candidate(
    content: object,
    request: EvaluationRequest,
    producer: Producer,
    *,
    allow_omitted_resolved_reason: bool = False,
) -> Candidate:
    if type(content) is not str:
        raise InvalidContract()
    value = load_json(content)
    if (
        type(value) is not dict
        or set(value) != {"decisions"}
        or type(value["decisions"]) is not list
    ):
        raise InvalidContract()
    decisions: list[JSONValue] = []
    required = {"criterion_id", "level_id", "rationale"}
    for d in value["decisions"]:
        if type(d) is not dict:
            raise InvalidContract()
        if allow_omitted_resolved_reason and set(d) == required and type(d["level_id"]) is str:
            d = {**d, "unresolved_reason": None}
        if set(d) != required | {"unresolved_reason"}:
            raise InvalidContract()
        decisions.append({**d, "evidence_ids": []})
    return candidate_from_wire({"findings": [], "decisions": decisions}, request, producer)


def _wire_size(value: object) -> int:
    return len(canonical_json(to_wire(value)).encode("utf-8"))


def _result_text(result: object) -> str:
    if (
        type(result) is not ToolResult
        or type(result.status) is not str
        or result.status
        not in {
            "ok",
            "invalid_arguments",
            "missing_dependency",
            "execution_error",
            "timeout",
            "output_limit",
            "unavailable",
            "invalid_output",
            "resource_limit",
        }
        or type(result.stdout) is not str
        or type(result.stderr) is not str
        or type(result.runtime) is not str
        or not result.runtime
        or type(result.elapsed_ms) is not int
        or result.elapsed_ms < 0
        or (result.exit_code is not None and type(result.exit_code) is not int)
    ):
        raise InvalidContract()
    result_text = canonical_json(to_wire(result))
    if len(result_text.encode("utf-8")) > MAX_TOOL_RESULT_BYTES:
        raise InvalidContract()
    return result_text


def _tokens(envelope: dict[str, object], name: str) -> int | None:
    usage = envelope.get("usage")
    value = usage.get(name) if type(usage) is dict else None
    return value if type(value) is int and 0 <= value <= 1000000 else None


def _dialogue_start(
    config: ToolRequest, available: tuple[Tool, ...], context: str | None
) -> tuple[list[JSONValue], list[JSONValue]]:
    messages: list[JSONValue] = [
        {
            "role": "system",
            "content": INSTRUCTIONS + (CONTEXT_INSTRUCTIONS if context is not None else ""),
        },
        {"role": "user", "content": canonical_json(to_wire(config))},
    ]
    if context is not None:
        messages.append({"role": "user", "content": context})
    return messages, tool_definitions(available if config.tools_enabled else ())


def tool_definitions(available: tuple[Tool, ...]) -> list[JSONValue]:
    return [
        {
            "type": "function",
            "function": {"name": t.name, "description": t.description, "parameters": t.parameters},
        }
        for t in available
    ]


@dataclass(frozen=True)
class TerminalOutput:
    """A native function whose arguments are the final stage result."""

    name: str
    description: str
    parameters: JSONValue

    def definition(self) -> JSONValue:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


def _dialogue_payload(
    plan: ModelPlan,
    messages: list[JSONValue],
    definitions: list[JSONValue],
    allowance: int,
    *,
    terminal: TerminalOutput | None = None,
    response_format: JSONValue = None,
) -> bytes:
    body: dict[str, JSONValue] = {
        "model": plan.model.model,
        "messages": messages,
        "stream": False,
        "n": 1,
        "max_completion_tokens": allowance,
    }
    if terminal is not None:
        body.update({"tools": [*definitions, terminal.definition()], "tool_choice": "required"})
    elif definitions:
        body.update({"tools": definitions, "tool_choice": "auto"})
    else:
        body["response_format"] = response_format or {"type": "json_object"}
    return canonical_json(body).encode("utf-8")


def _tool_allowance(plan: ModelPlan, tokens_left: int, rounds_left: int) -> int:
    return min(plan.model.max_output_tokens, tokens_left, max(1, tokens_left // rounds_left))


_TRACE_BASE_BYTES = len(canonical_json({"exchanges": [], "tools": []}).encode("utf-8"))


def initial_tool_payload_fits(
    config: ToolRequest, tools: tuple[Tool, ...], *, context: str
) -> bool:
    """Preflight common input before starting a file batch."""
    plan, budget = config.request.plan, config.budget
    assert isinstance(plan, ModelPlan)
    messages, definitions = _dialogue_start(config, tools, context)
    return _initial_payload_fits(plan, budget, messages, definitions)


def dialogue_input_fits(
    plan: ModelPlan,
    budget: ToolBudget,
    messages: list[JSONValue],
    tools: tuple[Tool, ...],
    *,
    terminal: TerminalOutput | None = None,
    response_format: JSONValue = None,
) -> bool:
    return _initial_payload_fits(
        plan,
        budget,
        messages,
        tool_definitions(tools),
        terminal=terminal,
        response_format=response_format,
    )


def _initial_payload_fits(
    plan: ModelPlan,
    budget: ToolBudget,
    messages: list[JSONValue],
    definitions: list[JSONValue],
    *,
    terminal: TerminalOutput | None = None,
    response_format: JSONValue = None,
) -> bool:
    if terminal is not None and (budget.max_rounds == 1 or budget.max_tool_calls == 0):
        definitions = []
    size = len(
        _dialogue_payload(
            plan,
            messages,
            definitions,
            _tool_allowance(plan, budget.max_output_tokens_total, budget.max_rounds),
            terminal=terminal,
            response_format=response_format,
        )
    )
    return (
        size <= plan.model.max_input_bytes
        and _TRACE_BASE_BYTES + max(size, 1024) <= budget.trace_bytes
    )


def _tool_batch(
    calls: list[object],
    tools: dict[str, Tool],
    terminal_name: str | None,
    used_ids: set[str],
    *,
    gemini_history: bool = False,
) -> list[tuple[str, str, str, JSONValue]]:
    # Validate the whole batch before effects; duplicate/missing IDs are fatal.
    batch: list[tuple[str, str, str, JSONValue]] = []
    for call in calls:
        if type(call) is not dict:
            raise InvalidContract()
        fields = {"id", "type", "function"}
        if gemini_history and "extra_content" in call:
            extra = call["extra_content"]
            if (
                type(extra) is not dict
                or set(extra) != {"google"}
                or type(google := extra["google"]) is not dict
                or set(google) != {"thought_signature"}
                or type(google["thought_signature"]) is not str
                or not google["thought_signature"]
            ):
                raise InvalidContract()
            fields.add("extra_content")
        if set(call) != fields:
            raise InvalidContract()
        cid, func = call["id"], call["function"]
        if (
            type(cid) is not str
            or re.fullmatch(r"[A-Za-z0-9_-]{1,128}", cid) is None
            or cid in used_ids
            or call["type"] != "function"
            or type(func) is not dict
            or set(func) != {"name", "arguments"}
            or type(func["name"]) is not str
            or (func["name"] != terminal_name and func["name"] not in tools)
            or type(func["arguments"]) is not str
        ):
            raise InvalidContract()
        args = load_json(func["arguments"])
        used_ids.add(cid)
        batch.append((cid, func["name"], func["arguments"], args))
    return batch


@dataclass
class Dialogue:
    """One bounded model/tool conversation with a caller-provided final-content contract."""

    provider: TextProvider
    available: tuple[Tool, ...]
    exchanges: list[Exchange] = field(default_factory=list)
    events: list[ToolEvent] = field(default_factory=list)
    failure: str | None = None
    origin: AnalysisOrigin = field(default_factory=AnalysisOrigin)
    requested_tokens: int = 0
    first_payload_hash: str = field(default_factory=lambda: bytes_hash(b""))

    def run(
        self,
        plan: ModelPlan,
        budget: ToolBudget,
        messages: list[JSONValue],
        parse_final: Callable[[object], Final],
        *,
        deadline: float | None = None,
        stop_on_tool_failure: bool = False,
        record_tool: Callable[[ToolEvent], None] | None = None,
        terminal: TerminalOutput | None = None,
        reserve_final_round: bool = False,
        exchange_timeout_ms: int | None = None,
        recover_execution_errors: bool = False,
        response_format: JSONValue = None,
    ) -> tuple[Final | None, FailureCode | None]:
        definitions = tool_definitions(self.available)
        gemini_history = reserve_final_round and plan.model.provider == "gemini"
        tools = {tool.name: tool for tool in self.available}
        terminal_name = terminal.name if terminal is not None else None
        if terminal_name in tools:
            raise InvalidContract("/tools/name")
        local_deadline = time.monotonic() + budget.timeout_ms / 1000
        deadline = min(deadline, local_deadline) if deadline is not None else local_deadline
        used_ids: set[str] = set()
        final: Final | None = None
        code: FailureCode | None = None
        tool_failed = False
        # Size of the complete serialized trace object, including array separators.
        trace_size = _TRACE_BASE_BYTES
        for round_index in range(budget.max_rounds):
            remaining = int((deadline - time.monotonic()) * 1000)
            tokens_left = budget.max_output_tokens_total - self.requested_tokens
            rounds_left = budget.max_rounds - round_index
            # Deterministic fair allocation, not usage-based credit or adaptive scheduling.
            # Reserve every requested token even when usage is absent/false/zero.
            allowance = _tool_allowance(plan, tokens_left, rounds_left)
            if remaining <= 0 or allowance <= 0:
                self.failure, code = "dialogue_budget", "timeout"
                break
            math_available = (terminal is None and not reserve_final_round) or (
                rounds_left > 1
                and tokens_left > allowance
                and len(self.events) < budget.max_tool_calls
            )
            try:
                payload = _dialogue_payload(
                    plan,
                    messages,
                    definitions if math_available else [],
                    allowance,
                    terminal=terminal,
                    response_format=response_format,
                )
            except InvalidContract:
                self.failure, code = "context_or_trace_budget", "adapter_error"
                break
            if not self.exchanges:
                self.first_payload_hash = bytes_hash(payload)
            if (
                len(payload) > plan.model.max_input_bytes
                or trace_size + max(len(payload), 1024) + bool(self.exchanges) > budget.trace_bytes
            ):
                self.failure, code = "context_or_trace_budget", "adapter_error"
                break
            # Encoding may consume the last part of the deadline.
            remaining = int((deadline - time.monotonic()) * 1000)
            if remaining <= 0:
                self.failure, code = "dialogue_timeout", "timeout"
                break
            self.requested_tokens += allowance  # conservative reservation, even if usage absent
            started = time.monotonic()
            raw: bytes | None = None
            envelope: dict[str, object] = {}
            message: dict[str, object] = {}
            finish: object = None
            try:
                raw = self.provider.complete(
                    payload, timeout_ms=min(remaining, exchange_timeout_ms or plan.timeout_ms)
                )
                if type(raw) is not bytes or len(raw) > 131072:
                    raw = None
                    raise InvalidContract()
                parsed = _provider_envelope(raw)
                allowed_models = {plan.model.model}
                if gemini_history:
                    allowed_models.add("models/" + plan.model.model)
                if type(parsed) is not dict or parsed.get("model") not in tuple(allowed_models):
                    raise InvalidContract()
                envelope = parsed
                choices = envelope.get("choices")
                if type(choices) is not list or len(choices) != 1 or type(choices[0]) is not dict:
                    raise InvalidContract()
                finish, msg = choices[0].get("finish_reason"), choices[0].get("message")
                if (
                    type(msg) is not dict
                    or msg.get("role") != "assistant"
                    or msg.get("refusal") is not None
                    or msg.get("function_call") is not None
                ):
                    raise InvalidContract()
                message = msg
            except TimeoutError:
                self.failure, code = "provider_timeout", "timeout"
            except AdapterError:
                self.failure, code = "provider_error", "adapter_error"
            except (InvalidContract, UnicodeError, RecursionError):
                self.failure, code = "malformed_reply", "malformed_reply"
            self.origin = origin_of(self.provider)
            # Preserve original bytes as UTF-8 where possible, including malformed JSON.
            text: str | None = None
            if raw is not None:
                try:
                    text = raw.decode("utf-8", errors="strict")
                except UnicodeError:
                    self.failure, code = "malformed_utf8", "malformed_reply"
            exchange = Exchange(
                payload.decode("utf-8"),
                text,
                bytes_hash(payload),
                bytes_hash(raw) if raw is not None else None,
                int((time.monotonic() - started) * 1000),
                _tokens(envelope, "prompt_tokens"),
                _tokens(envelope, "completion_tokens"),
                self.origin,
            )
            try:
                size = _wire_size(exchange)
            except InvalidContract:
                size = budget.trace_bytes + 1
            if trace_size + size + bool(self.exchanges) > budget.trace_bytes:
                self.failure, code = "trace_budget", "adapter_error"
                exchange = replace(exchange, payload="", response=None, capture="hash_only")
            trace_size += _wire_size(exchange) + bool(self.exchanges)
            self.exchanges.append(exchange)
            reported = exchange.completion_tokens
            if reported is not None and reported > allowance:
                self.failure, code = "provider_token_budget_violation", "adapter_error"
            if code is not None:
                break
            if time.monotonic() >= deadline:
                self.failure, code = "dialogue_timeout", "timeout"
                break
            try:
                batch: list[tuple[str, str, str, JSONValue]] = []
                if terminal is None and finish == "stop" and message.get("tool_calls") is None:
                    final = parse_final(message.get("content"))
                else:
                    calls = message.get("tool_calls")
                    if (
                        finish != "tool_calls"
                        or type(calls) is not list
                        or not calls
                        or len(calls) > max(1, budget.max_tool_calls - len(self.events))
                    ):
                        raise InvalidContract()
                    batch = _tool_batch(
                        calls,
                        tools if math_available else {},
                        terminal_name,
                        used_ids,
                        gemini_history=gemini_history,
                    )
                    if any(name == terminal_name for _, name, _, _ in batch):
                        if len(batch) != 1 or message.get("content") not in (None, ""):
                            raise InvalidContract()
                        final = parse_final(batch[0][2])
                if final is not None:
                    if time.monotonic() >= deadline:
                        final = None
                        self.failure, code = "dialogue_timeout", "timeout"
                    elif tool_failed:
                        final = None
                        self.failure, code = "tool_failure_during_dialogue", "adapter_error"
                    break
                if not batch or len(batch) + len(self.events) > budget.max_tool_calls:
                    raise InvalidContract()
                # Do not execute a tool if no subsequent model exchange is affordable.
                if rounds_left == 1 or self.requested_tokens >= budget.max_output_tokens_total:
                    self.failure, code = "no_final_within_budget", "adapter_error"
                    break
                # Retain assistant tool_calls/content/reasoning as returned, not a summary.
                canonical_message = load_json(
                    json.dumps(message, ensure_ascii=False, allow_nan=False)
                )
                messages.append(canonical_message)
                for cid, name, arguments, args in batch:
                    # Reserve a FULL maximum-size valid result before the side effect.
                    # An invalid/oversized result keeps this bounded failure receipt.
                    receipt = ToolEvent(
                        cid,
                        name,
                        arguments,
                        ToolResult(
                            "invalid_output",
                            "",
                            "No valid tool completion recorded",
                            None,
                            name,
                            0,
                        ),
                    )
                    receipt_size = _wire_size(receipt)
                    reservation = receipt_size - _wire_size(receipt.result) + MAX_TOOL_RESULT_BYTES
                    if trace_size + bool(self.events) + reservation > budget.trace_bytes:
                        self.failure, code = "trace_budget", "adapter_error"
                        break
                    remaining = int((deadline - time.monotonic()) * 1000)
                    if remaining <= 0:
                        self.failure, code = "dialogue_timeout", "timeout"
                        break
                    trace_size += receipt_size + bool(self.events)
                    self.events.append(receipt)
                    try:
                        result = tools[name].execute(
                            args, timeout_ms=min(remaining, budget.tool_timeout_ms)
                        )
                    except TimeoutError:
                        result = ToolResult("timeout", "", "", None, name, 0)
                    except AdapterError:
                        result = ToolResult("unavailable", "", "", None, name, 0)
                    try:
                        result_text = _result_text(result)
                    except (InvalidContract, UnicodeError, RecursionError):
                        if record_tool is not None:
                            record_tool(receipt)
                        raise
                    event = ToolEvent(cid, name, arguments, result)
                    if record_tool is not None:
                        record_tool(event)
                    trace_size += _wire_size(event) - receipt_size
                    self.events[-1] = event
                    tool_failed |= result.status != "ok" and not (
                        recover_execution_errors and result.status == "execution_error"
                    )
                    if time.monotonic() >= deadline:
                        self.failure, code = "dialogue_timeout", "timeout"
                        break
                    if tool_failed and stop_on_tool_failure:
                        self.failure, code = "tool_failure_during_dialogue", "adapter_error"
                        break
                    tool_message: dict[str, JSONValue] = {
                        "role": "tool",
                        "tool_call_id": cid,
                        "content": result_text,
                    }
                    if gemini_history:
                        tool_message["name"] = name
                    messages.append(tool_message)
            except (InvalidContract, UnicodeError, RecursionError):
                self.failure, code = "invalid_tool_call_or_final", "malformed_reply"
                break
            if code is not None:
                break
        if final is None and code is None:
            self.failure, code = "no_final_within_budget", "adapter_error"
        return final, code


def model_outcome(
    plan: ModelPlan,
    dialogue: Dialogue,
    candidate: Candidate | None,
    code: FailureCode | None,
    *,
    final_prompt: bool = False,
) -> ModelOutcome:
    exchanges = dialogue.exchanges
    return ModelOutcome(
        candidate,
        code,
        ModelTraceProducer(
            "model",
            dialogue.provider.id,
            plan.model.model,
            hash_json(to_wire(candidate)) if candidate is not None else None,
            exchanges[-1].payload_hash
            if final_prompt and exchanges
            else dialogue.first_payload_hash,
            exchanges[-1].response_hash if exchanges else None,
            plan.model.prompt_version,
        ),
    )


@dataclass
class _ToolEvaluator:
    config: ToolRequest
    dialogue: Dialogue
    context: str | None

    @property
    def producer(self) -> Producer:
        plan = self.config.request.plan
        assert isinstance(plan, ModelPlan)
        return Producer("model", self.dialogue.provider.id, plan.model.model)

    @property
    def origin(self) -> AnalysisOrigin:
        return self.dialogue.origin

    def __call__(self, request: EvaluationRequest) -> ModelOutcome:
        plan = request.plan
        assert isinstance(plan, ModelPlan)
        candidate, code = self.dialogue.run(
            plan,
            self.config.budget,
            _dialogue_start(self.config, (), self.context)[0],
            lambda content: _candidate(content, request, self.producer),
        )
        return model_outcome(plan, self.dialogue, candidate, code)


def evaluate_tools(
    config: ToolRequest,
    *,
    provider: TextProvider,
    tools: tuple[Tool, ...] = (),
    demo_rubric: DemoRubric | None = None,
    context: str | None = None,
) -> ToolAnalysisResult:
    """Same Core validation and Decimal mapping; tools are trusted explicit injection.

    Invalid API configuration raises InvalidContract before provider/tool effects.
    Operational failures produce an unscored needs_review result, never student zero.
    """
    validate_tool_request(config, context=context)
    assert isinstance(config.request.plan, ModelPlan)
    if provider.id != config.request.plan.model.provider:
        raise InvalidContract()
    if type(tools) is not tuple or len(tools) > 8:
        raise InvalidContract()
    names: set[str] = set()
    for tool in tools:
        if (
            not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tool.name)
            or tool.name in names
            or not tool.description
        ):
            raise InvalidContract()
        names.add(tool.name)
        canonical_json(tool.parameters)
    dialogue = Dialogue(provider, tools if config.tools_enabled else ())
    evaluator = _ToolEvaluator(config, dialogue, context)
    started = time.monotonic()
    analysis = evaluate_scored(config.request, evaluator=evaluator, demo_rubric=demo_rubric)
    return ToolAnalysisResult(
        analysis,
        tuple(dialogue.exchanges),
        tuple(dialogue.events),
        dialogue.failure,
        int((time.monotonic() - started) * 1000),
        hash_json(to_wire(config)),
    )
