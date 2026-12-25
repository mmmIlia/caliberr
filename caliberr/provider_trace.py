"""Persist bounded provider exchanges without exposing credentials."""

import json
import re
from dataclasses import dataclass, replace
from pathlib import Path
from time import monotonic

from .codec import MAX_JSON_BYTES, InvalidContract, JSONValue, canonical_json, load_json, to_wire
from .direct import (
    ChatCompletionsProvider,
    HTTPAttempt,
    HTTPProviderError,
    TextProvider,
    _provider_envelope,
    bytes_hash,
    reported_tokens,
)
from .models import AdapterError
from .provenance import AnalysisOrigin, origin_of
from .tool_contracts import Tool, ToolResult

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


def contains_key(
    value: object, key: str, *, embedded_json: bool = False, escaped: bool = False
) -> bool:
    if isinstance(value, str):
        return _text_contains_key(value, key, escaped=escaped)
    if isinstance(value, list):
        return any(
            contains_key(item, key, embedded_json=embedded_json, escaped=escaped) for item in value
        )
    if isinstance(value, dict):
        for name, item in value.items():
            if _text_contains_key(name, key, escaped=escaped) or contains_key(
                item, key, embedded_json=embedded_json, escaped=escaped
            ):
                return True
            if embedded_json and name in ("content", "arguments") and isinstance(item, str):
                try:
                    decoded = load_json(item)
                except InvalidContract:
                    continue
                if contains_key(decoded, key, escaped=escaped):
                    return True
    return False


@dataclass(frozen=True)
class GuardedTool:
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
    return contains_key(envelope, key.decode("utf-8"), embedded_json=True, escaped=escaped)


class RecordingProvider:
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

    def _record_http(
        self, stem: Path, attempt: HTTPAttempt, provider: ChatCompletionsProvider
    ) -> None:
        if self._has_credential(attempt.request) or (
            attempt.response is not None and self._has_credential(attempt.response)
        ):
            raise AdapterError("Credential found in HTTP exchange")
        with stem.with_suffix(".wire.json").open("xb") as wire:
            wire.write(attempt.request)
        if attempt.response is not None and len(attempt.response) <= MAX_JSON_BYTES:
            with stem.with_suffix(".raw.bin").open("xb") as raw:
                raw.write(attempt.response)
        prompt = completion = None
        if attempt.response is not None:
            try:
                prompt, completion = provider.response_usage(attempt.response)
            except (InvalidContract, UnicodeError, RecursionError):
                pass
        metadata: dict[str, JSONValue] = {
            "status": attempt.status,
            "timed_out": attempt.timed_out,
            "prompt_tokens": prompt,
            "completion_tokens": completion,
            "elapsed_ms": attempt.elapsed_ms,
            "request_hash": bytes_hash(attempt.request),
            "response_hash": bytes_hash(attempt.response) if attempt.response is not None else None,
        }
        with stem.with_suffix(".http.json").open("x", encoding="utf-8") as stream:
            stream.write(canonical_json(metadata) + "\n")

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
            provider = self.provider
            # A caller's complete override is an injected port. Calling the HTTP
            # implementation in its place would bypass the caller's transport.
            if (
                isinstance(provider, ChatCompletionsProvider)
                and type(provider).complete is ChatCompletionsProvider.complete
            ):
                sends = 0

                def record(attempt: HTTPAttempt) -> None:
                    nonlocal sends
                    sends += 1
                    self._record_http(
                        stem.with_name(f"{stem.name}-send-{sends:02}"), attempt, provider
                    )

                raw = provider.complete_recorded(payload, timeout_ms=timeout_ms, record=record)
            else:
                raw = provider.complete(payload, timeout_ms=timeout_ms)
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
                    prompt_tokens, completion_tokens = reported_tokens(
                        envelope.get("usage") if isinstance(envelope, dict) else None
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
            with stem.with_suffix(".meta.json").open("x", encoding="utf-8") as metadata:
                metadata.write(canonical_json(meta) + "\n")
