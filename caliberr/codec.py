"""Explicit versioned JSON boundary; no coercion, normalization or inferred defaults."""

import hashlib
import json
import re
from dataclasses import fields, is_dataclass
from decimal import Decimal
from typing import Literal, TypeAlias, cast

from .models import (
    Approval,
    AssessmentBundle,
    Candidate,
    ContractError,
    Criterion,
    CriterionDecision,
    ErrorCode,
    EvaluationRequest,
    ExecutionPlan,
    Finding,
    GroundedSubmission,
    Interpretation,
    Level,
    MethodPolicy,
    ModelPlan,
    ModelSettings,
    ModelTraceProducer,
    Producer,
    Rejected,
    SchemaVersion,
    SourceAnchor,
)

JSONValue: TypeAlias = "None | bool | int | str | list[JSONValue] | dict[str, JSONValue]"
MAX_JSON_BYTES = 1_048_576
MAX_CANDIDATE_BYTES = 524_288
MAX_DEPTH = 32
MAX_ITEMS = 1024
MAX_CRITERIA = 128
MAX_LEVELS = 128
MAX_NUMBER_DIGITS = 128
MAX_ID_BYTES = 256
MAX_MODEL_TIMEOUT_MS = 120_000
MAX_MODEL_OUTPUT_TOKENS = 8192
_HASH = re.compile(r"sha256:[0-9a-f]{64}\Z")
_POINTS = re.compile(r"(?:0|[1-9][0-9]*)(?:\.[0-9]+)?\Z")


class InvalidContract(Exception):
    def __init__(self, path: str = "", code: ErrorCode = "invalid_structure") -> None:
        self.error = ContractError(path, code)
        super().__init__(code)


def to_wire(value: object, *, _depth: int = 0) -> JSONValue:
    """Encode domain records, refusing mutable/unserializable nested API values."""
    if _depth > MAX_DEPTH:
        raise InvalidContract()
    if value is None or type(value) in (str, int, bool):
        return cast(JSONValue, value)
    if type(value) is tuple:
        if len(value) > MAX_ITEMS:
            raise InvalidContract()
        return [to_wire(v, _depth=_depth + 1) for v in value]
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: to_wire(getattr(value, f.name), _depth=_depth + 1) for f in fields(value)}
    raise InvalidContract()


def _check_json(value: JSONValue, depth: int = 0) -> None:
    if depth > MAX_DEPTH:
        raise InvalidContract()
    if type(value) is str:
        value.encode("utf-8", errors="strict")
    elif type(value) is int:
        # Avoid Python's own giant-integer-to-string exception on malformed typed input.
        if value.bit_length() > MAX_NUMBER_DIGITS * 4 or len(str(abs(value))) > MAX_NUMBER_DIGITS:
            raise InvalidContract()
    elif type(value) is list:
        if len(value) > MAX_ITEMS:
            raise InvalidContract()
        for item in value:
            _check_json(item, depth + 1)
    elif type(value) is dict:
        if len(value) > MAX_ITEMS:
            raise InvalidContract()
        for key, item in value.items():
            if type(key) is not str:
                raise InvalidContract()
            key.encode("utf-8", errors="strict")
            _check_json(item, depth + 1)
    elif value is not None and type(value) is not bool:
        raise InvalidContract()


def canonical_json(value: JSONValue) -> str:
    _check_json(value)
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    if len(encoded.encode("utf-8")) > MAX_JSON_BYTES:
        raise InvalidContract()
    return encoded


def hash_json(value: JSONValue) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def encode_json(value: object) -> str:
    return canonical_json(to_wire(value))


def _pairs(pairs: list[tuple[str, JSONValue]]) -> dict[str, JSONValue]:
    result: dict[str, JSONValue] = {}
    for key, value in pairs:
        if key in result:
            raise InvalidContract()
        result[key] = value
    return result


def _no_float(value: str) -> JSONValue:
    raise InvalidContract()


