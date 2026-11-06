"""Controlled test component. Does NOT inspect or verify mathematics."""

from dataclasses import dataclass
from typing import Literal, TypeAlias

from .codec import hash_json, to_wire
from .composition import ComponentInput, ComponentProducer, ComponentResult
from .models import AdapterError

FakeMode: TypeAlias = Literal[
    "compatible", "conflict", "unknown", "unsupported", "error", "timeout"
]


@dataclass(frozen=True)
class ControlledComponent:
    mode: FakeMode
    supported_bundle_hashes: tuple[str, ...]
    producer: ComponentProducer = ComponentProducer("controlled-fake", "1", "test_fake")

    def __call__(self, data: ComponentInput) -> ComponentResult:
        status: Literal["ok", "unknown", "unsupported", "tool_error"] = "ok"
        verdict: Literal["compatible", "conflict"] | None = None
        if (
            data.request.bundle.hash not in self.supported_bundle_hashes
            or self.mode == "unsupported"
        ):
            status = "unsupported"
        elif self.mode == "error":
            raise AdapterError()
        elif self.mode == "timeout":
            raise TimeoutError()
        elif self.mode == "unknown":
            status = "unknown"
        elif self.mode in ("compatible", "conflict"):
            verdict = self.mode
        else:
            raise ValueError("Unsupported fake configuration")
        return ComponentResult(
            self.producer,
            hash_json(to_wire(data)),
            tuple(c.id for c in data.request.bundle.criteria),
            "Controlled FAKE opinion on supplied criterion proposals; no mathematical checking",
            status,
            verdict,
            "Deliberately authored test outcome; not a mathematical fact or teacher policy",
        )
