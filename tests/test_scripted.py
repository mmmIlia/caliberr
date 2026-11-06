"""Packaged bytes cross the adapter boundary, never the student's grading boundary."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from caliberr import decode_request, encode_json, evaluate
from caliberr.cli import main
from caliberr.models import EvaluationRequest, Proposed
from caliberr.scripted import ScriptedEvaluator

ROOT = Path(__file__).resolve().parents[1]
REQUEST_PATH = ROOT / "examples/w06/request.json"


class ScriptedBoundaryTests(unittest.TestCase):
    def setUp(self) -> None:
        request = decode_request(REQUEST_PATH.read_text(encoding="utf-8"))
        assert isinstance(request, EvaluationRequest)
        self.request = request

    def assert_api_cli_failure(self, code: str) -> None:
        result = evaluate(self.request, evaluator=ScriptedEvaluator())
        self.assertIsInstance(result, Proposed)
        assert isinstance(result, Proposed)
        p = result.proposal
        self.assertEqual(
            (p.execution, p.completeness, p.review),
            ("technical_failure", "partial", "needs_review"),
        )
        self.assertEqual(tuple((f.stage, f.code) for f in p.failures), (("direct", code),))
        self.assertIsNone(p.score)
        self.assertEqual(p.findings, ())
        self.assertEqual(p.checks, ())
        self.assertEqual(p.trace.producers, ())
        self.assertEqual(len(p.decisions), len(self.request.bundle.criteria))
        self.assertTrue(
            all(
                d.level_id is None and d.unresolved_reason == "technical_failure"
                for d in p.decisions
            )
        )
        output = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        stderr = io.StringIO()
        with patch("sys.stdout", output), patch("sys.stderr", stderr):
            exit_code = main(["evaluate", "--input", str(REQUEST_PATH)])
            output.flush()
            data = output.buffer.getvalue()
        self.assertEqual(exit_code, 3)
        self.assertEqual(data, (encode_json(result) + "\n").encode("utf-8"))
        self.assertEqual(stderr.getvalue(), f"caliberr: technical_failure ({code})\n")
        self.assertNotIn("private-fixture-text", data.decode("utf-8") + stderr.getvalue())
        self.assertEqual(json.loads(data)["kind"], "proposal")

    def test_invalid_utf8_fixture_is_malformed_reply_through_api_and_cli(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory)
            (package / "fixtures").mkdir()
            (package / "fixtures/l_a1_candidate.json").write_bytes(b'"private-fixture-text\xff"')
            # Only redirect the trusted package resource root: real read_text performs
            # the UTF-8 decode, unlike a manufactured exception or mocked candidate.
            with patch("caliberr.scripted.files", return_value=package):
                self.assert_api_cli_failure("malformed_reply")

    def test_malformed_json_unicode_and_hash_are_malformed_reply(self) -> None:
        for data in (b'{"private-fixture-text":', b'{"a":1,"a":2}', b'"\\ud800"', b"{}"):
            with self.subTest(data=data), tempfile.TemporaryDirectory() as directory:
                package = Path(directory)
                (package / "fixtures").mkdir()
                (package / "fixtures/l_a1_candidate.json").write_bytes(data)
                with patch("caliberr.scripted.files", return_value=package):
                    self.assert_api_cli_failure("malformed_reply")

    def test_missing_fixture_is_adapter_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with patch("caliberr.scripted.files", return_value=Path(directory)):
                self.assert_api_cli_failure("adapter_error")

    def test_unreadable_resource_is_adapter_error(self) -> None:
        with patch("caliberr.scripted.files", side_effect=PermissionError("private-fixture-text")):
            self.assert_api_cli_failure("adapter_error")

    def test_unexpected_reader_bug_is_not_disguised_as_adapter_failure(self) -> None:
        with patch("caliberr.scripted.files", side_effect=RuntimeError("private-fixture-text")):
            with self.assertRaisesRegex(RuntimeError, "private-fixture-text"):
                evaluate(self.request, evaluator=ScriptedEvaluator())

    def test_scripted_elapsed_timeout_is_typed_without_sleeping(self) -> None:
        elapsed = self.request.plan.timeout_ms * 1_000_000 + 1
        with patch("caliberr.scripted.monotonic_ns", side_effect=(0, elapsed)):
            result = evaluate(self.request, evaluator=ScriptedEvaluator())
        assert isinstance(result, Proposed)
        self.assertEqual(result.proposal.execution, "technical_failure")
        self.assertEqual(result.proposal.failures[0].code, "timeout")
        self.assertIsNone(result.proposal.score)


if __name__ == "__main__":
    unittest.main()