def _integer(value: str) -> int:
    if len(value.lstrip("-")) > MAX_NUMBER_DIGITS:
        raise InvalidContract()
    return int(value)


def load_json(text: str) -> JSONValue:
    try:
        if type(text) is not str or len(text.encode("utf-8")) > MAX_JSON_BYTES:
            raise InvalidContract()
        value = cast(
            JSONValue,
            json.loads(
                text,
                object_pairs_hook=_pairs,
                parse_float=_no_float,
                parse_constant=_no_float,
                parse_int=_integer,
            ),
        )
        _check_json(value)
        return value
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise InvalidContract() from exc


def _obj(value: JSONValue, path: str, names: str) -> dict[str, JSONValue]:
    if type(value) is not dict or set(value) != set(names.split()):
        raise InvalidContract(path)
    return value


def _text(value: JSONValue, path: str, *, empty: bool = False) -> str:
    if type(value) is not str or (not empty and not value):
        raise InvalidContract(path)
    return value


def _nullable(value: JSONValue, path: str) -> str | None:
    return None if value is None else _text(value, path)


def _id(value: JSONValue, path: str) -> str:
    text = _text(value, path)
    if len(text.encode("utf-8")) > MAX_ID_BYTES:
        raise InvalidContract(path)
    return text


def _enum(value: JSONValue, path: str, allowed: tuple[str, ...]) -> str:
    text = _text(value, path)
    if text not in allowed:
        raise InvalidContract(path)
    return text


def _array(
    value: JSONValue, path: str, *, minimum: int = 0, maximum: int = MAX_ITEMS
) -> list[JSONValue]:
    if type(value) is not list or not minimum <= len(value) <= maximum:
        raise InvalidContract(path)
    return value


def _strings(value: JSONValue, path: str) -> tuple[str, ...]:
    return tuple(_text(v, f"{path}/{i}") for i, v in enumerate(_array(value, path)))


def _int(value: JSONValue, path: str) -> int:
    if type(value) is not int:
        raise InvalidContract(path)
    return value


def _hash(value: JSONValue, path: str) -> str:
    text = _text(value, path)
    if not _HASH.fullmatch(text):
        raise InvalidContract(path, "hash_mismatch")
    return text


def _verify_hash(
    obj: dict[str, JSONValue], path: str, *, keys: tuple[str, ...] | None = None
) -> str:
    actual = _hash(obj["hash"], path + "/hash")
    content = {k: v for k, v in obj.items() if (k in keys if keys else k != "hash")}
    if actual != hash_json(content):
        raise InvalidContract(path + "/hash", "hash_mismatch")
    return actual


def _points(value: JSONValue, path: str) -> str | None:
    if value is None:
        return None
    if (
        type(value) is not str
        or not _POINTS.fullmatch(value)
        or sum(c.isdigit() for c in value) > MAX_NUMBER_DIGITS
    ):
        raise InvalidContract(path, "invalid_bundle")
    return value


def _unique(ids: tuple[str, ...], path: str, code: ErrorCode = "invalid_reference") -> None:
    if len(ids) != len(set(ids)):
        raise InvalidContract(path, code)


