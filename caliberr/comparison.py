"""Bounded offline A/B harness using production analysis, composition and scoring."""

import argparse
import hashlib
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .codec import (
    MAX_JSON_BYTES,
    InvalidContract,
    JSONValue,
    decode_request,
    encode_json,
    hash_json,
    load_json,
    to_wire,
)
from .composition import CombinedResult, evaluate_combined
from .demo import limit_demo_rubric, series_demo_rubric
from .direct import ModelEvaluator
from .models import ModelPlan, Proposed, Rejected
from .replay import RecordedProvider, UnboundRecordedProvider
from .testing_component import ControlledComponent, FakeMode

FAKE_MODES: tuple[FakeMode, ...] = (
    "compatible",
    "conflict",
    "unknown",
    "unsupported",
    "error",
    "timeout",
)


class InvalidManifest(ValueError):
    """Manifest structure/version/hash error, safe constant diagnostics only."""


@dataclass(frozen=True)
class Variant:
    id: str
    version: str


@dataclass(frozen=True)
class Source:
    variant_id: str
    mode: str
    path: str | None
    hash: str | None
    component: str | None


@dataclass(frozen=True)
class Case:
    id: str
    request: str
    request_hash: str
    bundle_hash: str
    submission_hash: str
    rubric: str
    rubric_hash: str
    sources: tuple[Source, ...]


@dataclass(frozen=True)
class Manifest:
    id: str
    version: str
    hash: str
    variants: tuple[Variant, ...]
    cases: tuple[Case, ...]
    schema_version: Literal[1] = 1


@dataclass(frozen=True)
class ArmResult:
    variant: Variant
    source: Source
    config_hash: str
    result: CombinedResult | None
    error: str | None


@dataclass(frozen=True)
class CaseComparison:
    id: str
    request_hash: str
    bundle_hash: str
    submission_hash: str
    arms: tuple[ArmResult, ...]
    differences: tuple[str, ...]


@dataclass(frozen=True)
class ArmSummary:
    variant_id: str
    execution_failures: int
    component_errors: int
    unresolved_criteria: int
    withheld_totals: int


@dataclass(frozen=True)
class Summary:
    cases: int
    level_pairs_compared: int
    level_vectors_equal: int
    score_pairs_compared: int
    totals_equal: int
    status_changes: int
    arms: tuple[ArmSummary, ...]
    accuracy: None = None
    mae: None = None
    quality_note: str = (
        "No teacher-approved gold. Counts describe scenarios/agreement, not mathematical accuracy."
    )


@dataclass(frozen=True)
class ComparisonReport:
    manifest: Manifest
    cases: tuple[CaseComparison, ...]
    summary: Summary
    schema_version: Literal[1] = 1
    kind: Literal["offline_comparison"] = "offline_comparison"
    runner_version: str = "foundation-1"
    network_calls: Literal[0] = 0


def _object(value: JSONValue, keys: str) -> dict[str, JSONValue]:
    if type(value) is not dict or set(value) != set(keys.split()):
        raise InvalidManifest("Invalid manifest fields")
    return value


def _text(value: JSONValue) -> str:
    if type(value) is not str or not value or len(value.encode("utf-8")) > 1024:
        raise InvalidManifest("Invalid manifest string")
    return value


def _array(value: JSONValue) -> list[JSONValue]:
    if type(value) is not list:
        raise InvalidManifest("Invalid manifest array")
    return value


def _read(path: Path) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(MAX_JSON_BYTES + 1)
    if len(data) > MAX_JSON_BYTES:
        raise OSError("Input exceeds bound")
    return data


