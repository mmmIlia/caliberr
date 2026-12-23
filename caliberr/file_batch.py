"""Bounded local file workflow for provisional evaluation (Issue #34)."""

import json
import os
import re
import stat
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from time import monotonic
from typing import Literal, cast

from .bundles import freeze_bundle
from .codec import (
    MAX_JSON_BYTES,
    InvalidContract,
    JSONValue,
    _array,
    _obj,
    _text,
    canonical_json,
    hash_json,
    load_json,
    request_from_wire,
    to_wire,
)
from .criterion_checks import CHECK_CONTRACT, CHECK_GRADING_PROMPT
from .direct import (
    FILE_DIRECT_PROMPT,
    FILE_TOOL_PROMPT,
    ChatCompletionsProvider,
    HTTPProviderError,
    ModelEvaluator,
    StageScopedProvider,
    TextProvider,
    _provider_envelope,
    bytes_hash,
    provider_payload,
)
from .models import (
    AdapterError,
    AssessmentBundle,
    EvaluationRequest,
    GroundedSubmission,
    ModelPlan,
    Rejected,
    VersionedRef,
)
from .provenance import AnalysisOrigin, origin_of
from .python_session import EvaluationPython
from .python_tool import PythonTool
from .scoring import (
    DemoCriterion,
    DemoLevel,
    DemoRubric,
    ScoredResult,
    decimal_points,
    evaluate_scored,
    freeze_demo_rubric,
)
from .stage_definitions import (
    CONTENT_GRADING_VERSIONS,
    CRITERION_GRADING_PROMPT,
    RECOVERABLE_GRADING_PROMPT,
    RUBRIC_GRADING_PROMPT,
    SESSION_GRADING_PROMPT,
    SUBMIT_EVALUATION,
)
from .stages import (
    GRADING_PROMPT,
    StagedResult,
    StageEvaluator,
    StagePlan,
    stage_inputs_fit,
    stage_plan,
    stage_plan_artifact,
)
from .tool_analysis import (
    ToolAnalysisResult,
    ToolBudget,
    ToolEvent,
    ToolRequest,
    evaluate_tools,
    initial_tool_payload_fits,
    validate_tool_request,
)
from .tool_catalog import (
    MAX_CATALOG_TOOLS,
    MAX_GROUP_TOOLS,
    MAX_SOURCE_BYTES,
    PYTHON_NAME,
    PYTHON_VERSION,
    CatalogTool,
    Registration,
    freeze_config,
    tool_identity,
    validate_definition,
)
from .tool_contracts import EvaluationScopedTool, Tool, ToolCleanupError, ToolResult

MAX_FILE_BYTES = 64 * 1024
MAX_JOBS = 64
MAX_GROUPS = 16
FORMATS = {".txt": "text", ".tex": "latex"}
ProviderFactory = Callable[[str, str], TextProvider]
BatchMode = Literal["direct", "python-assisted", "tool-assisted", "staged"]
ToolSelection = tuple[str, str, str]


class BatchInputError(ValueError):
    """Invalid batch configuration. No provider has been called."""


def _relative(value: JSONValue) -> PurePosixPath:
    name = _text(value, "/path")
    parts = name.split("/")
    if any(p in {"", ".", ".."} for p in parts) or any(c in name for c in ("\\", "\x00")):
        raise BatchInputError("Input paths must be relative to the manifest without traversal")
    return PurePosixPath(name)


@contextmanager
def _directory(root: int, parts: tuple[str, ...]) -> Iterator[int]:
    fd = os.dup(root)
    try:
        for part in parts:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _require_file(root: int, path: PurePosixPath) -> None:
    with _directory(root, path.parts[:-1]) as parent:
        if not stat.S_ISREG(os.stat(path.name, dir_fd=parent, follow_symlinks=False).st_mode):
            raise BatchInputError(f"Expected a regular file: {path}")


def _read(root: int, path: PurePosixPath, *, limit: int = MAX_FILE_BYTES) -> str:
    with _directory(root, path.parts[:-1]) as parent:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise BatchInputError(f"Expected a regular file: {path}")
            data = stream.read(limit + 1)
    if len(data) > limit:
        raise BatchInputError(f"File exceeds {limit} bytes: {path}")
    return data.decode("utf-8", errors="strict")


def _identifier(value: JSONValue) -> str:
    name = _text(value, "/id")
    if not name.strip() or len(name.encode("utf-8")) > 256 or any(ord(c) < 32 for c in name):
        raise BatchInputError("Invalid task, rubric or submission identifier")
    return name


@dataclass(frozen=True)
class Material:
    path: str
    format: str
    text: str


@dataclass(frozen=True)
class GroupSnapshot:
    bundle: AssessmentBundle
    rubric: DemoRubric
    materials: tuple[Material, ...]
    hash: str


@dataclass(frozen=True)
class Work:
    id: str
    path: str
    request: EvaluationRequest | None
    failure: str | None


@dataclass(frozen=True)
class Group:
    snapshot: GroupSnapshot
    message: str
    works: tuple[Work, ...]
    tools: tuple[Tool, ...]
    tool_profile: str | None
    strategy: StagePlan | None