def bundle_from_wire(value: JSONValue) -> AssessmentBundle:
    p = "/bundle"
    b = _obj(value, p, "id version hash condition method_policy approval criteria")
    policy = _obj(b["method_policy"], p + "/method_policy", "kind text")
    method = MethodPolicy(
        cast(
            Literal["unrestricted", "specified"],
            _enum(policy["kind"], p + "/method_policy/kind", ("unrestricted", "specified")),
        ),
        _text(policy["text"], p + "/method_policy/text"),
    )
    a = _obj(b["approval"], p + "/approval", "status reference")
    if a["status"] != "NOT_TEACHER_APPROVED":
        raise InvalidContract(p + "/approval/status", "invalid_bundle")
    approval = Approval(
        "NOT_TEACHER_APPROVED", _nullable(a["reference"], p + "/approval/reference")
    )
    criteria: list[Criterion] = []
    for i, item in enumerate(
        _array(b["criteria"], p + "/criteria", minimum=1, maximum=MAX_CRITERIA)
    ):
        cp = f"{p}/criteria/{i}"
        c = _obj(item, cp, "id description max_points levels")
        maximum = _points(c["max_points"], cp + "/max_points")
        levels: list[Level] = []
        for j, entry in enumerate(
            _array(c["levels"], cp + "/levels", minimum=1, maximum=MAX_LEVELS)
        ):
            lp = f"{cp}/levels/{j}"
            level = _obj(entry, lp, "id description points")
            points = _points(level["points"], lp + "/points")
            if points is not None and (maximum is None or Decimal(points) > Decimal(maximum)):
                raise InvalidContract(lp + "/points", "invalid_bundle")
            levels.append(
                Level(
                    _id(level["id"], lp + "/id"),
                    _text(level["description"], lp + "/description"),
                    points,
                )
            )
        _unique(tuple(level.id for level in levels), cp + "/levels", "invalid_bundle")
        criteria.append(
            Criterion(
                _id(c["id"], cp + "/id"),
                _text(c["description"], cp + "/description"),
                maximum,
                tuple(levels),
            )
        )
    _unique(tuple(c.id for c in criteria), p + "/criteria", "invalid_bundle")
    return AssessmentBundle(
        _id(b["id"], p + "/id"),
        _id(b["version"], p + "/version"),
        _verify_hash(b, p),
        _text(b["condition"], p + "/condition"),
        method,
        approval,
        tuple(criteria),
    )


def _anchor(value: JSONValue, path: str, submission: GroundedSubmission) -> SourceAnchor:
    a = _obj(value, path, "submission_hash start end")
    h = _hash(a["submission_hash"], path + "/submission_hash")
    start, end = _int(a["start"], path + "/start"), _int(a["end"], path + "/end")
    if h != submission.hash or not 0 <= start < end <= len(submission.text):
        raise InvalidContract(path, "invalid_reference")
    return SourceAnchor(h, start, end)


def _submission(value: JSONValue) -> GroundedSubmission:
    p = "/submission"
    s = _obj(value, p, "id format text hash interpretations")
    base = GroundedSubmission(
        _id(s["id"], p + "/id"),
        cast(Literal["text", "latex"], _enum(s["format"], p + "/format", ("text", "latex"))),
        _text(s["text"], p + "/text", empty=True),
        _verify_hash(s, p, keys=("id", "format", "text")),
        (),
    )
    interpretations: list[Interpretation] = []
    for i, item in enumerate(_array(s["interpretations"], p + "/interpretations")):
        ip = f"{p}/interpretations/{i}"
        item = _obj(item, ip, "id span reading")
        interpretations.append(
            Interpretation(
                _id(item["id"], ip + "/id"),
                _anchor(item["span"], ip + "/span", base),
                _text(item["reading"], ip + "/reading"),
            )
        )
    return GroundedSubmission(base.id, base.format, base.text, base.hash, tuple(interpretations))


