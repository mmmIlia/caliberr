"""One built-in synthetic authority selected by trusted application code, never request JSON."""

import json
from importlib.resources import files

from .models import AssessmentBundle, VersionedRef
from .scoring import DemoCriterion, DemoLevel, DemoRubric


def limit_demo_rubric() -> DemoRubric:
    """Not teacher approval. No user-supplied path, ID, JSON or points parameter."""
    value = json.loads(
        files("caliberr").joinpath("fixtures/limit_demo_rubric.json").read_text("utf-8")
    )
    return DemoRubric(
        value["id"],
        value["version"],
        value["hash"],
        VersionedRef(**value["bundle_ref"]),
        tuple(
            DemoCriterion(
                c["id"], c["max_points"], tuple(DemoLevel(**level) for level in c["levels"])
            )
            for c in value["criteria"]
        ),
    )


def series_demo_bundle() -> AssessmentBundle:
    """A second independently authored task, not the limit fixture or teacher authority."""
    from .bundles import freeze_bundle

    source = {
        "id": "arithmetic-series",
        "version": "synthetic-1",
        "condition": "Найти сумму 1+2+…+n для n∈N, n≥1. Любой обоснованный метод.",
        "method_policy": {"kind": "unrestricted", "text": "Любой обоснованный метод"},
        "approval": {"status": "NOT_TEACHER_APPROVED", "reference": None},
        "criteria": [
            {
                "id": "S-formula",
                "description": "Формула суммы и её обоснование",
                "max_points": "3.5",
                "levels": [
                    {"id": "absent", "description": "Не обосновано", "points": None},
                    {"id": "justified", "description": "Обосновано", "points": None},
                ],
            },
            {
                "id": "S-domain",
                "description": "Область n∈N, n≥1",
                "max_points": "0.5",
                "levels": [
                    {"id": "absent", "description": "Не указано", "points": None},
                    {"id": "stated", "description": "Указано", "points": None},
                ],
            },
        ],
    }
    bundle = freeze_bundle(json.dumps(source, ensure_ascii=False))
    assert isinstance(bundle, AssessmentBundle)
    return bundle


def series_demo_rubric() -> DemoRubric:
    """Explicit trusted application selection, different IDs/levels and Decimal weights."""
    from .scoring import freeze_demo_rubric

    bundle = series_demo_bundle()
    return freeze_demo_rubric(
        DemoRubric(
            "series-demo",
            "1",
            "",
            VersionedRef(bundle.id, bundle.version, bundle.hash),
            (
                DemoCriterion(
                    "S-formula", "3.5", (DemoLevel("absent", "0"), DemoLevel("justified", "3.5"))
                ),
                DemoCriterion(
                    "S-domain", "0.5", (DemoLevel("absent", "0"), DemoLevel("stated", "0.5"))
                ),
            ),
        )
    )
