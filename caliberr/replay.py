"""Bound record replay or explicitly unbound test bytes; never fresh network provenance."""

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

from .codec import MAX_JSON_BYTES, InvalidContract, load_json
from .models import AdapterError
from .provenance import AnalysisOrigin


def _read(path: Path) -> bytes:
    with path.open("rb") as stream:
        value = stream.read(MAX_JSON_BYTES + 1)
    if len(value) > MAX_JSON_BYTES:
        raise AdapterError("Replay record exceeds bound")
    return value


def _hash(value: bytes) -> str:
    return "sha256:" + hashlib.sha256(value).hexdigest()


@dataclass
class RecordedProvider:
    """Checks current payload and both stored byte hashes against the original result receipt.

    Sidecars are local evidence, not signatures: a coherently forged entire record cannot
    be authenticated here. Binding means consistency with this record, not model truth.
    """

    id: str
    response_path: Path
    _origin: AnalysisOrigin = field(
        default_factory=lambda: AnalysisOrigin("recorded_replay", "not_checked"),
        init=False,
        repr=False,
    )

    @property
    def origin(self) -> AnalysisOrigin:
        return self._origin

    def complete(self, payload: bytes, *, timeout_ms: int) -> bytes:
        self._origin = AnalysisOrigin("recorded_replay", "not_checked")
        try:
            folder = self.response_path.parent
            saved_payload = _read(folder / "provider_request.json")
            raw = _read(self.response_path)
            receipt = load_json(_read(folder / "result.json").decode("utf-8", errors="strict"))
            if type(receipt) is not dict:
                raise InvalidContract()
            origin = receipt.get("analysis_origin")
            if "analysis_origin" in receipt and origin not in (
                {"kind": "live_transport", "binding": "not_applicable"},
                {"kind": "recorded_replay", "binding": "matched"},
            ):
                self._origin = AnalysisOrigin("recorded_replay", "mismatch")
                raise AdapterError("Replay receipt has no bound origin")
            analysis = receipt.get("analysis", receipt)
            if type(analysis) is not dict:
                raise InvalidContract()
            proposal = analysis.get("proposal")
            if type(proposal) is not dict:
                raise InvalidContract()
            trace_value = proposal.get("trace")
            if type(trace_value) is not dict:
                raise InvalidContract()
            producers = trace_value.get("producers")
            if type(producers) is not list or len(producers) != 1 or type(producers[0]) is not dict:
                raise InvalidContract()
            trace = producers[0]
            if (
                saved_payload != payload
                or trace.get("prompt_hash") != _hash(payload)
                or trace.get("response_hash") != _hash(raw)
                or trace.get("id") != self.id
                or trace.get("kind") != "model"
            ):
                self._origin = AnalysisOrigin("recorded_replay", "mismatch")
                raise AdapterError("Replay record mismatch")
        except AdapterError:
            if self._origin.binding != "mismatch":
                self._origin = AnalysisOrigin("recorded_replay", "unavailable")
            raise
        except (OSError, UnicodeError, InvalidContract) as exc:
            self._origin = AnalysisOrigin("recorded_replay", "unavailable")
            raise AdapterError("Replay record unavailable or malformed") from exc
        self._origin = AnalysisOrigin("recorded_replay", "matched")
        return raw


@dataclass(frozen=True)
class UnboundRecordedProvider:
    """Intentional arbitrary response injection for tests; no claim of original pairing."""

    id: str
    response_path: Path

    @property
    def origin(self) -> AnalysisOrigin:
        return AnalysisOrigin("unbound_replay", "unverified")

    def complete(self, payload: bytes, *, timeout_ms: int) -> bytes:
        try:
            with self.response_path.open("rb") as stream:
                return stream.read(MAX_JSON_BYTES + 1)
        except OSError as exc:
            raise AdapterError() from exc
