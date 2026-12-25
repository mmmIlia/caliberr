"""Translate native Gemini REST and the bounded Dialogue wire contract."""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from typing import Any

from .codec import InvalidContract, JSONValue, canonical_json, load_json
from .direct import ChatCompletionsProvider, _provider_envelope
from .stage_definitions import SUBMIT_EVALUATION


def _object(value: object) -> dict[str, Any]:
    if type(value) is not dict:
        raise InvalidContract()
    return value


def _list(value: object) -> list[Any]:
    if type(value) is not list:
        raise InvalidContract()
    return value


def _text(value: object) -> str:
    if type(value) is not str:
        raise InvalidContract()
    return value


@dataclass(frozen=True)
class _Call:
    internal_id: str
    name: str
    native_id: str | None


@dataclass
class NativeDialogue:
    """One attempt's wire translation. The engine owns execution and decides when to stop."""

    model: str
    effort: str | None
    server_json_schema: bool = True
    default_grading_schema: bool = True
    _turns: list[tuple[dict[str, Any], dict[str, Any], tuple[_Call, ...]]] = field(
        default_factory=list, init=False
    )

    def request(self, payload: bytes) -> bytes:
        body = _object(load_json(payload.decode()))
        messages = [_object(message) for message in _list(body.get("messages"))]
        if (
            body.get("model") != self.model
            or not messages
            or messages[0].get("role") != "system"
            or type(body.get("max_completion_tokens")) is not int
            or body["max_completion_tokens"] <= 0
        ):
            raise InvalidContract()
        system = {"parts": [{"text": _text(messages[0].get("content"))}]}
        user_parts = []
        index = 1
        while index < len(messages) and messages[index].get("role") == "user":
            user_parts.append({"text": _text(messages[index].get("content"))})
            index += 1
        if not user_parts:
            raise InvalidContract()
        contents: list[dict[str, Any]] = [{"role": "user", "parts": user_parts}]
        for original, normalized, calls in self._turns:
            if index >= len(messages) or messages[index] != normalized:
                raise InvalidContract()
            index += 1
            contents.append(original)
            replies = []
            for call in calls:
                if index >= len(messages):
                    raise InvalidContract()
                message = messages[index]
                index += 1
                if message.get("role") != "tool" or message.get("tool_call_id") != call.internal_id:
                    raise InvalidContract()
                if "name" in message and message["name"] != call.name:
                    raise InvalidContract()
                response = {
                    "name": call.name,
                    "response": _object(load_json(_text(message.get("content")))),
                }
                if call.native_id is not None:
                    response["id"] = call.native_id
                replies.append({"functionResponse": response})
            contents.append({"role": "user", "parts": replies})
        if index != len(messages):
            raise InvalidContract()

        generation: dict[str, Any] = {
            "candidateCount": 1,
            "maxOutputTokens": body["max_completion_tokens"],
        }
        if self.effort is not None:
            generation["thinkingConfig"] = {"thinkingLevel": self.effort.upper()}
        native = {"systemInstruction": system, "contents": contents, "generationConfig": generation}
        if "tools" in body:
            if body.get("tool_choice") != "auto" or "response_format" in body:
                raise InvalidContract()
            functions = [_object(function) for function in _list(body["tools"])]
            if not functions or any(function.get("type") != "function" for function in functions):
                raise InvalidContract()
            declarations = []
            for item in functions:
                function = _object(item.get("function"))
                declarations.append(
                    {
                        "name": _text(function.get("name")),
                        "description": _text(function.get("description")),
                        "parametersJsonSchema": _object(function.get("parameters")),
                    }
                )
            native["tools"] = [{"functionDeclarations": declarations}]
            native["toolConfig"] = {"functionCallingConfig": {"mode": "AUTO"}}
        else:
            response_format = _object(body.get("response_format"))
            if response_format == {"type": "json_object"}:
                # Frozen native v5/v6 wire used this compatibility default.
                schema = SUBMIT_EVALUATION.parameters if self.default_grading_schema else None
            elif response_format.get("type") == "json_schema":
                definition = _object(response_format.get("json_schema"))
                schema = _object(definition.get("schema"))
            else:
                raise InvalidContract()
            if self.server_json_schema:
                generation["responseMimeType"] = "application/json"
                if schema is not None:
                    generation["responseJsonSchema"] = schema
        # Original native parts may include provider metadata with finite floats.
        return json.dumps(
            native, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode()

    def response(self, envelope: dict[str, Any], usage: dict[str, int]) -> bytes:
        candidates = envelope.get("candidates", [])
        if candidates == [] and _object(envelope.get("promptFeedback", {})).get("blockReason"):
            return self._normalized("content_filter", {"role": "assistant", "content": None}, usage)
        candidates = _list(candidates)
        if len(candidates) != 1:
            raise InvalidContract()
        candidate = _object(candidates[0])
        finish = _text(candidate.get("finishReason"))
        if finish != "STOP":
            reason = "length" if finish == "MAX_TOKENS" else "provider_" + finish
            return self._normalized(reason, {"role": "assistant", "content": None}, usage)

        original = _object(candidate.get("content"))
        if original.get("role", "model") != "model":
            raise InvalidContract()
        parts = _list(original.get("parts"))
        calls: list[_Call] = []
        tool_calls = []
        visible = []
        native_ids = {call.native_id for _, _, batch in self._turns for call in batch}
        for value in parts:
            part = _object(value)
            if "functionCall" in part:
                function = _object(part["functionCall"])
                name = _text(function.get("name"))
                native_id = _text(function["id"]) if "id" in function else None
                if native_id is not None:
                    if not native_id or native_id in native_ids:
                        raise InvalidContract()
                    native_ids.add(native_id)
                internal_id = f"native-{len(self._turns) + 1}-{len(calls) + 1}"
                calls.append(_Call(internal_id, name, native_id))
                tool_calls.append(
                    {
                        "id": internal_id,
                        "type": "function",
                        "function": {
                            "name": name,
                            "arguments": canonical_json(_object(function.get("args"))),
                        },
                    }
                )
            if "text" in part and part.get("thought") is not True:
                visible.append(_text(part["text"]))
        message: dict[str, Any] = {
            "role": "assistant",
            "content": "".join(visible) if visible else None,
        }
        if calls:
            message["tool_calls"] = tool_calls
            raw = self._normalized("tool_calls", message, usage)
            self._turns.append((original, message, tuple(calls)))
            return raw
        return self._normalized("stop", message, usage)

    def _normalized(self, reason: str, message: dict[str, Any], usage: dict[str, int]) -> bytes:
        normalized: dict[str, JSONValue] = (
            {"prompt_tokens": usage["promptTokenCount"]} if "promptTokenCount" in usage else {}
        )
        if "candidatesTokenCount" in usage:
            normalized["completion_tokens"] = usage["candidatesTokenCount"] + usage.get(
                "thoughtsTokenCount", 0
            )
        elif "thoughtsTokenCount" in usage and reason == "length":
            normalized["completion_tokens"] = usage["thoughtsTokenCount"]
        return canonical_json(
            {
                "model": self.model,
                "choices": [{"finish_reason": reason, "message": message}],
                "usage": normalized,
            }
        ).encode()


def native_envelope(raw: bytes) -> tuple[dict[str, Any], dict[str, int]]:
    envelope = _object(_provider_envelope(raw))
    metadata = envelope.get("usageMetadata")
    usage = {
        key: metadata[key]
        for key in (
            "promptTokenCount",
            "candidatesTokenCount",
            "thoughtsTokenCount",
            "cachedContentTokenCount",
            "totalTokenCount",
            "toolUsePromptTokenCount",
        )
        if isinstance(metadata, dict) and type(metadata.get(key)) is int and metadata[key] >= 0
    }
    return envelope, usage


@dataclass(frozen=True)
class GeminiProvider(ChatCompletionsProvider):
    """Native generateContent using the same HTTP and tracing boundary."""

    model: str = field(kw_only=True)
    server_json_schema: bool = field(default=True, kw_only=True)
    _dialogue: NativeDialogue = field(init=False, repr=False, compare=False)
    _stage: str = field(default="grading", repr=False, kw_only=True)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "_dialogue",
            NativeDialogue(
                self.model,
                self.reasoning_effort,
                self.server_json_schema,
                default_grading_schema=self._stage == "grading",
            ),
        )

    @property
    def _auth_header(self) -> str:
        return "x-goog-api-key"

    def for_stage(self, kind: str) -> GeminiProvider:
        return replace(self, _stage=kind)

    def _wire(self, payload: bytes) -> bytes:
        return self._dialogue.request(payload)

    def response_usage(self, raw: bytes) -> tuple[int | None, int | None]:
        _, usage = native_envelope(raw)
        prompt = usage.get("promptTokenCount")
        if prompt is not None:
            prompt += usage.get("toolUsePromptTokenCount", 0)
        completion = usage.get("candidatesTokenCount")
        if completion is not None:
            completion += usage.get("thoughtsTokenCount", 0)
        return prompt, completion

    def _normalize(self, raw: bytes) -> bytes:
        envelope, usage = native_envelope(raw)
        return self._dialogue.response(envelope, usage)
