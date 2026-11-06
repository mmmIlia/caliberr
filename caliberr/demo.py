"""One built-in synthetic authority selected by trusted application code, never request JSON."""

import json
from importlib.resources import files

from .models import VersionedRef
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
