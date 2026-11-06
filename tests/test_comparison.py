"""Frozen-pair harness tests, not an accuracy measurement or real LLM execution."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from test_direct import ROOT

from caliberr import decode_request, encode_json
from caliberr.codec import hash_json, to_wire
from caliberr.comparison import InvalidManifest, compare_manifest
from caliberr.models import EvaluationRequest

MANIFEST = ROOT / "examples/foundation/manifest.json"


def write_manifest(path: Path, value: dict[str, Any]) -> None:
    value["hash"] = hash_json({k: v for k, v in value.items() if k != "hash"})
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


class ComparisonTests(unittest.TestCase):
    def test_frozen_report_repeats_without_network_and_has_no_accuracy(self) -> None:
        with patch(
            "caliberr.direct.ChatCompletionsProvider.complete",
            side_effect=AssertionError("Network forbidden"),
        ):
            first = compare_manifest(MANIFEST)
            second = compare_manifest(MANIFEST)
        self.assertEqual(encode_json(first), encode_json(second))
        self.assertEqual(
            encode_json(first) + "\n",
            (ROOT / "examples/foundation/expected-report.json").read_text(encoding="utf-8"),
        )
        self.assertEqual(len(first.cases), 10)
        self.assertEqual(first.summary.level_vectors_equal, 7)
        self.assertEqual(first.summary.level_pairs_compared, 9)
        self.assertEqual(first.summary.score_pairs_compared, 4)
        self.assertEqual(first.summary.totals_equal, 2)
        self.assertEqual(first.summary.status_changes, 5)
        self.assertIsNone(first.summary.accuracy)
        self.assertIsNone(first.summary.mae)
        self.assertEqual(first.summary.arms[1].execution_failures, 1)
        self.assertEqual(first.summary.arms[1].component_errors, 1)
        self.assertEqual(first.summary.arms[0].unresolved_criteria, 1)
        # Two null totals are not counted as score agreement.
        unknown = first.cases[5]
        assert unknown.arms[0].result is not None
        self.assertEqual(unknown.arms[0].result.direct.analysis_origin.kind, "unbound_replay")

    def test_installed_cli_and_module_equal_api_from_another_cwd(self) -> None:
        expected = encode_json(compare_manifest(MANIFEST))
        for command in [
            [str(Path(sys.executable).with_name("caliberr-compare"))],
            [sys.executable, "-m", "caliberr.comparison"],
        ]:
            with tempfile.TemporaryDirectory() as directory:
                result = subprocess.run(
                    command + ["--manifest", str(MANIFEST)], cwd=directory, capture_output=True
                )
            self.assertEqual((result.returncode, result.stderr), (0, b""))
            self.assertEqual(result.stdout.decode().strip(), expected)

    def test_public_api_demo_runs_installed_package_for_both_tasks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            process = subprocess.run(
                [sys.executable, str(ROOT / "examples/foundation/api_demo.py")],
                cwd=directory,
                capture_output=True,
            )
        self.assertEqual((process.returncode, process.stderr), (0, b""))
        self.assertEqual(
            process.stdout, (ROOT / "examples/foundation/expected-api-demo.json").read_bytes()
        )
        rows = json.loads(process.stdout)
        self.assertEqual(len(rows), 16)
        self.assertEqual({row["task"] for row in rows}, {"limit", "series"})

    def test_source_and_receipt_failures_remain_paired_and_never_zero(self) -> None:
        for mutation in [
            "missing_response",
            "changed_response",
            "missing_receipt",
            "invalid_decision",
            "unsupported_source",
            "unsupported_rubric",
            "wrong_rubric_hash",
            "bad_request_schema",
        ]:
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as directory:
                examples = Path(directory) / "examples"
                shutil.copytree(ROOT / "examples", examples)
                path = examples / "foundation/manifest.json"
                m = json.loads(path.read_text())
                case = m["cases"][0]
                source = case["sources"][0]
                response = path.parent / source["path"]
                if mutation == "missing_response":
                    response.unlink()
                elif mutation == "changed_response":
                    response.write_bytes(b"changed")
                elif mutation == "missing_receipt":
                    (response.parent / "result.json").unlink()
                elif mutation == "invalid_decision":
                    body = json.loads(response.read_bytes())
                    candidate = json.loads(body["choices"][0]["message"]["content"])
                    candidate["decisions"][0]["level_id"] = "FORGED"
                    body["choices"][0]["message"]["content"] = json.dumps(candidate)
                    response.write_text(json.dumps(body))
                    import hashlib

                    source["mode"] = "unbound_replay"
                    source["hash"] = "sha256:" + hashlib.sha256(response.read_bytes()).hexdigest()
                elif mutation == "unsupported_source":
                    source["mode"] = "live_groq_not_allowed"
                elif mutation == "unsupported_rubric":
                    case["rubric"] = "user-teacher-approved"
                elif mutation == "wrong_rubric_hash":
                    case["rubric_hash"] = "sha256:" + "0" * 64
                else:
                    (path.parent / case["request"]).write_text('{"schema_version":9000}')
                write_manifest(path, m)
                report = compare_manifest(path)
                self.assertEqual(len(report.cases), 10)
                self.assertEqual(len(report.cases[0].arms), 2)
                arm = report.cases[0].arms[0]
                self.assertTrue(
                    arm.error is not None
                    or (arm.result is not None and arm.result.status == "technical_failure")
                )
                if arm.result is not None:
                    self.assertIsNone(arm.result.scoring)
                self.assertGreaterEqual(report.summary.arms[0].execution_failures, 1)

    def test_rehashed_different_submission_cannot_become_matched(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            examples = Path(directory) / "examples"
            shutil.copytree(ROOT / "examples", examples)
            path = examples / "foundation/manifest.json"
            m = json.loads(path.read_text())
            case = m["cases"][0]
            request_path = path.parent / case["request"]
            r = json.loads(request_path.read_text())
            r["submission"]["text"] = "2 + 2 = 5."
            r["submission"]["hash"] = hash_json(
                {k: r["submission"][k] for k in ["id", "format", "text"]}
            )
            request_path.write_text(json.dumps(r, ensure_ascii=False))
            decoded = decode_request(request_path.read_text())
            assert isinstance(decoded, EvaluationRequest)
            case["request_hash"] = hash_json(to_wire(decoded))
            case["submission_hash"] = decoded.submission.hash
            write_manifest(path, m)
            report = compare_manifest(path)
            for arm in report.cases[0].arms:
                assert arm.result is not None
                self.assertIsNone(arm.result.scoring)
                self.assertEqual(arm.result.direct.analysis_origin.binding, "mismatch")

    def test_invalid_manifest_does_not_silently_drop_pairs_or_execute_python(self) -> None:
        original = json.loads(MANIFEST.read_text())
        for mutation in [
            "schema",
            "hash",
            "missing_pair",
            "duplicates",
            "unknown_field",
            "user_map",
        ]:
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "manifest.json"
                m = json.loads(json.dumps(original))
                if mutation == "schema":
                    m["schema_version"] = 2
                elif mutation == "missing_pair":
                    m["cases"][0]["sources"].pop()
                elif mutation == "duplicates":
                    m["cases"][1]["id"] = m["cases"][0]["id"]
                elif mutation == "unknown_field":
                    m["code"] = '__import__("os")'
                elif mutation == "user_map":
                    m["teacher_approved"] = {"points": "100"}
                write_manifest(path, m)
                if mutation == "hash":
                    m["hash"] = "stale"
                    path.write_text(json.dumps(m))
                with self.assertRaises(InvalidManifest):
                    compare_manifest(path)
                process = subprocess.run(
                    [sys.executable, "-m", "caliberr.comparison", "--manifest", str(path)],
                    cwd=directory,
                    capture_output=True,
                )
                self.assertEqual(process.returncode, 2)
                self.assertFalse(process.stdout)
