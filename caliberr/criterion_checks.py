"""Opt-in criterion-linked Python batches and their private grading response."""

from __future__ import annotations

import time
from dataclasses import dataclass, replace

from .codec import InvalidContract, JSONValue, _array, _obj, canonical_json, load_json
from .models import Candidate, EvaluationRequest, Producer
from .python_tool import PythonTool
from .tool_analysis import ToolEvent, _candidate, _result_text
from .tool_contracts import Tool, ToolResult

CHECK_CONTRACT = "criterion-checks-1"
CHECK_GRADING_PROMPT = "file-grading-9"
MAX_CHECKS = 4
MAX_TEXT = 1024
_VERDICTS = ("supported", "contradicted", "insufficient", "not_applicable")


def _text(value: JSONValue, limit: int = MAX_TEXT) -> str:
    if type(value) is not str or not value.strip() or len(value.encode()) > limit:
        raise InvalidContract("/criterion_checks/text")
    return value


def _object(properties: dict[str, JSONValue]) -> JSONValue:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


@dataclass(frozen=True)
class CriterionPython:
    python: Tool
    criteria: tuple[str, ...]
    output_bytes: int

    @property
    def name(self) -> str:
        return self.python.name

    @property
    def description(self) -> str:
        return (
            "Run a batch of up to four criterion-linked Python checks. Give each check an exact "
            "student claim or rubric condition and code that evaluates it. Print short results. "
            "Results have one-based positions. " + self.python.description
        )

    @property
    def parameters(self) -> JSONValue:
        return _object(
            {
                "checks": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": MAX_CHECKS,
                    "items": _object(
                        {
                            "criterion_id": {"type": "string", "enum": list(self.criteria)},
                            "claim": {"type": "string", "maxLength": 512},
                            "code": {"type": "string", "maxLength": 32768},
                        }
                    ),
                }
            }
        )

    def execute(self, arguments: JSONValue, *, timeout_ms: int) -> ToolResult:
        started = time.monotonic()
        result = ToolResult("invalid_arguments", "", "", None, self.name, 0)
        batch: list[tuple[str, str, dict[str, JSONValue]]] = []
        size = 0
        try:
            checks = _obj(arguments, "/python_execute", "checks")["checks"]
            for item in _array(checks, "/checks", minimum=1, maximum=MAX_CHECKS):
                check = _obj(item, "/checks", "criterion_id claim code")
                criterion = _text(check["criterion_id"], 128)
                claim = _text(check["claim"], 512)
                code = {"code": check["code"]}
                source = PythonTool.source(code, timeout_ms)
                if criterion not in self.criteria or source is None or size + len(source) > 32768:
                    raise InvalidContract("/checks")
                size += len(source)
                batch.append((criterion, claim, code))
        except (InvalidContract, UnicodeError):
            return result

        entries: list[JSONValue] = []
        output_left = self.output_bytes
        for position, (criterion, claim, code) in enumerate(batch, 1):
            remaining = timeout_ms - int((time.monotonic() - started) * 1000)
            if remaining <= 0:
                item_result = replace(result, status="timeout")
            else:
                item_result = self.python.execute(code, timeout_ms=remaining)
            output_left -= len(item_result.stdout.encode()) + len(item_result.stderr.encode())
            if output_left < 0:
                item_result = replace(item_result, status="output_limit", stdout="", stderr="")
            entry: dict[str, JSONValue] = {
                "position": position,
                "criterion_id": criterion,
                "claim": claim,
                "status": item_result.status,
                "stdout": item_result.stdout,
                "stderr": item_result.stderr,
                "exit_code": item_result.exit_code,
                "elapsed_ms": item_result.elapsed_ms,
            }
            result = replace(
                item_result,
                status="ok" if item_result.status == "execution_error" else item_result.status,
                stdout=canonical_json([*entries, entry]),
                stderr="",
                elapsed_ms=int((time.monotonic() - started) * 1000),
            )
            try:
                _result_text(result)
            except InvalidContract:
                entry.update(status="output_limit", stdout="", stderr="")
                result = replace(
                    result, status="output_limit", stdout=canonical_json([*entries, entry])
                )
            entries.append(entry)
            if result.status != "ok":
                break
        return result


