"""Execution-source metadata, separate from unchanged historical model traces."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class AnalysisOrigin:
    kind: Literal["injected", "live_transport", "recorded_replay", "unbound_replay"] = "injected"
    binding: Literal[
        "not_checked", "matched", "mismatch", "unavailable", "unverified", "not_applicable"
    ] = "unverified"


def origin_of(value: object) -> AnalysisOrigin:
    origin = getattr(value, "origin", None)
    return origin if type(origin) is AnalysisOrigin else AnalysisOrigin()