def _plan(value: JSONValue, schema_version: SchemaVersion) -> ExecutionPlan | ModelPlan:
    p = "/plan"
    plan = _obj(
        value,
        p,
        "id version hash mode steps max_calls timeout_ms"
        + (" model" if schema_version == 2 else ""),
    )
    mode = _text(plan["mode"], p + "/mode")
    steps = _strings(plan["steps"], p + "/steps")
    calls, timeout = (
        _int(plan["max_calls"], p + "/max_calls"),
        _int(plan["timeout_ms"], p + "/timeout_ms"),
    )
    if (
        mode != ("offline_scripted" if schema_version == 1 else "direct_model")
        or steps != ("direct",)
        or calls != 1
        or timeout <= 0
    ):
        raise InvalidContract(p, "unsupported_plan")
    if schema_version == 2:
        m = _obj(
            plan["model"],
            p + "/model",
            "provider model prompt_version max_input_bytes max_output_tokens",
        )
        input_bytes = _int(m["max_input_bytes"], p + "/model/max_input_bytes")
        output_tokens = _int(m["max_output_tokens"], p + "/model/max_output_tokens")
        if (
            timeout > MAX_MODEL_TIMEOUT_MS
            or not 1 <= input_bytes <= 262_144
            or not 1 <= output_tokens <= MAX_MODEL_OUTPUT_TOKENS
            or m["prompt_version"]
            not in (
                "direct-1",
                "direct-2-no-spans",
                "tool-assisted-1",
                "file-direct-1",
                "file-tool-1",
                "file-grading-1",
                "file-grading-2",
                "file-grading-3",
                "file-grading-4",
                "file-grading-5",
                "file-grading-6",
                "file-grading-7",
                "file-grading-8",
                "file-grading-9",
            )
        ):
            raise InvalidContract(p, "unsupported_plan")
        return ModelPlan(
            _id(plan["id"], p + "/id"),
            _id(plan["version"], p + "/version"),
            _verify_hash(plan, p),
            "direct_model",
            ("direct",),
            calls,
            timeout,
            ModelSettings(
                _id(m["provider"], p + "/model/provider"),
                _id(m["model"], p + "/model/model"),
                str(m["prompt_version"]),
                input_bytes,
                output_tokens,
            ),
        )
    return ExecutionPlan(
        _id(plan["id"], p + "/id"),
        _id(plan["version"], p + "/version"),
        _verify_hash(plan, p),
        "offline_scripted",
        ("direct",),
        calls,
        timeout,
    )


def request_from_wire(value: JSONValue) -> EvaluationRequest:
    canonical_json(value)
    root = _obj(value, "", "schema_version bundle submission plan")
    version = _int(root["schema_version"], "/schema_version")
    if version not in (1, 2):
        raise InvalidContract("/schema_version", "unsupported_version")
    supported = cast(SchemaVersion, version)
    bundle, submission, plan = (
        bundle_from_wire(root["bundle"]),
        _submission(root["submission"]),
        _plan(root["plan"], supported),
    )
    _unique(
        tuple(c.id for c in bundle.criteria) + tuple(i.id for i in submission.interpretations),
        "/submission/interpretations",
    )
    return EvaluationRequest(supported, bundle, submission, plan)


def result_version(value: JSONValue) -> SchemaVersion:
    if (
        type(value) is dict
        and type(value.get("schema_version")) is int
        and value["schema_version"] == 2
    ):
        return 2
    return 1


def decode_request(text: str) -> EvaluationRequest | Rejected:
    value: JSONValue = None
    try:
        value = load_json(text)
        return request_from_wire(value)
    except (InvalidContract, UnicodeError, RecursionError) as exc:
        error = (
            exc.error
            if isinstance(exc, InvalidContract)
            else ContractError("", "invalid_structure")
        )
        return Rejected((error,), schema_version=result_version(value))


def validate_request(request: EvaluationRequest) -> EvaluationRequest | Rejected:
    version: SchemaVersion = (
        2
        if type(request) is EvaluationRequest
        and type(request.schema_version) is int
        and request.schema_version == 2
        else 1
    )
    try:
        if type(request) is not EvaluationRequest:
            raise InvalidContract()
        return request_from_wire(to_wire(request))
    except (InvalidContract, UnicodeError, RecursionError) as exc:
        error = (
            exc.error
            if isinstance(exc, InvalidContract)
            else ContractError("", "invalid_structure")
        )
        return Rejected((error,), schema_version=version)


def validate_producer(
    producer: Producer, kind: Literal["scripted", "model"] = "scripted"
) -> Producer:
    value = to_wire(producer)
    canonical_json(value)
    return _producer_value(value, kind)


