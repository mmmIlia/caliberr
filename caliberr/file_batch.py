"""Bounded local file workflow for provisional evaluation (Issue #34)."""

import json
import os
import stat
from collections.abc import Callable, Iterator
from contextlib import contextmanager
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
from .direct import (
    FILE_DIRECT_PROMPT,
    FILE_TOOL_PROMPT,
    ChatCompletionsProvider,
    HTTPProviderError,
    ModelEvaluator,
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
from .tool_analysis import (
    ToolAnalysisResult,
    ToolBudget,
    ToolRequest,
    evaluate_tools,
    initial_tool_payload_fits,
    validate_tool_request,
)

MAX_FILE_BYTES = 64 * 1024
MAX_JOBS = 64
MAX_GROUPS = 16
FORMATS = {".txt": "text", ".tex": "latex"}
ProviderFactory = Callable[[str, str], TextProvider]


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


@dataclass(frozen=True)
class PreparedBatch:
    manifest_hash: str
    manifest: str
    groups: tuple[Group, ...]
    mode: Literal["direct", "python-assisted"]
    budget: ToolBudget | None
    max_calls: int
    max_output_tokens: int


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
    tool: PythonTool | None,
) -> Group:
    raw = _obj(value, "/groups", "task rubric materials solutions")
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
    if budget is not None:
        config = validate_tool_request(ToolRequest(dry, budget), context=message)
        assert tool is not None
        if not initial_tool_payload_fits(config, tool, context=message):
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
    return Group(snapshot, message, tuple(works))


def _prepare(manifest: Path, tool: PythonTool | None) -> PreparedBatch:
    manifest = manifest.absolute()
    with _directory_from_root(manifest.parent) as root:
        return _load_manifest(root, manifest.name, tool)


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


