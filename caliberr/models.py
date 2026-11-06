"""Immutable domain values: ADR-0003 v1 and proposed ADR-0004 v2; no I/O dependencies."""

from dataclasses import dataclass
from typing import Literal, Protocol, TypeAlias

CORE_VERSION = "0.2.0"
SchemaVersion: TypeAlias = Literal[1, 2]
ErrorCode: TypeAlias = Literal[
    "invalid_structure",
    "unsupported_version",
    "invalid_bundle",
    "invalid_reference",
    "hash_mismatch",
    "unsupported_plan",
]
FailureCode: TypeAlias = Literal["timeout", "malformed_reply", "adapter_error"]


@dataclass(frozen=True)
class MethodPolicy:
    kind: Literal["unrestricted", "specified"]
    text: str


@dataclass(frozen=True)
class Approval:
    status: Literal["NOT_TEACHER_APPROVED", "TEACHER_APPROVED"]
    reference: str | None


@dataclass(frozen=True)
class Level:
    id: str
    description: str
    points: str | None


@dataclass(frozen=True)
class Criterion:
    id: str
    description: str
    max_points: str | None
    levels: tuple[Level, ...]


@dataclass(frozen=True)
class AssessmentBundle:
    id: str
    version: str
    hash: str
    condition: str
    method_policy: MethodPolicy
    approval: Approval
    criteria: tuple[Criterion, ...]


@dataclass(frozen=True)
class SourceAnchor:
    submission_hash: str
    start: int
    end: int


@dataclass(frozen=True)
class Interpretation:
    id: str
    span: SourceAnchor
    reading: str


@dataclass(frozen=True)
class GroundedSubmission:
    id: str
    format: Literal["text", "latex"]
    text: str
    hash: str
    interpretations: tuple[Interpretation, ...]


@dataclass(frozen=True)
class ExecutionPlan:
    id: str
    version: str
    hash: str
    mode: Literal["offline_scripted"]
    steps: tuple[Literal["direct"], ...]
    max_calls: int
    timeout_ms: int


@dataclass(frozen=True)
class ModelSettings:
    provider: str
    model: str
    prompt_version: str
    max_input_bytes: int
    max_output_tokens: int


@dataclass(frozen=True)
class ModelPlan:
    id: str
    version: str
    hash: str
    mode: Literal["direct_model"]
    steps: tuple[Literal["direct"], ...]
    max_calls: int
    timeout_ms: int
    model: ModelSettings


@dataclass(frozen=True)
class EvaluationRequest:
    schema_version: SchemaVersion
    bundle: AssessmentBundle
    submission: GroundedSubmission
    plan: ExecutionPlan | ModelPlan


@dataclass(frozen=True)
class Producer:
    kind: Literal["scripted", "model", "checker", "human"]
    id: str
    version: str


@dataclass(frozen=True)
class Finding:
    id: str
    claim: str
    spans: tuple[SourceAnchor, ...]
    interpretation_id: str | None
    assumptions: tuple[str, ...]
    scope: str
    producer: Producer


@dataclass(frozen=True)
class CriterionDecision:
    criterion_id: str
    level_id: str | None
    evidence_ids: tuple[str, ...]
    rationale: str
    unresolved_reason: str | None


@dataclass(frozen=True)
class Candidate:
    findings: tuple[Finding, ...]
    decisions: tuple[CriterionDecision, ...]


@dataclass(frozen=True)
class EvaluationFailure:
    code: FailureCode


class AdapterError(Exception):
    """An expected operational adapter failure; its message is never published."""


class DirectEvaluator(Protocol):
    """Trusted injected code, responsible for enforcing plan.timeout_ms while waiting.

    V1 uses a scripted producer; v2 model outcomes carry bounded provenance. Text is data.
    Return a Candidate/typed failure, or raise TimeoutError/AdapterError for operational
    failures. Unexpected exceptions propagate; Core does not disguise program bugs.
    """

    @property
    def producer(self) -> Producer: ...

    def __call__(
        self, request: EvaluationRequest
    ) -> "Candidate | EvaluationFailure | ModelOutcome": ...


@dataclass(frozen=True)
class ContractError:
    path: str
    code: ErrorCode


@dataclass(frozen=True)
class Rejected:
    errors: tuple[ContractError, ...]
    schema_version: SchemaVersion = 1
    kind: Literal["rejected"] = "rejected"


@dataclass(frozen=True)
class VersionedRef:
    id: str
    version: str
    hash: str


@dataclass(frozen=True)
class SubmissionRef:
    id: str
    hash: str


@dataclass(frozen=True)
class Failure:
    stage: Literal["direct"]
    code: FailureCode


@dataclass(frozen=True)
class Uncertainty:
    code: str
    refs: tuple[str, ...]
    detail: str


@dataclass(frozen=True)
class TraceProducer:
    kind: Literal["scripted"]
    id: str
    version: str
    artifact_hash: str


@dataclass(frozen=True)
class ModelTraceProducer:
    kind: Literal["model"]
    id: str
    version: str
    artifact_hash: str | None
    prompt_hash: str
    response_hash: str | None
    prompt_version: str


@dataclass(frozen=True)
class ModelOutcome:
    candidate: Candidate | None
    failure: FailureCode | None
    trace: ModelTraceProducer


@dataclass(frozen=True)
class Trace:
    core_version: str
    request_hash: str
    producers: tuple[TraceProducer | ModelTraceProducer, ...]


@dataclass(frozen=True)
class GradingProposal:
    id: str
    bundle_ref: VersionedRef
    submission_ref: SubmissionRef
    plan_ref: VersionedRef
    execution: Literal["ok", "technical_failure"]
    failures: tuple[Failure, ...]
    completeness: Literal["complete", "partial"]
    review: Literal["needs_review"]
    review_reasons: tuple[str, ...]
    decisions: tuple[CriterionDecision, ...]
    score: None
    findings: tuple[Finding, ...]
    checks: tuple[()]
    uncertainties: tuple[Uncertainty, ...]
    trace: Trace


@dataclass(frozen=True)
class Proposed:
    proposal: GradingProposal
    schema_version: SchemaVersion = 1
    kind: Literal["proposal"] = "proposal"


EvaluationResult: TypeAlias = Rejected | Proposed
