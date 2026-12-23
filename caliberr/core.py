"""One direct call, strict candidate/provenance boundary and an unverified proposal."""

from .codec import (
    InvalidContract,
    candidate_from_wire,
    hash_json,
    to_wire,
    validate_model_trace,
    validate_producer,
    validate_request,
)
from .models import (
    CORE_VERSION,
    AdapterError,
    Candidate,
    CriterionDecision,
    DirectEvaluator,
    EvaluationFailure,
    EvaluationRequest,
    EvaluationResult,
    Failure,
    FailureCode,
    GradingProposal,
    ModelOutcome,
    ModelPlan,
    ModelTraceProducer,
    Proposed,
    Rejected,
    SubmissionRef,
    Trace,
    TraceProducer,
    Uncertainty,
    VersionedRef,
)


def evaluate(request: EvaluationRequest, *, evaluator: DirectEvaluator) -> EvaluationResult:
    """Validate before effects; never turn a draft or operational failure into a score.

    The injected adapter is trusted executable code, not a sandboxed plugin. It must
    enforce the supplied timeout during any waiting. Core calls it once, without retry.
    Unexpected program exceptions propagate to the caller.
    """
    validated = validate_request(request)
    if isinstance(validated, Rejected):
        return validated
    request = validated
    failure: FailureCode | None = None
    candidate = Candidate((), ())
    producers: tuple[TraceProducer | ModelTraceProducer, ...] = ()
    is_model = isinstance(request.plan, ModelPlan)
    try:
        producer = validate_producer(evaluator.producer, "model" if is_model else "scripted")
        if isinstance(request.plan, ModelPlan) and (producer.id, producer.version) != (
            request.plan.model.provider,
            request.plan.model.model,
        ):
            raise InvalidContract()
    except (InvalidContract, UnicodeError, RecursionError):
        failure = "malformed_reply"
    else:
        try:
            reply = evaluator(request)
        except TimeoutError:
            failure = "timeout"
        except AdapterError:
            failure = "adapter_error"
        else:
            if type(reply) is ModelOutcome:
                try:
                    if not is_model or (reply.candidate is None) == (reply.failure is None):
                        raise InvalidContract()
                    trace = validate_model_trace(reply.trace, request, reply.candidate)
                    producers = (trace,)
                    if reply.failure is not None:
                        reply = EvaluationFailure(reply.failure)
                    else:
                        assert reply.candidate is not None
                        reply = reply.candidate
                except (InvalidContract, UnicodeError, RecursionError):
                    reply = EvaluationFailure("malformed_reply")
            elif is_model and type(reply) is Candidate:
                reply = EvaluationFailure("malformed_reply")
            if type(reply) is EvaluationFailure:
                failure = (
                    reply.code
                    if type(reply.code) is str
                    and reply.code in ("timeout", "adapter_error", "malformed_reply")
                    else "malformed_reply"
                )
            else:
                try:
                    if type(reply) is not Candidate:
                        raise InvalidContract()
                    candidate = candidate_from_wire(to_wire(reply), request, producer)
                    artifact_hash = hash_json(to_wire(candidate))
                    if not is_model:
                        producers = (
                            TraceProducer("scripted", producer.id, producer.version, artifact_hash),
                        )
                except (InvalidContract, UnicodeError, RecursionError):
                    failure = "malformed_reply"

    if failure is not None:
        candidate = Candidate(
            (),
            tuple(
                CriterionDecision(
                    c.id,
                    None,
                    (),
                    "Direct evaluator failed; no student conclusion",
                    "technical_failure",
                )
                for c in request.bundle.criteria
            ),
        )
        producers = tuple(
            p for p in producers if isinstance(p, ModelTraceProducer) and p.artifact_hash is None
        )

    reasons = ["draft_rubric"]
    uncertainties = [
        Uncertainty(
            "policy_pending",
            tuple(c.id for c in request.bundle.criteria),
            "O-01; математический checker не запускался",
        )
    ]
    if candidate.findings or any(d.level_id is not None for d in candidate.decisions):
        reasons.append("unverified_hypothesis")
    if request.submission.interpretations:
        reasons.append("ambiguous_parse")
        uncertainties.append(
            Uncertainty(
                "ambiguous_parse",
                tuple(i.id for i in request.submission.interpretations),
                "Выбор разбора unknown",
            )
        )
    if failure is not None:
        reasons.append("technical_failure")
        uncertainties.append(
            Uncertainty("technical_failure", (), "Direct evaluator failed; no mathematical verdict")
        )
    if is_model:
        uncertainties.append(
            Uncertainty(
                "unverified_model",
                tuple(c.id for c in request.bundle.criteria),
                "Model output is an unverified hypothesis; no mathematical checker or scoring ran"
                + (
                    "; experimental no-spans: no source references"
                    if isinstance(request.plan, ModelPlan)
                    and request.plan.model.prompt_version
                    in (
                        "direct-2-no-spans",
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
                    else ""
                ),
            )
        )
    request_hash = hash_json(to_wire(request))
    proposal_hash = hash_json(
        {
            "request_hash": request_hash,
            "core_version": CORE_VERSION,
            "failure": failure,
            "producers": to_wire(producers),
        }
    )
    return Proposed(
        GradingProposal(
            id="proposal-" + proposal_hash.removeprefix("sha256:"),
            bundle_ref=VersionedRef(request.bundle.id, request.bundle.version, request.bundle.hash),
            submission_ref=SubmissionRef(request.submission.id, request.submission.hash),
            plan_ref=VersionedRef(request.plan.id, request.plan.version, request.plan.hash),
            execution="technical_failure" if failure else "ok",
            failures=(Failure("direct", failure),) if failure else (),
            completeness="complete"
            if all(d.level_id is not None for d in candidate.decisions)
            else "partial",
            review="needs_review",
            review_reasons=tuple(reasons),
            decisions=candidate.decisions,
            score=None,
            findings=candidate.findings,
            checks=(),
            uncertainties=tuple(uncertainties),
            trace=Trace(CORE_VERSION, request_hash, producers),
        ),
        schema_version=request.schema_version,
    )
