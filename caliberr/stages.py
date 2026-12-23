"""Linear file-grading strategies with a single bounded conversation per stage."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Literal, cast

from .codec import (
    InvalidContract,
    JSONValue,
    _array,
    _obj,
    canonical_json,
    hash_json,
    to_wire,
)
from .criterion_checks import (
    CHECK_CONTRACT,
    CHECK_GRADING_PROMPT,
    CriterionPython,
    check_candidate,
    check_response_format,
)
from .direct import TextProvider, bytes_hash
from .models import (
    Candidate,
    EvaluationFailure,
    EvaluationRequest,
    ModelOutcome,
    ModelPlan,
    Producer,
)
from .provenance import AnalysisOrigin
from .scoring import ScoredResult
from .stage_definitions import (
    CONTENT_GRADING_VERSIONS,
    CRITERION_ANALYSIS_PROMPT,
    CRITERION_GRADING_PROMPT,
    LEGACY_GRADING_PROMPT,
    RECOVERABLE_GRADING_PROMPT,
    STAGE_DEFINITIONS,
    SUBMIT_EVALUATION,
    criterion_analysis,
    criterion_response_format,
    stage_prompt,
)
from .stage_definitions import GRADING_PROMPT as GRADING_PROMPT
from .stage_definitions import StageKind as StageKind
from .tool_analysis import (
    Dialogue,
    Exchange,
    ToolBudget,
    ToolEvent,
    dialogue_input_fits,
    model_outcome,
    validate_tool_budget,
)
from .tool_contracts import Tool

MAX_STAGE_HANDOFF_BYTES = 65536


@dataclass(frozen=True)
class Stage:
    kind: StageKind
    tools: bool
    prompt_version: str
    budget: ToolBudget


@dataclass(frozen=True)
class StagePlan:
    stages: tuple[Stage, ...]
    budget: ToolBudget
    recover_execution_errors: bool | None = None


def stage_plan(
    value: JSONValue,
    budget: ToolBudget,
    *,
    grading_version: str = GRADING_PROMPT,
    recover_execution_errors: bool | None = None,
) -> StagePlan:
    """Reserve each stage's full capacity up front. No transfer or usage refunds."""
    validate_tool_budget(budget, max_timeout_ms=600000)
    selected: dict[StageKind, bool] = {}
    order = tuple(STAGE_DEFINITIONS)
    previous = -1
    for item in _array(value, "/stages", minimum=1, maximum=len(order)):
        spec = _obj(item, "/stages", "kind tools")
        kind = spec["kind"]
        if kind not in order or type(spec["tools"]) is not bool:
            raise InvalidContract("/stages")
        kind = cast(StageKind, kind)
        position = order.index(kind)
        if position <= previous:
            raise InvalidContract("/stages")
        if spec["tools"] and not STAGE_DEFINITIONS[kind].allows_tools:
            raise InvalidContract("/stages/tools")
        selected[kind] = spec["tools"]
        previous = position
    if not selected or next(reversed(selected)) != "grading":
        raise InvalidContract("/stages")
    count = len(selected)
    enabled = sum(selected.values())
    if budget.max_rounds < count + enabled or budget.max_tool_calls < enabled:
        raise InvalidContract("/tool_budget")
    if budget.max_output_tokens_total < count + enabled or budget.timeout_ms < count:
        raise InvalidContract("/tool_budget")

    # Divide optional tool rounds among tool-enabled stages. Reserve at least
    # one token per allocated round, leaving capacity for every final response.
    allocated_rounds = min(budget.max_rounds, budget.max_output_tokens_total) if enabled else count
    spare_rounds = allocated_rounds - count
    tokens_remaining = budget.max_output_tokens_total
    rounds_remaining = allocated_rounds
    time_remaining = budget.timeout_ms
    tool_calls = budget.max_tool_calls
    stages = []
    for i, (kind, uses_tools) in enumerate(selected.items()):
        rounds, calls = 1, 0
        if uses_tools:
            extra = spare_rounds // enabled
            calls = tool_calls // enabled
            rounds += extra
            spare_rounds -= extra
            tool_calls -= calls
            enabled -= 1
        tokens = tokens_remaining * rounds // rounds_remaining
        tokens_remaining -= tokens
        rounds_remaining -= rounds
        timeout = time_remaining // (count - i)
        time_remaining -= timeout
        limit = ToolBudget(
            rounds,
            calls,
            tokens,
            timeout,
            budget.tool_timeout_ms,
            budget.trace_bytes,
        )
        version = STAGE_DEFINITIONS[kind].version
        if kind == "grading":
            version = grading_version
        elif kind == "analysis" and grading_version == CRITERION_GRADING_PROMPT:
            version = CRITERION_ANALYSIS_PROMPT
        elif grading_version == LEGACY_GRADING_PROMPT:
            version = f"file-{kind}-1"
        stages.append(Stage(kind, uses_tools, version, limit))
    if grading_version == CRITERION_GRADING_PROMPT and (
        "analysis" not in selected
        or selected["grading"]
        or any(stage.budget.max_tool_calls > 1 for stage in stages)
    ):
        raise InvalidContract("/stages")
    if grading_version == CHECK_GRADING_PROMPT and (
        selected != {"grading": True}
        or budget.max_tool_calls > 2
        or budget.max_rounds > 3
        or recover_execution_errors is False
    ):
        raise InvalidContract("/stages")
    return StagePlan(tuple(stages), budget, recover_execution_errors)


