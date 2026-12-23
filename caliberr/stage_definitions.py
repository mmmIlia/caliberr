"""Contracts and packaged prompt composition for known model stages."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from ._prompts import prompt_text
from .codec import InvalidContract, JSONValue, _array, _obj, load_json
from .criterion_checks import CHECK_GRADING_PROMPT
from .models import Candidate, EvaluationRequest, ModelPlan, Producer
from .tool_analysis import TerminalOutput, ToolEvent, _candidate

LEGACY_GRADING_PROMPT = "file-grading-1"
CONTENT_GRADING_PROMPT = "file-grading-2"
GRADING_PROMPT = "file-grading-3"
STRICT_CONTENT_GRADING_PROMPT = "file-grading-4"
RECOVERABLE_GRADING_PROMPT = "file-grading-5"
SESSION_GRADING_PROMPT = "file-grading-6"
CRITERION_GRADING_PROMPT = "file-grading-7"
RUBRIC_GRADING_PROMPT = "file-grading-8"
CRITERION_ANALYSIS_PROMPT = "file-analysis-3"
CONTENT_GRADING_VERSIONS = (
    STRICT_CONTENT_GRADING_PROMPT,
    RECOVERABLE_GRADING_PROMPT,
    SESSION_GRADING_PROMPT,
    CRITERION_GRADING_PROMPT,
    RUBRIC_GRADING_PROMPT,
    CHECK_GRADING_PROMPT,
)
StageKind = Literal["decompose", "analysis", "grading"]
MAX_STAGE_OUTPUT_BYTES = 8192

_COMMON = prompt_text("stage-common-1")
_MATHEMATICAL_REVIEW = prompt_text("stage-review-1")
_LEGACY_TOOLS = prompt_text("stage-tools-1")
_JSON = prompt_text("stage-json-2")
_TOOLS = prompt_text("stage-tools-2")
_GRADING_TERMINAL = prompt_text("file-grading-3")
_MATH_TOOLS = prompt_text("stage-math-tools-3")

SUBMIT_EVALUATION = TerminalOutput(
    "submit_evaluation",
    "Submit the final evaluation as criterion decisions. This ends grading.",
    {
        "type": "object",
        "properties": {
            "decisions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "criterion_id": {"type": "string"},
                        "level_id": {"type": ["string", "null"]},
                        "rationale": {"type": "string"},
                        "unresolved_reason": {"type": ["string", "null"]},
                    },
                    "required": ["criterion_id", "level_id", "rationale", "unresolved_reason"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["decisions"],
        "additionalProperties": False,
    },
)


_CRITERION_VERDICTS = ("supported", "contradicted", "insufficient", "not_applicable")


def _response_schema(name: str, properties: dict[str, JSONValue]) -> JSONValue:
    return {
        "type": "json_schema",
        "json_schema": {
            "name": name,
            "strict": True,
            "schema": {
                "type": "object",
                "properties": properties,
                "required": list(properties),
                "additionalProperties": False,
            },
        },
    }


_CRITERION_CHECK_SCHEMA: dict[str, JSONValue] = {
    "claim": {"type": "string"},
    "explanation": {"type": "string"},
    "verdict": {"type": "string", "enum": list(_CRITERION_VERDICTS)},
    "tool_call": {"type": ["integer", "null"]},
}


def criterion_analysis(
    content: object, request: EvaluationRequest, tools: tuple[ToolEvent, ...]
) -> JSONValue:
    if type(content) is not str or len(content.encode()) > MAX_STAGE_OUTPUT_BYTES:
        raise InvalidContract("/stage/result")
    parsed = _obj(load_json(content), "/stage/result", "criteria")
    criteria = request.bundle.criteria
    records = _array(
        parsed["criteria"], "/stage/criteria", minimum=len(criteria), maximum=len(criteria)
    )
    for record, criterion in zip(records, criteria, strict=True):
        row = _obj(record, "/stage/criteria", "criterion_id checks limitations")
        if row["criterion_id"] != criterion.id:
            raise InvalidContract("/stage/criterion_id")
        limitations = row["limitations"]
        if limitations is not None:
            _analysis_text(limitations)
        for item in _array(row["checks"], "/stage/checks", minimum=1, maximum=3):
            check = _obj(item, "/stage/checks", "claim explanation verdict tool_call")
            for field in ("claim", "explanation"):
                _analysis_text(check[field])
            if check["verdict"] not in _CRITERION_VERDICTS:
                raise InvalidContract("/stage/verdict")
            call = check["tool_call"]
            if call is not None and (
                type(call) is not int
                or not 1 <= call <= len(tools)
                or tools[call - 1].result.status != "ok"
            ):
                raise InvalidContract("/stage/tool_call")
    return parsed


def _analysis_text(value: JSONValue) -> None:
    if type(value) is not str or not value.strip() or len(value.encode()) > 1024:
        raise InvalidContract("/stage/text")


def criterion_response_format(kind: StageKind, request: EvaluationRequest) -> JSONValue:
    if kind == "grading":
        return {
            "type": "json_schema",
            "json_schema": {
                "name": "criterion_decisions",
                "strict": True,
                "schema": SUBMIT_EVALUATION.parameters,
            },
        }
    if kind == "decompose":
        return _response_schema(
            "decomposition",
            {
                **{
                    name: {"type": "array", "items": {"type": "string"}}
                    for name in ("claims", "transitions", "assumptions", "conclusions")
                },
                "limitations": {"type": ["string", "null"]},
            },
        )
    properties: dict[str, JSONValue] = {
        "criterion_id": {"type": "string", "enum": [item.id for item in request.bundle.criteria]},
        "limitations": {"type": ["string", "null"]},
        "checks": {
            "type": "array",
            "minItems": 1,
            "maxItems": 3,
            "items": {
                "type": "object",
                "properties": _CRITERION_CHECK_SCHEMA,
                "required": list(_CRITERION_CHECK_SCHEMA),
                "additionalProperties": False,
            },
        },
    }
    count = len(request.bundle.criteria)
    return _response_schema(
        "criterion_analysis_v1",
        {
            "criteria": {
                "type": "array",
                "minItems": count,
                "maxItems": count,
                "items": {
                    "type": "object",
                    "properties": properties,
                    "required": list(properties),
                    "additionalProperties": False,
                },
            }
        },
    )


def _observations(content: object, fields: str) -> JSONValue:
    if type(content) is not str or len(content.encode("utf-8")) > MAX_STAGE_OUTPUT_BYTES:
        raise InvalidContract("/stage/result")
    result = _obj(load_json(content), "/stage/result", fields + " limitations")
    for field in fields.split():
        for entry in _array(result[field], "/stage/" + field, maximum=12):
            if type(entry) is not str or not entry.strip() or len(entry.encode("utf-8")) > 1024:
                raise InvalidContract("/stage/" + field)
    limitations = result["limitations"]
    if limitations is not None and (
        type(limitations) is not str
        or not limitations.strip()
        or len(limitations.encode("utf-8")) > 1024
    ):
        raise InvalidContract("/stage/limitations")
    if not any(result.values()):
        raise InvalidContract("/stage/limitations")
    return result


StageParser = Callable[[object, EvaluationRequest, Producer], "JSONValue | Candidate"]


def _decompose(content: object, request: EvaluationRequest, producer: Producer) -> JSONValue:
    return _observations(content, "claims transitions assumptions conclusions")


def _analyze(content: object, request: EvaluationRequest, producer: Producer) -> JSONValue:
    return _observations(content, "observations suspected_errors assumptions possible_checks")


def _grade(content: object, request: EvaluationRequest, producer: Producer) -> Candidate:
    plan = request.plan
    return _candidate(
        content,
        request,
        producer,
        allow_omitted_resolved_reason=(
            isinstance(plan, ModelPlan)
            and plan.model.prompt_version in (CONTENT_GRADING_PROMPT, GRADING_PROMPT)
        ),
    )


@dataclass(frozen=True)
class StageDefinition:
    version: str
    instructions: str
    allows_tools: bool
    parse: StageParser


STAGE_DEFINITIONS: dict[StageKind, StageDefinition] = {
    "decompose": StageDefinition(
        "file-decompose-2",
        prompt_text("file-decompose-1"),
        False,
        _decompose,
    ),
    "analysis": StageDefinition(
        "file-analysis-2",
        prompt_text("file-analysis-1"),
        True,
        _analyze,
    ),
    "grading": StageDefinition(
        GRADING_PROMPT,
        prompt_text("file-grading-1"),
        True,
        _grade,
    ),
}


def stage_prompt(kind: StageKind, tools: bool, version: str) -> str:
    if kind == "analysis" and version == CRITERION_ANALYSIS_PROMPT:
        return prompt_text(version + ("-python" if tools else ""))
    if kind == "grading" and version in CONTENT_GRADING_VERSIONS:
        if version in (SESSION_GRADING_PROMPT, CHECK_GRADING_PROMPT) and not tools:
            raise InvalidContract("/stages/tools")
        return prompt_text(version + ("-python" if tools else ""))
    review = _MATHEMATICAL_REVIEW if kind in ("analysis", "grading") else ""
    if kind == "grading" and version == GRADING_PROMPT:
        return _COMMON + review + _GRADING_TERMINAL + (_MATH_TOOLS if tools else "")
    base = _COMMON + review + STAGE_DEFINITIONS[kind].instructions
    if version == f"file-{kind}-1":
        return base + (_LEGACY_TOOLS if tools else "")
    return base + _JSON + (_TOOLS if tools else "")
