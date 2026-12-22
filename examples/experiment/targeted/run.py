"""Issue #49 phase 1 only: freeze a plan, run A once, and summarize saved results."""

import argparse
import os
import re
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from caliberr.codec import canonical_json, hash_json, load_json, to_wire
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
QWEN = "qwen/qwen3.8-27b"
RETRY_REQUESTS = 8
RETRY_OUTPUT = 46400


def wire_payload(payload: bytes, effort: str | None) -> bytes:
    if effort is None:
        return payload
    body = load_json(payload.decode("utf-8"))
    assert isinstance(body, dict)
    body["reasoning_effort"] = effort
    return canonical_json(body).encode()


@contextmanager
def selected_manifest(settings: dict[str, Any] | None) -> Iterator[Path]:
    if settings is None:
        yield MANIFEST
        return
    source = _read(MANIFEST)
    tasks = set(settings["tasks"])
    source["groups"] = [
        group for group in source["groups"] if Path(group["task"]).parent.name in tasks
    ]
    expect(len(source["groups"]) == len(tasks), "Unknown or duplicate task")
    source["model"]["model"] = settings["model"]
    cap = settings["cap"]
    source["model"]["max_output_tokens"] = cap
    for group in source["groups"]:
        group["tool_budget"]["max_output_tokens_total"] = cap
    source["limits"] = {"max_calls": len(tasks), "max_output_tokens": cap * len(tasks)}
    with tempfile.NamedTemporaryFile(dir=MANIFEST.parent, suffix=".json") as manifest:
        manifest.write(canonical_json(source).encode())
        manifest.flush()
        yield Path(manifest.name)


def preflight(
    manifest: Path = MANIFEST,
    settings: dict[str, Any] | None = None,
) -> tuple[PreparedBatch, dict[str, Any]]:
    batch = _prepare(manifest, None, None)
    gold = _read(GOLD)
    model = settings["model"] if settings else MODEL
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
            (request.plan.model.provider, request.plan.model.model) == ("groq", model),
            "Expected the approved Groq model",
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
        wire = wire_payload(payload, settings["effort"] if settings else None)
        estimate = (len(wire) + 2) // 3 + 256
        if settings and model == MODEL and settings["effort"] == "low":
            # Anchor to the measured 1828 input tokens for the frozen rational request.
            # Related inputs use the same schema; allow 230 extra tokens and scale
            # increases over the recorded rational payload size conservatively.
            estimate = 1828 + 230 + (max(0, len(wire) - 8412) + 2) // 3
        expect(cap + estimate <= 8000, f"{task}: exceeds estimated TPM")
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
            "daily_reservation": len(wire) + 512 + cap,
        }
        if settings:
            cases[task]["wire_hash"] = bytes_hash(wire)
            cases[task]["estimated_input_tokens"] = estimate
    expect(
        set(cases) == (set(settings["tasks"]) if settings else set(gold)),
        "Gold and scheduled population differ",
    )
    return batch, cases


def prepare(
    path: Path,
    commit: str,
    daily: dict[str, int],
    settings: dict[str, Any] | None = None,
    prior: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    expect(re.fullmatch(r"[a-f0-9]{40}", commit) is not None, "Expected an exact Git commit")
    with selected_manifest(settings) as manifest:
        batch, cases = preflight(manifest, settings)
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
        "model": settings["model"] if settings else MODEL,
        "endpoint": ENDPOINT,
        "prompt_version": GRADING_PROMPT,
        "max_calls": batch.max_calls,
        "max_requested_output_tokens": batch.max_output_tokens,
        "daily": daily,
        "limits_per_minute": {"requests": 10, "tokens": 8000},
        "min_request_spacing_seconds": 61,
        "cases": cases,
    }
    if settings:
        attempts = [attempt for receipt in prior or [] for attempt in receipt["attempts"]]
        expect(
            batch.max_calls + len(attempts) <= RETRY_REQUESTS
            and batch.max_output_tokens + sum(a["requested"] for a in attempts) <= RETRY_OUTPUT,
            "Continuation would exceed the shared authorization",
        )
        plan["settings"] = settings
        plan["prior_calls"] = len(attempts)
        plan["prior_requested_output"] = sum(a["requested"] for a in attempts)
        plan["not_before_unix"] = (
            max((receipt["finished_unix"] for receipt in prior or []), default=0) + 61
        )
    plan["id"] = hash_json(plan)
    _write(path, plan)
    return plan


