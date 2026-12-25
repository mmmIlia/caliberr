"""Exact provisional points for validated criterion levels."""

import re
from dataclasses import dataclass, field, replace
from decimal import Decimal, Inexact, localcontext
from typing import Literal, TypeAlias

from .codec import InvalidContract, hash_json, to_wire, validate_request
from .core import evaluate
from .models import (
    ContractError,
    DirectEvaluator,
    EvaluationRequest,
    EvaluationResult,
    Proposed,
    Rejected,
    VersionedRef,
)
from .provenance import AnalysisOrigin, origin_of

ScoringReason: TypeAlias = Literal[
    "input_rejected", "invalid_demo_rubric", "technical_failure", "no_demo_authority"
]


@dataclass(frozen=True)
class RubricLevel:
    id: str
    points: str


@dataclass(frozen=True)
class RubricCriterion:
    id: str
    max_points: str
    levels: tuple[RubricLevel, ...]


@dataclass(frozen=True)
class Rubric:
    """Versioned provisional rubric points selected by the caller."""

    id: str
    version: str
    hash: str
    bundle_ref: VersionedRef
    criteria: tuple[RubricCriterion, ...]


@dataclass(frozen=True)
class CriterionPoints:
    criterion_id: str
    level_id: str | None
    points: str | None
    max_points: str


@dataclass(frozen=True)
class RubricScore:
    rubric_ref: VersionedRef
    criteria: tuple[CriterionPoints, ...]
    total: str | None
    max_total: str
    completeness: Literal["complete", "partial"]
    scorer_version: Literal["decimal-demo-1"] = "decimal-demo-1"
    authority: Literal["synthetic_test_only"] = "synthetic_test_only"


@dataclass(frozen=True)
class ScoredResult:
    analysis: EvaluationResult
    scoring: RubricScore | None
    scoring_reason: ScoringReason | None
    schema_version: Literal[3] = 3
    kind: Literal["scored_result"] = "scored_result"
    review: Literal["needs_review"] = "needs_review"
    official_release: Literal[False] = False
    analysis_origin: AnalysisOrigin = field(default_factory=AnalysisOrigin)
    analysis_scope: Literal["pre_scoring_snapshot"] = "pre_scoring_snapshot"
    stage_note: str = "analysis is a preserved pre-scoring snapshot; scoring, when present, is a separate synthetic calculation. No mathematical checker ran."


def decimal_points(text: str) -> Decimal:
    """Canonical nonnegative fixed-point string, max 128 digits, no exponent/negative zero."""
    if (
        type(text) is not str
        or len(text.replace(".", "")) > 128
        or re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.[0-9]*[1-9])?", text) is None
    ):
        raise InvalidContract("/demo_rubric", "invalid_bundle")
    return Decimal(text)


