"""Compare project configurations with the same corpus through Caliberr's public API."""

import argparse
import hashlib
import json
import subprocess
from collections import Counter
from decimal import Decimal, localcontext
from importlib.metadata import distribution
from itertools import combinations
from pathlib import Path
from typing import Any

from caliberr.codec import InvalidContract, load_json
from caliberr.project import PreparedProject, ProjectResult, WorkSummary, prepare_project
from caliberr.scoring import score_levels

WorkKey = tuple[str, str]


def read(path: Path) -> Any:
    return load_json(path.read_text(encoding="utf-8"))


def write(path: Path, value: object) -> None:
    with path.open("x", encoding="utf-8") as file:
        json.dump(value, file, ensure_ascii=False, indent=2)
        file.write("\n")


def observations(output: Path, work: WorkSummary) -> dict[str, Any]:
    # Reports are produced locally by the engine and can exceed the input JSON limit.
    report = json.loads((output / work.report).read_bytes())
    result = report["result"] or {}
    score = (result.get("analysis") or {}).get("scoring") or {}
    return {
        "status": work.status,
        "failure": work.failure,
        "total": work.total,
        "levels": {row["criterion_id"]: row["level_id"] for row in score.get("criteria", [])},
        "report": work.report,
    }


def metrics(
    keys: list[WorkKey], rows: dict[WorkKey, dict[str, Any]], gold: dict[WorkKey, Any]
) -> dict[str, Any]:
    with localcontext() as context:
        context.prec = 280
        errors = sum(
            (abs(Decimal(gold[key]["total"]) - Decimal(rows[key]["total"])) for key in keys),
            Decimal(0),
        )
        mae = str((errors / len(keys)).normalize()) if keys else None
    return {
        "works": len(keys),
        "mae": mae,
        "exact_vectors": sum(rows[key]["levels"] == gold[key]["levels"] for key in keys),
        "exact_levels": sum(
            level == rows[key]["levels"].get(criterion)
            for key in keys
            for criterion, level in gold[key]["levels"].items()
        ),
        "criteria": sum(len(gold[key]["levels"]) for key in keys),
    }


def _token_totals(rows: list[Any]) -> dict[str, int | None]:
    fields: dict[str, int | None] = {}
    for field in ("prompt_tokens", "completion_tokens"):
        known = [row[field] for row in rows if row[field] is not None]
        fields[field] = sum(known) if known else None
        fields[field + "_known"] = len(known)
        fields[field + "_unknown"] = len(rows) - len(known)
    fields["unknown_usage"] = sum(
        row["prompt_tokens"] is None or row["completion_tokens"] is None for row in rows
    )
    return fields


def usage(result: ProjectResult, source: str) -> dict[str, Any]:
    exchanges = [read(path) for path in result.output.rglob("exchange-*.meta.json")]
    receipts = list(result.output.rglob("exchange-*-send-*.http.json"))
    sends = [read(path) for path in receipts]
    return {
        "source": source,
        "logical_exchanges": len(exchanges),
        "logical_statuses": dict(Counter(row["status"] for row in exchanges)),
        "logical_elapsed_ms": sum(row["elapsed_ms"] for row in exchanges),
        "http_attempts": len(sends),
        "http_retries": sum(path.name.endswith("-send-02.http.json") for path in receipts),
        "http_statuses": dict(
            Counter(
                "timeout" if row["timed_out"] else str(row["status"] or "transport_error")
                for row in sends
            )
        ),
        "http_elapsed_ms": sum(row["elapsed_ms"] for row in sends),
        "http_usage": _token_totals(sends),
        "offline_reported_usage": _token_totals(exchanges) if source != "live_transport" else None,
    }


def _relative(value: object, field: str) -> Path:
    if (
        not isinstance(value, str)
        or not value
        or "\\" in value
        or any(part in {"", ".", ".."} for part in value.split("/"))
    ):
        raise ValueError(f"{field} must be a relative file path")
    return Path(value)


def _gold(labels: object, prepared: PreparedProject) -> dict[WorkKey, Any]:
    works = {(work.task, work.submission): work for work in prepared.works}
    if not isinstance(labels, list):
        raise ValueError("Gold must be an array of complete work labels")
    gold: dict[WorkKey, Any] = {}
    for row in labels:
        if not isinstance(row, dict) or set(row) != {"task", "submission", "levels", "total"}:
            raise ValueError("Expected task, submission, levels and total in each gold label")
        task, submission, levels, total = (
            row["task"],
            row["submission"],
            row["levels"],
            row["total"],
        )
        if (
            not isinstance(task, str)
            or not isinstance(submission, str)
            or not isinstance(levels, dict)
        ):
            raise ValueError("Invalid gold label")
        key = (task, submission)
        if key in gold or key not in works:
            raise ValueError(f"Unknown or duplicate gold work {key}")
        rubric = works[key].rubric
        if levels.keys() != {criterion.id for criterion in rubric.criteria}:
            raise ValueError(f"Gold criteria differ from the rubric for {key}")
        ordered = tuple(levels[criterion.id] for criterion in rubric.criteria)
        if any(
            level not in tuple(option.id for option in criterion.levels)
            for level, criterion in zip(ordered, rubric.criteria, strict=True)
        ):
            raise ValueError(f"Gold level is not allowed for {key}")
        if total != score_levels(rubric, ordered).total:
            raise ValueError(f"Gold total must be the exact Decimal score for {key}")
        gold[key] = row
    if gold.keys() != works.keys():
        raise ValueError("Gold must contain every prepared work exactly once")
    return gold


