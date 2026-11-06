"""Independent W06 reviewer probes; not authored by the implementation agent.

Run under Python 3.12 against PR #15. Deliberately includes a check for a
corrupted packaged UTF-8 fixture, to falsify the claimed malformed-reply gate.
"""

import json
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

from caliberr import decode_request, encode_json, evaluate
from caliberr.codec import hash_json
from caliberr.models import (
    Candidate,
    EvaluationRequest,
    Producer,
    Proposed,
    SourceAnchor,
)
from caliberr.scripted import ScriptedEvaluator

ROOT = Path(__file__).resolve().parents[1]


def source_request() -> EvaluationRequest:
    raw = (ROOT / "examples/w06/request.json").read_text(encoding="utf-8")
    request = decode_request(raw)
    if not isinstance(request, EvaluationRequest):
        raise AssertionError("W06 synthetic request must decode")
    return request


def original_candidate(request: EvaluationRequest) -> Candidate:
    candidate = ScriptedEvaluator()(request)
    if not isinstance(candidate, Candidate):
        raise AssertionError("W06 fixture must return a candidate")
    return candidate


class ReviewEvaluator:
    def __init__(self, candidate: Candidate) -> None:
        self.candidate = candidate
        self.producer = Producer("scripted", "L-A1-direct", "1")
        self.calls = 0

    def __call__(self, request: EvaluationRequest) -> Candidate:
        self.calls += 1
        return self.candidate


class GarbledResource:
    def joinpath(self, path: str) -> "GarbledResource":
        return self

    def read_text(self, *, encoding: str) -> str:
        raise UnicodeDecodeError("utf-8", b"\\xff", 0, 1, "invalid start byte")


class IndependentW06Review(unittest.TestCase):
    def test_rehashed_teacher_condition_must_not_reuse_canned_hypothesis(self) -> None:
        raw: dict[str, Any] = json.loads(encode_json(source_request()))
        bundle: dict[str, Any] = raw["bundle"]
        bundle["condition"] += " Extra synthetic condition"
        bundle["hash"] = hash_json({k: v for k, v in bundle.items() if k != "hash"})
        changed = decode_request(json.dumps(raw, ensure_ascii=False))
        self.assertIsInstance(changed, EvaluationRequest)
        assert isinstance(changed, EvaluationRequest)
        result = evaluate(changed, evaluator=ScriptedEvaluator())
        self.assertIsInstance(result, Proposed)
        assert isinstance(result, Proposed)
        self.assertEqual(result.proposal.execution, "ok")
        self.assertFalse(result.proposal.findings)
        self.assertTrue(all(d.level_id is None for d in result.proposal.decisions))
        self.assertIsNone(result.proposal.score)

    def test_false_claim_can_only_be_unverified_hypothesis(self) -> None:
        request = source_request()
        candidate = original_candidate(request)
        altered = replace(
            candidate,
            findings=(replace(candidate.findings[0], claim="2 + 2 = 5"),),
        )
        adapter = ReviewEvaluator(altered)
        result = evaluate(request, evaluator=adapter)
        self.assertIsInstance(result, Proposed)
        assert isinstance(result, Proposed)
        self.assertEqual(adapter.calls, 1)
        self.assertEqual(result.proposal.execution, "ok")
        self.assertEqual(result.proposal.checks, ())
        self.assertIn("unverified_hypothesis", result.proposal.review_reasons)
        self.assertEqual(result.proposal.review, "needs_review")
        self.assertIsNone(result.proposal.score)

    def test_one_corrupted_evidence_reference_discards_entire_candidate(self) -> None:
        request = source_request()
        candidate = original_candidate(request)
        invalid_decision = replace(candidate.decisions[0], evidence_ids=("forged-evidence",))
        invalid = replace(candidate, decisions=(invalid_decision,) + candidate.decisions[1:])
        result = evaluate(request, evaluator=ReviewEvaluator(invalid))
        self.assertIsInstance(result, Proposed)
        assert isinstance(result, Proposed)
        self.assertEqual(result.proposal.execution, "technical_failure")
        self.assertFalse(result.proposal.findings)
        self.assertEqual(result.proposal.failures[0].code, "malformed_reply")
        self.assertIsNone(result.proposal.score)

    def test_unicode_codepoint_anchor_can_bind_exact_original(self) -> None:
        request = source_request()
        new_text = "A😀B"
        source = replace(
            request.submission,
            text=new_text,
            hash=hash_json({
                "id": request.submission.id,
                "format": request.submission.format,
                "text": new_text,
            }),
        )
        changed = replace(request, submission=source)
        candidate = original_candidate(request)
        emoji_span = SourceAnchor(source.hash, 1, 2)
        changed_finding = replace(candidate.findings[0], spans=(emoji_span,))
        changed_candidate = replace(candidate, findings=(changed_finding,))
        result = evaluate(changed, evaluator=ReviewEvaluator(changed_candidate))
        self.assertIsInstance(result, Proposed)
        assert isinstance(result, Proposed)
        self.assertEqual(result.proposal.execution, "ok")
        self.assertEqual(new_text[1:2], "😀")
        self.assertEqual(result.proposal.findings[0].spans[0], emoji_span)
        self.assertIsNone(result.proposal.score)

    def test_invalid_utf8_packaged_fixture_is_a_typed_technical_failure(self) -> None:
        # A malformed packaged resource must not escape as an uncaught UnicodeDecodeError.
        # It is not a student's mathematical error and must not generate a grade.
        request = source_request()
        with patch("caliberr.scripted.files", return_value=GarbledResource()):
            result = evaluate(request, evaluator=ScriptedEvaluator())
        self.assertIsInstance(result, Proposed)
        assert isinstance(result, Proposed)
        self.assertEqual(result.proposal.execution, "technical_failure")
        self.assertIsNone(result.proposal.score)
        self.assertEqual(result.proposal.review, "needs_review")


if __name__ == "__main__":
    unittest.main()