@dataclass(frozen=True)
class PreparedBatch:
    manifest_hash: str
    manifest: str
    groups: tuple[Group, ...]
    mode: BatchMode
    budget: ToolBudget | None
    max_calls: int
    max_output_tokens: int
    catalog: tuple[Registration, ...]


def _scoring_map(bundle: AssessmentBundle, rubric_id: str, version: str) -> DemoRubric:
    criteria = []
    for criterion in bundle.criteria:
        maximum = criterion.max_points
        if maximum is None:
            raise BatchInputError(f"Missing maximum in criterion {criterion.id}")
        decimal_points(maximum)
        levels = []
        for level in criterion.levels:
            if level.points is None:
                raise BatchInputError(f"Missing points for {criterion.id}/{level.id}")
            decimal_points(level.points)
            levels.append(DemoLevel(level.id, level.points))
        criteria.append(DemoCriterion(criterion.id, maximum, tuple(levels)))
    return freeze_demo_rubric(
        DemoRubric(
            rubric_id,
            version,
            "",
            VersionedRef(bundle.id, bundle.version, bundle.hash),
            tuple(criteria),
        )
    )


def _solutions(root: int, value: JSONValue) -> tuple[PurePosixPath, ...]:
    if type(value) is list:
        paths = tuple(
            _relative(v) for v in _array(value, "/solutions", minimum=1, maximum=MAX_JOBS)
        )
    else:
        directory = _relative(_obj(value, "/solutions", "directory")["directory"])
        with _directory(root, directory.parts) as fd:
            names: list[str] = []
            with os.scandir(fd) as entries:
                for entry in entries:
                    if PurePosixPath(entry.name).suffix in FORMATS and not entry.is_dir(
                        follow_symlinks=False
                    ):
                        names.append(entry.name)
                        if len(names) > MAX_JOBS:
                            raise BatchInputError("Too many solutions")
        paths = tuple(directory / name for name in sorted(names))
    if not paths or len({p.stem for p in paths}) != len(paths):
        raise BatchInputError("Expected distinct solution IDs (filename stems) within the group")
    for path in paths:
        if path.suffix not in FORMATS:
            raise BatchInputError(f"Unsupported solution format: {path}")
        _require_file(root, path)
        _identifier(path.stem)
    return paths


def _prepare_group(
    root: int,
    value: JSONValue,
    model: dict[str, JSONValue],
    timeout: JSONValue,
    budget: ToolBudget | None,
    remaining_jobs: int,
    tools: tuple[Tool, ...],
    tool_profile: str | None,
    strategy: StagePlan | None,
    *,
    check_payloads: bool,
) -> Group:
    fields = "task rubric materials solutions"
    if strategy is not None:
        fields += " tools stages tool_budget"
        if isinstance(value, dict):
            for name in ("recover_execution_errors", "analysis_contract", "check_contract"):
                if name in value:
                    fields += " " + name
    elif tool_profile is not None:
        fields += " tools"
    raw = _obj(value, "/groups", fields)
    task = _obj(
        load_json(_read(root, _relative(raw["task"]))),
        "/task",
        "id version condition method_policy",
    )
    rubric = _obj(
        load_json(_read(root, _relative(raw["rubric"]))), "/rubric", "id version criteria"
    )
    bundle = freeze_bundle(
        canonical_json(
            {
                **task,
                "criteria": rubric["criteria"],
                "approval": {"status": "NOT_TEACHER_APPROVED", "reference": None},
            }
        )
    )
    if isinstance(bundle, Rejected):
        error = bundle.errors[0]
        raise BatchInputError(f"Invalid task/rubric: {error.path} ({error.code})")
    _identifier(bundle.id)
    mapping = _scoring_map(bundle, _identifier(rubric["id"]), _identifier(rubric["version"]))
    paths = tuple(_relative(v) for v in _array(raw["materials"], "/materials", maximum=8))
    if len(set(paths)) != len(paths) or any(p.suffix not in FORMATS for p in paths):
        raise BatchInputError("Expected distinct .txt/.tex material paths")
    materials = tuple(Material(str(p), FORMATS[p.suffix], _read(root, p)) for p in paths)
    identity = hash_json(
        {"bundle": to_wire(bundle), "rubric": to_wire(mapping), "materials": to_wire(materials)}
    )
    snapshot = GroupSnapshot(bundle, mapping, materials, identity)
    message = canonical_json(
        {"kind": "reference_materials", "context_hash": identity, "materials": to_wire(materials)}
    )
    plan: dict[str, JSONValue] = {
        "id": identity,
        "version": "file-batch-1",
        "mode": "direct_model",
        "steps": ["direct"],
        "max_calls": 1,
        "timeout_ms": timeout,
        "model": model,
    }
    # Validate settings even if the group has no readable solutions.
    dry_source: dict[str, JSONValue] = {"id": "preflight", "format": "text", "text": ""}
    dry = request_from_wire(
        {
            "schema_version": 2,
            "bundle": to_wire(bundle),
            "plan": {**plan, "hash": hash_json(plan)},
            "submission": {**dry_source, "hash": hash_json(dry_source), "interpretations": []},
        }
    )
    if check_payloads:
        if strategy is not None:
            if not stage_inputs_fit(dry, message, strategy, tools):
                raise BatchInputError("Shared context exceeds a stage input or trace budget")
        elif budget is not None:
            config = validate_tool_request(ToolRequest(dry, budget), context=message)
            if not initial_tool_payload_fits(config, tools, context=message):
                raise BatchInputError("Shared context exceeds initial tool payload or trace budget")
        else:
            assert isinstance(dry.plan, ModelPlan)
            if len(provider_payload(dry, context=message)) > dry.plan.model.max_input_bytes:
                raise BatchInputError("Shared context exceeds max_input_bytes")

    solutions = _solutions(root, raw["solutions"])
    if len(solutions) > remaining_jobs:
        raise BatchInputError(f"Batch permits at most {MAX_JOBS} solutions")
    works = []
    for path in solutions:
        try:
            content = _read(root, path)
        except (OSError, UnicodeError, BatchInputError):
            works.append(Work(path.stem, str(path), None, "invalid_submission_file"))
            continue
        source: dict[str, JSONValue] = {
            "id": path.stem,
            "format": FORMATS[path.suffix],
            "text": content,
        }
        submission = GroundedSubmission(
            path.stem,
            cast(Literal["text", "latex"], FORMATS[path.suffix]),
            content,
            hash_json(source),
            (),
        )
        works.append(Work(path.stem, str(path), replace(dry, submission=submission), None))
    return Group(snapshot, message, tuple(works), tools, tool_profile, strategy)