def _provenance() -> dict[str, Any]:
    runner = Path(__file__)
    revision: str | None
    dirty: bool | None
    try:
        git = ["git", "-C", str(runner.parent)]
        revision = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
        dirty = bool(subprocess.check_output([*git, "status", "--porcelain"], text=True))
    except (OSError, subprocess.SubprocessError):
        revision, dirty = None, None
    installed = distribution("caliberr")
    files = sorted(
        file
        for file in installed.files or ()
        if file.parts[0] == "caliberr" and file.suffix in {".py", ".txt", ".json", ".typed"}
    )
    digest = hashlib.sha256()
    for file in files:
        digest.update(str(file).encode())
        digest.update(hashlib.sha256(Path(str(installed.locate_file(file))).read_bytes()).digest())
    return {
        "runner": {
            "git_revision": revision,
            "checkout_dirty": dirty,
            "source_sha256": hashlib.sha256(runner.read_bytes()).hexdigest(),
        },
        "engine": {
            "version": installed.version,
            "git_revision": None,
            "installed_files_sha256": digest.hexdigest() if files else None,
        },
    }


def compare(plan_path: Path, output: Path, *, allow_network: bool = False) -> dict[str, Any]:
    plan = read(plan_path)
    if not isinstance(plan, dict) or set(plan) != {"configs", "gold"}:
        raise ValueError("Expected a comparison plan with configs and gold")
    configs = plan["configs"]
    if (
        not isinstance(configs, dict)
        or len(configs) < 2
        or any(
            not isinstance(name, str) or not name.isidentifier() or name == "configs"
            for name in configs
        )
    ):
        raise ValueError("Use two or more distinct configuration names (excluding configs)")
    root = plan_path.parent
    gold_path = root / _relative(plan["gold"], "gold")
    gold_bytes = gold_path.read_bytes()
    prepared = {
        arm: prepare_project(
            root / _relative(path, f"configs/{arm}"),
            output_dir=output / arm,
            allow_network=allow_network,
        )
        for arm, path in configs.items()
    }
    reference = next(iter(prepared.values()))

    def identities(project: PreparedProject) -> dict[WorkKey, tuple[str, str | None]]:
        return {
            (work.task, work.submission): (work.content_hash, work.submission_hash)
            for work in project.works
        }

    expected = identities(reference)
    for arm, project in prepared.items():
        if not all(work.ready for work in project.works):
            raise ValueError(f"Unreadable work or input outside its budget in {arm}")
        if identities(project) != expected:
            raise ValueError(f"Corpus or rubric differs in {arm}")
    try:
        labels = load_json(gold_bytes.decode("utf-8"))
    except (InvalidContract, UnicodeError) as exc:
        raise ValueError("Gold must be valid JSON with exact totals as strings") from exc
    gold = _gold(labels, reference)

    provenance = _provenance()
    output.mkdir()
    write(
        output / "plan.json",
        {
            **plan,
            "provenance": provenance,
            "gold_sha256": hashlib.sha256(gold_bytes).hexdigest(),
            "inputs": [
                {
                    "task": work.task,
                    "submission": work.submission,
                    "content_hash": work.content_hash,
                    "submission_hash": work.submission_hash,
                    "rubric_hash": work.rubric.hash,
                }
                for work in reference.works
            ],
            "snapshots": {
                arm: {
                    "manifest_hash": project.manifest_hash,
                    "config_sha256": hashlib.sha256(project.config_text.encode()).hexdigest(),
                    "controlled_hash": project.controlled_sha256,
                    "contexts": {work.task: work.context_hash for work in project.works},
                }
                for arm, project in prepared.items()
            },
        },
    )
    config_dir = output / "configs"
    config_dir.mkdir()
    (output / "gold.json").write_bytes(gold_bytes)
    results = {}
    comparison = {}
    for arm, project in prepared.items():
        (config_dir / f"{arm}.json").write_text(project.config_text, encoding="utf-8")
    for arm, project in prepared.items():
        result = project.run()
        rows = {
            (row.task, row.submission): observations(result.output, row) for row in result.works
        }
        results[arm] = rows
        comparison[arm] = {
            "coverage": dict(Counter(row["status"] for row in rows.values())),
            "complete": metrics(
                [key for key, row in rows.items() if row["status"] == "complete"], rows, gold
            ),
            "usage": usage(result, project.source),
        }
    pairs = []
    for left, right in combinations(results, 2):
        common = [
            key
            for key in gold
            if all(results[arm][key]["status"] == "complete" for arm in (left, right))
        ]
        pairs.append(
            {
                "arms": [left, right],
                "common": common,
                "metrics": {arm: metrics(common, results[arm], gold) for arm in (left, right)},
            }
        )
    payload = {
        "configurations": comparison,
        "pairs": pairs,
        "works": [
            {
                "task": key[0],
                "submission": key[1],
                "gold": gold[key],
                "outcomes": {arm: rows[key] for arm, rows in results.items()},
            }
            for key in gold
        ],
    }
    write(output / "comparison.json", payload)
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--allow-network", action="store_true")
    args = parser.parse_args()
    try:
        compare(args.plan, args.output, allow_network=args.allow_network)
    except (InvalidContract, OSError, ValueError) as exc:
        parser.exit(2, f"compare: {exc}\n")
    print(args.output / "comparison.json")


if __name__ == "__main__":
    main()
