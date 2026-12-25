"""Compare project configurations with the same corpus through Caliberr's public API."""

import argparse
import hashlib
import json
import subprocess
from collections import Counter
from decimal import Decimal, localcontext
from importlib.metadata import version
from itertools import combinations
from pathlib import Path
from typing import Any

from caliberr.project import ProjectResult, WorkSummary, run_project

WorkKey = tuple[str, str]


def read(path: Path) -> Any:
    return json.loads(path.read_bytes())


def write(path: Path, value: object) -> None:
    with path.open("x", encoding="utf-8") as file:
        json.dump(value, file, ensure_ascii=False, indent=2)
        file.write("\n")


def observations(output: Path, work: WorkSummary) -> dict[str, Any]:
    report = output / work.report
    result = read(report)["result"] or {}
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


def usage(result: ProjectResult) -> dict[str, int | None]:
    traces = list(result.output.rglob("exchange-*.meta.json"))
    values = [read(path) for path in traces]
    data: dict[str, int | None] = {
        "logical_exchanges": len(values),
        "elapsed_ms": sum(row["elapsed_ms"] for row in values),
    }
    for field in ("prompt_tokens", "completion_tokens"):
        known = [row[field] for row in values if row[field] is not None]
        data[field] = sum(known) if known else None
        data[field + "_known_exchanges"] = len(known)
    return data


def compare(plan_path: Path, output: Path, *, allow_network: bool = False) -> dict[str, Any]:
    plan = read(plan_path)
    root = plan_path.parent
    gold_path = root / plan["gold"]
    labels = read(gold_path)
    gold = {(row["task"], row["submission"]): row for row in labels}
    if not gold or len(gold) != len(labels):
        raise ValueError("The gold file must contain one entry per work")
    configs = {arm: root / path for arm, path in plan["configs"].items()}
    if not configs or any(not name.isidentifier() for name in configs):
        raise ValueError("Use simple distinct configuration names")
    output.mkdir()
    commit = subprocess.run(
        ["git", "-C", str(Path(__file__).parent), "rev-parse", "HEAD"],
        text=True,
        capture_output=True,
        check=True,
    ).stdout.strip()
    write(
        output / "plan.json",
        {
            **plan,
            "sha": commit,
            "package": version("caliberr"),
            "gold_sha256": hashlib.sha256(gold_path.read_bytes()).hexdigest(),
        },
    )
    config_dir = output / "configs"
    config_dir.mkdir()
    results = {}
    comparison = {}
    expected_identities: dict[WorkKey, tuple[str, str | None]] | None = None
    for arm, config in configs.items():
        (config_dir / f"{arm}.json").write_bytes(config.read_bytes())
        result = run_project(config, output_dir=output / arm, allow_network=allow_network)
        identities = {
            (row.task, row.submission): (row.context_hash, row.submission_hash)
            for row in result.works
        }
        if identities.keys() != gold.keys() or (
            expected_identities is not None and identities != expected_identities
        ):
            raise ValueError(
                "Compared configurations must evaluate the same rubric and submissions"
            )
        expected_identities = identities
        rows = {
            (row.task, row.submission): observations(result.output, row) for row in result.works
        }
        results[arm] = rows
        comparison[arm] = {
            "coverage": dict(Counter(row["status"] for row in rows.values())),
            "complete": metrics(
                [key for key, row in rows.items() if row["status"] == "complete"], rows, gold
            ),
            "usage": usage(result),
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
    compare(args.plan, args.output, allow_network=args.allow_network)
    print(args.output / "comparison.json")


if __name__ == "__main__":
    main()
