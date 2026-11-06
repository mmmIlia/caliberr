"""Fake protocol tests and narrow independent arithmetic, never live model calls."""

import json
import unittest
from copy import deepcopy
from fractions import Fraction
from typing import Any

from test_direct import ROOT, FakeProvider, envelope, rehash_request, request_for
from test_http_direct import cli_result, fake_server, http_result

from caliberr import decode_request, encode_json, evaluate
from caliberr.direct import ModelEvaluator
from caliberr.models import EvaluationRequest, ModelPlan, Proposed, Rejected


def experimental_request() -> EvaluationRequest:
    raw = json.loads(encode_json(request_for()))
    raw["plan"]["model"]["prompt_version"] = "direct-2-no-spans"
    return rehash_request(raw)


def content() -> dict[str, Any]:
    return {
        "decisions": [
            dict(
                criterion_id=cid,
                level_id="2",
                rationale="FAKE: rationalization is valid for x≠0; denominator tends to 2.",
                unresolved_reason=None,
            )
            for cid in ["L-P", "L-T", "L-C"]
        ]
    }


class NoSpansTests(unittest.TestCase):
    def test_api_cli_without_findings_and_explicit_missing_references(self) -> None:
        request = experimental_request()
        with fake_server(envelope(content())) as (_, endpoint):
            result = http_result(request, endpoint)
            process = cli_result(request, endpoint)
        self.assertEqual(process.returncode, 0)
        self.assertEqual(process.stdout.decode().strip(), encode_json(result))
        self.assertEqual(result.proposal.execution, "ok")
        self.assertFalse(result.proposal.findings)
        self.assertTrue(all(not d.evidence_ids for d in result.proposal.decisions))
        self.assertIn("no source references", encode_json(result))
        self.assertIsNone(result.proposal.score)
        self.assertFalse(result.proposal.checks)

    def test_invalid_fields_empty_reason_and_levels_fail_closed(self) -> None:
        request = experimental_request()
        assert isinstance(request.plan, ModelPlan)
        for field, value in [
            ("rationale", ""),
            ("level_id", "7"),
            ("criterion_id", "invented-criterion"),
            ("evidence_ids", ["forged"]),
            ("producer", "teacher"),
        ]:
            bad = deepcopy(content())
            bad["decisions"][0][field] = value
            result = evaluate(
                request, evaluator=ModelEvaluator(request.plan.model, FakeProvider(envelope(bad)))
            )
            assert isinstance(result, Proposed)
            self.assertEqual(result.proposal.failures[0].code, "malformed_reply")
            self.assertIsNone(result.proposal.score)

    def test_missing_information_is_unresolved_not_level_zero(self) -> None:
        request = experimental_request()
        assert isinstance(request.plan, ModelPlan)
        reply = content()
        for decision in reply["decisions"]:
            decision.update(level_id=None, unresolved_reason="FAKE missing parameter")
        result = evaluate(
            request, evaluator=ModelEvaluator(request.plan.model, FakeProvider(envelope(reply)))
        )
        assert isinstance(result, Proposed)
        self.assertEqual(result.proposal.execution, "ok")
        self.assertTrue(all(d.level_id is None for d in result.proposal.decisions))

    def test_new_experiment_exact_offline_replay_is_not_live_inference(self) -> None:
        root = ROOT / "examples/direct/experiments/groq-no-spans-2026-11-06"
        paths = sorted(root.glob("*/result.json"))
        self.assertEqual(len(paths), 15)
        for path in paths:
            with self.subTest(case=path.parent.name):
                folder = path.parent
                request = decode_request((folder / "request.json").read_text(encoding="utf-8"))
                assert isinstance(request, EvaluationRequest) and isinstance(
                    request.plan, ModelPlan
                )
                port = FakeProvider((folder / "provider_response.bin").read_bytes())
                port.id = "groq-free"
                result = evaluate(request, evaluator=ModelEvaluator(request.plan.model, port))
                self.assertEqual(encode_json(result), path.read_text(encoding="utf-8"))
                self.assertEqual(
                    port.calls, [((folder / "provider_request.json").read_bytes(), 60000)]
                )

    def test_installed_closeout_recordings_and_injected_bad_candidates(self) -> None:
        root = ROOT / "examples/direct/experiments/groq-closeout-2026-11-06"
        self.assertEqual(
            (root / "API-correct/provider_request.json").read_bytes(),
            (root / "CLI-correct/provider_request.json").read_bytes(),
        )
        paths = sorted(root.glob("*/result.json"))
        self.assertEqual(len(paths), 4)
        for path in paths:
            folder = path.parent
            request = decode_request((folder / "request.json").read_text(encoding="utf-8"))
            assert isinstance(request, EvaluationRequest) and isinstance(request.plan, ModelPlan)
            port = FakeProvider((folder / "provider_response.bin").read_bytes())
            port.id = "groq-free"  # Exact historical replay, no new network inference.
            result = evaluate(request, evaluator=ModelEvaluator(request.plan.model, port))
            self.assertEqual(encode_json(result), path.read_text(encoding="utf-8"))
            assert isinstance(result, Proposed)
            self.assertIsNone(result.proposal.score)
            self.assertFalse(result.proposal.checks)
            self.assertFalse(result.proposal.findings)
            self.assertEqual(result.proposal.review, "needs_review")
        folder = root / "API-correct"
        request = decode_request((folder / "request.json").read_text(encoding="utf-8"))
        assert isinstance(request, EvaluationRequest) and isinstance(request.plan, ModelPlan)
        original = json.loads((folder / "provider_response.bin").read_bytes())
        for field, value in (("criterion_id", "FORGED"), ("level_id", "FORGED")):
            bad = deepcopy(original)
            candidate = json.loads(bad["choices"][0]["message"]["content"])
            candidate["decisions"][0][field] = value
            bad["choices"][0]["message"]["content"] = json.dumps(candidate)
            port = FakeProvider(json.dumps(bad).encode("utf-8"))
            port.id = "groq-free"
            result = evaluate(request, evaluator=ModelEvaluator(request.plan.model, port))
            assert isinstance(result, Proposed)
            self.assertEqual(result.proposal.failures[0].code, "malformed_reply")
            self.assertTrue(all(d.level_id is None for d in result.proposal.decisions))
        port = FakeProvider(b"\xff")
        port.id = "groq-free"
        result = evaluate(request, evaluator=ModelEvaluator(request.plan.model, port))
        assert isinstance(result, Proposed)
        self.assertEqual(result.proposal.failures[0].code, "malformed_reply")
        self.assertIsNone(result.proposal.score)

    def test_untrusted_prompt_version_is_rejected_without_type_error(self) -> None:
        values: tuple[Any, ...] = ([], {}, None, 2, "unknown")
        for value in values:
            raw = json.loads(encode_json(request_for()))
            raw["plan"]["model"]["prompt_version"] = value
            self.assertIsInstance(decode_request(json.dumps(raw)), Rejected)

    def test_independent_fraction_counterexamples_not_general_cas(self) -> None:
        x = Fraction(2)
        integrand = x / (x * x - 1)
        decomposition = (1 / (x - 1) - 1 / (x + 1)) / 2
        final_derivative = (1 / (x - 1) + 1 / (x + 1)) / 2
        self.assertEqual((integrand, decomposition), (Fraction(2, 3), Fraction(1, 3)))
        self.assertNotEqual(integrand, decomposition)
        self.assertEqual(final_derivative, integrand)
        residue = 1 / (Fraction(1) - 3)
        self.assertEqual(residue, Fraction(-1, 2))
        self.assertNotEqual(residue, Fraction(1, 2))
        self.assertEqual(2 * residue, -1)  # coefficient of πi for CCW contour
