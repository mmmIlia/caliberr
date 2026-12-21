"""Offline diagnostic corpus integrity, artifact comparison and exact metric arithmetic."""

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from importlib.metadata import version
from pathlib import Path
from typing import Any

from .codec import MAX_JSON_BYTES, InvalidContract, _pairs, hash_json, request_from_wire, to_wire
from .direct import TextProvider, _final_content, bytes_hash, provider_payload
from .direct import _candidate as _direct_candidate
from .file_batch import _prepare, run_file_batch
from .models import ModelPlan, ModelTraceProducer, Producer
from .python_tool import PythonTool
from .scoring import DemoRubric, DemoScore, score_levels
from .tool_analysis import ToolRequest, _dialogue_start
from .tool_analysis import _candidate as _tool_candidate
from .tools_cli import ScriptedDialogue

MODES = ("direct", "python-assisted")
STATUSES = ("complete", "partial", "technical_failure", "input_rejected", "missing")
CONFIG_IMAGE = "sha256:" + "0" * 64
Identity = tuple[str, str]


def _read(path: Path) -> Any:
    with path.open("rb") as stream:
        raw = stream.read(4 * MAX_JSON_BYTES + 1)
    if len(raw) > 4 * MAX_JSON_BYTES:
        raise ValueError(f"Oversized diagnostic artifact: {path.name}")
    return json.loads(raw, object_pairs_hook=_pairs)


def _write(path: Path, data: object) -> None:
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


@dataclass(frozen=True)
class Case:
    context_hash: str
    submission_hash: str
    source_path: str
    score: DemoScore
    rubric: DemoRubric
    requests: dict[str, object]
    snapshot: object
    initial_messages: dict[str, object]


@dataclass(frozen=True)
class Corpus:
    version: str
    freeze_hash: str
    cases: dict[str, dict[Identity, Case]]
    manifests: dict[tuple[str, str], str]
    fixture_hash: str


def load_corpus(root: Path, *, check_payloads: bool = True) -> Corpus:
    labels = _read(root / "labels.json")
    frozen = _read(root / "freeze.json")
    if frozen["version"] != labels["version"] or frozen["labels_hash"] != hash_json(labels):
        raise ValueError("Frozen labels changed")
    task_splits = {}
    for task in labels["tasks"]:
        if (
            task["task_id"] in task_splits
            or task["split"] not in ("dev", "test")
            or not task["source"]
        ):
            raise ValueError("Invalid or duplicate task metadata")
        task_splits[task["task_id"]] = task["split"]
    rows = {}
    for row in labels["works"]:
        identity = (row["task_id"], row["submission_id"])
        if identity in rows:
            raise ValueError("Duplicate gold identity")
        rows[identity] = row["levels"]
    cases: dict[str, dict[Identity, Case]] = {"test": {}, "dev": {}}
    manifests = {}
    for split, bucket in cases.items():
        for mode in MODES:
            prepared = _prepare(
                root / "inputs" / f"{split}-{mode}.json",
                PythonTool(CONFIG_IMAGE) if mode == "python-assisted" else None,
                check_payloads=check_payloads,
            )
            if (
                mode != prepared.mode
                or frozen["manifests"][f"{split}-{mode}"] != prepared.manifest_hash
            ):
                raise ValueError("Frozen manifest or mode changed")
            manifests[split, mode] = prepared.manifest_hash
            seen = set()
            for group in prepared.groups:
                snapshot = group.snapshot
                task = snapshot.bundle.id
                if task_splits.get(task) != split:
                    raise ValueError("Task is not in this split")
                for work in group.works:
                    identity = (task, work.id)
                    request = work.request
                    if identity in seen or request is None:
                        raise ValueError("Duplicate or unreadable frozen solution")
                    seen.add(identity)
                    expected = rows.get(identity)
                    if expected is None or set(expected) != {
                        c.id for c in snapshot.rubric.criteria
                    }:
                        raise ValueError("Labels must cover every rubric criterion")
                    levels = []
                    for criterion in snapshot.rubric.criteria:
                        label = expected[criterion.id]
                        if (
                            label["level"] not in {level.id for level in criterion.levels}
                            or not label["reason"].strip()
                        ):
                            raise ValueError("Invalid gold level or missing rationale")
                        levels.append(label["level"])
                    score = score_levels(snapshot.rubric, tuple(levels))
                    binding = [snapshot.hash, request.submission.hash]
                    if frozen["works"].get(task, {}).get(work.id) != binding:
                        raise ValueError("Frozen context or submission changed")
                    wire_request = to_wire(request)
                    assert isinstance(request.plan, ModelPlan)
                    if identity not in bucket:
                        bucket[identity] = Case(
                            snapshot.hash,
                            request.submission.hash,
                            work.path,
                            score,
                            snapshot.rubric,
                            {},
                            to_wire(snapshot),
                            {},
                        )
                    case = bucket[identity]
                    if (
                        case.context_hash != snapshot.hash
                        or case.submission_hash != request.submission.hash
                        or case.source_path != work.path
                    ):
                        raise ValueError("Modes must use the same frozen inputs")
                    if mode == "python-assisted":
                        direct = case.requests.get("direct")
                        current = wire_request
                        assert isinstance(direct, dict) and isinstance(current, dict)
                        same_a, same_b = direct["plan"], current["plan"]
                        assert isinstance(same_a, dict) and isinstance(same_b, dict)
                        ma, mb = same_a["model"], same_b["model"]
                        assert isinstance(ma, dict) and isinstance(mb, dict)
                        if {k: v for k, v in ma.items() if k != "prompt_version"} != {
                            k: v for k, v in mb.items() if k != "prompt_version"
                        } or same_a["timeout_ms"] != same_b["timeout_ms"]:
                            raise ValueError("Model settings differ")
                        assert prepared.budget is not None
                        wire_request = to_wire(ToolRequest(request, prepared.budget))
                    if check_payloads:
                        if mode == "direct":
                            case.initial_messages[mode] = json.loads(
                                provider_payload(request, context=group.message)
                            )["messages"]
                        else:
                            assert prepared.budget is not None
                            case.initial_messages[mode] = _dialogue_start(
                                ToolRequest(request, prepared.budget),
                                (PythonTool(CONFIG_IMAGE),),
                                group.message,
                            )[0]
                    case.requests[mode] = wire_request
            if seen != set(bucket):
                raise ValueError("Different populations in paired modes")
    identities = set(cases["test"]) | set(cases["dev"])
    lock_ids = {(task, work) for task, works in frozen["works"].items() for work in works}
    if (
        set(rows) != identities
        or lock_ids != identities
        or set(task_splits) != {task for task, _ in identities}
    ):
        raise ValueError("Label, lock and input identities differ")
    fixture_hash = hash_json(_read(root / "controlled.json"))
    if fixture_hash != frozen["controlled_hash"]:
        raise ValueError("Frozen controlled fixtures changed")
    return Corpus(labels["version"], hash_json(frozen), cases, manifests, fixture_hash)


