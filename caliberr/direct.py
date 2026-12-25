"""One prompt, one injected provider, one strictly validated mathematical hypothesis.

No canned answer lookup and no scoring. HTTP is an optional concrete adapter, outside Core.
"""

import hashlib
import json
import math
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal, Protocol, runtime_checkable
from urllib.parse import urlsplit

from ._prompts import prompt_text
from .codec import (
    MAX_DEPTH,
    MAX_ITEMS,
    MAX_JSON_BYTES,
    MAX_NUMBER_DIGITS,
    InvalidContract,
    JSONValue,
    candidate_from_wire,
    canonical_json,
    hash_json,
    load_json,
    to_wire,
)
from .models import (
    AdapterError,
    Candidate,
    EvaluationRequest,
    FailureCode,
    ModelOutcome,
    ModelPlan,
    ModelSettings,
    ModelTraceProducer,
    Producer,
)
from .provenance import AnalysisOrigin, origin_of

PROMPT_VERSION = "direct-1"
INSTRUCTIONS = prompt_text("direct-1")


EXPERIMENTAL_PROMPT_VERSION = "direct-2-no-spans"
NO_SPANS_INSTRUCTIONS = prompt_text("direct-2-no-spans")


FILE_DIRECT_PROMPT = "file-direct-1"
FILE_TOOL_PROMPT = "file-tool-1"
CONTEXT_INSTRUCTIONS = prompt_text("file-reference-1")
NO_SPANS_PROMPTS = (EXPERIMENTAL_PROMPT_VERSION, FILE_DIRECT_PROMPT)


class TextProvider(Protocol):
    @property
    def id(self) -> str: ...

    def complete(self, payload: bytes, *, timeout_ms: int) -> bytes: ...


@runtime_checkable
class StageScopedProvider(Protocol):
    """Optional application boundary for transports with per-stage conversation state."""

    def for_stage(self, kind: str) -> TextProvider: ...


class HTTPProviderError(AdapterError):
    """Bounded original error response for an explicit recorder, never exception text."""

    def __init__(self, status: int | None, response: bytes, *, retry_after_ms: int = 0) -> None:
        super().__init__("Provider HTTP failure")
        self.status = status
        self.response = response
        self.retry_after_ms = retry_after_ms


def bytes_hash(value: bytes) -> str:
    return "sha256:" + hashlib.sha256(value).hexdigest()


