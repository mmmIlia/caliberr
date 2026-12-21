"""Adapter for caller-selected Python tools. Only Docker runs registered source."""

import base64
import re
from dataclasses import dataclass, replace
from typing import cast

from .codec import InvalidContract, JSONValue, _obj, canonical_json, hash_json, load_json
from .direct import bytes_hash
from .python_tool import PythonTool
from .tool_contracts import ToolResult

MAX_SOURCE_BYTES = 12 * 1024
MAX_DATA_BYTES = 4096
MAX_SCHEMA_BYTES = 4096
MAX_GROUP_TOOLS = 4
MAX_CATALOG_TOOLS = 32
PYTHON_NAME = "python_execute"
PYTHON_VERSION = "1"

# Both literals are generated from ASCII Base64, never source or argument text.
# This bootstrap itself runs under the existing isolated Python runner.
_BOOTSTRAP = """
import base64
import json

namespace = {}
exec(compile(base64.b64decode(source).decode("utf-8"), "<registered-tool>", "exec"), namespace)
data = json.loads(base64.b64decode(payload))
result = namespace["run"](data["arguments"], data["config"])
print(json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
"""


def tool_identity(name: JSONValue, version: JSONValue) -> tuple[str, str]:
    if (
        type(name) is not str
        or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,63}", name) is None
        or type(version) is not str
        or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,31}", version) is None
    ):
        raise InvalidContract("/tools/name/version")
    return name, version


def _bounds(value: JSONValue, lower: int, upper: int) -> bool:
    return type(value) is int and lower <= value <= upper


def _validate_schema(value: JSONValue, *, depth: int = 0) -> None:
    path = "/tools/parameters"
    if type(value) is not dict or depth > 4:
        raise InvalidContract(path)
    match value.get("type"):
        case "object":
            _obj(value, path, "type properties required additionalProperties")
            properties, required = value["properties"], value["required"]
            if (
                type(properties) is not dict
                or len(properties) > 16
                or any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,63}", k) for k in properties)
                or type(required) is not list
                or any(type(k) is not str or k not in properties for k in required)
                or len(set(cast(list[str], required))) != len(required)
                or value["additionalProperties"] is not False
            ):
                raise InvalidContract(path)
            for schema in properties.values():
                _validate_schema(schema, depth=depth + 1)
        case "array":
            _obj(value, path, "type items maxItems")
            if not _bounds(value["maxItems"], 0, 64):
                raise InvalidContract(path)
            _validate_schema(value["items"], depth=depth + 1)
        case "string":
            _obj(value, path, "type maxLength")
            if not _bounds(value["maxLength"], 0, MAX_DATA_BYTES):
                raise InvalidContract(path)
        case "integer":
            _obj(value, path, "type minimum maximum")
            low, high = value["minimum"], value["maximum"]
            if not (_bounds(low, -(2**31), 2**31 - 1) and _bounds(high, cast(int, low), 2**31 - 1)):
                raise InvalidContract(path)
        case "boolean":
            _obj(value, path, "type")
        case _:
            raise InvalidContract(path)


def _matches(value: JSONValue, schema: JSONValue) -> bool:
    assert isinstance(schema, dict)
    match schema["type"]:
        case "object":
            properties = cast(dict[str, JSONValue], schema["properties"])
            required = cast(list[str], schema["required"])
            return (
                type(value) is dict
                and all(key in value for key in required)
                and all(
                    key in properties and _matches(item, properties[key])
                    for key, item in value.items()
                )
            )
        case "array":
            return (
                type(value) is list
                and len(value) <= cast(int, schema["maxItems"])
                and all(_matches(item, schema["items"]) for item in value)
            )
        case "string":
            return type(value) is str and len(value) <= cast(int, schema["maxLength"])
        case "integer":
            return _bounds(value, cast(int, schema["minimum"]), cast(int, schema["maximum"]))
        case _:
            return type(value) is bool  # The remaining validated schema is boolean.


@dataclass(frozen=True)
class Registration:
    """Immutable metadata and exact UTF-8 bytes selected during preflight."""

    name: str
    version: str
    description: str
    schema: str
    source_path: str
    source: str

    def metadata(self) -> dict[str, JSONValue]:
        return {
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "parameters": load_json(self.schema),
            "source_path": self.source_path,
        }

    def reference(self) -> dict[str, JSONValue]:
        return {
            "name": self.name,
            "version": self.version,
            "source_hash": bytes_hash(self.source.encode("utf-8")),
            "metadata_hash": hash_json(self.metadata()),
        }

    def snapshot(self) -> dict[str, JSONValue]:
        return {**self.metadata(), **self.reference(), "source": self.source}


def validate_definition(value: JSONValue) -> tuple[str, str, str, str, JSONValue]:
    row = _obj(value, "/tools", "name version description parameters source")
    name, version = tool_identity(row["name"], row["version"])
    description = row["description"]
    if (
        name == PYTHON_NAME
        or type(description) is not str
        or not description.strip()
        or len(description.encode("utf-8")) > 1024
    ):
        raise InvalidContract("/tools/description")
    schema = row["parameters"]
    if type(schema) is not dict or schema.get("type") != "object":
        raise InvalidContract("/tools/parameters")
    encoded = canonical_json(schema)
    if len(encoded.encode("utf-8")) > MAX_SCHEMA_BYTES:
        raise InvalidContract("/tools/parameters")
    _validate_schema(schema)
    return name, version, description, encoded, row["source"]


def freeze_config(value: JSONValue) -> str:
    encoded = canonical_json(value)
    if len(encoded.encode("utf-8")) > MAX_DATA_BYTES:
        raise InvalidContract("/tools/config")
    return encoded


@dataclass(frozen=True)
class CatalogTool:
    registration: Registration
    config: str
    runtime: PythonTool

    @property
    def name(self) -> str:
        return self.registration.name

    @property
    def description(self) -> str:
        return self.registration.description

    @property
    def parameters(self) -> JSONValue:
        return load_json(self.registration.schema)

    def execute(self, arguments: JSONValue, *, timeout_ms: int) -> ToolResult:
        encoded = canonical_json(arguments).encode("utf-8")
        if len(encoded) > MAX_DATA_BYTES or not _matches(arguments, self.parameters):
            return ToolResult(
                "invalid_arguments",
                "",
                "Arguments violate tool schema",
                None,
                self.runtime.image,
                0,
            )
        data = canonical_json({"arguments": arguments, "config": load_json(self.config)}).encode(
            "utf-8"
        )
        source = base64.b64encode(self.registration.source.encode("utf-8"))
        payload = base64.b64encode(data)
        code = f"source = {source!r}\npayload = {payload!r}\n" + _BOOTSTRAP
        result = self.runtime.execute({"code": code}, timeout_ms=timeout_ms)
        if result.status != "ok":
            return replace(result, stdout="", stderr="Registered tool execution failed")
        try:
            stdout = canonical_json(load_json(result.stdout))
        except InvalidContract:
            return replace(
                result, status="invalid_output", stdout="", stderr="Expected a strict JSON result"
            )
        return replace(result, stdout=stdout, stderr="")
