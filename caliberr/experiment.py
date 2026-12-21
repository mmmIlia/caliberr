"""P5 preflight, one-shot controlled/live execution and offline comparison."""

import argparse
import json
import os
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from .codec import InvalidContract, load_json, to_wire
from .diagnostics import Case, Corpus, Identity, _read, _write
from .direct import ChatCompletionsProvider, TextProvider
from .experiment_audit import audit_work, expect
from .experiment_metrics import all_max, outcome, review_rows, summarize
from .experiment_plan import SPLITS, Arm, prepare, verified_plan
from .file_batch import BatchInputError, run_file_batch
from .provenance import AnalysisOrigin
from .stages import stage_plan_artifact
from .tools_cli import ScriptedDialogue


def _reply(model: str, message: dict[str, Any], reason: str) -> bytes:
    return json.dumps(
        {"model": model, "choices": [{"message": message, "finish_reason": reason}]}
    ).encode()


def _tool_calls() -> list[dict[str, Any]]:
    terms = [{"c": "2", "p": 2, "q": 1}, {"c": "-1", "p": 2, "q": 0}, {"c": "1", "p": 0, "q": 0}]
    return [
        {
            "id": call_id,
            "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)},
        }
        for call_id, name, args in (
            ("offline-check", "check_antiderivative", {"terms": terms}),
            ("offline-python", "python_execute", {"code": "print(2 * 2)"}),
        )
    ]


def _controlled(
    fixture: Any, model: str, split: str, arm: str, task: str, work: str
) -> ScriptedDialogue:
    responses = []
    if arm in "EF":
        decompose = {
            "claims": [],
            "transitions": [],
            "assumptions": [],
            "conclusions": [],
            "limitations": "Controlled extraction for protocol validation.",
        }
        responses.append(
            _reply(model, {"role": "assistant", "content": json.dumps(decompose)}, "stop")
        )
    if arm in "CDF":
        analysis = {
            "observations": ["Controlled observation; not a mathematical verdict."],
            "suspected_errors": [],
            "assumptions": [],
            "possible_checks": [],
            "limitations": None,
        }
        responses.append(
            _reply(model, {"role": "assistant", "content": json.dumps(analysis)}, "stop")
        )
    if split == "test" and arm in "BD" and (task, work) == ("b1-int", "work-01"):
        responses.append(
            _reply(
                model,
                {"role": "assistant", "content": None, "tool_calls": _tool_calls()},
                "tool_calls",
            )
        )
    raw = fixture[split]["direct"][task][work][-1]
    try:
        final = json.loads(raw)
    except json.JSONDecodeError:
        # Keep the frozen malformed control as an operational failure.
        responses.append(raw.encode())
    else:
        final["model"] = model
        responses.append(json.dumps(final, ensure_ascii=False).encode())
    return ScriptedDialogue("controlled", tuple(responses))


