"""Executable independent-stage proof. All additional verdicts are explicitly test-only."""

import json
import unittest
from dataclasses import replace
from pathlib import Path

from test_direct import FakeProvider
from test_scoring import RECORDS, fake_reply, request_for

from caliberr import CombinedResult, ComponentInput, encode_json, evaluate_combined, run_component
from caliberr.codec import hash_json, to_wire
from caliberr.composition import ComponentProducer, ComponentResult
from caliberr.demo import limit_demo_rubric, series_demo_bundle, series_demo_rubric
from caliberr.direct import ModelEvaluator
from caliberr.models import EvaluationRequest, ModelPlan, Proposed, Rejected
from caliberr.replay import RecordedProvider
from caliberr.scoring import evaluate_scored
from caliberr.testing_component import ControlledComponent

ROOT = Path(__file__).resolve().parents[1]


class TestOnlyExternalComponent:
    """A separately written component: no provider, model adapter or scoring dependency."""

    producer = ComponentProducer("independent-test-component", "7", "test_fake")

    def __init__(self) -> None:
        self.calls: list[ComponentInput] = []

    def __call__(self, data: ComponentInput) -> ComponentResult:
        self.calls.append(data)
        return ComponentResult(
            self.producer,
            hash_json(to_wire(data)),
            (data.request.bundle.criteria[0].id,),
            "FAKE contradiction of first proposed criterion only",
            "ok",
            "conflict",
            "Controlled contradictory opinion, not a checked mathematical fact",
        )


