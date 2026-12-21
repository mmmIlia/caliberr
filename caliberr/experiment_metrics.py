"""Descriptive P5 metrics. Labels are consumed only after execution."""

import json
from collections import Counter
from fractions import Fraction
from typing import Any

from .diagnostics import STATUSES, Case, _count
from .experiment_records import WorkRecords
from .scoring import score_levels

COVERAGE = (*STATUSES, "incomplete")


def outcome(case: Case, status: str, records: WorkRecords, **metadata: Any) -> dict[str, Any]:
    score = records.score
    criteria = [
        {
            "criterion_id": expected.criterion_id,
            "max_points": expected.max_points,
            "expected_level": expected.level_id,
            "expected_points": expected.points,
            "predicted_level": score.criteria[i].level_id if score else None,
            "predicted_points": score.criteria[i].points if score else None,
            "rationale": records.decisions[i]["rationale"] if records.decisions else None,
            "unresolved_reason": records.decisions[i]["unresolved_reason"]
            if records.decisions
            else None,
        }
        for i, expected in enumerate(case.score.criteria)
    ]
    total = score.total if score else None
    expected_total = case.score.total
    assert expected_total is not None
    difference = Fraction(total) - Fraction(expected_total) if total is not None else None
    maximum = Fraction(case.score.max_total)
    return {
        "status": status,
        "criteria": criteria,
        "expected_total": expected_total,
        "max_total": case.score.max_total,
        "predicted_total": total,
        "exact": all(r["expected_level"] == r["predicted_level"] for r in criteria)
        if total is not None
        else None,
        "signed_error": str(difference) if difference is not None else None,
        "absolute_error": str(abs(difference)) if difference is not None else None,
        "normalized_error": str(abs(difference) / maximum)
        if difference is not None and maximum
        else None,
        "stages": records.stages,
        **metadata,
    }


def all_max(case: Case) -> dict[str, Any]:
    levels = tuple(
        max(c.levels, key=lambda level: Fraction(level.points)).id for c in case.rubric.criteria
    )
    return outcome(
        case, "complete", WorkRecords(score=score_levels(case.rubric, levels)), provenance="all_max"
    )


def _aggregate(values: list[int | None]) -> dict[str, int | None]:
    known = [count for count in values if count is not None]
    return {"sum_known": sum(known) if known else None, "known": len(known), "all": len(values)}


def _cost(stages: list[dict[str, Any]]) -> dict[str, Any]:
    receipts = [e for stage in stages for e in stage["exchanges"]]
    confirmed = [r for r in receipts if r["receipt"] is not None]
    tools = [t for stage in stages for t in stage["tools"]]
    requested = [e["requested_output_tokens"] for e in receipts]
    known_caps = [cap for cap in requested if cap is not None]
    tool_outcomes: Counter[tuple[str, str]] = Counter()
    for tool in tools:
        tool_outcomes[(tool["name"], tool["result"]["status"])] += 1
    checker_verdicts: Counter[str] = Counter()
    for tool in tools:
        if tool["name"] == "check_antiderivative" and tool["result"]["status"] == "ok":
            try:
                data = json.loads(tool["result"]["stdout"])
            except (ValueError, RecursionError):
                continue
            status = data.get("status") if isinstance(data, dict) else None
            if isinstance(status, str):
                checker_verdicts[status] += 1
    return {
        "transport_attempts_recorded": len(confirmed),
        "requests_without_receipt": sum(
            e["request"] is not None and e["receipt"] is None for e in receipts
        ),
        "responses_confirmed": sum(e["response_received"] is True for e in receipts),
        "requested_output_tokens": sum(known_caps) if len(known_caps) == len(requested) else None,
        "reported_input_tokens": _aggregate([e["prompt_tokens"] for e in receipts]),
        "reported_output_tokens": _aggregate([e["completion_tokens"] for e in receipts]),
        "provider_elapsed_ms": _aggregate([e["elapsed_ms"] for e in receipts]),
        "stage_elapsed_ms": _aggregate([stage["elapsed_ms"] for stage in stages]),
        "tool_elapsed_ms": _aggregate([t["result"]["elapsed_ms"] for t in tools]),
        "provider_tool_requests": sum(r["tool_requests"] for r in receipts),
        "tool_event_receipts": len(tools),
        "checker_semantic_outcomes": dict(sorted(checker_verdicts.items())),
        "tool_outcomes": [
            {"name": name, "status": status, "n": n}
            for (name, status), n in sorted(tool_outcomes.items())
        ],
    }