def _arm_rows(
    output: Path,
    directory: Path,
    arm: Arm,
    cases: dict[Identity, Case],
    origin: AnalysisOrigin,
    plan_id: str,
) -> tuple[dict[Identity, dict[str, Any]], int | None]:
    batch = arm.batch
    expected_manifest = load_json(batch.manifest)
    results: dict[Identity, dict[str, Any]] = {}
    if directory.exists():
        expect(directory.resolve() == directory, "Aliased arm output")
    index_path = directory / "index.json"
    index = _read(index_path) if index_path.exists() else None
    if index is not None:
        expect(
            index["schema_version"] == 2
            and index["mode"] == "staged"
            and index["manifest_hash"] == batch.manifest_hash
            and index["sandbox_image"] == arm.image
            and index["max_calls"] == batch.max_calls
            and index["max_output_tokens"] == batch.max_output_tokens
            and index["status"] in ("running", "completed")
            and index["authority"] == "caller_provisional"
            and index["official_release"] is False,
            "Arm index differs from experiment plan",
        )
        manifest = directory / "manifest.json"
        if index["status"] == "completed" or manifest.exists():
            expect(_read(manifest) == expected_manifest, "Changed output manifest")
    lock_path = directory / "arm.json"
    lock = _read(lock_path) if lock_path.exists() else None
    if lock is not None:
        expect(
            lock["plan_id"] == plan_id
            and type(lock["wall_ms"]) is int
            and lock["wall_ms"] >= 0
            and index is not None
            and index["status"] == "completed",
            "Invalid arm measurement",
        )
    rows = {}
    if index is not None:
        for record in index["results"]:
            identity = (record["task_id"], record["submission_id"])
            expect(
                identity in cases and identity not in rows, "Duplicate or unexpected index identity"
            )
            rows[identity] = record
    if index is not None and index["status"] == "completed":
        expect(set(rows) == set(cases), "Completed arm has missing work")
    catalog = directory / "tool-catalog.json"
    if catalog.exists() or (index is not None and arm.catalog is not None):
        expect(
            arm.catalog is not None
            and _read(catalog)
            == {
                "schema_version": 1,
                "tools": [entry.snapshot() for entry in batch.catalog],
            },
            "Saved tool catalog differs",
        )
    expected_groups = {f"group-{i:02}" for i in range(1, len(batch.groups) + 1)}
    expect(
        {p.name for p in directory.glob("group-*")} <= expected_groups, "Unexpected group artifacts"
    )
    for g, group in enumerate(batch.groups, start=1):
        task = group.snapshot.bundle.id
        group_path = directory / f"group-{g:02}"
        assert group.strategy is not None
        strategy = stage_plan_artifact(group.strategy)
        profile = load_json(group.tool_profile) if group.tool_profile else None
        profile_hash = profile["hash"] if isinstance(profile, dict) else None
        if group_path.exists():
            expect(group_path.resolve() == group_path, "Aliased group directory")
            for filename, value in (
                ("context.json", to_wire(group.snapshot)),
                ("stage-plan.json", strategy),
                ("tool-profile.json", profile),
            ):
                artifact = group_path / filename
                if artifact.exists():
                    expect(value is not None and _read(artifact) == value, f"Changed {filename}")
                elif value is not None:
                    expect(not any(group_path.glob("work-*")), f"Missing {filename}")
        expected_works = {f"work-{i:02}" for i in range(1, len(group.works) + 1)}
        expect(
            {p.name for p in group_path.glob("work-*")} <= expected_works,
            "Unexpected work artifacts",
        )
        for w, work in enumerate(group.works, start=1):
            ident = (task, work.id)
            case = cases[ident]
            path = group_path / f"work-{w:02}"
            report = path / "report.json"
            row = rows.get(ident)
            saved = _read(report) if report.exists() else None
            if saved is not None:
                saved_row = saved["submission"]
                expect(
                    saved["schema_version"] == 2
                    and saved["stage_plan_hash"] == strategy["hash"]
                    and saved.get("tool_profile_hash") == profile_hash
                    and saved["authority"] == "caller_provisional"
                    and saved["official_release"] is False
                    and saved["mathematical_verification"] == "not_established"
                    and saved_row["report"] == report.relative_to(directory).as_posix()
                    and (saved_row["task_id"], saved_row["submission_id"]) == ident
                    and saved_row["task_version"] == group.snapshot.bundle.version
                    and (
                        saved_row["context_hash"],
                        saved_row["submission_hash"],
                        saved_row["source_path"],
                    )
                    == (case.context_hash, case.submission_hash, case.source_path)
                    and (row is None or saved_row == row),
                    "Saved work identity, authority or profile differs",
                )
                if row is None:
                    expect(
                        index is not None and index["status"] == "running",
                        "Unindexed report outside running batch",
                    )
                expect(saved["result"]["kind"] == "staged_result", "Unexpected work result")
            elif row is not None:
                raise ValueError("Missing indexed work report")
            audit = audit_work(
                output, path, group, work, origin, saved["result"] if saved is not None else None
            )
            status: str
            if row is not None:
                assert saved is not None
                status = (
                    audit.score.completeness if audit.score is not None else "technical_failure"
                )
                expect(
                    row["status"] == status and row["failure"] == saved["result"]["failure"],
                    "Saved work status differs from outcome",
                )
            else:
                status = "incomplete" if path.exists() else "missing"
                audit.score, audit.decisions, audit.verified = None, [], False
            results[ident] = outcome(
                case,
                status,
                audit,
                provenance=origin.kind,
                failure=row["failure"] if row else None,
                artifact=report.relative_to(output).as_posix() if saved is not None else None,
            )
    return results, lock["wall_ms"] if lock is not None else None