def _prompt(stage: Stage) -> str:
    return stage_prompt(stage.kind, stage.tools, stage.prompt_version)


def _messages(
    request: EvaluationRequest, context: str, stage: Stage, handoff: list[JSONValue]
) -> list[JSONValue]:
    messages: list[JSONValue] = [
        {"role": "system", "content": _prompt(stage)},
        {"role": "user", "content": canonical_json(to_wire(request))},
        {"role": "user", "content": context},
    ]
    messages.extend({"role": "user", "content": canonical_json(data)} for data in handoff)
    return messages


def stage_tools(
    stage: Stage, request: EvaluationRequest, tools: tuple[Tool, ...]
) -> tuple[Tool, ...]:
    if not stage.tools:
        return ()
    if stage.prompt_version != CHECK_GRADING_PROMPT:
        return tools
    if len(tools) != 1 or tools[0].name != "python_execute":
        raise InvalidContract("/stages/tools")
    return (CriterionPython(tools[0], tuple(item.id for item in request.bundle.criteria), 16384),)


def stage_inputs_fit(
    request: EvaluationRequest, context: str, strategy: StagePlan, tools: tuple[Tool, ...]
) -> bool:
    plan = request.plan
    assert isinstance(plan, ModelPlan)
    return all(
        dialogue_input_fits(
            plan,
            stage.budget,
            _messages(request, context, stage, []),
            stage_tools(stage, request, tools),
            terminal=SUBMIT_EVALUATION if stage.prompt_version == GRADING_PROMPT else None,
            response_format=(
                check_response_format(request)
                if stage.prompt_version == CHECK_GRADING_PROMPT
                else criterion_response_format(stage.kind, request)
                if strategy.stages[-1].prompt_version == CRITERION_GRADING_PROMPT
                else None
            ),
        )
        for stage in strategy.stages
    )


@dataclass(frozen=True)
class StageRun:
    kind: StageKind
    prompt_version: str
    elapsed_ms: int
    requested_output_tokens: int
    exchanges: tuple[Exchange, ...]
    tools: tuple[ToolEvent, ...]
    observations_json: str | None
    failure: str | None


@dataclass(frozen=True)
class StagedResult:
    analysis: ScoredResult
    stages: tuple[StageRun, ...]
    failure: str | None
    kind: Literal["staged_result"] = "staged_result"


