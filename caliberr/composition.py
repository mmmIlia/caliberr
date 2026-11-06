"""One optional independent stage and a conservative final-score gate, not a plugin system."""

from dataclasses import dataclass
from typing import Literal, Protocol

from .codec import InvalidContract, hash_json, to_wire, validate_request
from .models import (
    AdapterError,
    CriterionDecision,
    DirectEvaluator,
    EvaluationRequest,
    Rejected,
)
from .scoring import DemoRubric, DemoScore, ScoredResult, evaluate_scored


@dataclass(frozen=True)
class ComponentProducer:
    id: str
    version: str
    kind: Literal["test_fake", "external"]


@dataclass(frozen=True)
class ComponentInput:
    request: EvaluationRequest
    decisions: tuple[CriterionDecision, ...] = ()


@dataclass(frozen=True)
class ComponentResult:
    producer: ComponentProducer
    input_hash: str
    criterion_ids: tuple[str, ...]
    scope: str
    status: Literal["ok", "unknown", "unsupported", "tool_error"]
    verdict: Literal["compatible", "conflict"] | None
    detail: str


class AdditionalComponent(Protocol):
    @property
    def producer(self) -> ComponentProducer: ...

    def __call__(self, data: ComponentInput) -> ComponentResult: ...


@dataclass(frozen=True)
class CombinedResult:
    direct: ScoredResult
    component: ComponentResult | None
    scoring: DemoScore | None
    scoring_reason: str | None
    status: Literal["ok", "rejected", "technical_failure", "withheld"]
    component_state: Literal["disabled", "skipped", "executed"]
    schema_version: Literal[4] = 4
    kind: Literal["combined_result"] = "combined_result"
    review: Literal["needs_review"] = "needs_review"
    official_release: Literal[False] = False
    stage_note: str = "direct is an unchanged provisional baseline; only top-level scoring is the combined proposal. Component opinions are not mathematical verification."


def _producer_ok(value: object) -> bool:
    return (
        type(value) is ComponentProducer
        and type(value.id) is str
        and bool(value.id)
        and type(value.version) is str
        and bool(value.version)
        and value.kind in ("test_fake", "external")
    )


def run_component(
    data: ComponentInput, *, component: AdditionalComponent
) -> ComponentResult | Rejected:
    """Run independently, with no model/provider/scorer dependency and no awarded points."""
    validated = validate_request(data.request)
    if isinstance(validated, Rejected):
        return validated
    data = ComponentInput(validated, data.decisions)
    declared = component.producer
    if not _producer_ok(declared):
        raise InvalidContract("/component/producer")
    digest = hash_json(to_wire(data))
    ids = tuple(c.id for c in validated.bundle.criteria)

    def failure(detail: str) -> ComponentResult:
        return ComponentResult(
            declared, digest, ids, "Component execution/protocol only", "tool_error", None, detail
        )

    try:
        result = component(data)
    except (AdapterError, TimeoutError):
        return failure("Component operational failure; no conclusion about student")
    try:
        # Encode once to enforce the same JSON/Unicode/size/depth budget as domain values.
        hash_json(to_wire(result))
        if (
            type(result) is not ComponentResult
            or result.producer != declared
            or result.input_hash != digest
            or type(result.criterion_ids) is not tuple
            or not result.criterion_ids
            or any(type(cid) is not str or cid not in ids for cid in result.criterion_ids)
            or len(set(result.criterion_ids)) != len(result.criterion_ids)
            or type(result.scope) is not str
            or not result.scope.strip()
            or type(result.detail) is not str
            or not result.detail.strip()
            or result.status not in ("ok", "unknown", "unsupported", "tool_error")
            or (result.status == "ok" and result.verdict not in ("compatible", "conflict"))
            or (result.status != "ok" and result.verdict is not None)
        ):
            raise InvalidContract()
    except (InvalidContract, UnicodeError, RecursionError):
        return failure("Invalid component result; no conclusion about student")
    return result


def evaluate_combined(
    request: EvaluationRequest,
    *,
    evaluator: DirectEvaluator,
    demo_rubric: DemoRubric | None = None,
    component: AdditionalComponent | None = None,
) -> CombinedResult:
    """Reuse production Core/scoring, retain both stages, and conservatively gate the total.

    Nested direct.scoring is the unchanged provisional baseline, not the final combined
    total. No component can change rubric, levels or points. Every non-compatible outcome
    withholds the combined scoring report; it never manufactures zero or truth.
    """
    direct = evaluate_scored(request, evaluator=evaluator, demo_rubric=demo_rubric)
    if isinstance(direct.analysis, Rejected):
        return CombinedResult(
            direct,
            None,
            None,
            direct.scoring_reason,
            "rejected",
            "skipped" if component is not None else "disabled",
        )
    if direct.analysis.proposal.execution != "ok":
        return CombinedResult(
            direct,
            None,
            None,
            direct.scoring_reason,
            "technical_failure",
            "skipped" if component is not None else "disabled",
        )
    if component is None:
        return CombinedResult(direct, None, direct.scoring, direct.scoring_reason, "ok", "disabled")
    extra = run_component(
        ComponentInput(request, direct.analysis.proposal.decisions), component=component
    )
    # The same request has already passed Core validation; retain defensive rejection.
    if isinstance(extra, Rejected):
        return CombinedResult(direct, None, None, "component_input_rejected", "rejected", "skipped")
    reason = None
    if extra.status != "ok":
        reason = "component_" + extra.status
    elif extra.verdict == "conflict":
        reason = "component_conflict"
    return CombinedResult(
        direct,
        extra,
        None if reason else direct.scoring,
        reason or direct.scoring_reason,
        "withheld" if reason else "ok",
        "executed",
    )
