"""Independent architecture probes: real extension uses and unsupported future roles."""

import unittest
from dataclasses import fields, replace
from typing import cast

from test_scoring import RECORDS, request_for

from caliberr import evaluate_combined, run_component
from caliberr.codec import hash_json, to_wire
from caliberr.composition import (
    AdditionalComponent,
    CombinedResult,
    ComponentInput,
    ComponentProducer,
    ComponentResult,
)
from caliberr.demo import limit_demo_rubric
from caliberr.direct import ModelEvaluator
from caliberr.models import AdapterError, CriterionDecision, EvaluationRequest, ModelPlan, Proposed
from caliberr.replay import RecordedProvider
from caliberr.testing_component import ControlledComponent


class InspectingCritic:
    """Independent opinion-only critic; does not alter the model or scorer."""

    producer = ComponentProducer("standalone-review-critic", "1", "external")

    def __init__(self, verdict: str) -> None:
        self.verdict = verdict
        self.observed: list[ComponentInput] = []

    def __call__(self, data: ComponentInput) -> ComponentResult:
        self.observed.append(data)
        return ComponentResult(
            self.producer,
            hash_json(to_wire(data)),
            (data.request.bundle.criteria[0].id,),
            "Test opinion about first rubric criterion only",
            "ok",
            "conflict" if self.verdict == "conflict" else "compatible",
            "This is NOT verification of mathematics",
        )


class UnexpectedCrash:
    producer = ComponentProducer("crashing-checker", "1", "external")

    def __call__(self, data: ComponentInput) -> ComponentResult:
        raise RuntimeError("Unexpected bug in trusted component")


class OperationalFailure:
    producer = ComponentProducer("expected-checker-error", "1", "external")

    def __call__(self, data: ComponentInput) -> ComponentResult:
        raise AdapterError("Expected external API failure")


class WrongContractRepair:
    producer = ComponentProducer("changing-levels", "1", "external")

    def __call__(self, data: ComponentInput) -> object:
        # An imagined level-changing contract is NOT an accepted ComponentResult.
        return replace(data.decisions[0], level_id="0")


class ArchitectureProbes(unittest.TestCase):
    def _setup(self) -> tuple[EvaluationRequest, ModelEvaluator]:
        request = request_for()
        assert isinstance(request.plan, ModelPlan)
        return request, ModelEvaluator(
            request.plan.model,
            RecordedProvider(
                request.plan.model.provider,
                RECORDS / "API-correct/provider_response.bin",
            ),
        )

    def test_an_independent_critic_can_withhold_scoring_and_still_show_baseline(self) -> None:
        request, evaluator = self._setup()
        critic = InspectingCritic("conflict")
        result = evaluate_combined(
            request,
            evaluator=evaluator,
            demo_rubric=limit_demo_rubric(),
            component=critic,
        )
        self.assertEqual(len(critic.observed), 1)
        self.assertEqual(
            [d.criterion_id for d in critic.observed[0].decisions],
            [c.id for c in request.bundle.criteria],
        )
        self.assertIsNone(result.scoring)
        self.assertEqual(result.scoring_reason, "component_conflict")
        assert result.direct.scoring is not None
        self.assertEqual(result.direct.scoring.total, "6")
        self.assertIsNotNone(result.component)

    def test_compatible_critic_keeps_baseline_without_adding_facts(self) -> None:
        request, evaluator = self._setup()
        result = evaluate_combined(
            request,
            evaluator=evaluator,
            demo_rubric=limit_demo_rubric(),
            component=InspectingCritic("compatible"),
        )
        assert result.scoring is not None
        self.assertEqual(result.scoring.total, "6")
        assert isinstance(result.direct.analysis, Proposed)
        self.assertEqual(result.direct.analysis.proposal.checks, ())
        self.assertFalse(result.official_release)

    def test_expected_failure_is_withheld_unexpected_bug_propagates(self) -> None:
        request, evaluator = self._setup()
        result = evaluate_combined(
            request,
            evaluator=evaluator,
            demo_rubric=limit_demo_rubric(),
            component=OperationalFailure(),
        )
        self.assertEqual(result.status, "withheld")
        self.assertIsNone(result.scoring)
        assert result.component is not None
        self.assertEqual(result.component.status, "tool_error")
        _, second_evaluator = self._setup()
        with self.assertRaises(RuntimeError):
            evaluate_combined(
                request,
                evaluator=second_evaluator,
                demo_rubric=limit_demo_rubric(),
                component=UnexpectedCrash(),
            )

    def test_level_rewriting_requires_a_different_contract(self) -> None:
        request, evaluator = self._setup()
        result = evaluate_combined(
            request,
            evaluator=evaluator,
            demo_rubric=limit_demo_rubric(),
            component=cast(AdditionalComponent, WrongContractRepair()),
        )
        self.assertEqual(result.status, "withheld")
        self.assertIsNone(result.scoring)
        assert result.component is not None
        self.assertEqual(result.component.status, "tool_error")

    def test_no_structural_claim_or_graph_output_channel_exists_yet(self) -> None:
        # Source-based interface test: no claim/assumption IR or typed verifier
        # result is currently available at the extension boundary.
        incoming = {f.name for f in fields(ComponentInput)}
        outgoing = {f.name for f in fields(ComponentResult)}
        final = {f.name for f in fields(CombinedResult)}
        self.assertEqual(incoming, {"request", "decisions"})
        self.assertEqual(
            outgoing,
            {"producer", "input_hash", "criterion_ids", "scope", "status", "verdict", "detail"},
        )
        self.assertEqual(
            final,
            {
                "direct",
                "component",
                "scoring",
                "scoring_reason",
                "status",
                "component_state",
                "schema_version",
                "kind",
                "review",
                "official_release",
                "stage_note",
            },
        )
        self.assertNotIn("claims", incoming)
        self.assertNotIn("witness", outgoing)
        self.assertNotIn("checks", final)
        self.assertNotIn("steps", outgoing)

    def test_standalone_accepts_forged_decision_data_from_trusted_caller(self) -> None:
        request, _ = self._setup()
        forged = CriterionDecision("not-in-bundle", "not-a-level", (), "fake", None)
        result = run_component(
            ComponentInput(request, (forged,)),
            component=ControlledComponent("compatible", (request.bundle.hash,)),
        )
        assert isinstance(result, ComponentResult)
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.verdict, "compatible")


if __name__ == "__main__":
    unittest.main()