def read_manifest(path: Path) -> Manifest:
    try:
        obj = _object(
            load_json(_read(path).decode("utf-8", errors="strict")),
            "schema_version id version hash variants cases",
        )
        if type(obj["schema_version"]) is not int or obj["schema_version"] != 1:
            raise InvalidManifest("Unsupported manifest version")
        if obj["hash"] != hash_json({k: v for k, v in obj.items() if k != "hash"}):
            raise InvalidManifest("Manifest hash mismatch")
        variants = []
        for raw in _array(obj["variants"]):
            value = _object(raw, "id version")
            variants.append(Variant(_text(value["id"]), _text(value["version"])))
        if len(variants) != 2 or variants[0].id == variants[1].id:
            raise InvalidManifest("Exactly two distinct variants required")
        cases = []
        for raw in _array(obj["cases"]):
            value = _object(
                raw,
                "id request request_hash bundle_hash submission_hash rubric rubric_hash sources",
            )
            sources = []
            for item in _array(value["sources"]):
                source = _object(item, "variant_id mode path hash component")
                sources.append(
                    Source(
                        _text(source["variant_id"]),
                        _text(source["mode"]),
                        None if source["path"] is None else _text(source["path"]),
                        None if source["hash"] is None else _text(source["hash"]),
                        None if source["component"] is None else _text(source["component"]),
                    )
                )
            if tuple(s.variant_id for s in sources) != tuple(v.id for v in variants):
                raise InvalidManifest("Each case must contain both variants in declared order")
            cases.append(
                Case(
                    _text(value["id"]),
                    _text(value["request"]),
                    _text(value["request_hash"]),
                    _text(value["bundle_hash"]),
                    _text(value["submission_hash"]),
                    _text(value["rubric"]),
                    _text(value["rubric_hash"]),
                    tuple(sources),
                )
            )
        if not 5 <= len(cases) <= 10 or len({c.id for c in cases}) != len(cases):
            raise InvalidManifest("Five to ten unique case IDs required")
        return Manifest(
            _text(obj["id"]),
            _text(obj["version"]),
            _text(obj["hash"]),
            tuple(variants),
            tuple(cases),
        )
    except (OSError, UnicodeError, InvalidContract) as exc:
        raise InvalidManifest("Unreadable or malformed manifest") from exc


@dataclass(frozen=True)
class _TimeoutProvider:
    id: str

    def complete(self, payload: bytes, *, timeout_ms: int) -> bytes:
        raise TimeoutError()


def _arm(case: Case, variant: Variant, source: Source, root: Path) -> ArmResult:
    config_hash = hash_json(
        {
            "variant": to_wire(variant),
            "source": to_wire(source),
            "rubric": case.rubric,
            "rubric_hash": case.rubric_hash,
        }
    )

    def failure(code: str) -> ArmResult:
        return ArmResult(variant, source, config_hash, None, code)

    try:
        request = decode_request(_read(root / case.request).decode("utf-8", errors="strict"))
    except (OSError, UnicodeError):
        return failure("invalid_request")
    if isinstance(request, Rejected) or not isinstance(request.plan, ModelPlan):
        return failure("invalid_request")
    if (hash_json(to_wire(request)), request.bundle.hash, request.submission.hash) != (
        case.request_hash,
        case.bundle_hash,
        case.submission_hash,
    ):
        return failure("input_hash_mismatch")
    if case.rubric == "limit-demo":
        rubric = limit_demo_rubric()
    elif case.rubric == "series-demo":
        rubric = series_demo_rubric()
    else:
        return failure("unsupported_rubric")
    if rubric.hash != case.rubric_hash:
        return failure("rubric_hash_mismatch")
    if source.component is not None and source.component not in FAKE_MODES:
        return failure("unsupported_component")
    mode: FakeMode | None = next((m for m in FAKE_MODES if m == source.component), None)
    component = ControlledComponent(mode, (request.bundle.hash,)) if mode is not None else None
    if source.mode == "fake_timeout":
        if source.path is not None or source.hash is not None:
            return failure("invalid_source")
        provider: RecordedProvider | UnboundRecordedProvider | _TimeoutProvider = _TimeoutProvider(
            request.plan.model.provider
        )
    elif source.mode in ("matched_replay", "unbound_replay"):
        if source.path is None or source.hash is None:
            return failure("invalid_source")
        try:
            body = _read(root / source.path)
        except OSError:
            return failure("source_unavailable")
        if "sha256:" + hashlib.sha256(body).hexdigest() != source.hash:
            return failure("source_hash_mismatch")
        provider = (
            RecordedProvider(request.plan.model.provider, root / source.path)
            if source.mode == "matched_replay"
            else UnboundRecordedProvider(request.plan.model.provider, root / source.path)
        )
    else:
        return failure("unsupported_source")
    result = evaluate_combined(
        request,
        evaluator=ModelEvaluator(request.plan.model, provider),
        demo_rubric=rubric,
        component=component,
    )
    analysis = result.direct.analysis
    if source.hash is not None and isinstance(analysis, Proposed):
        # Check the bytes actually consumed, not only an earlier filesystem read.
        for producer in analysis.proposal.trace.producers:
            response_hash = getattr(producer, "response_hash", None)
            if response_hash is not None and response_hash != source.hash:
                return failure("source_hash_mismatch")
    return ArmResult(variant, source, config_hash, result, None)