def _safe_report(directory: Path, name: str) -> Path:
    if re.fullmatch(r"group-[0-9]{2}/work-[0-9]{2}/report\.json", name) is None:
        raise ValueError("Invalid report path")
    path = directory / name
    if path.resolve() != path or not path.is_file():
        raise ValueError("Missing or aliased report")
    return path


def _usage(meta: list[Any], field: str) -> int | None:
    values = [item[field] for item in meta]
    return sum(values) if values and all(type(v) is int and v >= 0 for v in values) else None


def _verify_scored_reply(
    mode: str,
    case: Case,
    scored: dict[str, Any],
    score: dict[str, Any],
    exchanges: list[Any],
    metas: list[Path],
) -> None:
    if not exchanges or not exchanges[-1]["response_saved"]:
        raise ValueError("Scored result has no final provider reply")
    raw = metas[-1].with_name(metas[-1].name.replace(".meta.json", ".response.bin")).read_bytes()
    if len(raw) > MAX_JSON_BYTES:
        raise ValueError("Oversized final provider reply")
    expected = case.requests[mode]
    assert isinstance(expected, dict)
    request = request_from_wire(expected["request"] if mode == "python-assisted" else expected)
    plan = request.plan
    assert isinstance(plan, ModelPlan)
    producer = Producer("model", plan.model.provider, plan.model.model)
    try:
        candidate = (
            _tool_candidate(_final_content(raw, producer.version), request, producer)
            if mode == "python-assisted"
            else _direct_candidate(raw, request, producer)
        )
    except InvalidContract as exc:
        raise ValueError("Invalid final provider reply") from exc
    proposal = scored["analysis"]["proposal"]
    trace = proposal["trace"]
    expected_producer = ModelTraceProducer(
        "model",
        producer.id,
        producer.version,
        hash_json(to_wire(candidate)),
        exchanges[0]["payload_hash"],
        bytes_hash(raw),
        plan.model.prompt_version,
    )
    if trace["request_hash"] != hash_json(to_wire(request)) or trace["producers"] != [
        to_wire(expected_producer)
    ]:
        raise ValueError("Saved proposal trace differs from provider exchange")
    if (
        proposal["execution"] != "ok"
        or proposal["decisions"] != to_wire(candidate.decisions)
        or proposal["findings"] != to_wire(candidate.findings)
    ):
        raise ValueError("Saved proposal differs from final provider reply")
    if score != to_wire(score_levels(case.rubric, tuple(d.level_id for d in candidate.decisions))):
        raise ValueError("Saved scoring differs from final provider reply")


