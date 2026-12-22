"""Frozen experimental inputs and v3 manifests for the P5 strategy comparison."""

import re
from dataclasses import dataclass
from importlib.metadata import version
from importlib.resources import files
from pathlib import Path, PurePosixPath
from typing import Any, cast

from .codec import JSONValue, hash_json, load_json, to_wire
from .diagnostics import Corpus, Identity, _read, _write, load_corpus
from .direct import bytes_hash
from .file_batch import PreparedBatch, _prepare, _relative, read_controlled_input
from .models import ModelPlan
from .python_tool import PythonTool
from .stage_definitions import CONTENT_GRADING_PROMPT, GRADING_PROMPT, LEGACY_GRADING_PROMPT
from .stages import stage_inputs_fit, stage_plan_artifact

ARMS = {
    "A": (("grading", False),),
    "B": (("grading", True),),
    "C": (("analysis", False), ("grading", False)),
    "D": (("analysis", False), ("grading", True)),
    "E": (("decompose", False), ("grading", False)),
    "F": (("decompose", False), ("analysis", False), ("grading", False)),
}
PAIRS = (("A", "B"), ("A", "C"), ("B", "D"), ("C", "D"), ("A", "E"), ("C", "F"), ("E", "F"))
SPLITS = ("dev", "test")
FREEZE = "sha256:7c6e576b5d0ccaeefac359f12ac8dd7859e0c99a8d36d54575d41a343fb780b3"
_CATALOG_HASH = "sha256:508be03f325b616108f3f13cff4e137c10aefc9e4fe7082dd229e251200fa518"
_CHECKER_HASH = "sha256:bf33e8befdf181636cc0f116c0664b7540643834bc6cf15f46e12479a14143d2"
_ROUNDS = dict(zip(ARMS, (1, 3, 2, 4, 2, 3), strict=True))
_TEST_ROUNDS = dict(zip(ARMS, (1, 2, 2, 3, 2, 3), strict=True))
_SMALL_SAMPLE = {"b1-int": (1, 3), "ai-fun": (1, 4), "aiv-complex": (1, 3)}
_CHECKER = {
    "name": "check_antiderivative",
    "version": "1",
    "config": {"integrand": [{"c": "4", "p": 1, "q": 1}], "initial": "0"},
}


@dataclass(frozen=True)
class Arm:
    manifest: Path
    catalog: Path | None
    image: str | None
    batch: PreparedBatch


def _splits(config: dict[str, Any]) -> tuple[str, ...]:
    return ("test",) if "test_sample" in config else SPLITS


def _selected(config: dict[str, Any], task: str, work: str) -> bool:
    sample = config.get("test_sample", 12)
    if sample == 12:
        return True
    numbers = (1, 3, 4) if sample == 9 else _SMALL_SAMPLE[task]
    return work in {f"work-{number:02}" for number in numbers}


