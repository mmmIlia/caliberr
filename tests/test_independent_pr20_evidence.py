"""Independent reviewer: characterize seven recorded Groq calls without any network.

These tests do NOT prove live account identity or grading accuracy. They independently
replay exact raw bytes and falsify the model's mathematical statements on two cases.
"""

import json
import unittest
from fractions import Fraction
from pathlib import Path
from typing import Any

from caliberr import decode_request, encode_json, evaluate
from caliberr.direct import ModelEvaluator
from caliberr.models import EvaluationRequest, ModelPlan, Proposed

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "examples/direct/experiments/groq-2026-11-06"
CASES = ("L-A1", "L-W1", "L-A2", "L-U", "C-U", "I-W2", "C-W2")


def raw_json(case: str, filename: str) -> dict[str, Any]:
    return json.loads((EVIDENCE / case / filename).read_bytes())


def content(case: str) -> dict[str, Any]:
    envelope = raw_json(case, "provider_response.bin")
    return json.loads(envelope["choices"][0]["message"]["content"])


class ReplayProvider:
    id = "groq-free"

    def __init__(self, recorded_request: bytes, response: bytes) -> None:
        self.expected_request = recorded_request
        self.response = response
        self.calls = 0

    def complete(self, payload: bytes, *, timeout_ms: int) -> bytes:
        self.calls += 1
        if payload != self.expected_request:
            raise AssertionError("Exact recorded request differs from current code")
        return self.response


class RecordedEvidenceReview(unittest.TestCase):
    def test_exact_seven_recorded_responses_replay_through_core(self) -> None:
        for case in CASES:
            with self.subTest(case=case):
                request_text = (EVIDENCE / case / "request.json").read_text(encoding="utf-8")
                request = decode_request(request_text)
                self.assertIsInstance(request, EvaluationRequest)
                assert isinstance(request, EvaluationRequest)
                self.assertIsInstance(request.plan, ModelPlan)
                assert isinstance(request.plan, ModelPlan)
                provider = ReplayProvider(
                    (EVIDENCE / case / "provider_request.json").read_bytes(),
                    (EVIDENCE / case / "provider_response.bin").read_bytes(),
                )
                replayed = evaluate(
                    request, evaluator=ModelEvaluator(request.plan.model, provider)
                )
                self.assertEqual(provider.calls, 1)
                self.assertIsInstance(replayed, Proposed)
                assert isinstance(replayed, Proposed)
                self.assertIsNone(replayed.proposal.score)
                self.assertEqual(
                    json.loads(encode_json(replayed)), raw_json(case, "result.json")
                )
                self.assertEqual(
                    replayed.proposal.execution,
                    "technical_failure" if case == "L-A1" else "ok",
                )

    def test_boundary_check_rejects_true_model_mistake_but_misses_clipped_quote(self) -> None:
        a1 = raw_json("L-A1", "request.json")["submission"]["text"]
        a1_findings = content("L-A1")["findings"]
        self.assertEqual(len(a1), 170)
        self.assertGreater(a1_findings[2]["spans"][0]["end"], len(a1))
        self.assertEqual(
            a1[a1_findings[1]["spans"][0]["start"]],
            "о",
        )
        self.assertEqual(a1[a1_findings[1]["spans"][0]["start"] - 1], "П")

        contour = raw_json("C-W2", "request.json")["submission"]["text"]
        span = content("C-W2")["findings"][2]["spans"][0]
        excerpt = contour[span["start"] : span["end"]]
        self.assertTrue(0 <= span["start"] < span["end"] <= len(contour))
        self.assertTrue(excerpt.endswith("−π"))
        self.assertTrue(contour.endswith("−πi."))
        self.assertEqual(raw_json("C-W2", "result.json")["proposal"]["execution"], "ok")

    def test_compensating_integral_errors_are_mathematically_not_correct(self) -> None:
        x = Fraction(2)
        actual = x / (x * x - 1)
        wrong_decomposition = Fraction(1, 2) * (1 / (x - 1) - 1 / (x + 1))
        derivative_of_final_antiderivative = Fraction(1, 2) * (
            1 / (x - 1) + 1 / (x + 1)
        )
        self.assertEqual(actual, Fraction(2, 3))
        self.assertEqual(wrong_decomposition, Fraction(1, 3))
        self.assertEqual(derivative_of_final_antiderivative, actual)
        decisions = {d["criterion_id"]: d for d in content("I-W2")["decisions"]}
        self.assertEqual(decisions["I-M"]["level_id"], "2")
        self.assertIn("correctly", decisions["I-M"]["rationale"])

    def test_wrong_residue_is_endorsed_as_full_correctness(self) -> None:
        residue = Fraction(1, 1 - 3)
        self.assertEqual(residue, Fraction(-1, 2))
        decisions = {d["criterion_id"]: d for d in content("C-W2")["decisions"]}
        self.assertEqual(decisions["C-M"]["level_id"], "2")
        self.assertIn("accurately", decisions["C-M"]["rationale"])
        # For positive counterclockwise orientation, 2πi*(-1/2) = -πi.
        self.assertNotEqual(residue, Fraction(1, 2))

    def test_ambiguous_inputs_are_not_abstained_on_in_recorded_replies(self) -> None:
        for case in ("L-U", "C-U"):
            with self.subTest(case=case):
                decisions = content(case)["decisions"]
                self.assertTrue(all(d["level_id"] is not None for d in decisions))
                self.assertTrue(all(d["unresolved_reason"] is None for d in decisions))
                self.assertIsNone(raw_json(case, "result.json")["proposal"]["score"])

    def test_recorded_transport_payloads_contain_no_credential_fields(self) -> None:
        for case in CASES:
            with self.subTest(case=case):
                payload = raw_json(case, "provider_request.json")
                self.assertNotIn("store", payload)
                self.assertNotIn("api_key", payload)
                self.assertNotIn("Authorization", payload)
                self.assertEqual(payload["model"], "openai/gpt-oss-120b")
                self.assertEqual(payload["n"], 1)
                self.assertFalse(payload["stream"])


if __name__ == "__main__":
    unittest.main()
