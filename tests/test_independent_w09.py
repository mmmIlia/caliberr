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
from caliberr.replay import RecordedProvider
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
        self.assertEqual(results, [("6", "synthetic_test_only"), ("5", "synthetic_test_only")])

    def test_swapped_recorded_response_is_accepted_for_different_submission(self) -> None:
        """Negative observation: replay does NOT authenticate prompt-response pairing."""
        original = json.loads(
            (CLOSEOUT / "API-correct/request.json").read_text(encoding="utf-8")
        )
        original["submission"]["text"] = "2 + 2 = 5. This is the entire student solution."
        original["submission"]["hash"] = hash_json(
            {key: value for key, value in original["submission"].items() if key != "hash"}
        )
        new_request = decode_request(json.dumps(original, ensure_ascii=False))
        self.assertIsInstance(new_request, EvaluationRequest)
        assert isinstance(new_request, EvaluationRequest)
        assert isinstance(new_request.plan, ModelPlan)
        result = evaluate_scored(
            new_request,
            evaluator=ModelEvaluator(
                new_request.plan.model,
                RecordedProvider(
                    "groq-free", CLOSEOUT / "API-correct/provider_response.bin"
                ),
            ),
            demo_rubric=limit_demo_rubric(),
        )
        # The incorrect outcome is an observed design gap, not a valid student grade.
        self.assertIsInstance(result.analysis, Proposed)
        self.assertIsNotNone(result.scoring)
        assert result.scoring is not None
        self.assertEqual(result.scoring.total, "6")
        self.assertEqual(result.scoring.authority, "synthetic_test_only")
        self.assertFalse(result.official_release)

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