def _config(value: Any) -> None:
    fields = {
        "schema_version",
        "provenance",
        "arms",
        "model",
        "request_timeout_ms",
        "work_timeout_ms",
        "tool_timeout_ms",
        "trace_bytes",
        "rounds",
        "tool_calls",
        "requested_tokens_per_work",
        "aggregate_limits",
        "endpoint",
    }
    if (
        type(value) is not dict
        or set(value) - {"test_sample", "free_daily"} != fields
        or ("free_daily" in value) != ("test_sample" in value)
        or type(value["schema_version"]) is not int
        or value["schema_version"] != 1
    ):
        raise ValueError("Invalid experiment configuration")
    if value["provenance"] not in ("controlled", "live"):
        raise ValueError("Invalid provenance")
    if (
        type(value["arms"]) is not list
        or not value["arms"]
        or value["arms"] != [name for name in ARMS if name in value["arms"]]
    ):
        raise ValueError("Select distinct arms in A–F order")
    if type(value["rounds"]) is not dict or set(value["rounds"]) != set(ARMS):
        raise ValueError("Round budget must cover A–F")
    if "test_sample" in value and (
        type(value["test_sample"]) is not int
        or value["test_sample"] not in (6, 9, 12)
        or value["provenance"] != "live"
        or value["arms"] != list("ABCD")
        or value["rounds"] != _TEST_ROUNDS
        or value["requested_tokens_per_work"] != 8192
        or value["model"]
        != {
            "provider": "groq",
            "model": "openai/gpt-oss-120b",
            "max_input_bytes": 65536,
            "max_output_tokens": 8192,
        }
    ):
        raise ValueError("Invalid A–D main test configuration")
    if "test_sample" in value:
        daily = value["free_daily"]
        if (
            type(daily) is not dict
            or set(daily) != {"remaining_requests", "remaining_tokens"}
            or type(daily["remaining_requests"]) is not int
            or not 8 * value["test_sample"] <= daily["remaining_requests"] <= 100
            or type(daily["remaining_tokens"]) is not int
            or not 16000 * value["test_sample"] <= daily["remaining_tokens"] <= 200000
        ):
            raise ValueError("Free daily quota is insufficient for the planned test sample")
    minimum_rounds = _TEST_ROUNDS if "test_sample" in value else _ROUNDS
    for name, rounds in value["rounds"].items():
        if type(rounds) is not int or not minimum_rounds[name] <= rounds <= 8:
            raise ValueError("Insufficient or invalid rounds")
    if value["rounds"]["D"] != value["rounds"]["B"] + 1:
        raise ValueError("B and D must reserve the same grading round cap")
    for name in "ACEF":
        if value["rounds"][name] != len(ARMS[name]):
            raise ValueError("A stage without tools makes exactly one request")
    limits = value["aggregate_limits"]
    if (
        type(limits) is not dict
        or set(limits) != {"max_calls", "max_output_tokens"}
        or any(type(n) is not int or n < 1 for n in limits.values())
    ):
        raise ValueError("Invalid aggregate limits")
    if "test_sample" in value and limits != {
        "max_calls": 8 * value["test_sample"],
        "max_output_tokens": 4 * value["test_sample"] * 8192,
    }:
        raise ValueError("Invalid A–D main test aggregate limits")
    model = value["model"]
    if (
        type(model) is not dict
        or set(model) != {"provider", "model", "max_input_bytes", "max_output_tokens"}
        or type(model["max_output_tokens"]) is not int
        or type(value["requested_tokens_per_work"]) is not int
        or not max(value["rounds"][arm] for arm in value["arms"])
        <= value["requested_tokens_per_work"]
        <= model["max_output_tokens"]
    ):
        raise ValueError("Invalid model configuration or unequal effective token caps")
    if value["provenance"] == "controlled":
        if value["endpoint"] is not None or model["provider"] != "controlled":
            raise ValueError("Controlled mode requires a local controlled provider")
    elif value["endpoint"] != "https://api.groq.com/openai/v1/chat/completions":
        raise ValueError("The live configuration expects the Groq chat-completions endpoint")
    if type(value["tool_calls"]) is not int or not 1 <= value["tool_calls"] <= 16:
        raise ValueError("Invalid limit on tool calls")


def _package() -> dict[str, str]:
    package = files("caliberr")
    sources: dict[str, JSONValue] = {
        p.name: bytes_hash(p.read_bytes()) for p in package.iterdir() if p.name.endswith(".py")
    }
    sources.update(
        {
            "prompts/" + p.name: bytes_hash(p.read_bytes())
            for p in package.joinpath("prompts").iterdir()
            if p.name.endswith(".txt")
        }
    )
    return {"version": version("caliberr"), "source_hash": hash_json(sources)}


def _frozen(root: Path, *, check_payloads: bool = True) -> Corpus:
    corpus = load_corpus(root, check_payloads=check_payloads)
    if corpus.freeze_hash != FREEZE or [len(corpus.cases[s]) for s in SPLITS] != [3, 12]:
        raise ValueError("Expected the frozen 3-dev/12-test P2 corpus")
    return corpus


def _manifest(root: Path, split: str, name: str, config: dict[str, Any]) -> dict[str, Any]:
    groups = _read(root / "inputs" / f"{split}-direct.json")["groups"]
    tools = name in "BD"
    for group in groups:
        if "test_sample" in config:
            group["solutions"] = [
                path
                for path in group["solutions"]
                if _selected(config, Path(group["task"]).parent.name, Path(path).stem)
            ]
        group["tools"] = [{"name": "python_execute", "version": "1"}] if tools else []
        if tools and split == "test" and group["task"] == "b1-int/task.json":
            group["tools"].append(_CHECKER)
        group["stages"] = [{"kind": kind, "tools": flag} for kind, flag in ARMS[name]]
        group["tool_budget"] = {
            "max_rounds": config["rounds"][name],
            "max_tool_calls": config["tool_calls"] if tools else 0,
            "max_output_tokens_total": config["requested_tokens_per_work"],
            "timeout_ms": config["work_timeout_ms"],
            "tool_timeout_ms": config["tool_timeout_ms"],
            "trace_bytes": config["trace_bytes"],
        }
    return {
        "schema_version": 3,
        "mode": "staged",
        "model": config["model"],
        "timeout_ms": config["request_timeout_ms"],
        "groups": groups,
        "limits": {"max_calls": 512, "max_output_tokens": 2_097_152},
    }