def _prepare(
    manifest: Path,
    tool: PythonTool | None,
    tool_catalog: Path | None = None,
    *,
    check_payloads: bool = True,
    grading_version: str = GRADING_PROMPT,
) -> PreparedBatch:
    manifest = manifest.absolute()
    with _directory_from_root(manifest.parent) as root:
        return _load_manifest(
            root,
            manifest.name,
            tool,
            tool_catalog,
            check_payloads=check_payloads,
            grading_version=grading_version,
        )


def read_controlled_input(path: Path) -> str:
    """Read an explicit local response fixture with the same path rules as the manifest."""
    path = path.absolute()
    with _directory_from_root(path.parent) as root:
        return _read(root, PurePosixPath(path.name), limit=MAX_JSON_BYTES)


@contextmanager
def _directory_from_root(path: Path) -> Iterator[int]:
    if ".." in path.parts:
        raise BatchInputError("Explicit local paths must not use traversal")
    fd = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with _directory(fd, path.parts[1:]) as child:
            yield child
    finally:
        os.close(fd)


def _selections(group: JSONValue, *, staged: bool) -> tuple[ToolSelection, ...]:
    fields = "task rubric materials solutions tools"
    if staged:
        fields += " stages tool_budget"
        if isinstance(group, dict):
            for name in ("recover_execution_errors", "analysis_contract", "check_contract"):
                if name in group:
                    fields += " " + name
    raw = _obj(group, "/groups", fields)
    selected = []
    names: set[str] = set()
    for item in _array(
        raw["tools"], "/groups/tools", minimum=0 if staged else 1, maximum=MAX_GROUP_TOOLS
    ):
        if type(item) is not dict or set(item) - {"name", "version", "config"}:
            raise InvalidContract("/groups/tools")
        name, version = tool_identity(item.get("name"), item.get("version"))
        config = item.get("config")
        if name in names:
            raise BatchInputError("Tool names must be distinct within each group")
        if name == PYTHON_NAME and (
            version != PYTHON_VERSION
            or (config is not None and config not in ({"scope": "call"}, {"scope": "evaluation"}))
        ):
            raise BatchInputError(
                "python_execute version 1 accepts null or an explicit call/evaluation scope"
            )
        names.add(name)
        selected.append((name, version, freeze_config(config)))
    return tuple(selected)


def _load_catalog(
    path: Path, selections: tuple[tuple[ToolSelection, ...], ...]
) -> dict[tuple[str, str], Registration]:
    selected = {(name, version) for group in selections for name, version, _ in group}
    selected.discard((PYTHON_NAME, PYTHON_VERSION))
    path = path.absolute()
    with _directory_from_root(path.parent) as root:
        raw = _obj(
            load_json(_read(root, PurePosixPath(path.name))), "/catalog", "schema_version tools"
        )
        if type(raw["schema_version"]) is not int or raw["schema_version"] != 1:
            raise InvalidContract("/catalog/schema_version")
        known: set[tuple[str, str]] = set()
        sources: dict[PurePosixPath, str] = {}
        registrations = {}
        for item in _array(raw["tools"], "/tools", maximum=MAX_CATALOG_TOOLS):
            name, version, description, schema, relative = validate_definition(item)
            source_path = _relative(relative)
            if source_path.suffix != ".py":
                raise InvalidContract("/tools/source")
            identity = (name, version)
            if identity in known:
                raise BatchInputError("Duplicate tool name and version in catalog")
            known.add(identity)
            if identity not in selected:
                continue
            if source_path not in sources:
                source = _read(root, source_path, limit=MAX_SOURCE_BYTES)
                if not source.strip() or "\x00" in source:
                    raise InvalidContract("/tools/source")
                sources[source_path] = source
            registrations[identity] = Registration(
                name, version, description, schema, str(source_path), sources[source_path]
            )
        if selected - known:
            raise BatchInputError("Unknown tool name or version")
        return registrations