class StageEvaluator:
    """Core adapter. Only the final stage can return a Candidate to Core."""

    def __init__(
        self,
        strategy: StagePlan,
        context: str,
        provider_id: str,
        provider_for_stage: Callable[[StageKind], TextProvider],
        tools: tuple[Tool, ...],
        model: ModelPlan,
        *,
        record_tool: Callable[[StageKind, ToolEvent], None] | None = None,
        execution_timeouts_ms: tuple[int, int] | None = None,
    ) -> None:
        self.strategy = strategy
        self.context = context
        self.provider_for_stage = provider_for_stage
        self.tools = tools
        self.record_tool = record_tool
        self.execution_timeouts_ms = execution_timeouts_ms
        self.producer = Producer("model", provider_id, model.model.model)
        self.origin = AnalysisOrigin()
        self.runs: list[StageRun] = []
        self.failure: str | None = None

    def __call__(self, request: EvaluationRequest) -> ModelOutcome | EvaluationFailure:
        plan = request.plan
        assert isinstance(plan, ModelPlan)
        if not stage_inputs_fit(request, self.context, self.strategy, self.tools):
            self.failure = "stage_input_budget"
            return EvaluationFailure("adapter_error")
        total_timeout, exchange_timeout = self.execution_timeouts_ms or (
            self.strategy.budget.timeout_ms,
            plan.timeout_ms,
        )
        deadline = time.monotonic() + total_timeout / 1000
        handoff: list[JSONValue] = []
        criterion_pipeline = self.strategy.stages[-1].prompt_version == CRITERION_GRADING_PROMPT
        for stage in self.strategy.stages:
            started = time.monotonic()
            provider = self.provider_for_stage(stage.kind)
            dialogue = Dialogue(provider, stage_tools(stage, request, self.tools))
            parser = STAGE_DEFINITIONS[stage.kind].parse

            def save_event(event: ToolEvent) -> None:
                if self.record_tool is not None:
                    self.record_tool(stage.kind, event)

            def parse(content: object) -> "JSONValue | Candidate":
                if stage.prompt_version == CRITERION_ANALYSIS_PROMPT:
                    return criterion_analysis(content, request, tuple(dialogue.events))
                if stage.prompt_version == CHECK_GRADING_PROMPT:
                    return check_candidate(content, request, self.producer, dialogue.events)
                return parser(content, request, self.producer)

            result, code = dialogue.run(
                plan,
                replace(stage.budget, timeout_ms=total_timeout)
                if self.execution_timeouts_ms
                else stage.budget,
                _messages(request, self.context, stage, handoff),
                parse,
                deadline=(
                    deadline
                    if self.execution_timeouts_ms
                    else min(deadline, started + stage.budget.timeout_ms / 1000)
                ),
                stop_on_tool_failure=True,
                record_tool=save_event,
                terminal=SUBMIT_EVALUATION if stage.prompt_version == GRADING_PROMPT else None,
                reserve_final_round=(
                    criterion_pipeline or stage.prompt_version in CONTENT_GRADING_VERSIONS
                ),
                response_format=(
                    check_response_format(request)
                    if stage.prompt_version == CHECK_GRADING_PROMPT
                    else criterion_response_format(stage.kind, request)
                    if criterion_pipeline
                    else None
                ),
                recover_execution_errors=(
                    stage.prompt_version in (RECOVERABLE_GRADING_PROMPT, CHECK_GRADING_PROMPT)
                    if self.strategy.recover_execution_errors is None
                    else self.strategy.recover_execution_errors
                ),
                exchange_timeout_ms=exchange_timeout,
            )
            self.origin = dialogue.origin
            candidate = result if isinstance(result, Candidate) else None
            notes = None
            if result is not None and candidate is None:
                notes = canonical_json(cast(JSONValue, result))
                identity: dict[str, JSONValue] = {
                    "source_stage": stage.kind,
                    "prompt_version": stage.prompt_version,
                    "submission_hash": request.submission.hash,
                    "context_hash": plan.id,
                }
                handoff.append(
                    {
                        **identity,
                        "kind": "prior_model_observations",
                        "authority": "unverified_model_data",
                        "response_hash": dialogue.exchanges[-1].response_hash,
                        "origin": to_wire(dialogue.origin),
                        "observations": cast(JSONValue, result),
                    }
                )
                if dialogue.events:
                    handoff.append(
                        {
                            **identity,
                            "kind": "prior_tool_actions",
                            "authority": "untrusted_tool_data",
                            "actions": to_wire(tuple(dialogue.events)),
                        }
                    )
                try:
                    if len(canonical_json(handoff).encode("utf-8")) > MAX_STAGE_HANDOFF_BYTES:
                        raise InvalidContract("/stage/handoff")
                except InvalidContract:
                    dialogue.failure, code = "stage_handoff_budget", "adapter_error"
            self.runs.append(
                StageRun(
                    stage.kind,
                    stage.prompt_version,
                    int((time.monotonic() - started) * 1000),
                    dialogue.requested_tokens,
                    tuple(dialogue.exchanges),
                    tuple(dialogue.events),
                    notes,
                    dialogue.failure,
                )
            )
            if code is not None:
                self.failure = f"{stage.kind}:{dialogue.failure}"
                if stage.kind != "grading":
                    # The preliminary reply is audited as preliminary, never as a grading reply.
                    return EvaluationFailure(code)
                return model_outcome(plan, dialogue, None, code, final_prompt=True)
            if candidate is not None:
                return model_outcome(plan, dialogue, candidate, None, final_prompt=True)
        raise AssertionError("A validated strategy ends with grading")


def stage_plan_artifact(strategy: StagePlan) -> dict[str, JSONValue]:
    plan: dict[str, JSONValue] = {
        "schema_version": 1,
        **cast(dict[str, JSONValue], to_wire(strategy)),
        "prompt_hashes": {
            stage.kind: bytes_hash(_prompt(stage).encode()) for stage in strategy.stages
        },
    }
    recover = plan.pop("recover_execution_errors")
    version = strategy.stages[-1].prompt_version
    if recover is not None:
        plan["recover_execution_errors"] = recover
    if version == CHECK_GRADING_PROMPT:
        plan["check_contract"] = CHECK_CONTRACT
    if version == GRADING_PROMPT:
        plan["terminal_output"] = SUBMIT_EVALUATION.definition()
    return {**plan, "hash": hash_json(plan)}
