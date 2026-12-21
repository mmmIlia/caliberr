"""Read immutable, packaged UTF-8 prompt bytes without newline translation."""

from importlib.resources import files


def prompt_text(name: str) -> str:
    return files("caliberr").joinpath("prompts", name + ".txt").read_bytes().decode("utf-8")