def _group_tools(
    selected: tuple[ToolSelection, ...],
    registrations: dict[tuple[str, str], Registration],
    tool: PythonTool | None,
) -> tuple[tuple[Tool, ...], str | None]:
    if not selected:
        return (() if tool is None else (tool,)), None
    assert tool is not None
    runtime = replace(tool, output_bytes=8192)
    tools: list[Tool] = []
    entries: list[JSONValue] = []
    for name, version, config in selected:
        if name == PYTHON_NAME:
            python_config = load_json(config)
            python = (
                EvaluationPython(tool.image, tool.output_bytes)
                if python_config == {"scope": "evaluation"}
                else tool
            )
            tools.append(python)
            entries.append(
                {
                    "name": name,
                    "version": version,
                    "description": python.description,
                    "parameters": python.parameters,
                    "config": python_config,
                    "output_bytes": python.output_bytes,
                    **(
                        {"lifecycle_version": "python-session-1"}
                        if isinstance(python, EvaluationPython)
                        else {}
                    ),
                }
            )
        else:
            registration = registrations[name, version]
            tools.append(CatalogTool(registration, config, runtime))
            entries.append(
                {
                    **registration.reference(),
                    "config": load_json(config),
                    "output_bytes": runtime.output_bytes,
                }
            )
    profile: dict[str, JSONValue] = {
        "schema_version": 1,
        "sandbox_image": tool.image,
        "tools": entries,
    }
    return tuple(tools), canonical_json({**profile, "hash": hash_json(profile)})


def _budget(value: JSONValue) -> ToolBudget:
    fields = _obj(value, "/tool_budget", " ".join(ToolBudget.__dataclass_fields__))
    return ToolBudget(**cast(dict[str, int], fields))


def _load_manifest(
    root: int,
    name: str,
    tool: PythonTool | None,
    tool_catalog: Path | None,
    *,
    check_payloads: bool,
    grading_version: str,
) -> PreparedBatch:
    value = load_json(_read(root, PurePosixPath(name)))
    if type(value) is not dict:
        raise InvalidContract("/schema_version")
    version = value.get("schema_version")
    fields = "schema_version mode model timeout_ms limits groups"
    modes = {1: ("direct", "python-assisted"), 2: ("tool-assisted",), 3: ("staged",)}
    if type(version) is not int or version not in modes:
        raise InvalidContract("/schema_version")
    raw = _obj(value, "", fields if version == 3 else fields + " tool_budget")
    if raw["mode"] not in modes[version]:
        raise InvalidContract("/mode")
    mode = cast(BatchMode, raw["mode"])
    model = _obj(raw["model"], "/model", "provider model max_input_bytes max_output_tokens")
    prompt = {"direct": FILE_DIRECT_PROMPT, "staged": grading_version}.get(mode, FILE_TOOL_PROMPT)
    budget = None
    if mode in ("python-assisted", "tool-assisted"):
        budget = _budget(raw["tool_budget"])
    elif raw.get("tool_budget") is not None:
        raise InvalidContract("/tool_budget")
    limits = _obj(raw["limits"], "/limits", "max_calls max_output_tokens")
    calls, tokens = limits["max_calls"], limits["max_output_tokens"]
    if (
        type(calls) is not int
        or not 1 <= calls <= 512
        or type(tokens) is not int
        or not 1 <= tokens <= 2_097_152
    ):
        raise InvalidContract("/limits")
    groups: list[Group] = []
    remaining = MAX_JOBS
    task_ids: set[str] = set()
    items = _array(raw["groups"], "/groups", minimum=1, maximum=MAX_GROUPS)
    selections = tuple(
        _selections(item, staged=version == 3) if version > 1 else () for item in items
    )
    if mode == "staged":
        has_tools = any(selections)
        has_custom = any(name != PYTHON_NAME for group in selections for name, _, _ in group)
    else:
        has_tools = mode != "direct"
        has_custom = mode == "tool-assisted"
    if has_tools != (tool is not None):
        raise BatchInputError("Provide --sandbox-image exactly when tools are selected")
    if has_custom != (tool_catalog is not None):
        raise BatchInputError("Provide --tool-catalog when required by the manifest")
    registrations = _load_catalog(tool_catalog, selections) if tool_catalog is not None else {}
    upper_calls = upper_tokens = 0
    per_reply = cast(int, model["max_output_tokens"])
    for item, selected in zip(items, selections, strict=True):
        strategy = None
        session = any(
            name == PYTHON_NAME and config == '{"scope":"evaluation"}'
            for name, _, config in selected
        )
        group_prompt = prompt
        if mode == "staged":
            assert isinstance(item, dict)
            if "check_contract" in item:
                if (
                    item["check_contract"] != CHECK_CONTRACT
                    or "analysis_contract" in item
                    or not session
                    or len(selected) != 1
                    or item.get("recover_execution_errors") is False
                ):
                    raise InvalidContract("/groups/check_contract")
                group_prompt = CHECK_GRADING_PROMPT
            elif "analysis_contract" in item:
                if item["analysis_contract"] != "criterion-analysis-1":
                    raise InvalidContract("/groups/analysis_contract")
                group_prompt = CRITERION_GRADING_PROMPT
            elif session and group_prompt != RUBRIC_GRADING_PROMPT:
                configured_stages = item["stages"]
                grading_uses_tools = (
                    isinstance(configured_stages, list)
                    and bool(configured_stages)
                    and isinstance(configured_stages[-1], dict)
                    and configured_stages[-1].get("tools") is True
                )
                group_prompt = (
                    SESSION_GRADING_PROMPT if grading_uses_tools else RECOVERABLE_GRADING_PROMPT
                )
            if group_prompt in (GRADING_PROMPT, *CONTENT_GRADING_VERSIONS) and any(
                selection[0] == SUBMIT_EVALUATION.name for selection in selected
            ):
                raise InvalidContract("/groups/tools")
            assert isinstance(item, dict)
            recover = item.get("recover_execution_errors", True if session else None)
            if "recover_execution_errors" in item and type(recover) is not bool:
                raise InvalidContract("/groups/recover_execution_errors")
            assert recover is None or isinstance(recover, bool)
            strategy = stage_plan(
                item["stages"],
                _budget(item["tool_budget"]),
                grading_version=group_prompt,
                recover_execution_errors=recover,
            )
            uses_tools = any(stage.tools for stage in strategy.stages)
            if (uses_tools and not selected) or (session and not uses_tools):
                raise InvalidContract("/groups/tools")
        tools, profile = _group_tools(
            selected, registrations, None if mode == "staged" and not selected else tool
        )
        group = _prepare_group(
            root,
            item,
            {**model, "prompt_version": group_prompt},
            raw["timeout_ms"],
            budget,
            remaining,
            tools,
            profile,
            strategy,
            check_payloads=check_payloads,
        )
        if group.snapshot.bundle.id in task_ids:
            raise BatchInputError("Duplicate task ID")
        task_ids.add(group.snapshot.bundle.id)
        groups.append(group)
        count = len(group.works)
        remaining -= count
        budgets = (
            tuple(stage.budget for stage in strategy.stages)
            if strategy is not None
            else (() if budget is None else (budget,))
        )
        upper_calls += count * (sum(limit.max_rounds for limit in budgets) if budgets else 1)
        upper_tokens += count * (
            sum(
                min(limit.max_output_tokens_total, limit.max_rounds * per_reply)
                for limit in budgets
            )
            if budgets
            else per_reply
        )
    if upper_calls > calls or upper_tokens > tokens:
        raise BatchInputError(
            f"Batch requires limits of at least {upper_calls} calls / {upper_tokens} requested output tokens"
        )
    return PreparedBatch(
        hash_json(value),
        canonical_json(value),
        tuple(groups),
        mode,
        budget,
        upper_calls,
        upper_tokens,
        tuple(registrations.values()),
    )