def _outcome(directory: Path, row: dict[str, Any], case: Case, mode: str) -> dict[str, Any]:
    path = _safe_report(directory, row["report"])
    data = _read(path)
    if data["submission"] != row or _read(path.parent.parent / "context.json") != case.snapshot:
        raise ValueError("Report identity or snapshot differs")
    result = data["result"]
    status = row["status"]
    if status not in STATUSES[:-1]:
        raise ValueError("Unknown attempt status")
    if status != "input_rejected" and _read(path.parent / "request.json") != case.requests[mode]:
        raise ValueError("Attempt used a different request")
    scored = (
        (result["analysis"] if mode == "python-assisted" else result)
        if result is not None
        else None
    )
    score = scored["scoring"] if scored is not None else None
    predicted = {r["criterion_id"]: r for r in score["criteria"]} if score else {}
    expected_ids = {r.criterion_id for r in case.score.criteria}
    if (score is not None) != (status in ("complete", "partial")) or (
        score is not None
        and (
            len(score["criteria"]) != len(expected_ids)
            or set(predicted) != expected_ids
            or score["completeness"] != status
            or score["max_total"] != case.score.max_total
            or score["rubric_ref"] != to_wire(case.score.rubric_ref)
        )
    ):
        raise ValueError("Inconsistent scoring receipt")
    criteria = []
    for expected in case.score.criteria:
        actual = predicted.get(expected.criterion_id, {})
        criteria.append(
            {
                "criterion_id": expected.criterion_id,
                "max_points": expected.max_points,
                "expected_level": expected.level_id,
                "predicted_level": actual.get("level_id"),
                "expected_points": expected.points,
                "predicted_points": actual.get("points"),
            }
        )
    total = score["total"] if score else None
    if (total is not None) != (status == "complete"):
        raise ValueError("Inconsistent total and status")
    delta = Fraction(total) - Fraction(case.score.total or "0") if total is not None else None
    maximum = Fraction(case.score.max_total)
    exchanges = []
    metas = sorted(path.parent.glob("exchange-*.meta.json"))
    requests = sorted(path.parent.glob("exchange-*.request.json"))
    if [m.name.replace(".meta.json", ".request.json") for m in metas] != [p.name for p in requests]:
        raise ValueError("Incomplete provider exchange receipts")
    for meta in metas:
        exchange = _read(meta)
        payload = meta.with_name(meta.name.replace(".meta.json", ".request.json")).read_bytes()
        if bytes_hash(payload) != exchange["payload_hash"]:
            raise ValueError("Changed provider payload")
        response = meta.with_name(meta.name.replace(".meta.json", ".response.bin"))
        if (
            exchange["response_saved"]
            and bytes_hash(response.read_bytes()) != exchange["response_hash"]
        ):
            raise ValueError("Changed provider reply")
        request = case.requests[mode]
        assert isinstance(request, dict)
        sent = json.loads(payload)
        messages = sent["messages"]
        if (
            messages[:3] != case.initial_messages[mode]
            or len([m for m in messages if m["role"] == "user"]) != 2
        ):
            raise ValueError("Provider payload did not use the frozen prompt, request and context")
        base = request["request"] if mode == "python-assisted" else request
        assert isinstance(base, dict)
        plan = base["plan"]
        assert isinstance(plan, dict)
        model = plan["model"]
        assert isinstance(model, dict)
        if sent["model"] != model["model"]:
            raise ValueError("Provider payload model differs from the frozen request")
        if exchange["origin"]["kind"] != "injected":
            raise ValueError("This runner expects controlled provider artifacts")
        exchanges.append(exchange)
    if score is not None:
        assert scored is not None
        _verify_scored_reply(mode, case, scored, score, exchanges, metas)
    return {
        "status": status,
        "failure": row["failure"],
        "criteria": criteria,
        "predicted_total": total,
        "expected_total": case.score.total,
        "max_total": case.score.max_total,
        "exact": all(c["predicted_level"] == c["expected_level"] for c in criteria)
        if status == "complete"
        else None,
        "absolute_error": str(abs(delta)) if delta is not None else None,
        "normalized_error": str(abs(delta) / maximum) if delta is not None and maximum else None,
        "signed_error": str(delta) if delta is not None else None,
        "provider_calls": len(exchanges),
        "provider_elapsed_ms": sum(e["elapsed_ms"] for e in exchanges),
        "elapsed_ms": result["elapsed_ms"]
        if mode == "python-assisted"
        else sum(e["elapsed_ms"] for e in exchanges),
        "elapsed_scope": "evaluation" if mode == "python-assisted" else "provider_only",
        "reported_input_tokens": _usage(exchanges, "prompt_tokens"),
        "reported_output_tokens": _usage(exchanges, "completion_tokens"),
        "tool_calls": len(result["tools"])
        if mode == "python-assisted" and result is not None
        else 0,
        "tool_outcomes": result["tools"]
        if mode == "python-assisted" and result is not None
        else [],
        "prompt_version": ("file-direct-1" if mode == "direct" else "file-tool-1"),
    }