def comparison(
    output: Path,
    split: str,
    plan: dict[str, Any],
    corpus: Corpus,
    arms: dict[tuple[str, str], Arm],
) -> dict[str, Any]:
    names = plan["config"]["arms"]
    provenance = plan["config"]["provenance"]
    origin = (
        AnalysisOrigin("live_transport", "not_applicable")
        if provenance == "live"
        else AnalysisOrigin()
    )
    indexed = {}
    elapsed = {}
    for name in names:
        indexed[name], elapsed[name] = _arm_rows(
            output,
            output / split / name,
            arms[split, name],
            corpus.cases[split],
            origin,
            plan["id"],
        )
    rows: list[dict[str, Any]] = []
    for (task, work), case in sorted(corpus.cases[split].items()):
        rows.append(
            {
                "task_id": task,
                "submission_id": work,
                "submission_hash": case.submission_hash,
                "context_hash": case.context_hash,
                "arms": {name: indexed[name][task, work] for name in names}
                | {"all_max": all_max(case)},
            }
        )
    pairs = plan["pairs"]
    tasks = sorted({row["task_id"] for row in rows})
    run_path = output / split / "run.json"
    run = _read(run_path) if run_path.exists() else None
    if run is not None:
        expect(
            run["plan_id"] == plan["id"]
            and run["split"] == split
            and type(run["wall_ms"]) is int
            and all(value is not None for value in elapsed.values()),
            "Invalid split measurement",
        )
    return {
        "schema_version": 1,
        "plan_id": plan["id"],
        "split": split,
        "provenance": provenance,
        "arm_wall_ms": elapsed,
        "arms_not_selected": [name for name in "ABCDEF" if name not in names],
        "split_wall_ms": run["wall_ms"] if run else None,
        "rows": rows,
        "summary": summarize(rows, [*names, "all_max"], pairs),
        "by_task": {
            task: summarize([r for r in rows if r["task_id"] == task], [*names, "all_max"], pairs)
            for task in tasks
        },
        "review": review_rows(rows, pairs),
    }


def _run(
    args: argparse.Namespace,
    output: Path,
    plan: dict[str, Any],
    corpus: Corpus,
    arms: dict[tuple[str, str], Arm],
) -> None:
    config = plan["config"]
    live = config["provenance"] == "live"
    split = args.split
    destination = output / split
    expect(not destination.exists(), "Split already attempted; no automatic retry")
    if split == "test":
        dev_path = output / "dev/run.json"
        expect(dev_path.is_file(), "Complete dev once on this plan before test")
        dev = comparison(output, "dev", plan, corpus, arms)
        expect(dev["split_wall_ms"] is not None, "Dev has no finished run receipt")
    transport = None
    fixture = None
    if live:
        expect(
            args.allow_network and args.approve_plan == plan["id"] and args.api_key_env is not None,
            "Live requires --allow-network, --approve-plan with the preflight ID and --api-key-env",
        )
        key = os.environ.get(args.api_key_env, "")
        expect(
            bool(key) and all(33 <= ord(c) <= 126 for c in key), "Missing or invalid transport key"
        )
        transport = ChatCompletionsProvider(
            config["model"]["provider"], config["endpoint"], key, True
        )
    else:
        expect(
            not args.allow_network and args.approve_plan is None and args.api_key_env is None,
            "Controlled mode forbids live transport options",
        )
        fixture = _read(args.corpus / "controlled.json")
    destination.mkdir()
    started = time.monotonic()
    for name in config["arms"]:
        arm = arms[split, name]
        target = destination / name
        before = time.monotonic()

        def provider(task: str, work: str) -> TextProvider:
            if transport is not None:
                return transport
            return _controlled(fixture, config["model"]["model"], split, name, task, work)

        run_file_batch(
            arm.manifest,
            target,
            provider_factory=provider,
            sandbox_image=arm.image,
            tool_catalog=arm.catalog,
            _expected=arm.batch,
        )
        _write(
            target / "arm.json",
            {"plan_id": plan["id"], "wall_ms": int((time.monotonic() - before) * 1000)},
        )
    _write(
        destination / "run.json",
        {
            "plan_id": plan["id"],
            "split": split,
            "wall_ms": int((time.monotonic() - started) * 1000),
        },
    )
    report = comparison(output, split, plan, corpus, arms)
    _write(destination / "comparison.json", report)
    (destination / "summary.md").write_text(_summary(report), encoding="utf-8")


