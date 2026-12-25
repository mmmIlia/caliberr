"""Public local project configuration and a summary of the existing file evaluation."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Literal, cast
from urllib.parse import urlsplit

from .codec import InvalidContract, JSONValue, _array, _text, hash_json, load_json, to_wire
from .controlled import controlled_dialogues
from .direct import ChatCompletionsProvider, bytes_hash
from .file_batch import (
    FORMATS,
    MAX_GROUPS,
    BatchIndex,
    BatchInputError,
    PreparedBatch,
    ProviderFactory,
    _check_input_credentials,
    _directory,
    _directory_from_root,
    _prepare_value,
    _relative,
    _run_prepared,
    _write_json,
    read_controlled_input,
)
from .file_batch import WorkSummary as WorkSummary
from .gemini_native import GeminiProvider
from .provider_trace import contains_key
from .python_tool import PythonTool
from .scoring import Rubric
from .stage_definitions import RUBRIC_GRADING_PROMPT
from .tool_analysis import ToolBudget

_PROVIDER_DEFAULTS = {
    "gemini": (
        "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        "GEMINI_API_KEY",
    ),
    "groq": ("https://api.groq.com/openai/v1/chat/completions", "GROQ_API_KEY"),
    "openai": ("https://api.openai.com/v1/chat/completions", "OPENAI_API_KEY"),
    "openai-compatible": (None, "CALIBERR_API_KEY"),
}


@dataclass(frozen=True)
class ProjectResult:
    output: Path
    index: BatchIndex
    works: tuple[WorkSummary, ...]


@dataclass(frozen=True)
class ProjectWork:
    task: str
    submission: str
    context_hash: str
    content_hash: str
    submission_hash: str | None
    rubric: Rubric
    ready: bool


@dataclass(frozen=True)
class PreparedProject:
    """A validated project with frozen inputs and no provider exchanges."""

    config_text: str = field(repr=False)
    manifest_hash: str
    controlled_sha256: str | None
    works: tuple[ProjectWork, ...]
    source: str
    output: Path
    _batch: PreparedBatch = field(repr=False)
    _factory: ProviderFactory = field(repr=False, compare=False)
    _image: str | None = field(repr=False)

    def run(self) -> ProjectResult:
        """Grade the prepared inputs without reopening the config or input files."""
        index, works = _run_prepared(self._batch, self.output, self._factory, self._image)
        _write_json(
            self.output / "summary.json",
            {"works": to_wire(works), "official_release": False, "source": self.source},
        )
        return ProjectResult(self.output, index, works)


def _fields(
    value: JSONValue, path: str, required: str = "", optional: str = ""
) -> dict[str, JSONValue]:
    if (
        not isinstance(value, dict)
        or set(required.split()) - value.keys()
        or (value.keys() - set((required + " " + optional).split()))
    ):
        raise InvalidContract(path)
    return value


def _positive(value: JSONValue, path: str, maximum: int) -> int:
    if type(value) is not int or not 1 <= value <= maximum:
        raise InvalidContract(path)
    return value


def _strategy(value: JSONValue) -> tuple[list[JSONValue], list[JSONValue], dict[str, JSONValue]]:
    if value == "direct":
        return [{"kind": "grading", "tools": False}], [], {}
    settings = _fields(
        {"mode": value} if value == "tools" else value,
        "/strategy",
        "mode",
        "stages python_scope tools check_contract analysis_contract",
    )
    mode = settings["mode"]
    if mode == "tools" and "stages" not in settings:
        stages: list[JSONValue] = [{"kind": "grading", "tools": True}]
    elif mode == "staged":
        stages = _array(settings.get("stages"), "/strategy/stages", minimum=1, maximum=3)
    else:
        raise InvalidContract("/strategy/mode")
    uses_tools = any(
        _fields(stage, "/strategy/stages", "kind tools")["tools"] is True for stage in stages
    )
    scope = settings.get("python_scope", "evaluation")
    if scope not in ("call", "evaluation") or (
        not uses_tools and ("python_scope" in settings or "tools" in settings)
    ):
        raise InvalidContract("/strategy/python_scope")
    tools = (
        _array(settings["tools"], "/strategy/tools", minimum=1, maximum=4)
        if "tools" in settings
        else [{"name": "python_execute", "version": "1", "config": {"scope": scope}}]
        if uses_tools
        else []
    )
    if "tools" in settings and "python_scope" in settings:
        raise InvalidContract("/strategy/python_scope")
    contracts = {
        key: settings[key] for key in ("check_contract", "analysis_contract") if key in settings
    }
    if uses_tools:
        contracts["recover_execution_errors"] = True
    return stages, tools, contracts


def _task_groups(root: int, inputs: PurePosixPath) -> list[dict[str, JSONValue]]:
    with _directory(root, inputs.parts) as fd, os.scandir(fd) as entries:
        names = sorted(entry.name for entry in entries if entry.is_dir(follow_symlinks=False))
    if not 1 <= len(names) <= MAX_GROUPS:
        raise BatchInputError(f"Expected 1–{MAX_GROUPS} task directories in {inputs}")
    groups: list[dict[str, JSONValue]] = []
    for name in names:
        task = inputs / name
        materials: list[JSONValue] = []
        path = task / "materials"
        try:
            with _directory(root, path.parts) as fd, os.scandir(fd) as entries:
                materials = list(
                    sorted(
                        str(path / entry.name)
                        for entry in entries
                        if PurePosixPath(entry.name).suffix in FORMATS
                    )
                )
        except FileNotFoundError:
            pass
        groups.append(
            {
                "task": str(task / "task.json"),
                "rubric": str(task / "rubric.json"),
                "materials": materials,
                "solutions": {"directory": str(task / "solutions")},
            }
        )
    return groups


def _provider(
    value: JSONValue, *, controlled: bool, injected: bool
) -> tuple[str, str, Callable[[], ChatCompletionsProvider] | None]:
    fields = _fields(
        value,
        "/provider",
        "kind model",
        "endpoint api_key_env reasoning_effort retry_503_delay_ms server_json_schema proxy",
    )
    kind = _text(fields["kind"], "/provider/kind")
    model = _text(fields["model"], "/provider/model")
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}", model) is None:
        raise InvalidContract("/provider/model")
    if kind == "controlled" and controlled and set(fields) == {"kind", "model"}:
        return kind, model, None
    if kind not in _PROVIDER_DEFAULTS:
        raise InvalidContract("/provider/kind")
    default_url, default_env = _PROVIDER_DEFAULTS[kind]
    if (
        kind == "gemini"
        and "endpoint" not in fields
        and re.fullmatch(r"(?:models/)?[A-Za-z0-9][A-Za-z0-9._-]*", model) is None
    ):
        raise InvalidContract("/provider/model")
    endpoint = _text(
        fields.get(
            "endpoint",
            default_url.format(model=model.removeprefix("models/")) if default_url else None,
        ),
        "/provider/endpoint",
    )
    try:
        url = urlsplit(endpoint)
        _ = url.port
    except ValueError as exc:
        raise InvalidContract("/provider/endpoint") from exc
    if (
        url.scheme not in ("https", "http")
        or (url.scheme == "http" and url.hostname not in ("127.0.0.1", "::1", "localhost"))
        or not url.hostname
        or url.username is not None
        or url.password is not None
        or url.query
        or url.fragment
        or any(ord(char) < 33 for char in endpoint)
    ):
        raise InvalidContract("/provider/endpoint")
    env = _text(fields.get("api_key_env", default_env), "/provider/api_key_env")
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", env) is None:
        raise InvalidContract("/provider/api_key_env")
    effort = fields.get("reasoning_effort")
    efforts = (
        {"minimal", "low", "medium", "high"}
        if kind == "gemini"
        else {
            "none",
            "minimal",
            "low",
            "medium",
            "high",
            "xhigh",
            "default",
        }
    )
    if effort is not None and (not isinstance(effort, str) or effort not in efforts):
        raise InvalidContract("/provider/reasoning_effort")
    retry = (
        _positive(fields["retry_503_delay_ms"], "/provider/retry_503_delay_ms", 60000)
        if "retry_503_delay_ms" in fields
        else None
    )
    schema = fields.get("server_json_schema", True)
    if type(schema) is not bool or ("server_json_schema" in fields and kind != "gemini"):
        raise InvalidContract("/provider/server_json_schema")
    proxy_value = fields.get("proxy", "direct")
    if proxy_value not in ("direct", "environment"):
        raise InvalidContract("/provider/proxy")
    proxy = cast(Literal["direct", "environment"], proxy_value)
    if controlled or injected:
        return kind, model, None
    key = os.environ.get(env, "")
    if url.scheme == "http":
        if key:
            raise BatchInputError("Loopback HTTP must be used without a key")
    elif not key or any(not 33 <= ord(char) <= 126 for char in key):
        raise BatchInputError(f"Set {env} in the environment")
    if key and any(key in value for value in (endpoint, model, effort or "")):
        raise BatchInputError("The provider key must be supplied only through the environment")

    def build() -> ChatCompletionsProvider:
        if kind == "gemini":
            return GeminiProvider(
                kind,
                endpoint,
                key,
                True,
                model=model,
                server_json_schema=schema,
                reasoning_effort=effort,
                retry_503_delay_ms=retry,
                proxy=proxy,
            )
        return ChatCompletionsProvider(
            kind,
            endpoint,
            key,
            True,
            reasoning_effort=effort,
            retry_503_delay_ms=retry,
            proxy=proxy,
        )

    return kind, model, build


def _limits(
    value: JSONValue, stages: list[JSONValue], tools: bool, criterion_analysis: bool
) -> tuple[dict[str, JSONValue], dict[str, JSONValue], int, ToolBudget]:
    limits = _fields(
        value,
        "/limits",
        optional="max_input_bytes max_output_tokens request_ms "
        "max_calls max_total_output_tokens max_rounds max_tool_calls work_ms tool_ms trace_bytes "
        "work_output_tokens",
    )

    def limit(name: str, default: int, maximum: int) -> int:
        return _positive(limits.get(name, default), "/limits/" + name, maximum)

    request_ms = limit("request_ms", 45000, 120000)
    rounds = limit("max_rounds", len(stages) + (2 if tools else 0), 8)
    work_ms = limit("work_ms", min(600000, rounds * request_ms + (30000 if tools else 0)), 600000)
    out_tokens = limit("max_output_tokens", 2048, 8192)
    if not tools and (
        rounds != len(stages) or any(name in limits for name in ("max_tool_calls", "tool_ms"))
    ):
        raise InvalidContract("/limits")
    budget = ToolBudget(
        rounds,
        limit("max_tool_calls", 1 if criterion_analysis else 2, 16) if tools else 0,
        limit("work_output_tokens", min(rounds * out_tokens, 32768), 32768),
        work_ms,
        limit("tool_ms", 8000, 30000),
        limit("trace_bytes", 524288, 524288),
    )
    model_limits: dict[str, JSONValue] = {
        "max_input_bytes": limit("max_input_bytes", 65536, 262144),
        "max_output_tokens": out_tokens,
    }
    batch_limits: dict[str, JSONValue] = {
        "max_calls": limit("max_calls", 512, 512),
        "max_output_tokens": limit("max_total_output_tokens", 2097152, 2097152),
    }
    return model_limits, batch_limits, request_ms, budget


def prepare_project(
    config: Path,
    *,
    allow_network: bool = False,
    provider_factory: ProviderFactory | None = None,
    output_dir: Path | None = None,
) -> PreparedProject:
    """Validate a project and read all grading inputs before any provider exchanges."""

    try:
        config_text = read_controlled_input(config)
        fields = _fields(
            load_json(config_text),
            "/",
            "provider",
            "inputs output strategy controlled sandbox_image tool_catalog limits",
        )
        root = config.absolute().parent
        controlled = _relative(fields["controlled"]) if "controlled" in fields else None
        if sum((controlled is not None, provider_factory is not None, allow_network)) != 1:
            raise BatchInputError(
                "Choose exactly one source: controlled, injected provider or --allow-network"
            )
        kind, model, adapter = _provider(
            fields["provider"],
            controlled=controlled is not None,
            injected=provider_factory is not None,
        )
        stages, tools, contracts = _strategy(fields.get("strategy", "direct"))
        model_limits, batch_limits, request_ms, budget = _limits(
            fields.get("limits", {}), stages, bool(tools), "analysis_contract" in contracts
        )
        if "sandbox_image" in fields:
            image = _text(fields["sandbox_image"], "/sandbox_image")
        else:
            image = None
        runtime = PythonTool(image) if image is not None else None
        catalog = root / _relative(fields["tool_catalog"]) if "tool_catalog" in fields else None
        inputs = _relative(fields.get("inputs", "tasks"))
        output = (output_dir or (root / _relative(fields.get("output", "results")))).absolute()
        if output == root / inputs or (root / inputs) in output.parents:
            raise BatchInputError("Choose an output outside the inputs directory")
        if output != output.resolve(strict=False) or output.exists():
            raise BatchInputError("Choose a new output directory without symlinks or traversal")
        with _directory_from_root(root) as directory:
            groups = _task_groups(directory, inputs)
            manifest: dict[str, JSONValue] = {
                "schema_version": 3,
                "mode": "staged",
                "model": {
                    "provider": kind,
                    "model": model,
                    **model_limits,
                },
                "timeout_ms": request_ms,
                "limits": batch_limits,
                "groups": [
                    {
                        **group,
                        "stages": stages,
                        "tools": tools,
                        "tool_budget": to_wire(budget),
                        **contracts,
                    }
                    for group in groups
                ],
            }
            prepared = _prepare_value(
                directory,
                manifest,
                runtime,
                catalog,
                grading_version=RUBRIC_GRADING_PROMPT,
            )
        if adapter is not None:
            credential = adapter().api_key
            if credential:
                if contains_key(fields, credential, escaped=True):
                    raise BatchInputError("A provider credential appears in the project config")
                _check_input_credentials(prepared, {credential}, escaped=True)
        controlled_hash = None
        if controlled is not None:
            responses = read_controlled_input(root / controlled)
            controlled_hash = bytes_hash(responses.encode())
            factory = controlled_dialogues(responses, kind)
        elif provider_factory is not None:
            factory = provider_factory
        else:
            assert adapter is not None

            def factory(task: str, submission: str) -> ChatCompletionsProvider:
                return adapter()

        # Snapshot identities include the material filenames relative to each task.
        # Checkout layout is recorded separately in the effective context hash.
        contexts = tuple(
            hash_json(
                {
                    "bundle": to_wire(group.snapshot.bundle),
                    "rubric": to_wire(group.snapshot.rubric),
                    "materials": [
                        {
                            "name": PurePosixPath(material.path).name,
                            "format": material.format,
                            "text": material.text,
                        }
                        for material in group.snapshot.materials
                    ],
                }
            )
            for group in prepared.groups
        )
        return PreparedProject(
            config_text,
            prepared.manifest_hash,
            controlled_hash,
            tuple(
                ProjectWork(
                    group.snapshot.bundle.id,
                    work.id,
                    group.snapshot.hash,
                    context,
                    work.request.submission.hash if work.request is not None else None,
                    group.snapshot.rubric,
                    work.ready,
                )
                for group, context in zip(prepared.groups, contexts, strict=True)
                for work in group.works
            ),
            "controlled"
            if controlled is not None
            else "injected"
            if provider_factory is not None
            else "live_transport",
            output,
            prepared,
            factory,
            image,
        )
    except InvalidContract as exc:
        raise BatchInputError(
            f"Invalid project configuration or input at {exc.error.path or '/'}"
        ) from exc
    except (OSError, UnicodeError, ValueError) as exc:
        if isinstance(exc, BatchInputError):
            raise
        raise BatchInputError("Cannot read project inputs or write evaluation results") from exc


def run_project(
    config: Path,
    *,
    allow_network: bool = False,
    provider_factory: ProviderFactory | None = None,
    output_dir: Path | None = None,
) -> ProjectResult:
    """Prepare and run one project through the shared file engine."""
    return prepare_project(
        config,
        allow_network=allow_network,
        provider_factory=provider_factory,
        output_dir=output_dir,
    ).run()
