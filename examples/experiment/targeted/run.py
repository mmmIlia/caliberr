"""Issue #49 phase 1 only: freeze a plan, run A once, and summarize saved results."""

import argparse
import os
import re
import time
from pathlib import Path
from typing import Any

from caliberr.codec import hash_json, to_wire
from caliberr.diagnostics import _read, _write
from caliberr.direct import bytes_hash
from caliberr.experiment import _FreeGroq, _FreeQuota, _QuotaStop
from caliberr.experiment_plan import _package
from caliberr.experiment_records import expect
from caliberr.file_batch import PreparedBatch, _prepare, run_file_batch
from caliberr.models import ModelPlan
from caliberr.scoring import score_levels
from caliberr.stage_definitions import GRADING_PROMPT, SUBMIT_EVALUATION
from caliberr.stages import _messages
from caliberr.tool_analysis import _dialogue_payload

ROOT = Path(__file__).resolve().parent
MANIFEST = ROOT / "inputs/manifest.json"
MODEL = "openai/gpt-oss-20b"
ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"
GOLD = ROOT / "gold.json"


def preflight() -> tuple[PreparedBatch, dict[str, Any]]:
    batch = _prepare(MANIFEST, None, None)
    gold = _read(GOLD)
    cases = {}
    expect(
        1 <= batch.max_calls <= 8 and 1 <= batch.max_output_tokens <= 65536,
        "Expected a budget of at most 8 calls and 65536 requested output tokens",
    )
    for group in batch.groups:
        task = group.snapshot.bundle.id
        expect(task not in cases, "Expected distinct tasks")
        expect(
            len(group.works) == 1 and not group.tools and not group.snapshot.materials,
            "Expected one submission, no tools and no extra materials per task",
        )
        assert group.strategy is not None
        (stage,) = group.strategy.stages
        (work,) = group.works
        request = work.request
        expect(
            stage.kind == "grading"
            and stage.prompt_version == GRADING_PROMPT
            and not stage.tools
            and stage.budget.max_rounds == 1,
            "Expected the stock, single-stage terminal grading path",
        )
        assert request is not None and isinstance(request.plan, ModelPlan)
        expect(
            (request.plan.model.provider, request.plan.model.model) == ("groq", MODEL),
            "Expected Groq GPT-OSS 20B",
        )
        cap = stage.budget.max_output_tokens_total
        expect(cap == request.plan.model.max_output_tokens, "Mismatched output limits")
        payload = _dialogue_payload(
            request.plan,
            _messages(request, group.message, stage, []),
            [],
            cap,
            terminal=SUBMIT_EVALUATION,
        )
        # Same admission estimate as the existing pacing adapter, before it applies its clamp.
        expect(cap + (len(payload) + 2) // 3 + 256 <= 8000, f"{task}: exceeds estimated TPM")
        label = gold[task]
        expect(
            set(label["levels"]) == {item.id for item in group.snapshot.rubric.criteria},
            f"{task}: gold and rubric differ",
        )
        levels = [label["levels"][item.id]["level"] for item in group.snapshot.rubric.criteria]
        scored = score_levels(group.snapshot.rubric, tuple(levels))
        expect(
            scored.total is not None and scored.total == label["total"],
            f"{task}: wrong reference score",
        )
        cases[task] = {
            "submission": work.id,
            "kind": label["kind"],
            "criteria": [item.id for item in group.snapshot.rubric.criteria],
            "request_hash": hash_json(to_wire(request)),
            "payload_hash": bytes_hash(payload),
            "payload_bytes": len(payload),
            "max_completion_tokens": cap,
            "daily_reservation": len(payload) + 512 + cap,
        }
    expect(set(cases) == set(gold), "Gold and scheduled population differ")
    return batch, cases


def prepare(path: Path, commit: str, daily: dict[str, int]) -> dict[str, Any]:
    expect(re.fullmatch(r"[a-f0-9]{40}", commit) is not None, "Expected an exact Git commit")
    batch, cases = preflight()
    expect(0 < batch.max_calls <= daily["remaining_requests"] <= 100, "Insufficient daily requests")
    expect(
        sum(c["daily_reservation"] for c in cases.values()) <= daily["remaining_tokens"] <= 200000,
        "Insufficient conservative daily token allowance",
    )
    plan: dict[str, Any] = {
        "commit": commit,
        "package": _package(),
        "manifest_hash": batch.manifest_hash,
        "gold_hash": bytes_hash(GOLD.read_bytes()),
        "model": MODEL,
        "endpoint": ENDPOINT,
        "prompt_version": GRADING_PROMPT,
        "max_calls": batch.max_calls,
        "max_requested_output_tokens": batch.max_output_tokens,
        "daily": daily,
        "limits_per_minute": {"requests": 10, "tokens": 8000},
        "min_request_spacing_seconds": 61,
        "cases": cases,
    }
    plan["id"] = hash_json(plan)
    _write(path, plan)
    return plan


def run(plan: dict[str, Any], approved: str, output: Path) -> None:
    expect(plan["id"] == approved, "Use the exact preflight plan ID")
    expect(
        plan["id"] == hash_json({k: v for k, v in plan.items() if k != "id"}),
        "Plan hash differs",
    )
    expect(plan["package"] == _package(), "Installed package differs from the plan")
    batch, cases = preflight()
    expect(
        (batch.manifest_hash, cases, bytes_hash(GOLD.read_bytes()))
        == (plan["manifest_hash"], plan["cases"], plan["gold_hash"]),
        "Corpus or gold differs from the plan",
    )
    expect(
        not output.exists() and not output.with_suffix(".quota.json").exists(), "Already attempted"
    )
    key = os.environ.get("GROQ_API_KEY", "")
    expect(bool(key) and all(33 <= ord(c) <= 126 for c in key), "Missing Groq key")
    quota = _FreeQuota(plan["daily"], batch.max_calls, batch.max_output_tokens)
    provider = _FreeGroq("groq", ENDPOINT, key, True, quota)

    def before_work() -> None:
        if len(quota.attempts) == 1 and quota.attempts[0]["status"] != "ok":
            quota.reason = "First substantive request failed at the provider"
        quota.before_work()
        if quota.last_sent is not None:
            quota._wait(quota.last_sent + 61 - time.monotonic())

    started = time.monotonic()
    try:
        run_file_batch(
            MANIFEST,
            output,
            provider_factory=lambda *_: provider,
            _expected=batch,
            _before_work=before_work,
        )
    except _QuotaStop:
        pass
    finally:
        _write(
            output.with_suffix(".quota.json"),
            {
                "id": plan["id"],
                "wall_ms": int((time.monotonic() - started) * 1000),
                **quota.record(),
            },
        )


def summarize(plan: dict[str, Any], output: Path) -> dict[str, Any]:
    gold = _read(GOLD)
    expect(bytes_hash(GOLD.read_bytes()) == plan["gold_hash"], "Gold differs")
    index = _read(output / "index.json")
    expect(index["manifest_hash"] == plan["manifest_hash"], "Manifest differs")
    by_task = {item["task_id"]: item for item in index["results"]}
    rows = []
    for task, case in plan["cases"].items():
        row = by_task.get(task)
        report = _read(output / row["report"]) if row else None
        saved = report["result"]["analysis"] if report else None
        proposal = saved["analysis"].get("proposal", {}) if saved else {}
        decisions = {d["criterion_id"]: d for d in proposal.get("decisions", [])}
        levels = [decisions.get(cid, {}).get("level_id") for cid in case["criteria"]]
        expected = [gold[task]["levels"][cid]["level"] for cid in case["criteria"]]
        scoring = saved.get("scoring") if saved else None
        rows.append(
            {
                "task": task,
                "kind": case["kind"],
                "status": row["status"] if row else "missing",
                "expected_total": gold[task]["total"],
                "total": scoring["total"] if scoring else None,
                "expected_levels": expected,
                "levels": levels,
                "criteria": case["criteria"],
                "rationales": [decisions.get(cid, {}).get("rationale") for cid in case["criteria"]],
                "failure": row.get("failure") if row else None,
                "report": row["report"] if row else None,
            }
        )
    return {"plan_id": plan["id"], "rows": rows, "quota": _read(output.with_suffix(".quota.json"))}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    actions = parser.add_subparsers(dest="action", required=True)
    freeze = actions.add_parser("prepare")
    freeze.add_argument("--commit", required=True)
    freeze.add_argument("--remaining-requests", type=int, required=True)
    freeze.add_argument("--remaining-tokens", type=int, required=True)
    live = actions.add_parser("run")
    live.add_argument("--approve-plan", required=True)
    live.add_argument("--output", type=Path, required=True)
    offline = actions.add_parser("summarize")
    offline.add_argument("--output", type=Path, required=True)
    offline.add_argument("--summary", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "prepare":
        print(
            prepare(
                args.plan,
                args.commit,
                {
                    "remaining_requests": args.remaining_requests,
                    "remaining_tokens": args.remaining_tokens,
                },
            )["id"]
        )
    elif args.action == "run":
        run(_read(args.plan), args.approve_plan, args.output)
    else:
        _write(args.summary, summarize(_read(args.plan), args.output))


if __name__ == "__main__":
    main()