@dataclass(frozen=True)
class FileResult:
    task_id: str
    task_version: str
    context_hash: str
    submission_id: str
    source_path: str
    submission_hash: str | None
    status: Literal["complete", "partial", "technical_failure", "input_rejected"]
    failure: str | None
    report: str


@dataclass(frozen=True)
class BatchIndex:
    mode: str
    manifest_hash: str
    max_calls: int
    max_output_tokens: int
    results: tuple[FileResult, ...]
    sandbox_image: str | None
    status: Literal["running", "completed"] = "running"
    schema_version: Literal[1, 2] = 1
    authority: Literal["caller_provisional"] = "caller_provisional"
    official_release: Literal[False] = False


def _json_file(path: Path, value: object) -> None:
    # Each part has its own existing limits. The outer report can exceed a Core request.
    _write_json(path, to_wire(value))


def _write_json(path: Path, value: JSONValue) -> None:
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True, allow_nan=False)
        stream.write("\n")


# Detect literal credentials and their JSON/Python hex escapes, including inside
# source, arguments or output strings that themselves contain serialized JSON.
_HEX_ESCAPE = re.compile(r"\\+(?:u([0-9a-fA-F]{4})|x([0-9a-fA-F]{2}))")


def _text_contains_key(value: str, key: str, *, escaped: bool = False) -> bool:
    return key in value or (
        escaped
        and "\\" in value
        and (
            json.dumps(key)[1:-1] in value
            or key in _HEX_ESCAPE.sub(lambda match: chr(int(match[1] or match[2], 16)), value)
        )
    )


def _contains_key(
    value: object, key: str, *, embedded_json: bool = False, escaped: bool = False
) -> bool:
    if isinstance(value, str):
        return _text_contains_key(value, key, escaped=escaped)
    if isinstance(value, list):
        return any(
            _contains_key(item, key, embedded_json=embedded_json, escaped=escaped) for item in value
        )
    if isinstance(value, dict):
        for name, item in value.items():
            if _text_contains_key(name, key, escaped=escaped) or _contains_key(
                item, key, embedded_json=embedded_json, escaped=escaped
            ):
                return True
            if embedded_json and name in ("content", "arguments") and isinstance(item, str):
                try:
                    decoded = load_json(item)
                except InvalidContract:
                    continue
                if _contains_key(decoded, key, escaped=escaped):
                    return True
    return False