def _index(
    directory: Path, corpus: Corpus, split: str, mode: str
) -> dict[Identity, dict[str, Any]]:
    index = _read(directory / "index.json")
    manifest = _read(directory / "manifest.json")
    if (
        index["mode"] != mode
        or manifest["mode"] != mode
        or index["manifest_hash"] != corpus.manifests[split, mode]
        or hash_json(manifest) != index["manifest_hash"]
    ):
        raise ValueError("Wrong mode or manifest in saved results")
    results = {}
    paths = set()
    for row in index["results"]:
        identity = (row["task_id"], row["submission_id"])
        case = corpus.cases[split].get(identity)
        if (
            case is None
            or identity in results
            or row["report"] in paths
            or row["context_hash"] != case.context_hash
            or row["submission_hash"] != case.submission_hash
            or row["source_path"] != case.source_path
        ):
            raise ValueError("Unknown, duplicate or mismatched attempt")
        paths.add(row["report"])
        results[identity] = _outcome(directory, row, case, mode)
    return results


def _count(n: int, denominator: int, total: int) -> dict[str, object]:
    return {
        "n": n,
        "denominator": denominator,
        "all": total,
        "rate": str(Fraction(n, denominator)) if denominator else None,
    }


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    modes: dict[str, Any] = {}
    common = [row for row in rows if all(row[mode]["status"] == "complete" for mode in MODES)]
    for mode in MODES:
        outcomes = [row[mode] for row in rows]
        complete = [o for o in outcomes if o["status"] == "complete"]
        known = [c for o in outcomes for c in o["criteria"] if c["predicted_level"] is not None]
        common_errors = [
            Fraction(row[mode]["normalized_error"])
            for row in common
            if row[mode]["normalized_error"] is not None
        ]
        modes[mode] = {
            "coverage": {
                status: sum(o["status"] == status for o in outcomes) for status in STATUSES
            },
            "exact_vector": _count(sum(o["exact"] for o in complete), len(complete), len(rows)),
            "criterion_agreement": _count(
                sum(c["predicted_level"] == c["expected_level"] for c in known),
                len(known),
                sum(len(o["criteria"]) for o in outcomes),
            ),
            "over": sum(Fraction(o["signed_error"]) > 0 for o in complete),
            "under": sum(Fraction(o["signed_error"]) < 0 for o in complete),
            "signed_error_denominator": len(complete),
            "paired_normalized_mae": str(sum(common_errors) / len(common_errors))
            if common_errors
            else None,
            "paired_mae_n": len(common_errors),
        }
    first, second = MODES
    transitions = Counter(
        f"{row[first]['status']} -> {row[second]['status']}"
        for row in rows
        if row[first]["status"] != "complete" or row[second]["status"] != "complete"
    )
    return {
        "all": len(rows),
        "paired_complete": len(common),
        "modes": modes,
        "rescue": _count(
            sum(not row[first]["exact"] and row[second]["exact"] for row in common),
            len(common),
            len(rows),
        ),
        "harm": _count(
            sum(row[first]["exact"] and not row[second]["exact"] for row in common),
            len(common),
            len(rows),
        ),
        "noncomplete_transitions": dict(transitions),
    }


