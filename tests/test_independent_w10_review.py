"""Independent W10 probes: public component boundaries and failure semantics."""

import unittest
from dataclasses import replace

from test_scoring import RECORDS, request_for

from caliberr import ComponentInput, evaluate_combined, run_component
from caliberr.codec import hash_json, to_wire
from caliberr.composition import ComponentProducer, ComponentResult
from caliberr.demo import limit_demo_rubric
from caliberr.direct import ModelEvaluator
from caliberr.models import CriterionDecision, ModelPlan
from caliberr.replay import RecordedProvider
from caliberr.testing_component import ControlledComponent


class CrashingComponent:
    producer = ComponentProducer("crashing-external", "1", "external")

    def __call__(self, data: ComponentInput) -> ComponentResult:
        raise RuntimeError("component programming bug")


class ForeignResultComponent:
    producer = ComponentProducer("external-verifier", "1", "external")

    def __call__(self, data: ComponentInput) -> ComponentResult:
        return ComponentResult(
            self.producer,
            hash_json(to_wire(data)),
            ("foreign-criterion",),
            "Specific fake criterion",
            "ok",
            "compatible",
            "Not a trusted math result",
        )


class IndependentW10Review(unittest.TestCase):
    def _direct(self) -> tuple[object, ModelEvaluator]:
        request = request_for()
        assert isinstance(request.plan, ModelPlan)
        port = RecordedProvider(
            request.plan.model.provider, RECORDS / "API-correct/provider_response.bin"
        )
        return request, ModelEvaluator(request.plan.model, port)

    def test_typed_external_component_cannot_return_foreign_criterion(self) -> None:
        request, evaluator = self._direct()
        result = evaluate_combined(
            request,
            evaluator=evaluator,
            demo_rubric=limit_demo_rubric(),
            component=ForeignResultComponent(),
        )
        self.assertIsNotNone(result.component)
        assert result.component is not None
        self.assertEqual(result.component.status, "tool_error")
        self.assertIsNone(result.scoring)
        self.assertEqual(result.status, "withheld")
        assert result.direct.scoring is not None
        self.assertEqual(result.direct.scoring.total, "6")

    def test_unexpected_component_error_propagates_instead_of_isolating(self) -> None:
        """Observed limitation, not a passing failure-isolation requirement."""
        request, evaluator = self._direct()
        with self.assertRaises(RuntimeError):
            evaluate_combined(
                request,
                evaluator=evaluator,
                demo_rubric=limit_demo_rubric(),
                component=CrashingComponent(),
            )

    def test_standalone_accepts_inconsistent_decisions_in_untrusted_python_call(self) -> None:
        """Observed limit: standalone validates request but not supplied decisions."""
        request, _ = self._direct()
        fake = ControlledComponent("compatible", (request.bundle.hash,))
        bad_decision = CriterionDecision(
            "not-in-rubric", "not-a-level", (), "Fabricated", None
        )
        result = run_component(
            ComponentInput(request, (bad_decision,)), component=fake
        )
        self.assertIsInstance(result, ComponentResult)
        assert isinstance(result, ComponentResult)
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.verdict, "compatible")

    def test_bound_input_hash_depends_on_changed_decisions(self) -> None:
        request, _ = self._direct()
        original = CriterionDecision("L-P", "2", (), "Correct", None)
        changed = replace(original, level_id="1")
        one = ComponentInput(request, (original,))
        two = ComponentInput(request, (changed,))
        self.assertNotEqual(hash_json(to_wire(one)), hash_json(to_wire(two)))
        fake = ControlledComponent("compatible", (request.bundle.hash,))
        first = run_component(one, component=fake)
        second = run_component(two, component=fake)
        assert isinstance(first, ComponentResult) and isinstance(second, ComponentResult)
        self.assertNotEqual(first.input_hash, second.input_hash)


if __name__ == "__main__":
    unittest.main()