@dataclass(frozen=True)
class _GuardedTool:
    tool: Tool
    keys: frozenset[str]

    @property
    def name(self) -> str:
        return self.tool.name

    @property
    def description(self) -> str:
        return self.tool.description

    @property
    def parameters(self) -> JSONValue:
        return self.tool.parameters

    def execute(self, arguments: JSONValue, *, timeout_ms: int) -> ToolResult:
        result = self.tool.execute(arguments, timeout_ms=timeout_ms)
        if any(
            _text_contains_key(stream, key, escaped=True)
            for key in self.keys
            for stream in (result.stdout, result.stderr)
        ):
            return replace(
                result, status="invalid_output", stdout="", stderr="Credential in tool output"
            )
        return result


def _reply_contains_key(raw: bytes, key: bytes, *, escaped: bool = False) -> bool:
    if not key:
        return False
    if key in raw:
        return True
    if len(raw) > MAX_JSON_BYTES:
        return False
    if escaped and _text_contains_key(
        raw.decode("utf-8", errors="replace"), key.decode(), escaped=True
    ):
        return True
    try:
        envelope = _provider_envelope(raw)
    except (InvalidContract, UnicodeError, RecursionError):
        return False
    return _contains_key(envelope, key.decode("utf-8"), embedded_json=True, escaped=escaped)


class _RecordingProvider:
    def __init__(
        self,
        provider: TextProvider,
        directory: Path,
        *,
        guarded_keys: frozenset[str] = frozenset(),
        staged: bool = False,
    ) -> None:
        self.provider = provider
        self.directory = directory
        self.calls = 0
        self.staged = staged
        self.keys = tuple(key.encode() for key in guarded_keys)
        self.guard_escaped = bool(guarded_keys)
        if not self.keys and isinstance(provider, ChatCompletionsProvider) and provider.api_key:
            self.keys = (provider.api_key.encode(),)

    def _has_credential(self, raw: bytes) -> bool:
        return any(_reply_contains_key(raw, key, escaped=self.guard_escaped) for key in self.keys)

    @property
    def id(self) -> str:
        return self.provider.id

    @property
    def origin(self) -> AnalysisOrigin:
        return origin_of(self.provider)

    def complete(self, payload: bytes, *, timeout_ms: int) -> bytes:
        credential_in_payload = (
            self._has_credential(payload)
            if self.guard_escaped
            else any(key in payload for key in self.keys)
        )
        if credential_in_payload:
            raise AdapterError("Credential found in payload")
        self.calls += 1
        stem = self.directory / f"exchange-{self.calls:02}"
        with stem.with_suffix(".request.json").open("xb") as stream:
            stream.write(payload)
        started = monotonic()
        raw = None
        received = False
        capture_reason = "transport_error"
        status = "error"
        try:
            raw = self.provider.complete(payload, timeout_ms=timeout_ms)
            received = type(raw) is bytes
            capture_reason = "oversize" if received else "non_bytes_reply"
            if received and self._has_credential(raw):
                capture_reason = "credential_redacted"
                raw = None
                raise AdapterError("Credential found in reply")
            status = "ok"
            return raw
        except TimeoutError:
            status = "timeout"
            capture_reason = "transport_timeout"
            raise
        except HTTPProviderError as exc:
            if self.staged and exc.status is None and not exc.response:
                raise
            status = f"http_{exc.status}"
            received = True
            capture_reason = "oversize"
            if self._has_credential(exc.response):
                capture_reason = "credential_redacted"
                raise AdapterError("Credential found in error reply") from None
            raw = exc.response
            raise
        finally:
            elapsed = int((monotonic() - started) * 1000)
            response_hash = None
            prompt_tokens = completion_tokens = None
            if type(raw) is bytes:
                response_hash = bytes_hash(raw)
                if len(raw) <= MAX_JSON_BYTES:
                    with stem.with_suffix(".response.bin").open("xb") as stream:
                        stream.write(raw)
                    try:
                        envelope = _provider_envelope(raw)
                    except (InvalidContract, UnicodeError, RecursionError):
                        envelope = None
                    usage = envelope.get("usage") if isinstance(envelope, dict) else None
                    if type(usage) is dict:
                        prompt = usage.get("prompt_tokens")
                        completion = usage.get("completion_tokens")
                        prompt_tokens = prompt if type(prompt) is int and prompt >= 0 else None
                        completion_tokens = (
                            completion if type(completion) is int and completion >= 0 else None
                        )
            # Metadata has a strict bounded shape, including for malformed replies.
            meta: dict[str, JSONValue] = {
                "status": status,
                "timeout_ms": timeout_ms,
                "elapsed_ms": elapsed,
                "payload_hash": bytes_hash(payload),
                "response_hash": response_hash,
                "response_saved": type(raw) is bytes and len(raw) <= MAX_JSON_BYTES,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "origin": to_wire(self.origin),
            }
            if self.staged:
                meta["response_received"] = received
                meta["capture_reason"] = None if meta["response_saved"] else capture_reason
            with stem.with_suffix(".meta.json").open("x", encoding="utf-8") as stream:
                stream.write(canonical_json(meta) + "\n")


