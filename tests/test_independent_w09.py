"""Independent W09 adversarial review: exact points, provenance and authority."""

import json
import unittest
from decimal import localcontext
from fractions import Fraction
from pathlib import Path

from caliberr import decode_request, evaluate_scored
from caliberr.codec import hash_json
from caliberr.demo import limit_demo_rubric
from caliberr.direct import ModelEvaluator
from caliberr.models import EvaluationRequest, ModelPlan, Proposed
from caliberr.replay import RecordedProvider, UnboundRecordedProvider
from caliberr.scoring import exact_total

ROOT = Path(__file__).resolve().parents[1]
CLOSEOUT = ROOT / "examples/direct/experiments/groq-closeout-2026-11-06"


class IndependentW09Tests(unittest.TestCase):
    def test_large_decimal_sum_matches_rational_arithmetic(self) -> None:
        values = ("9" * 128, "0." + "0" * 124 + "1", "0.01", "0.99")
        scale = 125
        exact = sum((Fraction(value) for value in values), Fraction(0))
        scaled = exact * (10**scale)
        self.assertEqual(scaled.denominator, 1)
        whole, fraction = divmod(scaled.numerator, 10**scale)
        expected = f"{whole}.{fraction:0{scale}d}".rstrip("0").rstrip(".")
        with localcontext() as context:
            context.prec = 2
            context.Emax = 9
            self.assertEqual(exact_total(values), expected)

    def test_same_text_and_rubric_can_yield_different_proposed_points(self) -> None:
        results = []
        for case in ("API-correct", "CLI-correct"):
            folder = CLOSEOUT / case
            request = decode_request((folder / "request.json").read_text("utf-8"))
            self.assertIsInstance(request, EvaluationRequest)
            assert isinstance(request, EvaluationRequest)
            assert isinstance(request.plan, ModelPlan)
            answer = evaluate_scored(
                request,
                evaluator=ModelEvaluator(
                    request.plan.model,
                    RecordedProvider("groq-free", folder / "provider_response.bin"),
                ),
                demo_rubric=limit_demo_rubric(),
            )
            self.assertIsInstance(answer.analysis, Proposed)
            self.assertIsNotNone(answer.scoring)
            assert answer.scoring is not None
            results.append((answer.scoring.total, answer.scoring.authority))
        self.assertEqual([row[0] for row in results], ["6", "5"])
        self.assertTrue(all(row[1] == "synthetic_test_only" for row in results))

    def test_bound_replay_rejects_other_submission(self) -> None:
        """Bound replay must reject a response paired with another submission."""
        request_path = CLOSEOUT / "API-correct" / "request.json"
        original = json.loads(request_path.read_text(encoding="utf-8"))
        original["submission"]["text"] = "2 + 2 = 5."
        content = {key: original["submission"][key] for key in ("id", "format", "text")}
        original["submission"]["hash"] = hash_json(content)
        new_request = decode_request(json.dumps(original, ensure_ascii=False))
        self.assertIsInstance(new_request, EvaluationRequest)
        assert isinstance(new_request, EvaluationRequest)
        assert isinstance(new_request.plan, ModelPlan)
        response_path = CLOSEOUT / "API-correct" / "provider_response.bin"
        evaluator = ModelEvaluator(
            new_request.plan.model, RecordedProvider("groq-free", response_path)
        )
        result = evaluate_scored(
            new_request,
            evaluator=evaluator,
            demo_rubric=limit_demo_rubric(),
        )
        self.assertIsInstance(result.analysis, Proposed)
        self.assertIsNone(result.scoring)
        self.assertEqual(result.scoring_reason, "technical_failure")
        self.assertEqual(result.analysis_origin.kind, "recorded_replay")
        self.assertEqual(result.analysis_origin.binding, "mismatch")
        assert isinstance(result.analysis, Proposed)
        self.assertEqual(result.analysis.proposal.failures[0].code, "adapter_error")
        self.assertFalse(result.official_release)

    def test_unbound_replay_is_explicitly_unverified(self) -> None:
        request_path = CLOSEOUT / "API-correct" / "request.json"
        original = json.loads(request_path.read_text(encoding="utf-8"))
        original["submission"]["text"] = "2 + 2 = 5."
        data = {key: original["submission"][key] for key in ("id", "format", "text")}
        original["submission"]["hash"] = hash_json(data)
        request = decode_request(json.dumps(original, ensure_ascii=False))
        assert isinstance(request, EvaluationRequest)
        assert isinstance(request.plan, ModelPlan)
        provider = UnboundRecordedProvider(
            "groq-free", CLOSEOUT / "API-correct" / "provider_response.bin"
        )
        result = evaluate_scored(
            request,
            evaluator=ModelEvaluator(request.plan.model, provider),
            demo_rubric=limit_demo_rubric(),
        )
        assert result.scoring is not None
        self.assertEqual(result.scoring.total, "6")
        self.assertEqual(result.analysis_origin.kind, "unbound_replay")
        self.assertEqual(result.analysis_origin.binding, "unverified")

    def test_missing_replay_does_not_turn_into_student_zero(self) -> None:
        folder = CLOSEOUT / "API-correct"
        request = decode_request((folder / "request.json").read_text("utf-8"))
        assert isinstance(request, EvaluationRequest)
        assert isinstance(request.plan, ModelPlan)
        result = evaluate_scored(
            request,
            evaluator=ModelEvaluator(
                request.plan.model,
                RecordedProvider("groq-free", ROOT / "nonexistent-replay-response.bin"),
            ),
            demo_rubric=limit_demo_rubric(),
        )
        self.assertIsNone(result.scoring)
        self.assertEqual(result.scoring_reason, "technical_failure")


if __name__ == "__main__":
    unittest.main()