class CompositionTests(unittest.TestCase):
    def test_direct_only_matches_accepted_v3_and_disable_has_no_effect(self) -> None:
        request = request_for()
        assert isinstance(request.plan, ModelPlan)

        settings = request.plan.model

        def evaluator() -> ModelEvaluator:
            return ModelEvaluator(
                settings,
                RecordedProvider("groq-free", RECORDS / "API-correct/provider_response.bin"),
            )

        direct = evaluate_scored(request, evaluator=evaluator(), demo_rubric=limit_demo_rubric())
        combined = evaluate_combined(
            request, evaluator=evaluator(), demo_rubric=limit_demo_rubric(), component=None
        )
        self.assertEqual(combined.direct, direct)
        self.assertEqual(combined.scoring, direct.scoring)
        self.assertEqual(combined.component_state, "disabled")
        self.assertIsNone(combined.component)
        self.assertEqual(combined.schema_version, 4)

    def test_separate_independent_component_receives_proposals_and_gates_score(self) -> None:
        request = request_for()
        assert isinstance(request.plan, ModelPlan)
        component = TestOnlyExternalComponent()
        result = evaluate_combined(
            request,
            evaluator=ModelEvaluator(
                request.plan.model,
                RecordedProvider("groq-free", RECORDS / "API-correct/provider_response.bin"),
            ),
            demo_rubric=limit_demo_rubric(),
            component=component,
        )
        self.assertEqual(len(component.calls), 1)
        self.assertEqual(component.calls[0].request, request)
        self.assertEqual(component.calls[0].decisions[0].level_id, "2")
        assert result.direct.scoring is not None and result.component is not None
        self.assertEqual(result.direct.scoring.total, "6")
        self.assertIsNone(result.scoring)
        self.assertEqual(result.scoring_reason, "component_conflict")
        self.assertEqual(result.component.producer, component.producer)
        self.assertEqual(result.component.criterion_ids, ("L-P",))
        self.assertFalse(result.official_release)

    def test_all_component_modes_and_repeat(self) -> None:
        request = request_for()
        assert isinstance(request.plan, ModelPlan)
        settings = request.plan.model
        for mode in ["compatible", "conflict", "unknown", "unsupported", "error", "timeout"]:
            # Literal modes are selected explicitly; no dynamic plugin loading.
            from caliberr.comparison import FAKE_MODES

            selected = next(m for m in FAKE_MODES if m == mode)

            def run() -> CombinedResult:
                return evaluate_combined(
                    request,
                    evaluator=ModelEvaluator(
                        settings,
                        RecordedProvider(
                            "groq-free", RECORDS / "API-correct/provider_response.bin"
                        ),
                    ),
                    demo_rubric=limit_demo_rubric(),
                    component=ControlledComponent(selected, (request.bundle.hash,)),
                )

            first = run()
            second = run()
            self.assertEqual(encode_json(first), encode_json(second))
            assert first.component is not None
            self.assertEqual(first.component_state, "executed")
            if mode == "compatible":
                assert first.scoring is not None
                self.assertEqual(first.scoring.total, "6")
            else:
                self.assertIsNone(first.scoring)
                self.assertEqual(first.status, "withheld")
                assert first.direct.scoring is not None
                self.assertEqual(first.direct.scoring.total, "6")

    def test_second_task_different_rubric_and_fake_only(self) -> None:
        from caliberr import decode_request

        request = decode_request((ROOT / "examples/foundation/series-request.json").read_text())
        assert isinstance(request, EvaluationRequest) and isinstance(request.plan, ModelPlan)
        self.assertEqual(request.bundle, series_demo_bundle())
        component = ControlledComponent("compatible", (request.bundle.hash,))
        standalone = run_component(ComponentInput(request), component=component)
        assert isinstance(standalone, ComponentResult)
        self.assertEqual(standalone.status, "ok")
        self.assertEqual(standalone.producer.kind, "test_fake")
        port = FakeProvider(fake_reply(request, ("justified", "stated")))
        port.id = request.plan.model.provider
        result = evaluate_combined(
            request,
            evaluator=ModelEvaluator(request.plan.model, port),
            demo_rubric=series_demo_rubric(),
            component=component,
        )
        assert result.scoring is not None
        self.assertEqual([c.points for c in result.scoring.criteria], ["3.5", "0.5"])
        self.assertEqual(result.scoring.total, "4")
        self.assertEqual(result.scoring.max_total, "4")
        unsupported = run_component(
            ComponentInput(request),
            component=ControlledComponent("compatible", ("unrelated-hash",)),
        )
        assert isinstance(unsupported, ComponentResult)
        self.assertEqual(unsupported.status, "unsupported")

    def test_direct_failure_skips_component_and_unknown_never_becomes_zero(self) -> None:
        request = request_for()
        assert isinstance(request.plan, ModelPlan)
        extra = TestOnlyExternalComponent()
        port = FakeProvider(TimeoutError())
        port.id = "groq-free"
        failed = evaluate_combined(
            request,
            evaluator=ModelEvaluator(request.plan.model, port),
            demo_rubric=limit_demo_rubric(),
            component=extra,
        )
        self.assertEqual(failed.status, "technical_failure")
        self.assertEqual(failed.component_state, "skipped")
        self.assertFalse(extra.calls)
        self.assertIsNone(failed.scoring)
        port = FakeProvider(fake_reply(request, (None, "2", "2")))
        port.id = "groq-free"
        result = evaluate_combined(
            request,
            evaluator=ModelEvaluator(request.plan.model, port),
            demo_rubric=limit_demo_rubric(),
            component=ControlledComponent("compatible", (request.bundle.hash,)),
        )
        assert result.scoring is not None
        self.assertIsNone(result.scoring.total)
        self.assertEqual(result.scoring.completeness, "partial")

    def test_malformed_or_foreign_component_result_isolated(self) -> None:
        request = request_for()
        assert isinstance(request.plan, ModelPlan)
        baseline = evaluate_scored(
            request,
            evaluator=ModelEvaluator(
                request.plan.model,
                RecordedProvider("groq-free", RECORDS / "API-correct/provider_response.bin"),
            ),
            demo_rubric=limit_demo_rubric(),
        )
        assert isinstance(baseline.analysis, Proposed)
        valid = run_component(
            ComponentInput(request, baseline.analysis.proposal.decisions),
            component=ControlledComponent("compatible", (request.bundle.hash,)),
        )
        assert isinstance(valid, ComponentResult)
        expected_producer = valid.producer
        for result in [
            replace(valid, input_hash="foreign"),
            replace(valid, producer=ComponentProducer("forged", "1", "external")),
            replace(valid, criterion_ids=("unknown",)),
            replace(valid, status="unknown", verdict="compatible"),
            replace(valid, detail=""),
        ]:

            class BadComponent:
                producer = expected_producer

                def __call__(self, data: ComponentInput) -> ComponentResult:
                    return result

            combined = evaluate_combined(
                request,
                evaluator=ModelEvaluator(
                    request.plan.model,
                    RecordedProvider("groq-free", RECORDS / "API-correct/provider_response.bin"),
                ),
                demo_rubric=limit_demo_rubric(),
                component=BadComponent(),
            )
            self.assertIsNone(combined.scoring)
            assert combined.component is not None
            self.assertEqual(combined.component.status, "tool_error")

    def test_component_reply_is_bound_to_proposals_not_just_submission(self) -> None:
        request = request_for()
        first = run_component(
            ComponentInput(request),
            component=ControlledComponent("compatible", (request.bundle.hash,)),
        )
        assert isinstance(first, ComponentResult)
        expected_producer = first.producer
        saved_result: ComponentResult = first

        class StaleComponent:
            producer = expected_producer

            def __call__(self, data: ComponentInput) -> ComponentResult:
                return saved_result

        # Same request, different actual stage input (now including model decisions).
        assert isinstance(request.plan, ModelPlan)
        result = evaluate_combined(
            request,
            evaluator=ModelEvaluator(
                request.plan.model,
                RecordedProvider("groq-free", RECORDS / "API-correct/provider_response.bin"),
            ),
            demo_rubric=limit_demo_rubric(),
            component=StaleComponent(),
        )
        assert result.component is not None
        self.assertEqual(result.component.status, "tool_error")
        self.assertIsNone(result.scoring)

    def test_invalid_input_does_not_run_either_stage_or_gain_teacher_authority(self) -> None:
        raw = json.loads(encode_json(request_for()))
        raw["bundle"]["approval"]["status"] = "TEACHER_APPROVED"
        # Decode rejects before an application can route the request to components.
        from caliberr import decode_request

        self.assertIsInstance(decode_request(json.dumps(raw)), Rejected)
        request = request_for()
        bad = replace(request, bundle=replace(request.bundle, hash="stale"))
        assert isinstance(request.plan, ModelPlan)
        port = FakeProvider(fake_reply(request, ("2", "2", "2")))
        port.id = "groq-free"
        component = TestOnlyExternalComponent()
        result = evaluate_combined(
            bad,
            evaluator=ModelEvaluator(request.plan.model, port),
            demo_rubric=limit_demo_rubric(),
            component=component,
        )
        self.assertFalse(port.calls)
        self.assertFalse(component.calls)
        self.assertIsNone(result.scoring)
        self.assertEqual(result.status, "rejected")