def _score_work(
    prepared: PreparedBatch,
    group: Group,
    request: EvaluationRequest,
    provider: TextProvider,
    attempt: Path,
    keys: frozenset[str],
    execution_timeouts_ms: tuple[int, int] | None,
    restore_tools: Callable[[tuple[Tool, ...]], tuple[Tool, ...]] | None,
) -> ScoredResult | ToolAnalysisResult | StagedResult:
    selected = restore_tools(group.tools) if restore_tools is not None else group.tools
    with ExitStack() as lifetime:
        bound = tuple(
            lifetime.enter_context(tool.for_evaluation())
            if isinstance(tool, EvaluationScopedTool)
            else tool
            for tool in selected
        )
        return _score_with_tools(
            prepared, group, request, provider, attempt, keys, execution_timeouts_ms, bound
        )


def _score_with_tools(
    prepared: PreparedBatch,
    group: Group,
    request: EvaluationRequest,
    provider: TextProvider,
    attempt: Path,
    keys: frozenset[str],
    execution_timeouts_ms: tuple[int, int] | None,
    selected: tuple[Tool, ...],
) -> ScoredResult | ToolAnalysisResult | StagedResult:
    assert isinstance(request.plan, ModelPlan)
    tools = tuple(_GuardedTool(tool, keys) for tool in selected) if keys else selected
    if group.strategy is not None:

        def record_stage(kind: str) -> TextProvider:
            directory = attempt / kind
            directory.mkdir()
            scoped = (
                provider.for_stage(kind) if isinstance(provider, StageScopedProvider) else provider
            )
            return _RecordingProvider(scoped, directory, guarded_keys=keys, staged=True)

        events: dict[str, int] = {}

        def record_tool(kind: str, event: ToolEvent) -> None:
            number = events.get(kind, 0) + 1
            _json_file(attempt / kind / f"tool-{number:02}.json", event)
            events[kind] = number

        evaluator_staged = StageEvaluator(
            group.strategy,
            group.message,
            provider.id,
            record_stage,
            tools,
            request.plan,
            record_tool=record_tool,
            execution_timeouts_ms=execution_timeouts_ms,
        )
        scored = evaluate_scored(
            request, evaluator=evaluator_staged, demo_rubric=group.snapshot.rubric
        )
        return StagedResult(scored, tuple(evaluator_staged.runs), evaluator_staged.failure)
    recording = _RecordingProvider(provider, attempt, guarded_keys=keys)
    if prepared.budget is None:
        evaluator = ModelEvaluator(request.plan.model, recording, context=group.message)
        return evaluate_scored(request, evaluator=evaluator, demo_rubric=group.snapshot.rubric)
    return evaluate_tools(
        ToolRequest(request, prepared.budget),
        provider=recording,
        tools=tools,
        demo_rubric=group.snapshot.rubric,
        context=group.message,
    )