@dataclass(frozen=True)
class DiagnosticGroq(_FreeGroq):
    task: str = ""
    effort: str | None = None
    planned_hash: str = ""
    wire_file: Path | None = None

    def complete(self, payload: bytes, *, timeout_ms: int) -> bytes:
        wire = wire_payload(payload, self.effort)
        expect(bytes_hash(wire) == self.planned_hash, f"{self.task}: outgoing request differs")
        if self.effort is not None:
            assert self.wire_file is not None
            # The stock recorder also keeps the unmodified staged request and its hash.
            with self.wire_file.open("xb") as recorded:
                recorded.write(wire)
        return super().complete(wire, timeout_ms=timeout_ms)


def run(plan: dict[str, Any], approved: str, output: Path) -> None:
    expect(plan["id"] == approved, "Use the exact preflight plan ID")
    expect(
        plan["id"] == hash_json({k: v for k, v in plan.items() if k != "id"}),
        "Plan hash differs",
    )
    expect(plan["package"] == _package(), "Installed package differs from the plan")
    with selected_manifest(plan.get("settings")) as manifest:
        run_batch(plan, output, manifest)


def run_batch(plan: dict[str, Any], output: Path, manifest: Path) -> None:
    settings = plan.get("settings")
    batch, cases = preflight(manifest, settings)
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
    groups = {task: i for i, task in enumerate(cases, start=1)}

    def provider(task: str, _: str) -> _FreeGroq:
        if settings is None:
            return _FreeGroq("groq", ENDPOINT, key, True, quota)
        return DiagnosticGroq(
            "groq",
            ENDPOINT,
            key,
            True,
            quota,
            task,
            settings["effort"],
            cases[task]["wire_hash"],
            output / f"group-{groups[task]:02}/work-01/grading/exchange-01.wire.json",
        )

    def before_work() -> None:
        if settings is None and len(quota.attempts) == 1 and quota.attempts[0]["status"] != "ok":
            quota.reason = "First substantive request failed at the provider"
        quota.before_work()
        if quota.last_sent is not None:
            quota._wait(quota.last_sent + 61 - time.monotonic())
        elif settings:
            quota._wait(plan["not_before_unix"] - time.time())

    started = time.monotonic()
    try:
        run_file_batch(
            manifest,
            output,
            provider_factory=provider,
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
                **({"finished_unix": int(time.time()) + 1} if settings else {}),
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
    freeze.add_argument("--profile", choices=("gpt-low", "qwen"))
    freeze.add_argument("--selection", choices=("rational", "remaining"), default="rational")
    freeze.add_argument("--prior-quota", type=Path, action="append", default=[])
    live = actions.add_parser("run")
    live.add_argument("--approve-plan", required=True)
    live.add_argument("--output", type=Path, required=True)
    offline = actions.add_parser("summarize")
    offline.add_argument("--output", type=Path, required=True)
    offline.add_argument("--summary", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "prepare":
        settings = None
        prior = [_read(path) for path in args.prior_quota]
        if args.profile:
            source = _read(MANIFEST)
            tasks = [Path(g["task"]).parent.name for g in source["groups"]]
            gpt = args.profile == "gpt-low"
            settings = {
                "model": MODEL if gpt else QWEN,
                "effort": "low" if gpt else None,
                "tasks": ["rational"] if args.selection == "rational" else tasks[1:],
                "cap": 5800 if gpt else 4800,
            }
        expect(len({receipt["id"] for receipt in prior}) == len(prior), "Repeated quota record")
        print(
            prepare(
                args.plan,
                args.commit,
                {
                    "remaining_requests": args.remaining_requests,
                    "remaining_tokens": args.remaining_tokens,
                },
                settings,
                prior,
            )["id"]
        )
    elif args.action == "run":
        run(_read(args.plan), args.approve_plan, args.output)
    else:
        _write(args.summary, summarize(_read(args.plan), args.output))


if __name__ == "__main__":
    main()