def exact_total(values: tuple[str, ...]) -> str:
    numbers = tuple(decimal_points(value) for value in values)
    # Enough integer places for every carry, plus the finest fractional scale.
    integers = max((len(v.split(".")[0]) for v in values), default=1)
    scale = max((len(v.partition(".")[2]) for v in values), default=0)
    with localcontext() as context:
        context.Emax, context.Emin, context.clamp = 999999, -999999, 0
        context.prec = integers + scale + len(str(len(values))) + 1
        context.traps[Inexact] = True
        total = sum(numbers, Decimal(0))
    text = format(total, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def rubric_hash(rubric: Rubric) -> str:
    value = to_wire(rubric)
    assert isinstance(value, dict)
    return hash_json({k: v for k, v in value.items() if k != "hash"})


def freeze_rubric(rubric: Rubric) -> Rubric:
    """Trusted code only; calculates identity, not approval. Validation happens before effects."""
    return replace(rubric, hash=rubric_hash(rubric))


def _validate_rubric(rubric: Rubric, request: EvaluationRequest) -> None:
    if (
        type(rubric) is not Rubric
        or type(rubric.id) is not str
        or not rubric.id
        or type(rubric.version) is not str
        or not rubric.version
        or rubric.hash != rubric_hash(rubric)
        or rubric.bundle_ref
        != VersionedRef(request.bundle.id, request.bundle.version, request.bundle.hash)
        or type(rubric.criteria) is not tuple
        or len(rubric.criteria) != len(request.bundle.criteria)
    ):
        raise InvalidContract("/demo_rubric", "invalid_bundle")
    for mapped, original in zip(rubric.criteria, request.bundle.criteria, strict=True):
        if (
            type(mapped) is not RubricCriterion
            or mapped.id != original.id
            or mapped.max_points != original.max_points
            or type(mapped.levels) is not tuple
            or any(type(level) is not RubricLevel for level in mapped.levels)
            or tuple(level.id for level in mapped.levels)
            != tuple(level.id for level in original.levels)
        ):
            raise InvalidContract("/demo_rubric", "invalid_bundle")
        maximum = decimal_points(mapped.max_points)
        points = tuple(decimal_points(level.points) for level in mapped.levels)
        if any(point > maximum for point in points) or any(
            declared.points is not None and level.points != declared.points
            for level, declared in zip(mapped.levels, original.levels, strict=True)
        ):
            raise InvalidContract("/demo_rubric", "invalid_bundle")
        if all(level.points is not None for level in original.levels) and max(points) != maximum:
            raise InvalidContract("/demo_rubric", "invalid_bundle")


def evaluate_scored(
    request: EvaluationRequest, *, evaluator: DirectEvaluator, demo_rubric: Rubric | None = None
) -> ScoredResult:
    """One complete Core call, then exact mapping of validated hypotheses, never math truth."""
    validated = validate_request(request)
    if isinstance(validated, Rejected):
        return ScoredResult(validated, None, "input_rejected")
    if demo_rubric is not None:
        try:
            _validate_rubric(demo_rubric, validated)
        except (InvalidContract, UnicodeError, RecursionError):
            return ScoredResult(
                Rejected(
                    (ContractError("/demo_rubric", "invalid_bundle"),), validated.schema_version
                ),
                None,
                "invalid_demo_rubric",
            )
    analysis = evaluate(validated, evaluator=evaluator)
    origin = (
        origin_of(evaluator)
        if isinstance(analysis, Proposed) and analysis.proposal.trace.producers
        else AnalysisOrigin()
    )
    if not isinstance(analysis, Proposed):
        return ScoredResult(analysis, None, "input_rejected", analysis_origin=origin)
    if analysis.proposal.execution != "ok":
        return ScoredResult(analysis, None, "technical_failure", analysis_origin=origin)
    if demo_rubric is None:
        return ScoredResult(analysis, None, "no_demo_authority", analysis_origin=origin)
    score = score_levels(demo_rubric, tuple(d.level_id for d in analysis.proposal.decisions))
    return ScoredResult(analysis, score, None, analysis_origin=origin)


def score_levels(rubric: Rubric, levels: tuple[str | None, ...]) -> RubricScore:
    """Map ordered levels against an already validated rubric."""
    rows = tuple(
        CriterionPoints(
            criterion.id,
            level_id,
            next((level.points for level in criterion.levels if level.id == level_id), None),
            criterion.max_points,
        )
        for level_id, criterion in zip(levels, rubric.criteria, strict=True)
    )
    complete = all(row.points is not None for row in rows)
    return RubricScore(
        VersionedRef(rubric.id, rubric.version, rubric.hash),
        rows,
        exact_total(tuple(row.points for row in rows if row.points is not None))
        if complete
        else None,
        exact_total(tuple(row.max_points for row in rows)),
        "complete" if complete else "partial",
    )


# Compatibility names for existing callers. The serialized result is unchanged.
DemoLevel = RubricLevel
DemoCriterion = RubricCriterion
DemoRubric = Rubric
DemoScore = RubricScore
freeze_demo_rubric = freeze_rubric