def run_file_batch(
    manifest: Path,
    output_dir: Path,
    *,
    provider_factory: ProviderFactory,
    sandbox_image: str | None = None,
    tool_catalog: Path | None = None,
    _expected: PreparedBatch | None = None,
    _before_work: Callable[[], None] | None = None,
    grading_version: str = GRADING_PROMPT,
    _execution_timeouts_ms: tuple[int, int] | None = None,
    _restore_tools: Callable[[tuple[Tool, ...]], tuple[Tool, ...]] | None = None,
) -> BatchIndex:
    """Prepare a bounded batch, then run one independent evaluation per file.

    Only trusted caller code supplies the provider and sandbox image. The factory
    constructs per-work transports without performing provider calls. Expected
    provider failures are handled by the existing evaluators. Unexpected faults
    propagate, leaving the index and artifacts of completed submissions intact.
    """
    try:
        tool = PythonTool(sandbox_image) if sandbox_image is not None else None
        prepared = _prepare(manifest, tool, tool_catalog, grading_version=grading_version)
        if _execution_timeouts_ms is not None and (
            grading_version not in CONTENT_GRADING_VERSIONS
            or not 1 <= _execution_timeouts_ms[1] <= _execution_timeouts_ms[0] <= 3_300_000
            or any(
                group.strategy is None
                or (
                    len(group.strategy.stages) != 1
                    and group.strategy.stages[-1].prompt_version != CRITERION_GRADING_PROMPT
                )
                for group in prepared.groups
            )
        ):
            raise BatchInputError("Execution deadlines require strict content grading")
        if _expected is not None and prepared != _expected:
            raise BatchInputError("Prepared inputs differ from the approved run plan")
        # Reject aliases and traversal before creating the output root.
        target = output_dir.absolute()
        if target != target.resolve(strict=False):
            raise BatchInputError("Output path must not use traversal or symlinks")
        with _directory_from_root(target.parent) as parent:
            os.mkdir(target.name, mode=0o700, dir_fd=parent)
    except InvalidContract as exc:
        raise BatchInputError(f"Invalid batch input: {exc.error.path} ({exc.error.code})") from exc
    except BatchInputError:
        raise
    except OSError as exc:
        name = f" ({exc.filename!r})" if exc.filename else ""
        raise BatchInputError(
            f"Cannot access input or create output{name}: {exc.strerror}"
        ) from exc
    except (UnicodeError, ValueError, RuntimeError) as exc:
        raise BatchInputError("Invalid UTF-8, sandbox image or filesystem path") from exc

    providers: dict[tuple[str, str], TextProvider] = {}
    keys: set[str] = set()
    for group in prepared.groups:
        task_id = group.snapshot.bundle.id
        for work in group.works:
            if work.request is None:
                continue
            assert isinstance(work.request.plan, ModelPlan)
            provider = provider_factory(task_id, work.id)
            if provider.id != work.request.plan.model.provider:
                raise BatchInputError("Provider ID must match manifest model.provider")
            providers[task_id, work.id] = provider
            if isinstance(provider, ChatCompletionsProvider) and provider.api_key:
                keys.add(provider.api_key)
    catalog_snapshot: dict[str, JSONValue] = {
        "schema_version": 1,
        "tools": [entry.snapshot() for entry in prepared.catalog],
    }
    guarded_keys = frozenset(keys) if prepared.mode in {"staged", "tool-assisted"} else frozenset()
    if keys:
        documents: list[JSONValue] = [load_json(prepared.manifest), catalog_snapshot]
        for group in prepared.groups:
            documents.extend((to_wire(group.snapshot), to_wire(group.works)))
            if group.tool_profile is not None:
                documents.append(load_json(group.tool_profile))
        if any(
            _contains_key(document, key, escaped=bool(guarded_keys))
            for key in keys
            for document in documents
        ):
            raise BatchInputError("A provider credential appears in batch input")

    if tool_catalog is not None:
        _write_json(target / "tool-catalog.json", catalog_snapshot)
    index = BatchIndex(
        prepared.mode,
        prepared.manifest_hash,
        prepared.max_calls,
        prepared.max_output_tokens,
        (),
        sandbox_image,
        schema_version=2 if prepared.mode == "staged" else 1,
    )
    _json_file(target / "index.json", index)
    with (target / "manifest.json").open("x", encoding="utf-8") as stream:
        stream.write(prepared.manifest + "\n")

    for i, group in enumerate(prepared.groups, start=1):
        directory = target / f"group-{i:02}"
        directory.mkdir()
        _json_file(directory / "context.json", group.snapshot)
        profile = load_json(group.tool_profile) if group.tool_profile is not None else None
        if profile is not None:
            _write_json(directory / "tool-profile.json", profile)
        strategy_hash = None
        if group.strategy is not None:
            strategy = stage_plan_artifact(group.strategy)
            strategy_hash = str(strategy["hash"])
            _write_json(directory / "stage-plan.json", strategy)
        for j, work in enumerate(group.works, start=1):
            if _before_work is not None:
                _before_work()
            attempt = directory / f"work-{j:02}"
            attempt.mkdir()
            context = group.snapshot
            failure = work.failure
            status: Literal["input_rejected", "technical_failure", "partial", "complete"] = (
                "input_rejected"
            )
            result = None
            if work.request is not None:
                _json_file(
                    attempt / "request.json",
                    ToolRequest(work.request, prepared.budget) if prepared.budget else work.request,
                )
                try:
                    result = _score_work(
                        prepared,
                        group,
                        work.request,
                        providers[context.bundle.id, work.id],
                        attempt,
                        guarded_keys,
                        _execution_timeouts_ms,
                        _restore_tools,
                    )
                except ToolCleanupError:
                    failure, status = "tool_cleanup_failure", "technical_failure"
                else:
                    if isinstance(result, (ToolAnalysisResult, StagedResult)):
                        scored, execution_failure = result.analysis, result.failure
                    else:
                        scored, execution_failure = result, None
                    if isinstance(scored.analysis, Rejected):
                        failure = scored.scoring_reason
                    else:
                        proposal = scored.analysis.proposal
                        if proposal.execution != "ok":
                            status = "technical_failure"
                            failure = execution_failure or proposal.failures[0].code
                        else:
                            assert scored.scoring is not None
                            status = scored.scoring.completeness
            identity = FileResult(
                context.bundle.id,
                context.bundle.version,
                context.hash,
                work.id,
                work.path,
                work.request.submission.hash if work.request else None,
                status,
                failure,
                str((attempt / "report.json").relative_to(target)),
            )
            report = to_wire(SubmissionReport(identity, result))
            assert isinstance(report, dict)
            if isinstance(profile, dict):
                report["tool_profile_hash"] = profile["hash"]
            if strategy_hash is not None:
                report["schema_version"] = 2
                report["stage_plan_hash"] = strategy_hash
            _write_json(attempt / "report.json", report)
            index = replace(index, results=(*index.results, identity))
            _write_index(target, index)
    index = replace(index, status="completed")
    _write_index(target, index)
    return index


@dataclass(frozen=True)
class SubmissionReport:
    submission: FileResult
    result: ScoredResult | ToolAnalysisResult | StagedResult | None
    schema_version: Literal[1] = 1
    authority: Literal["caller_provisional"] = "caller_provisional"
    official_release: Literal[False] = False
    mathematical_verification: Literal["not_established"] = "not_established"


def _write_index(target: Path, index: BatchIndex) -> None:
    pending = target / ".index.pending"
    _json_file(pending, index)
    pending.replace(target / "index.json")
