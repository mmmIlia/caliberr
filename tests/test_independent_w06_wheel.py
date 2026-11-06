"""Independent W06 reviewer: wheel-install API/CLI parity outside checkout."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from caliberr import decode_request, encode_json, evaluate
from caliberr.models import EvaluationRequest, Proposed, Rejected
from caliberr.scripted import ScriptedEvaluator

ROOT = Path(__file__).resolve().parents[1]
REQUEST = ROOT / "examples/w06/request.json"


def checked(argv: list[str], *, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=70,
        check=True,
    )


class IndependentInstalledWheel(unittest.TestCase):
    def test_wheel_install_and_cli_parity_from_outside_checkout(self) -> None:
        request = decode_request(REQUEST.read_text(encoding="utf-8"))
        self.assertIsInstance(request, EvaluationRequest)
        assert isinstance(request, EvaluationRequest)
        source_result = evaluate(request, evaluator=ScriptedEvaluator())
        self.assertIsInstance(source_result, Proposed)
        assert isinstance(source_result, Proposed)
        self.assertTrue(source_result.proposal.findings)
        self.assertIsNone(source_result.proposal.score)

        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            wheelhouse = temp / "wheels"
            wheelhouse.mkdir()
            checked(
                [
                    sys.executable,
                    "-m",
                    "pip",
                    "wheel",
                    "--no-build-isolation",
                    "--no-deps",
                    "--wheel-dir",
                    str(wheelhouse),
                    str(ROOT),
                ],
                cwd=temp,
            )
            wheels = list(wheelhouse.glob("caliberr-*.whl"))
            self.assertEqual(len(wheels), 1)
            venv = temp / "isolated"
            checked([sys.executable, "-m", "venv", str(venv)], cwd=temp)
            py = venv / "bin/python"
            cli = venv / "bin/caliberr"
            checked(
                [
                    str(py),
                    "-m",
                    "pip",
                    "install",
                    "--no-index",
                    "--no-deps",
                    str(wheels[0]),
                ],
                cwd=temp,
            )
            path_result = checked(
                [str(py), "-c", "import caliberr; print(caliberr.__file__)"],
                cwd=temp,
            )
            self.assertIn("site-packages", path_result.stdout)
            self.assertNotIn(str(ROOT), path_result.stdout)
            result = subprocess.run(
                [str(cli), "evaluate", "--input", str(REQUEST)],
                cwd=temp,
                capture_output=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8"))
            self.assertEqual(result.stderr, b"")
            self.assertEqual(
                result.stdout, (encode_json(source_result) + "\n").encode("utf-8")
            )
            payload = json.loads(result.stdout)
            self.assertEqual(payload["kind"], "proposal")
            self.assertEqual(payload["proposal"]["execution"], "ok")
            self.assertEqual(payload["proposal"]["review"], "needs_review")
            self.assertIsNone(payload["proposal"]["score"])

            tampered = temp / "stale_hash.json"
            changed = REQUEST.read_text(encoding="utf-8").replace("sqrt", "other", 1)
            self.assertNotEqual(changed, REQUEST.read_text(encoding="utf-8"))
            tampered.write_text(changed, encoding="utf-8")
            rejected = subprocess.run(
                [str(cli), "evaluate", "--input", str(tampered)],
                cwd=temp,
                capture_output=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(rejected.returncode, 2, rejected.stderr.decode("utf-8"))
            self.assertEqual(json.loads(rejected.stdout)["kind"], "rejected")
            parsed = decode_request(changed)
            self.assertIsInstance(parsed, Rejected)


if __name__ == "__main__":
    unittest.main()