def _summary(report: dict[str, Any]) -> str:
    lines = [
        f"# {report['split']} · {report['provenance']}",
        "",
        "| Arm | Complete | Partial | Technical | Missing / incomplete | Exact / all | Calls | Requested output |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, row in report["summary"]["arms"].items():
        c, cost, exact = row["coverage"], row["cost"], row["exact_from_all"]
        lines.append(
            f"| {name} | {c['complete']} | {c['partial']} | {c['technical_failure']} | "
            f"{c['missing'] + c['incomplete']} | {exact['n']}/{exact['all']} | "
            f"{cost['transport_attempts_recorded']} | {cost['requested_output_tokens']} |"
        )
    lines.extend(
        [
            "",
            "| Contrast | Complete pairs | Normalized MAE | Rescue | Harm |",
            "| --- | ---: | --- | ---: | ---: |",
        ]
    )
    for name, row in report["summary"]["pairs"].items():
        mae = " / ".join(str(v) for v in row["paired_normalized_mae"].values())
        lines.append(
            f"| {name} | {row['common_complete']} | {mae} | {row['rescue']['n']} | {row['harm']['n']} |"
        )
    lines.extend(
        [
            "",
            "## Ручная проверка",
            "",
            "Структурные результаты в comparison.json требуют предметного прочтения.",
            "Сверьте формулу, предпосылки, результат вызова, использование заметок и итоговый уровень.",
            "",
        ]
    )
    for event in report["review"]["tool_events"]:
        artifact = event.get("artifact")
        link = f" · [отчёт]({artifact.split('/', 1)[1]})" if artifact else ""
        lines.append(
            f"- {event['arm']} / {event['task_id']} / {event['submission_id']} · "
            f"{event['stage']} · {event['name']} · {event['result']['status']}{link}"
        )
    for failure in report["review"]["failures"]:
        lines.append(
            f"- {failure['arm']} / {failure['task_id']} / {failure['submission_id']} · "
            f"{failure['failure'] or failure['status']}"
        )
    lines.extend(["", "## Отчёты работ", ""])
    for row in report["rows"]:
        artifacts = ", ".join(
            f"[{name}]({value['artifact'].split('/', 1)[1]})"
            for name, value in row["arms"].items()
            if value.get("artifact")
        )
        if artifacts:
            lines.append(f"- {row['task_id']} / {row['submission_id']} · {artifacts}")
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="caliberr-experiment")
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    preflight = commands.add_parser("prepare")
    preflight.add_argument("--config", type=Path, required=True)
    preflight.add_argument("--commit", required=True)
    preflight.add_argument("--sandbox-image")
    preflight.add_argument("--tool-catalog", type=Path)
    run = commands.add_parser("run")
    run.add_argument("--split", choices=SPLITS, required=True)
    run.add_argument("--allow-network", action="store_true")
    run.add_argument("--approve-plan")
    run.add_argument("--api-key-env")
    offline = commands.add_parser("summarize")
    offline.add_argument("--split", choices=SPLITS, required=True)
    args = parser.parse_args(argv)
    try:
        # Keep the new directory beneath a real parent, with no symlink aliases.
        output = args.output.absolute()
        expect(output == output.resolve(), "Use a real output path")
        if args.command == "prepare":
            plan = prepare(
                args.corpus,
                args.config,
                output,
                commit=args.commit,
                image=args.sandbox_image,
                catalog=args.tool_catalog,
            )
            print(
                json.dumps(
                    {
                        "plan_id": plan["id"],
                        "upper_bound": plan["upper_bound"],
                        "by_split": plan["bounds_by_split"],
                        "split_order": plan["split_order"],
                    },
                    sort_keys=True,
                )
            )
        else:
            plan, corpus, arms = verified_plan(args.corpus, output)
            if args.command == "run":
                _run(args, output, plan, corpus, arms)
            else:
                print(
                    json.dumps(
                        comparison(output, args.split, plan, corpus, arms),
                        ensure_ascii=False,
                        indent=2,
                        allow_nan=False,
                    )
                )
    except (ValueError, KeyError, TypeError, OSError, InvalidContract, BatchInputError) as exc:
        print(f"caliberr-experiment: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
