"""Explicit offline replay of an untrusted saved provider response, not live inference."""

from dataclasses import dataclass
from pathlib import Path

from .codec import MAX_JSON_BYTES
from .models import AdapterError


@dataclass(frozen=True)
class RecordedProvider:
    """Original model identity is retained for exact trace replay, not fresh network provenance."""

    id: str
    response_path: Path

    def complete(self, payload: bytes, *, timeout_ms: int) -> bytes:
        try:
            with self.response_path.open("rb") as stream:
                return stream.read(MAX_JSON_BYTES + 1)
        except OSError as exc:
            raise AdapterError() from exc