def _levels(arm: ArmResult) -> tuple[str | None, ...] | None:
    if arm.result is None:
        return None
    analysis = arm.result.direct.analysis
    return (
        tuple(d.level_id for d in analysis.proposal.decisions)
        if isinstance(analysis, Proposed) and analysis.proposal.execution == "ok"
        else None
    )


def _total(arm: ArmResult) -> str | None:
    return (
        arm.result.scoring.total
        if arm.result is not None and arm.result.scoring is not None
        else None
    )


def _status(arm: ArmResult) -> str:
    return arm.error if arm.error else arm.result.status if arm.result else "missing_result"


def compare_manifest(path: Path) -> ComparisonReport:
    manifest = read_manifest(path)
    cases = []
    for case in manifest.cases:
        arms = tuple(
            _arm(case, v, s, path.parent)
            for v, s in zip(manifest.variants, case.sources, strict=True)
        )
        a, b = arms
        differences = tuple(
            name
            for name, changed in (
                ("levels", _levels(a) != _levels(b)),
                ("total", _total(a) != _total(b)),
                ("status", _status(a) != _status(b)),
                (
                    "component",
                    (a.result.component if a.result else None)
                    != (b.result.component if b.result else None),
                ),
            )
            if changed
        )
        cases.append(
            CaseComparison(
                case.id,
                case.request_hash,
                case.bundle_hash,
                case.submission_hash,
                arms,
                differences,
            )
        )
    summaries = []
    for i, variant in enumerate(manifest.variants):
        selected = [c.arms[i] for c in cases]
        summaries.append(
            ArmSummary(
                variant.id,
                sum(
                    a.error is not None
                    or (
                        a.result is not None
                        and a.result.status in ("technical_failure", "rejected")
                    )
                    for a in selected
                ),
                sum(
                    a.result is not None
                    and a.result.component is not None
                    and a.result.component.status == "tool_error"
                    for a in selected
                ),
                sum(
                    sum(level is None for level in levels)
                    for a in selected
                    if (levels := _levels(a)) is not None
                ),
                sum(_total(a) is None for a in selected),
            )
        )
    level_pairs = [c.arms for c in cases if all(_levels(a) is not None for a in c.arms)]
    score_pairs = [c.arms for c in cases if all(_total(a) is not None for a in c.arms)]
    summary = Summary(
        len(cases),
        len(level_pairs),
        sum(_levels(a) == _levels(b) for a, b in level_pairs),
        len(score_pairs),
        sum(_total(a) == _total(b) for a, b in score_pairs),
        sum(_status(c.arms[0]) != _status(c.arms[1]) for c in cases),
        tuple(summaries),
    )
    return ComparisonReport(manifest, tuple(cases), summary)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()
    try:
        output = encode_json(compare_manifest(args.manifest))
    except InvalidManifest:
        print("caliberr-compare: invalid manifest", file=sys.stderr)
        return 2
    except Exception:
        print("caliberr-compare: unexpected internal error", file=sys.stderr)
        return 1
    sys.stdout.buffer.write((output + "\n").encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
