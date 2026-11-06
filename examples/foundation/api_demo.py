"""Installed public API composition proof. Reads fixed artifacts; never calls a network."""

from pathlib import Path

from caliberr import ComponentInput, decode_request, evaluate_combined, run_component
from caliberr.codec import JSONValue, canonical_json, to_wire
from caliberr.comparison import FAKE_MODES
from caliberr.composition import ComponentResult
from caliberr.demo import limit_demo_rubric, series_demo_rubric
from caliberr.direct import ModelEvaluator
from caliberr.models import EvaluationRequest, ModelPlan
from caliberr.replay import RecordedProvider, UnboundRecordedProvider
from caliberr.testing_component import ControlledComponent


def main() -> None:
    root = Path(__file__).resolve().parent
    rows: list[JSONValue] = []
    for task in ("limit", "series"):
        request_file = root / (
            "../direct/experiments/groq-closeout-2026-11-06/API-correct/request.json"
            if task == "limit"
            else "series-request.json"
        )
        request = decode_request(request_file.read_text(encoding="utf-8"))
        assert isinstance(request, EvaluationRequest) and isinstance(request.plan, ModelPlan)
        rubric = limit_demo_rubric() if task == "limit" else series_demo_rubric()
        response = root / (
            "../direct/experiments/groq-closeout-2026-11-06/API-correct/provider_response.bin"
            if task == "limit"
            else "series-A-fake.json"
        )
        for mode in (None, *FAKE_MODES):
            provider = (
                RecordedProvider(request.plan.model.provider, response)
                if task == "limit"
                else UnboundRecordedProvider(request.plan.model.provider, response)
            )
            component = None if mode is None else ControlledComponent(mode, (request.bundle.hash,))
            result = evaluate_combined(
                request,
                evaluator=ModelEvaluator(request.plan.model, provider),
                demo_rubric=rubric,
                component=component,
            )
            expected = "6" if task == "limit" else "4"
            if mode in (None, "compatible"):
                assert result.scoring is not None and result.scoring.total == expected
            else:
                assert result.scoring is None and result.status == "withheld"
            rows.append(
                {
                    "task": task,
                    "mode": mode or "disabled",
                    "baseline_total": result.direct.scoring.total
                    if result.direct.scoring
                    else None,
                    "final_total": result.scoring.total if result.scoring else None,
                    "status": result.status,
                    "source": to_wire(result.direct.analysis_origin),
                    "component": to_wire(result.component),
                    "rubric_hash": rubric.hash,
                }
            )
        standalone = run_component(
            ComponentInput(request),
            component=ControlledComponent("compatible", (request.bundle.hash,)),
        )
        assert isinstance(standalone, ComponentResult) and standalone.status == "ok"
        rows.append(
            {"task": task, "mode": "fake-only", "component": to_wire(standalone), "scoring": None}
        )
    print(canonical_json(rows))


if __name__ == "__main__":
    main()