def provider_payload(request: EvaluationRequest, *, context: str | None = None) -> bytes:
    if not isinstance(request.plan, ModelPlan):
        raise InvalidContract("/plan", "unsupported_plan")
    prompt = request.plan.model.prompt_version
    if (context is not None) != (prompt == FILE_DIRECT_PROMPT):
        raise InvalidContract("/plan/model/prompt_version", "unsupported_plan")
    messages = [
        {
            "role": "system",
            "content": (
                NO_SPANS_INSTRUCTIONS + (CONTEXT_INSTRUCTIONS if context is not None else "")
                if prompt in NO_SPANS_PROMPTS
                else INSTRUCTIONS
            ),
        },
        {"role": "user", "content": canonical_json(to_wire(request))},
    ]
    if context is not None:
        messages.append({"role": "user", "content": context})
    body = {
        "model": request.plan.model.model,
        "messages": messages,
        "max_completion_tokens": request.plan.model.max_output_tokens,
        "response_format": {"type": "json_object"},
        "stream": False,
        "n": 1,
    }
    return json.dumps(
        body, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")


def _provider_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    value: dict[str, object] = {}
    for key, item in pairs:
        if key in value or len(value) >= MAX_ITEMS:
            raise InvalidContract()
        value[key] = item
    return value


def _check_provider_json(value: object, depth: int = 0) -> None:
    """Same bounded JSON shape, with finite timing floats only outside domain content."""
    if depth > MAX_DEPTH:
        raise InvalidContract()
    if type(value) is dict:
        for key, item in value.items():
            key.encode("utf-8", errors="strict")
            _check_provider_json(item, depth + 1)
    elif type(value) is list:
        if len(value) > MAX_ITEMS:
            raise InvalidContract()
        for item in value:
            _check_provider_json(item, depth + 1)
    elif type(value) is str:
        value.encode("utf-8", errors="strict")
    elif type(value) is float:
        if not math.isfinite(value):
            raise InvalidContract()
    elif type(value) is int:
        if value.bit_length() > MAX_NUMBER_DIGITS * 4 or len(str(abs(value))) > MAX_NUMBER_DIGITS:
            raise InvalidContract()


def _provider_envelope(raw: bytes) -> object:
    try:
        value: object = json.loads(
            raw.decode("utf-8", errors="strict"), object_pairs_hook=_provider_pairs
        )
        _check_provider_json(value)
        return value
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise InvalidContract() from exc


def _final_content(raw: bytes, model: str) -> str:
    envelope = _provider_envelope(raw)
    if type(envelope) is not dict or envelope.get("model") != model:
        raise InvalidContract()
    choices = envelope.get("choices")
    if type(choices) is not list or len(choices) != 1 or type(choices[0]) is not dict:
        raise InvalidContract()
    choice = choices[0]
    message = choice.get("message")
    if (
        choice.get("finish_reason") != "stop"
        or type(message) is not dict
        or message.get("role") != "assistant"
    ):
        raise InvalidContract()
    if (
        message.get("refusal") is not None
        or message.get("tool_calls") is not None
        or message.get("function_call") is not None
    ):
        raise InvalidContract()
    content = message.get("content")
    if type(content) is not str:
        raise InvalidContract()
    return content


def decision_candidate(
    value: JSONValue,
    request: EvaluationRequest,
    producer: Producer,
    *,
    allow_omitted_resolved_reason: bool = False,
) -> Candidate:
    if (
        type(value) is not dict
        or set(value) != {"decisions"}
        or type(value["decisions"]) is not list
    ):
        raise InvalidContract("/decisions")
    decisions: list[JSONValue] = []
    required = {"criterion_id", "level_id", "rationale"}
    for row in value["decisions"]:
        if type(row) is not dict:
            raise InvalidContract("/decisions")
        if allow_omitted_resolved_reason and set(row) == required and type(row["level_id"]) is str:
            row = {**row, "unresolved_reason": None}
        if set(row) != required | {"unresolved_reason"}:
            raise InvalidContract("/decisions")
        decisions.append({**row, "evidence_ids": []})
    return candidate_from_wire({"findings": [], "decisions": decisions}, request, producer)


def _candidate(raw: bytes, request: EvaluationRequest, producer: Producer) -> Candidate:
    value = load_json(_final_content(raw, producer.version))
    if (
        isinstance(request.plan, ModelPlan)
        and request.plan.model.prompt_version in NO_SPANS_PROMPTS
    ):
        return decision_candidate(value, request, producer)
    if (
        type(value) is not dict
        or set(value) != {"findings", "decisions"}
        or type(value["findings"]) is not list
    ):
        raise InvalidContract()
    findings: list[JSONValue] = []
    for finding in value["findings"]:
        if type(finding) is not dict or set(finding) != {
            "id",
            "claim",
            "spans",
            "interpretation_id",
            "assumptions",
            "scope",
        }:
            raise InvalidContract()
        findings.append({**finding, "producer": to_wire(producer)})
    return candidate_from_wire(
        {"findings": findings, "decisions": value["decisions"]}, request, producer
    )


@dataclass
class ModelEvaluator:
    settings: ModelSettings
    provider: TextProvider
    # Optional explicit recorder receives prompt/response bytes, never the API key.
    record: Callable[[bytes, bytes | None], None] | None = None
    context: str | None = field(default=None, kw_only=True)
    _origin: AnalysisOrigin = field(default_factory=AnalysisOrigin, init=False, repr=False)

    @property
    def origin(self) -> AnalysisOrigin:
        return self._origin

    @property
    def producer(self) -> Producer:
        return Producer("model", self.provider.id, self.settings.model)

    def __call__(self, request: EvaluationRequest) -> ModelOutcome:
        self._origin = AnalysisOrigin()
        if (
            not isinstance(request.plan, ModelPlan)
            or request.plan.model != self.settings
            or self.settings.prompt_version not in (PROMPT_VERSION, *NO_SPANS_PROMPTS)
            or (self.context is not None) != (self.settings.prompt_version == FILE_DIRECT_PROMPT)
        ):
            raise AdapterError()
        payload = provider_payload(request, context=self.context)
        raw: bytes | None = None
        candidate: Candidate | None = None
        failure: FailureCode | None = None
        if len(payload) > self.settings.max_input_bytes:
            failure = "adapter_error"
        else:
            try:
                raw = self.provider.complete(payload, timeout_ms=request.plan.timeout_ms)
            except TimeoutError:
                failure = "timeout"
            except HTTPProviderError as exc:
                raw = exc.response or None
                failure = "adapter_error"
            except AdapterError:
                failure = "adapter_error"
            else:
                try:
                    if type(raw) is not bytes or len(raw) > MAX_JSON_BYTES:
                        raw = None if type(raw) is not bytes else raw
                        raise InvalidContract()
                    candidate = _candidate(raw, request, self.producer)
                except (InvalidContract, UnicodeError, RecursionError):
                    failure = "malformed_reply"
            finally:
                self._origin = origin_of(self.provider)
        if self.record is not None:
            self.record(payload, raw)
        trace = ModelTraceProducer(
            "model",
            self.provider.id,
            self.settings.model,
            hash_json(to_wire(candidate)) if candidate is not None else None,
            bytes_hash(payload),
            bytes_hash(raw) if raw is not None else None,
            self.settings.prompt_version,
        )
        return ModelOutcome(candidate, failure, trace)


def reported_tokens(usage: object) -> tuple[int | None, int | None]:
    fields = usage if isinstance(usage, dict) else {}
    prompt, completion = fields.get("prompt_tokens"), fields.get("completion_tokens")
    return (
        prompt if type(prompt) is int and prompt >= 0 else None,
        completion if type(completion) is int and completion >= 0 else None,
    )


@dataclass(frozen=True)
class HTTPAttempt:
    """One physical request and its bounded original response, when available."""

    request: bytes
    response: bytes | None
    status: int | None
    timed_out: bool
    elapsed_ms: int


@dataclass(frozen=True)
class ChatCompletionsProvider:
    """Chat Completions through a fixed worker with a hard wall deadline."""

    id: str
    endpoint: str
    api_key: str = field(repr=False)
    allow_network: bool = False
    reasoning_effort: str | None = field(default=None, kw_only=True)
    retry_503_delay_ms: int | None = field(default=None, kw_only=True)
    proxy: Literal["direct", "environment"] = field(default="direct", kw_only=True)

    @property
    def origin(self) -> AnalysisOrigin:
        return AnalysisOrigin("live_transport", "not_applicable")

    @property
    def _auth_header(self) -> str:
        return "Authorization"

    def _wire(self, payload: bytes) -> bytes:
        if self.reasoning_effort is None:
            return payload
        body = load_json(payload.decode("utf-8"))
        if not isinstance(body, dict):
            raise InvalidContract("/provider/request")
        return canonical_json({**body, "reasoning_effort": self.reasoning_effort}).encode()

    def _normalize(self, raw: bytes) -> bytes:
        return raw

    def response_usage(self, raw: bytes) -> tuple[int | None, int | None]:
        envelope = _provider_envelope(raw)
        return reported_tokens(envelope.get("usage") if isinstance(envelope, dict) else None)

    def complete(self, payload: bytes, *, timeout_ms: int) -> bytes:
        return self.complete_recorded(payload, timeout_ms=timeout_ms)

    def complete_recorded(
        self,
        payload: bytes,
        *,
        timeout_ms: int,
        record: Callable[[HTTPAttempt], None] | None = None,
    ) -> bytes:
        deadline = time.monotonic() + timeout_ms / 1000
        try:
            wire = self._wire(payload)
        except (InvalidContract, UnicodeError, RecursionError) as exc:
            raise AdapterError("Invalid provider request") from exc
        attempts = 2 if self.retry_503_delay_ms is not None else 1
        for send in range(attempts):
            started = time.monotonic()
            remaining = int((deadline - started) * 1000)
            if remaining <= 0:
                raise TimeoutError()
            raw: bytes | None = None
            status: int | None = None
            timed_out = False
            try:
                raw, status = self._post(wire, timeout_ms=remaining)
            except TimeoutError:
                timed_out = True
                raise
            except HTTPProviderError as exc:
                status, raw = exc.status, exc.response
                if (
                    status != 503
                    or send
                    or self.retry_503_delay_ms is None
                    or (bool(self.api_key) and self.api_key.encode() in exc.response)
                ):
                    raise
                delay = max(self.retry_503_delay_ms, exc.retry_after_ms) / 1000
                if time.monotonic() + delay + 0.1 >= deadline:
                    raise
            else:
                try:
                    return self._normalize(raw)
                except (InvalidContract, UnicodeError, RecursionError):
                    # An invalid provider envelope must remain a malformed reply to the evaluator.
                    return b""
            finally:
                if record is not None:
                    record(
                        HTTPAttempt(
                            wire, raw, status, timed_out, int((time.monotonic() - started) * 1000)
                        )
                    )
            time.sleep(delay)
        raise AssertionError("Bounded HTTP exchange exhausted")

    def _post(self, payload: bytes, *, timeout_ms: int) -> tuple[bytes, int]:
        try:
            url = urlsplit(self.endpoint)
            _ = url.port
        except ValueError as exc:
            raise AdapterError() from exc
        if (
            not self.allow_network
            or self.proxy not in ("direct", "environment")
            or any(ord(c) < 33 for c in self.endpoint)
            or any(not 33 <= ord(c) <= 126 for c in self.api_key)
            or url.username
            or url.password
            or url.query
            or url.fragment
            or not url.hostname
        ):
            raise AdapterError()
        if url.scheme != "https" and not (
            url.scheme == "http"
            and url.hostname in {"127.0.0.1", "::1", "localhost"}
            and not self.api_key
        ):
            raise AdapterError()
        job = json.dumps(
            {
                "endpoint": self.endpoint,
                "api_key": self.api_key,
                "auth_header": self._auth_header,
                "proxy": self.proxy,
                "payload": payload.decode("utf-8"),
                "timeout_ms": timeout_ms,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        try:
            process = subprocess.run(
                [sys.executable, "-I", "-m", "caliberr._http"],
                input=job,
                capture_output=True,
                timeout=timeout_ms / 1000,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError() from exc
        except OSError as exc:
            raise AdapterError() from exc
        if process.returncode == 2:
            fields = process.stderr.split()
            status = int(fields[0]) if fields and fields[0].isdigit() else None
            retry_after = int(fields[1]) if len(fields) == 2 and fields[1].isdigit() else 0
            raise HTTPProviderError(status, process.stdout, retry_after_ms=retry_after)
        if process.returncode == 3:
            raise TimeoutError()
        if process.returncode != 0:
            raise RuntimeError("HTTP worker failed")
        status_bytes = process.stderr.strip()
        if (
            len(status_bytes) != 3
            or not status_bytes.isdigit()
            or not 200 <= int(status_bytes) < 300
        ):
            raise RuntimeError("HTTP worker returned an invalid success status")
        return process.stdout, int(status_bytes)