def _stage_catalog(source: Path, target: Path) -> None:
    content = read_controlled_input(source)
    raw = load_json(content)
    relative = _check_catalog(source, raw)
    target.mkdir()
    implementation = target / relative
    implementation.parent.mkdir(parents=True, exist_ok=True)
    implementation.write_bytes(read_controlled_input(source.parent / relative).encode("utf-8"))
    (target / "catalog.json").write_bytes(content.encode("utf-8"))


def _check_catalog(source: Path, raw: JSONValue) -> PurePosixPath:
    if hash_json(raw) != _CATALOG_HASH:
        raise ValueError("Catalog metadata differs from the accepted P3 tool")
    assert isinstance(raw, dict) and isinstance(raw["tools"], list)
    (entry,) = raw["tools"]
    assert isinstance(entry, dict)
    relative = _relative(entry["source"])
    code = read_controlled_input(source.parent / relative).encode("utf-8")
    if bytes_hash(code) != _CHECKER_HASH:
        raise ValueError("Tool implementation differs from the accepted P3 tool")
    return relative


def _verified(
    root: Path,
    corpus: Corpus,
    output: Path,
    config: dict[str, Any],
    image: str | None,
    *,
    check_payloads: bool = True,
    grading_version: str = GRADING_PROMPT,
) -> tuple[dict[tuple[str, str], Arm], dict[str, Any]]:
    arms = {}
    schedules: dict[str, Any] = {}
    total_calls = total_tokens = 0
    profiles: dict[tuple[str, str], list[str | None]] = {}
    if set(config["arms"]) & {"B", "D"}:
        catalog_file = output / "catalog/catalog.json"
        _check_catalog(catalog_file, load_json(read_controlled_input(catalog_file)))
    for split in _splits(config):
        population = {case for case in corpus.cases[split] if _selected(config, *case)}
        schedules[split] = {}
        for name in config["arms"]:
            manifest = output / "inputs" / f"{split}-{name}.json"
            if _read(manifest) != _manifest(root, split, name, config):
                raise ValueError(f"{split}/{name}: changed arm manifest")
            sandbox = image if name in "BD" else None
            catalog = output / "catalog/catalog.json" if name in "BD" and split == "test" else None
            batch = _prepare(
                manifest,
                PythonTool(sandbox) if sandbox else None,
                catalog,
                check_payloads=check_payloads,
                grading_version=grading_version,
            )
            seen: set[Identity] = set()
            contexts = []
            for group in batch.groups:
                assert group.strategy is not None
                task = group.snapshot.bundle.id
                profile = load_json(group.tool_profile) if group.tool_profile else None
                if isinstance(profile, dict):
                    profiles.setdefault((split, task), []).append(str(profile["hash"]))
                allocations = stage_plan_artifact(group.strategy)
                works = []
                for work in group.works:
                    identity = (task, work.id)
                    case = corpus.cases[split].get(identity)
                    request = work.request
                    if case is None or identity in seen or request is None:
                        raise ValueError(f"{split}/{name}: missing or duplicate frozen work")
                    seen.add(identity)
                    original = case.requests["direct"]
                    wire = to_wire(request)
                    assert isinstance(wire, dict) and isinstance(original, dict)
                    assert isinstance(request.plan, ModelPlan)
                    if (
                        to_wire(group.snapshot) != case.snapshot
                        or wire["submission"] != original["submission"]
                        or work.path != case.source_path
                        or (
                            check_payloads
                            and not stage_inputs_fit(
                                request, group.message, group.strategy, group.tools
                            )
                        )
                    ):
                        raise ValueError(f"{split}/{name}: changed or oversized input")
                    works.append(
                        {
                            "id": work.id,
                            "submission_hash": case.submission_hash,
                            "request_hash": hash_json(wire),
                        }
                    )
                contexts.append(
                    {
                        "task": task,
                        "context_hash": group.snapshot.hash,
                        "stage_plan": allocations,
                        "tool_profile": profile,
                        "works": works,
                    }
                )
            if seen != population:
                raise ValueError(f"{split}/{name}: frozen population differs")
            schedules[split][name] = {
                "manifest_hash": batch.manifest_hash,
                "max_calls": batch.max_calls,
                "max_output_tokens": batch.max_output_tokens,
                "groups": contexts,
            }
            arms[split, name] = Arm(manifest, catalog, sandbox, batch)
            total_calls += batch.max_calls
            total_tokens += batch.max_output_tokens
    if any(len(set(hashes)) != 1 for hashes in profiles.values()):
        raise ValueError("Tool profiles differ between arms")
    total = {"max_calls": total_calls, "max_output_tokens": total_tokens}
    by_split = {
        split: {key: sum(item[key] for item in schedules[split].values()) for key in total}
        for split in _splits(config)
    }
    if any(total[k] > config["aggregate_limits"][k] for k in total):
        raise ValueError(f"Aggregate limit exceeded: {total}")
    return arms, {"schedules": schedules, "upper_bound": total, "bounds_by_split": by_split}


