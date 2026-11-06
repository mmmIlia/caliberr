"""Trusted packaged W02/ADR-0003 fixture; no mathematical inference or network."""

from importlib.resources import files
from time import monotonic_ns

from .codec import InvalidContract, candidate_from_wire, hash_json, load_json, to_wire
from .models import (
    AdapterError,
    Candidate,
    CriterionDecision,
    EvaluationFailure,
    EvaluationRequest,
    Producer,
)

L_A1_REQUEST_HASH = "sha256:33f74c99abb95be786519bf04fbd2157d55af6f83fd77025338f19a46ccf257f"
L_A1_ARTIFACT_HASH = "sha256:a0dae7238610420fbe48b98eafb746397c0204ef8c1e0cd2a573b5d09d8a3064"


class ScriptedEvaluator:
    """Exactly one canned hypothesis; every other request stays explicitly unresolved.

    The only adapter operations are bounded local fixture decoding and hashing; it does
    not call providers, execute math, sleep or retry. It checks its elapsed budget before
    returning. This is not a mechanism for interrupting arbitrary injected Python code.
    """

    @property
    def producer(self) -> Producer:
        return Producer("scripted", "L-A1-direct", "1")

    def __call__(self, request: EvaluationRequest) -> Candidate | EvaluationFailure:
        started = monotonic_ns()
        if hash_json(to_wire(request)) != L_A1_REQUEST_HASH:
            result = Candidate(
                (),
                tuple(
                    CriterionDecision(
                        c.id,
                        None,
                        (),
                        "No scripted hypothesis for this exact request; math not evaluated",
                        "unsupported_fixture",
                    )
                    for c in request.bundle.criteria
                ),
            )
        else:
            try:
                raw = (
                    files("caliberr")
                    .joinpath("fixtures/l_a1_candidate.json")
                    .read_text(encoding="utf-8")
                )
            except UnicodeDecodeError:
                return EvaluationFailure("malformed_reply")
            except OSError as exc:
                raise AdapterError() from exc
            try:
                fixture = load_json(raw)
                if hash_json(fixture) != L_A1_ARTIFACT_HASH:
                    return EvaluationFailure("malformed_reply")
                result = candidate_from_wire(fixture, request, self.producer)
            except InvalidContract:
                return EvaluationFailure("malformed_reply")
        if monotonic_ns() - started > request.plan.timeout_ms * 1_000_000:
            return EvaluationFailure("timeout")
        return result
