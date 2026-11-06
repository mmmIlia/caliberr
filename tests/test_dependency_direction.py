"""Small executable import budget for the actual domain modules (NFR-06/AC-21)."""

import ast
import unittest
from pathlib import Path

DOMAIN = Path(__file__).resolve().parents[1] / "caliberr"
ALLOWED = {
    "__init__": {"codec", "core", "models", "bundles", "scoring", "composition"},
    "bundles": {"codec", "models"},
    "models": {"dataclasses", "typing"},
    "codec": {"hashlib", "json", "re", "dataclasses", "decimal", "typing", "models"},
    "composition": {"dataclasses", "typing", "codec", "models", "scoring"},
    "provenance": {"dataclasses", "typing"},
    "core": {"codec", "models"},
    "scoring": {"re", "dataclasses", "decimal", "typing", "codec", "core", "models", "provenance"},
}


def boundary_errors(text: str, allowed: set[str]) -> list[str]:
    errors: list[str] = []
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            errors.extend(name.name for name in node.names if name.name not in allowed)
        elif isinstance(node, ast.ImportFrom):
            if node.module not in allowed or node.level > 1:
                errors.append(str(node.module))
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in {"open", "eval", "exec", "compile", "__import__"}:
                errors.append(node.func.id)
    return errors


class DependencyTests(unittest.TestCase):
    def test_domain_imports_only_its_values_and_pure_stdlib(self) -> None:
        for module, allowed in ALLOWED.items():
            with self.subTest(module=module):
                self.assertEqual(
                    boundary_errors((DOMAIN / f"{module}.py").read_text(), allowed), []
                )

    def test_guard_detects_adapter_io_and_dynamic_execution_negative_controls(self) -> None:
        for text in (
            "from .cli import main",
            "import pathlib",
            "import urllib.request",
            "open('x')",
            "eval('x')",
            "__import__('os')",
        ):
            self.assertTrue(boundary_errors(text, ALLOWED["core"]))