def prepare(
    root: Path,
    config_path: Path,
    output: Path,
    *,
    commit: str,
    image: str | None,
    catalog: Path | None,
) -> dict[str, Any]:
    config = load_json(read_controlled_input(config_path))
    _config(config)
    assert isinstance(config, dict)
    if re.fullmatch(r"[a-f0-9]{40}", commit) is None:
        raise ValueError("Commit must be a full Git SHA")
    names = cast(list[str], config["arms"])
    tools = bool(set(names) & {"B", "D"})
    if tools != (image is not None) or tools != (catalog is not None):
        raise ValueError("B/D require the pinned sandbox image and external catalog")
    corpus = _frozen(root)
    output.mkdir(mode=0o700)
    inputs = output / "inputs"
    inputs.mkdir()
    copied: set[PurePosixPath] = set()
    for split in _splits(config):
        for name in names:
            manifest = _manifest(root, split, name, config)
            for group in manifest["groups"]:
                for item in (
                    group["task"],
                    group["rubric"],
                    *group["materials"],
                    *group["solutions"],
                ):
                    relative = _relative(item)
                    if relative not in copied:
                        path = inputs / relative
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes(read_controlled_input(root / "inputs" / relative).encode())
                        copied.add(relative)
            _write(inputs / f"{split}-{name}.json", manifest)
    if catalog is not None:
        _stage_catalog(catalog, output / "catalog")
    _, schedule = _verified(root, corpus, output, config, image)
    plan = {
        "schema_version": 1,
        "config": config,
        "commit": commit,
        "package": _package(),
        "corpus": corpus.version,
        "freeze_hash": corpus.freeze_hash,
        "sandbox_image": image,
        "split_order": list(_splits(config)),
        "pairs": [list(p) for p in PAIRS if set(p) <= set(names)],
        "generation": {"seed": None, "temperature": None, "stream": False, "n": 1},
        **schedule,
    }
    plan["id"] = hash_json(plan)
    _write(output / "plan.json", plan)
    return plan


def verified_plan(
    root: Path, output: Path, *, for_execution: bool = True
) -> tuple[dict[str, Any], Corpus, dict[tuple[str, str], Arm]]:
    plan = _read(output / "plan.json")
    if plan["schema_version"] != 1 or re.fullmatch(r"[a-f0-9]{40}", plan["commit"]) is None:
        raise ValueError("Unsupported experiment plan or commit")
    if plan["generation"] != {"seed": None, "temperature": None, "stream": False, "n": 1}:
        raise ValueError("Generation parameters differ")
    if plan["id"] != hash_json({k: v for k, v in plan.items() if k != "id"}):
        raise ValueError("Experiment plan hash differs")
    config = plan["config"]
    _config(config)
    corpus = _frozen(root, check_payloads=for_execution)
    splits = list(_splits(config))
    first_group = plan["schedules"][splits[0]][config["arms"][0]]["groups"][0]
    grading_version = first_group["stage_plan"]["stages"][-1]["prompt_version"]
    arms, schedule = _verified(
        root,
        corpus,
        output,
        config,
        plan["sandbox_image"],
        check_payloads=for_execution,
        grading_version=grading_version
        if not for_execution and grading_version in (LEGACY_GRADING_PROMPT, CONTENT_GRADING_PROMPT)
        else GRADING_PROMPT,
    )
    if (
        (plan["corpus"], plan["freeze_hash"]) != (corpus.version, corpus.freeze_hash)
        or (for_execution and plan["package"] != _package())
        or any(plan[k] != entry for k, entry in schedule.items())
        or plan["split_order"] != splits
        or plan["pairs"] != [list(p) for p in PAIRS if set(p) <= set(config["arms"])]
    ):
        raise ValueError("Experiment plan and frozen execution inputs differ")
    return plan, corpus, arms