def _load_manifest(root: int, name: str, tool: PythonTool | None) -> PreparedBatch:
    value = load_json(_read(root, PurePosixPath(name)))
    raw = _obj(value, "", "schema_version mode model timeout_ms tool_budget limits groups")
    if type(raw["schema_version"]) is not int or raw["schema_version"] != 1:
        raise InvalidContract("/schema_version")
    if raw["mode"] not in ("direct", "python-assisted"):
        raise InvalidContract("/mode")
    mode = cast(Literal["direct", "python-assisted"], raw["mode"])
    model = _obj(raw["model"], "/model", "provider model max_input_bytes max_output_tokens")
    model = {
        **model,
        "prompt_version": FILE_DIRECT_PROMPT if mode == "direct" else FILE_TOOL_PROMPT,
    }
    if (mode == "python-assisted") != (tool is not None):
        raise BatchInputError("Only python-assisted mode requires --sandbox-image")
    budget = None
    if mode == "python-assisted":
        fields = _obj(raw["tool_budget"], "/tool_budget", " ".join(ToolBudget.__dataclass_fields__))
        budget = ToolBudget(**cast(dict[str, int], fields))
    elif raw["tool_budget"] is not None:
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
    for item in _array(raw["groups"], "/groups", minimum=1, maximum=MAX_GROUPS):
        group = _prepare_group(root, item, model, raw["timeout_ms"], budget, remaining, tool)
        if group.snapshot.bundle.id in task_ids:
            raise BatchInputError("Duplicate task ID")
        task_ids.add(group.snapshot.bundle.id)
        groups.append(group)
        remaining -= len(group.works)
    count = MAX_JOBS - remaining
    upper_calls = count * (budget.max_rounds if budget else 1)
    per_reply = cast(int, model["max_output_tokens"])
    upper_tokens = count * (
        min(budget.max_output_tokens_total, budget.max_rounds * per_reply) if budget else per_reply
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
    schema_version: Literal[1] = 1
    authority: Literal["caller_provisional"] = "caller_provisional"
    official_release: Literal[False] = False


def _json_file(path: Path, value: object) -> None:
    # Each part has its own existing limits. The outer report can exceed a Core request.
    with path.open("x", encoding="utf-8") as stream:
        json.dump(to_wire(value), stream, ensure_ascii=False, sort_keys=True, allow_nan=False)
        stream.write("\n")


def _contains_key(value: object, key: str, *, embedded_json: bool = False) -> bool:
    if isinstance(value, str):
        return key in value
    if isinstance(value, list):
        return any(_contains_key(item, key, embedded_json=embedded_json) for item in value)
    if isinstance(value, dict):
        for name, item in value.items():
            if key in name or _contains_key(item, key, embedded_json=embedded_json):
                return True
            if embedded_json and name in ("content", "arguments") and isinstance(item, str):
                try:
                    decoded = load_json(item)
                except InvalidContract:
                    continue
                if _contains_key(decoded, key):
                    return True
    return False


def _reply_contains_key(raw: bytes, key: bytes) -> bool:
    if not key:
        return False
    if key in raw:
        return True
    if len(raw) > MAX_JSON_BYTES:
        return False
    try:
        envelope = _provider_envelope(raw)
    except (InvalidContract, UnicodeError, RecursionError):
        return False
    return _contains_key(envelope, key.decode("utf-8"), embedded_json=True)


class _RecordingProvider:
    def __init__(self, provider: TextProvider, directory: Path) -> None:
        self.provider = provider
        self.directory = directory
        self.calls = 0
        self.key = (
            provider.api_key.encode() if isinstance(provider, ChatCompletionsProvider) else b""
        )

    @property
    def id(self) -> str:
        return self.provider.id

    @property
    def origin(self) -> AnalysisOrigin:
        return origin_of(self.provider)

    def complete(self, payload: bytes, *, timeout_ms: int) -> bytes:
        if self.key and self.key in payload:
            raise AdapterError("Credential found in payload")
        self.calls += 1
        stem = self.directory / f"exchange-{self.calls:02}"
        with stem.with_suffix(".request.json").open("xb") as stream:
            stream.write(payload)
        started = monotonic()
        raw = None
        status = "error"
        try:
            raw = self.provider.complete(payload, timeout_ms=timeout_ms)
            if type(raw) is bytes and _reply_contains_key(raw, self.key):
                raw = None
                raise AdapterError("Credential found in reply")
            status = "ok"
            return raw
        except TimeoutError:
            status = "timeout"
            raise
        except HTTPProviderError as exc:
            status = f"http_{exc.status}"
            if _reply_contains_key(exc.response, self.key):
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
            with stem.with_suffix(".meta.json").open("x", encoding="utf-8") as stream:
                stream.write(canonical_json(meta) + "\n")


def _score_work(
    prepared: PreparedBatch,
    group: Group,
    request: EvaluationRequest,
    provider: TextProvider,
    tool: PythonTool | None,
) -> ScoredResult | ToolAnalysisResult:
    assert isinstance(request.plan, ModelPlan)
    if prepared.budget is None:
        evaluator = ModelEvaluator(request.plan.model, provider, context=group.message)
        return evaluate_scored(request, evaluator=evaluator, demo_rubric=group.snapshot.rubric)
    assert tool is not None
    return evaluate_tools(
        ToolRequest(request, prepared.budget),
        provider=provider,
        tools=(tool,),
        demo_rubric=group.snapshot.rubric,
        context=group.message,
    )


def run_file_batch(
    manifest: Path,
    output_dir: Path,
    *,
    provider_factory: ProviderFactory,
    sandbox_image: str | None = None,
) -> BatchIndex:
    """Prepare a bounded batch, then run one independent evaluation per file.

    Only trusted caller code supplies the provider and sandbox image. The factory
    constructs per-work transports without performing provider calls. Expected
    provider failures are handled by the existing evaluators. Unexpected faults
    propagate, leaving the index and artifacts of completed submissions intact.
    """
    try:
        tool = PythonTool(sandbox_image) if sandbox_image is not None else None
        prepared = _prepare(manifest, tool)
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
    if keys:
        manifest_data = load_json(prepared.manifest)
        for group in prepared.groups:
            documents = [manifest_data, to_wire(group.snapshot), to_wire(group.works)]
            if any(_contains_key(document, key) for key in keys for document in documents):
                raise BatchInputError("A provider credential appears in batch input")

    index = BatchIndex(
        prepared.mode,
        prepared.manifest_hash,
        prepared.max_calls,
        prepared.max_output_tokens,
        (),
        sandbox_image,
    )
    _json_file(target / "index.json", index)
    with (target / "manifest.json").open("x", encoding="utf-8") as stream:
        stream.write(prepared.manifest + "\n")

    for i, group in enumerate(prepared.groups, start=1):
        directory = target / f"group-{i:02}"
        directory.mkdir()
        _json_file(directory / "context.json", group.snapshot)
        for j, work in enumerate(group.works, start=1):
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
                provider = _RecordingProvider(providers[context.bundle.id, work.id], attempt)
                result = _score_work(prepared, group, work.request, provider, tool)
                scored = result.analysis if isinstance(result, ToolAnalysisResult) else result
                if isinstance(scored.analysis, Rejected):
                    failure = scored.scoring_reason
                else:
                    proposal = scored.analysis.proposal
                    if proposal.execution != "ok":
                        status = "technical_failure"
                        failure = (
                            result.failure if isinstance(result, ToolAnalysisResult) else None
                        ) or proposal.failures[0].code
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
            _json_file(attempt / "report.json", SubmissionReport(identity, result))
            index = replace(index, results=(*index.results, identity))
            _write_index(target, index)
    index = replace(index, status="completed")
    _write_index(target, index)
    return index


@dataclass(frozen=True)
class SubmissionReport:
    submission: FileResult
    result: ScoredResult | ToolAnalysisResult | None
    schema_version: Literal[1] = 1
    authority: Literal["caller_provisional"] = "caller_provisional"
    official_release: Literal[False] = False
    mathematical_verification: Literal["not_established"] = "not_established"


def _write_index(target: Path, index: BatchIndex) -> None:
    pending = target / ".index.pending"
    _json_file(pending, index)
    pending.replace(target / "index.json")
