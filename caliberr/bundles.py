"""Freeze a draft with the existing exact-value bundle validator; no approval authority."""

from .codec import InvalidContract, bundle_from_wire, hash_json, load_json
from .models import AssessmentBundle, Rejected


def freeze_bundle(source_json: str) -> AssessmentBundle | Rejected:
    """Accept precisely a draft bundle without hash; never repair stale frozen input."""
    try:
        source = load_json(source_json)
        if type(source) is not dict or set(source) != {
            "id",
            "version",
            "condition",
            "method_policy",
            "approval",
            "criteria",
        }:
            raise InvalidContract("/bundle")
        return bundle_from_wire({**source, "hash": hash_json(source)})
    except InvalidContract as exc:
        return Rejected((exc.error,))