def candidate_from_wire(
    value: JSONValue, request: EvaluationRequest, producer: Producer
) -> Candidate:
    if len(canonical_json(value).encode("utf-8")) > MAX_CANDIDATE_BYTES:
        raise InvalidContract()
    root = _obj(value, "", "findings decisions")
    findings: list[Finding] = []
    interpretations = {i.id for i in request.submission.interpretations}
    for i, value in enumerate(_array(root["findings"], "/findings")):
        p = f"/findings/{i}"
        f = _obj(value, p, "id claim spans interpretation_id assumptions scope producer")
        if (
            _producer_value(f["producer"], "model" if request.schema_version == 2 else "scripted")
            != producer
        ):
            raise InvalidContract(p + "/producer")
        interpretation = _nullable(f["interpretation_id"], p + "/interpretation_id")
        if interpretation is not None and interpretation not in interpretations:
            raise InvalidContract(p + "/interpretation_id")
        findings.append(
            Finding(
                _id(f["id"], p + "/id"),
                _text(f["claim"], p + "/claim"),
                tuple(
                    _anchor(a, f"{p}/spans/{j}", request.submission)
                    for j, a in enumerate(_array(f["spans"], p + "/spans", minimum=1))
                ),
                interpretation,
                _strings(f["assumptions"], p + "/assumptions"),
                _text(f["scope"], p + "/scope"),
                producer,
            )
        )
    finding_ids = tuple(f.id for f in findings)
    _unique(
        tuple(c.id for c in request.bundle.criteria) + tuple(interpretations) + finding_ids,
        "/findings",
    )
    decisions: list[CriterionDecision] = []
    raw_decisions = _array(root["decisions"], "/decisions")
    if len(raw_decisions) != len(request.bundle.criteria):
        raise InvalidContract("/decisions")
    for i, (value, criterion) in enumerate(
        zip(raw_decisions, request.bundle.criteria, strict=True)
    ):
        p = f"/decisions/{i}"
        d = _obj(value, p, "criterion_id level_id evidence_ids rationale unresolved_reason")
        level, reason = (
            _nullable(d["level_id"], p + "/level_id"),
            _nullable(d["unresolved_reason"], p + "/unresolved_reason"),
        )
        evidence = _strings(d["evidence_ids"], p + "/evidence_ids")
        if d["criterion_id"] != criterion.id or (
            level is not None and level not in {entry.id for entry in criterion.levels}
        ):
            raise InvalidContract(p)
        if (level is None) != (reason is not None) or not set(evidence) <= set(finding_ids):
            raise InvalidContract(p)
        _unique(evidence, p + "/evidence_ids")
        decisions.append(
            CriterionDecision(
                criterion.id, level, evidence, _text(d["rationale"], p + "/rationale"), reason
            )
        )
    return Candidate(tuple(findings), tuple(decisions))


def _producer_value(value: JSONValue, kind: Literal["scripted", "model"] = "scripted") -> Producer:
    p = _obj(value, "", "kind id version")
    if p["kind"] != kind:
        raise InvalidContract()
    return Producer(kind, _id(p["id"], ""), _id(p["version"], ""))


def validate_model_trace(
    trace: ModelTraceProducer, request: EvaluationRequest, candidate: Candidate | None
) -> ModelTraceProducer:
    if type(trace) is not ModelTraceProducer:
        raise InvalidContract()
    value = to_wire(trace)
    canonical_json(value)
    t = _obj(value, "", "kind id version artifact_hash prompt_hash response_hash prompt_version")
    if not isinstance(request.plan, ModelPlan) or t["kind"] != "model":
        raise InvalidContract()
    settings = request.plan.model
    if (t["id"], t["version"], t["prompt_version"]) != (
        settings.provider,
        settings.model,
        settings.prompt_version,
    ):
        raise InvalidContract()
    _hash(t["prompt_hash"], "")
    if t["response_hash"] is not None:
        _hash(t["response_hash"], "")
    expected = hash_json(to_wire(candidate)) if candidate is not None else None
    if t["artifact_hash"] != expected or (candidate is not None and t["response_hash"] is None):
        raise InvalidContract()
    return trace
