"""Controlled response fixtures for the public file API and CLI."""

from dataclasses import dataclass
from pathlib import Path

from .codec import InvalidContract, _array, _obj, _text, load_json
from .file_batch import ProviderFactory, read_controlled_input
from .models import AdapterError


@dataclass
class ScriptedDialogue:
    """Unbound, authored test responses. Never matched replay or real model inference."""

    id: str
    responses: tuple[bytes, ...]
    position: int = 0

    def complete(self, payload: bytes, *, timeout_ms: int) -> bytes:
        if self.position >= len(self.responses):
            raise AdapterError()
        raw = self.responses[self.position]
        self.position += 1
        return raw


def controlled_factory(path: Path, provider_id: str) -> ProviderFactory:
    return controlled_dialogues(read_controlled_input(path), provider_id)


def controlled_dialogues(source: str, provider_id: str) -> ProviderFactory:
    responses: dict[tuple[str, str], tuple[bytes, ...]] = {}
    root = _obj(load_json(source), "", "schema_version dialogues")
    if type(root["schema_version"]) is not int or root["schema_version"] != 1:
        raise InvalidContract("/schema_version")
    for item in _array(root["dialogues"], "/dialogues", maximum=64):
        row = _obj(item, "/dialogues", "task_id submission_id responses")
        key = (_text(row["task_id"], "/task_id"), _text(row["submission_id"], "/submission_id"))
        if key in responses:
            raise InvalidContract("/dialogues")
        responses[key] = tuple(
            _text(value, "/responses", empty=True).encode("utf-8")
            for value in _array(row["responses"], "/responses", minimum=1, maximum=8)
        )

    def provider(task: str, submission: str) -> ScriptedDialogue:
        # A missing dialogue becomes an operational failure for this individual work.
        return ScriptedDialogue(provider_id, responses.get((task, submission), ()))

    return provider