def check_response_format(request: EvaluationRequest) -> JSONValue:
    text: JSONValue = {"type": "string", "maxLength": MAX_TEXT}
    audit = _object(
        {
            "claim": text,
            "student_work": text,
            "verdict": {"type": "string", "enum": list(_VERDICTS)},
            "reference": {
                "type": ["object", "null"],
                "properties": {"call": {"type": "integer"}, "position": {"type": "integer"}},
                "required": ["call", "position"],
                "additionalProperties": False,
            },
            "basis": text,
            "applicable": {"type": "boolean"},
        }
    )
    count = len(request.bundle.criteria)
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "criterion_checks_grading_v1",
            "strict": True,
            "schema": _object(
                {
                    "decisions": {
                        "type": "array",
                        "minItems": count,
                        "maxItems": count,
                        "items": _object(
                            {
                                "criterion_id": {"type": "string"},
                                "level_id": {"type": ["string", "null"]},
                                "rationale": text,
                                "unresolved_reason": {"type": ["string", "null"]},
                                "audit": {
                                    "type": "array",
                                    "minItems": 1,
                                    "maxItems": MAX_CHECKS,
                                    "items": audit,
                                },
                            }
                        ),
                    },
                }
            ),
        },
    }


def _reference(value: JSONValue, criterion: str, events: list[ToolEvent]) -> None:
    if value is None:
        return
    ref = _obj(value, "/reference", "call position")
    call, position = ref["call"], ref["position"]
    if type(call) is not int or not 1 <= call <= len(events) or type(position) is not int:
        raise InvalidContract("/reference")
    event = events[call - 1]
    if event.name != "python_execute" or event.result.status != "ok":
        raise InvalidContract("/reference")
    items = _array(load_json(event.result.stdout), "/reference", maximum=MAX_CHECKS)
    if not 1 <= position <= len(items):
        raise InvalidContract("/reference")
    item = items[position - 1]
    if (
        not isinstance(item, dict)
        or item["position"] != position
        or item["criterion_id"] != criterion
        or item["status"] != "ok"
    ):
        raise InvalidContract("/reference")


def check_candidate(
    content: object, request: EvaluationRequest, producer: Producer, events: list[ToolEvent]
) -> Candidate:
    if type(content) is not str or len(content.encode()) > 32768:
        raise InvalidContract("/criterion_checks/final")
    root = _obj(load_json(content), "/criterion_checks/final", "decisions")
    decisions: list[JSONValue] = []
    count = len(request.bundle.criteria)
    rows = _array(root["decisions"], "/decisions", minimum=count, maximum=count)
    for row, criterion in zip(rows, request.bundle.criteria, strict=True):
        decision = _obj(
            row, "/decisions", "criterion_id level_id rationale unresolved_reason audit"
        )
        if decision["criterion_id"] != criterion.id:
            raise InvalidContract("/decisions/criterion_id")
        _text(decision["rationale"])
        if decision["unresolved_reason"] is not None:
            _text(decision["unresolved_reason"])
        for entry in _array(decision["audit"], "/audit", minimum=1, maximum=MAX_CHECKS):
            check = _obj(entry, "/audit", "claim student_work verdict reference basis applicable")
            for field in ("claim", "student_work", "basis"):
                _text(check[field])
            if check["verdict"] not in _VERDICTS or type(check["applicable"]) is not bool:
                raise InvalidContract("/audit")
            _reference(check["reference"], criterion.id, events)
        decisions.append({key: value for key, value in decision.items() if key != "audit"})
    return _candidate(canonical_json({"decisions": decisions}), request, producer)