def compare(corpus: Corpus, split: str, output: Path) -> dict[str, Any]:
    run = _read(output / "run.json")
    if (
        run["corpus"] != corpus.version
        or run["freeze_hash"] != corpus.freeze_hash
        or run["fixture_hash"] != corpus.fixture_hash
        or run["split"] != split
        or run["provenance"] != "controlled"
    ):
        raise ValueError("Run metadata differs from corpus, split or provenance")
    indexed = {mode: _index(output / mode, corpus, split, mode) for mode in MODES}
    rows = []
    for (task, work), case in sorted(corpus.cases[split].items()):
        row: dict[str, Any] = {
            "task_id": task,
            "submission_id": work,
            "context_hash": case.context_hash,
            "submission_hash": case.submission_hash,
        }
        for mode in MODES:
            row[mode] = indexed[mode].get((task, work)) or {
                "status": "missing",
                "criteria": [
                    {
                        "criterion_id": c.criterion_id,
                        "expected_level": c.level_id,
                        "expected_points": c.points,
                        "predicted_level": None,
                        "predicted_points": None,
                    }
                    for c in case.score.criteria
                ],
                "expected_total": case.score.total,
                "max_total": case.score.max_total,
                **dict.fromkeys(
                    (
                        "predicted_total",
                        "exact",
                        "absolute_error",
                        "normalized_error",
                        "signed_error",
                        "elapsed_ms",
                        "provider_calls",
                        "reported_input_tokens",
                        "reported_output_tokens",
                        "tool_calls",
                        "tool_outcomes",
                    )
                ),
            }
        rows.append(row)
    tasks = sorted({row["task_id"] for row in rows})
    return {
        "schema_version": 1,
        "run": run,
        "rows": rows,
        "summary": summarize(rows),
        "by_task": {task: summarize([r for r in rows if r["task_id"] == task]) for task in tasks},
    }


def _run(root: Path, output: Path, split: str, image: str, commit: str, corpus: Corpus) -> None:
    if re.fullmatch(r"[a-f0-9]{40,64}", commit) is None:
        raise ValueError("Provide the code commit SHA")
    fixtures = _read(root / "controlled.json")
    if fixtures["version"] != corpus.version or hash_json(fixtures) != corpus.fixture_hash:
        raise ValueError("Controlled fixture version differs from corpus")
    providers = {}
    for mode in MODES:
        table = fixtures[split][mode]
        if {(task, work) for task, works in table.items() for work in works} != set(
            corpus.cases[split]
        ):
            raise ValueError("Controlled fixture identities differ from corpus")

        def factory(task: str, work: str, *, selected: Any = table) -> TextProvider:
            return ScriptedDialogue(
                "controlled", tuple(s.encode("utf-8") for s in selected[task][work])
            )

        providers[mode] = factory
    PythonTool(image)  # Reject invalid configuration before the direct run.
    output.mkdir(exist_ok=False)
    _write(
        output / "run.json",
        {
            "corpus": corpus.version,
            "freeze_hash": corpus.freeze_hash,
            "split": split,
            "provenance": "controlled",
            "commit": commit,
            "package": version("caliberr"),
            "sandbox_image": image,
            "egress": 0,
            "fixture_hash": hash_json(fixtures),
        },
    )
    for mode in MODES:
        run_file_batch(
            root / "inputs" / f"{split}-{mode}.json",
            output / mode,
            provider_factory=providers[mode],
            sandbox_image=image if mode == "python-assisted" else None,
        )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="caliberr-diagnostics")
    parser.add_argument("command", choices=("run", "summarize"))
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--split", choices=("test", "dev"), default="test")
    parser.add_argument("--sandbox-image")
    parser.add_argument("--commit")
    args = parser.parse_args(argv)
    try:
        root, output = args.corpus.resolve(), args.output.resolve()
        corpus = load_corpus(root)
        if args.command == "run":
            if not args.sandbox_image or not args.commit:
                parser.error("run requires --sandbox-image and --commit")
            _run(root, output, args.split, args.sandbox_image, args.commit, corpus)
        report = compare(corpus, args.split, output)
        if args.command == "run":
            _write(output / "comparison.json", report)
            summary = report["summary"]
            print(
                f"Controlled {args.split}: {summary['all']} works, {summary['paired_complete']} complete pairs"
            )
            for mode, counts in summary["modes"].items():
                exact = counts["exact_vector"]
                print(
                    f"{mode}: exact {exact['n']}/{exact['denominator']} complete, "
                    f"coverage {counts['coverage']}, paired normalized MAE {counts['paired_normalized_mae']}"
                )
        else:
            print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    except (InvalidContract, OSError, ValueError, KeyError, TypeError) as exc:
        print(f"caliberr-diagnostics: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
