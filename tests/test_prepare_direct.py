"""Reproducible experiment configuration; this script never calls a provider."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from caliberr import decode_request
from caliberr.models import EvaluationRequest, ModelPlan

ROOT = Path(__file__).resolve().parents[1]
PREPARE = ROOT / "examples/direct/prepare.py"


class PrepareTests(unittest.TestCase):
    def test_defaults_reproduce_existing_fake_inputs_byte_for_byte(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "inputs"
            process = subprocess.run(
                [sys.executable, str(PREPARE), "--output-dir", str(target)],
                cwd=directory,
                capture_output=True,
                check=False,
            )
            self.assertEqual((process.returncode, process.stderr), (0, b""))
            for path in target.glob("*.json"):
                self.assertEqual(
                    path.read_bytes(), (ROOT / "examples/direct" / path.name).read_bytes()
                )
            self.assertEqual(len(list(target.glob("*.json"))), 10)

    def test_groq_blinded_inputs_have_explicit_timeout_budget_and_valid_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "inputs"
            command = [
                sys.executable,
                str(PREPARE),
                "--provider",
                "groq-free",
                "--model",
                "openai/gpt-oss-120b",
                "--timeout-ms",
                "60000",
                "--max-output-tokens",
                "4096",
                "--blind-limit-rubric",
                "--output-dir",
                str(target),
            ]
            process = subprocess.run(command, cwd=directory, capture_output=True, check=False)
            self.assertEqual((process.returncode, process.stderr), (0, b""))
            for path in target.glob("*.json"):
                if path.name.endswith("-draft.json"):
                    continue
                request = decode_request(path.read_text(encoding="utf-8"))
                assert isinstance(request, EvaluationRequest) and isinstance(
                    request.plan, ModelPlan
                )
                self.assertEqual(request.plan.timeout_ms, 60000)
                self.assertEqual(request.plan.model.max_output_tokens, 4096)
                self.assertEqual(request.plan.model.model, "openai/gpt-oss-120b")
                original = decode_request(
                    (ROOT / "examples/direct" / path.name).read_text(encoding="utf-8")
                )
                assert isinstance(original, EvaluationRequest)
                self.assertEqual(request.submission, original.submission)
                self.assertNotEqual(request.plan.hash, original.plan.hash)
                if path.name.startswith("L-"):
                    self.assertTrue(request.bundle.version.endswith("-blind-1"))
                    self.assertNotEqual(request.bundle.hash, original.bundle.hash)
                    self.assertNotIn("1/2", request.bundle.condition)
                    self.assertNotIn(
                        "1/2", " ".join(c.description for c in request.bundle.criteria)
                    )
                else:
                    self.assertEqual(request.bundle, original.bundle)
            before = {p.name: p.read_bytes() for p in target.glob("*.json")}
            subprocess.run(command, check=True, capture_output=True)
            self.assertEqual(before, {p.name: p.read_bytes() for p in target.glob("*.json")})

    def test_timeout_and_token_bounds_reject_without_writing_inputs(self) -> None:
        for flag, value in (
            ("--timeout-ms", "0"),
            ("--timeout-ms", "120001"),
            ("--timeout-ms", "True"),
            ("--max-output-tokens", "8193"),
        ):
            with self.subTest(flag=flag, value=value), tempfile.TemporaryDirectory() as directory:
                target = Path(directory) / "must-not-exist"
                process = subprocess.run(
                    [sys.executable, str(PREPARE), flag, value, "--output-dir", str(target)],
                    capture_output=True,
                    check=False,
                )
                self.assertEqual(process.returncode, 2)
                self.assertFalse(target.exists())
        with tempfile.TemporaryDirectory() as directory:
            process = subprocess.run(
                [sys.executable, str(PREPARE), "--timeout-ms", "120000", "--output-dir", directory],
                capture_output=True,
                check=False,
            )
            self.assertEqual(process.returncode, 0)


if __name__ == "__main__":
    unittest.main()