def summarize(
    rows: list[dict[str, Any]], names: list[str], pairs: list[list[str]]
) -> dict[str, Any]:
    rows = sorted(rows, key=lambda r: (r["task_id"], r["submission_id"]))
    arms = {}
    for name in names:
        outcomes = [r["arms"][name] for r in rows]
        complete = [o for o in outcomes if o["status"] == "complete"]
        known = [c for o in outcomes for c in o["criteria"] if c["predicted_level"] is not None]
        stages = [s for o in outcomes for s in o["stages"]]
        criteria = sum(len(o["criteria"]) for o in outcomes)
        normalized = [
            Fraction(o["normalized_error"]) for o in complete if o["normalized_error"] is not None
        ]
        arms[name] = {
            "normalized_mae_on_complete": str(sum(normalized) / len(normalized))
            if normalized
            else None,
            "normalized_mae_n": len(normalized),
            "coverage": dict.fromkeys(COVERAGE, 0) | dict(Counter(o["status"] for o in outcomes)),
            "exact_vector": _count(sum(o["exact"] for o in complete), len(complete), len(rows)),
            "exact_from_all": _count(sum(o["exact"] for o in complete), len(rows), len(rows)),
            "criterion_agreement": _count(
                sum(c["expected_level"] == c["predicted_level"] for c in known),
                len(known),
                criteria,
            ),
            "criterion_coverage": _count(len(known), criteria, criteria),
            "over": sum(Fraction(o["signed_error"]) > 0 for o in complete),
            "under": sum(Fraction(o["signed_error"]) < 0 for o in complete),
            "score_denominator": len(complete),
            "works_with_tool_events": sum(any(s["tools"] for s in o["stages"]) for o in outcomes),
            "cost": _cost(stages),
            "by_stage": {
                kind: _cost([s for s in stages if s["kind"] == kind])
                for kind in sorted({s["kind"] for s in stages})
            },
        }
    comparisons = {}
    for first, second in pairs:
        observations = [(r, r["arms"][first], r["arms"][second]) for r in rows]
        complete_pairs = [
            (row, a, b) for row, a, b in observations if a["status"] == b["status"] == "complete"
        ]
        measurable = [
            (a, b)
            for _, a, b in complete_pairs
            if a["normalized_error"] is not None and b["normalized_error"] is not None
        ]
        mae = {
            name: str(sum(Fraction(o[i]["normalized_error"]) for o in measurable) / len(measurable))
            if measurable
            else None
            for i, name in enumerate((first, second))
        }
        comparisons[f"{second}-{first}"] = {
            "common_complete": len(complete_pairs),
            "paired_normalized_mae": mae,
            "paired_mae_n": len(measurable),
            "rescue": _count(
                sum(not a["exact"] and b["exact"] for _, a, b in complete_pairs),
                len(complete_pairs),
                len(rows),
            ),
            "harm": _count(
                sum(a["exact"] and not b["exact"] for _, a, b in complete_pairs),
                len(complete_pairs),
                len(rows),
            ),
            "coverage_transitions": dict(
                Counter(f"{a['status']} -> {b['status']}" for _, a, b in observations)
            ),
        }
    return {"all": len(rows), "arms": arms, "pairs": comparisons}


def review_rows(rows: list[dict[str, Any]], pairs: list[list[str]]) -> dict[str, Any]:
    disagreements, label_disagreements, actions, failures = [], [], [], []
    for row in rows:
        identity = {k: row[k] for k in ("task_id", "submission_id")}
        for name, result in row["arms"].items():
            if name == "all_max":
                continue
            if result["status"] not in ("complete", "partial"):
                failures.append(
                    {
                        **identity,
                        "arm": name,
                        "status": result["status"],
                        "failure": result.get("failure"),
                        "artifact": result.get("artifact"),
                    }
                )
            for criterion in result["criteria"]:
                predicted = criterion["predicted_level"]
                if predicted is not None and predicted != criterion["expected_level"]:
                    label_disagreements.append(
                        {
                            **identity,
                            "arm": name,
                            "artifact": result.get("artifact"),
                            **criterion,
                        }
                    )
            for stage in result["stages"]:
                for event in stage["tools"]:
                    actions.append(
                        {
                            **identity,
                            "arm": name,
                            "stage": stage["kind"],
                            "artifact": result.get("artifact"),
                            **event,
                        }
                    )
        for first, second in pairs:
            a, b = row["arms"][first], row["arms"][second]
            av, bv = ([v["predicted_level"] for v in x["criteria"]] for x in (a, b))
            if av != bv or a["status"] != b["status"]:
                label = "disagreement"
                if a["status"] == b["status"] == "complete" and a["exact"] != b["exact"]:
                    label = "rescue" if b["exact"] else "harm"
                disagreements.append(
                    {
                        **identity,
                        "contrast": f"{second}-{first}",
                        "kind": label,
                        "before": a.get("artifact"),
                        "after": b.get("artifact"),
                        "levels_before": av,
                        "levels_after": bv,
                    }
                )
    return {
        "pair_disagreements": disagreements,
        "label_disagreements": label_disagreements,
        "tool_events": actions,
        "failures": failures,
        "subject_classification": "manual_review_required",
    }
