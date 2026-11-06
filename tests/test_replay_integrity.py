"""Independent review counterexample and record-binding failures; no live network."""

import json
import shutil
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from test_direct import CLI, ROOT, rehash_request
from test_scoring import RECORDS, request_for

from caliberr import encode_json, evaluate_scored
from caliberr.demo import limit_demo_rubric
from caliberr.direct import ModelEvaluator
from caliberr.models import EvaluationRequest, ModelPlan, Proposed
from caliberr.replay import RecordedProvider, UnboundRecordedProvider
from caliberr.scoring import ScoredResult


def swapped_request() -> EvaluationRequest:
    raw = json.loads(encode_json(request_for()))
    raw["submission"]["text"] = "2 + 2 = 5."
    return rehash_request(raw)


def run_record(
    request: EvaluationRequest, port: RecordedProvider | UnboundRecordedProvider
) -> ScoredResult:
    assert isinstance(request.plan, ModelPlan)
    return evaluate_scored(
        request, evaluator=ModelEvaluator(request.plan.model, port), demo_rubric=limit_demo_rubric()
    )


class ReplayIntegrityTests(unittest.TestCase):
    def test_rehashed_other_submission_cannot_use_foreign_response(self) -> None:
        result = run_record(
            swapped_request(),
            RecordedProvider("groq-free", RECORDS / "API-correct/provider_response.bin"),
        )
        self.assertIsNone(result.scoring)
        self.assertEqual(result.analysis_origin.kind, "recorded_replay")
        self.assertEqual(result.analysis_origin.binding, "mismatch")
        assert isinstance(result.analysis, Proposed)
        self.assertEqual(result.analysis.proposal.failures[0].code, "adapter_error")
        self.assertEqual(result.analysis.proposal.execution, "technical_failure")

    def test_same_counterexample_explicit_unbound_is_not_matched(self) -> None:
        result = run_record(
            swapped_request(),
            UnboundRecordedProvider("groq-free", RECORDS / "API-correct/provider_response.bin"),
        )
        assert result.scoring is not None
        self.assertEqual(result.scoring.total, "6")  # Intentional test bytes, not real analysis.
        self.assertEqual(result.analysis_origin.kind, "unbound_replay")
        self.assertEqual(result.analysis_origin.binding, "unverified")

    def test_real_records_match_and_old_analysis_bytes_remain_unchanged(self) -> None:
        for case, total in [("API-correct", "6"), ("CLI-correct", "5")]:
            result = run_record(
                request_for(case),
                RecordedProvider("groq-free", RECORDS / case / "provider_response.bin"),
            )
            assert result.scoring is not None
            self.assertEqual(result.scoring.total, total)
            self.assertEqual(result.analysis_origin.binding, "matched")
            self.assertEqual(
                encode_json(result.analysis), (RECORDS / case / "result.json").read_text()
            )
            self.assertEqual(result.analysis_scope, "pre_scoring_snapshot")
            self.assertIn("when present", result.stage_note)
            self.assertIn("No mathematical checker ran", result.stage_note)

    def test_response_receipt_and_request_tampering_fail_closed(self) -> None:
        for mode in ["response", "request", "missing", "receipt"]:
            with tempfile.TemporaryDirectory() as directory:
                folder = Path(directory)
                for name in ["provider_request.json", "provider_response.bin", "result.json"]:
                    shutil.copyfile(RECORDS / "API-correct" / name, folder / name)
                if mode == "response":
                    shutil.copyfile(
                        RECORDS / "CLI-correct/provider_response.bin",
                        folder / "provider_response.bin",
                    )
                elif mode == "request":
                    (folder / "provider_request.json").write_bytes(b"{}")
                elif mode == "missing":
                    (folder / "result.json").unlink()
                else:
                    (folder / "result.json").write_bytes(b"\xff")
                result = run_record(
                    request_for(), RecordedProvider("groq-free", folder / "provider_response.bin")
                )
                self.assertIsNone(result.scoring)
                self.assertIn(result.analysis_origin.binding, ["mismatch", "unavailable"])

    def test_cli_matches_api_for_bound_mismatch_and_explicit_unbound(self) -> None:
        for unbound in [False, True]:
            with tempfile.TemporaryDirectory() as directory:
                source = Path(directory) / "request.json"
                source.write_text(encode_json(swapped_request()))
                response = RECORDS / "API-correct/provider_response.bin"
                port = (
                    UnboundRecordedProvider("groq-free", response)
                    if unbound
                    else RecordedProvider("groq-free", response)
                )
                api = run_record(swapped_request(), port)
                p = subprocess.run(
                    [
                        str(CLI),
                        "evaluate",
                        "--demo-scoring",
                        "--input",
                        str(source),
                        "--unbound-replay-response" if unbound else "--replay-response",
                        str(response),
                    ],
                    cwd=directory,
                    capture_output=True,
                )
                self.assertEqual(p.returncode, 0 if unbound else 3)
                self.assertEqual(p.stdout.decode().strip(), encode_json(api))
        with tempfile.TemporaryDirectory() as directory:
            p = subprocess.run(
                [
                    str(CLI),
                    "evaluate",
                    "--demo-scoring",
                    "--input",
                    str(RECORDS / "API-correct/request.json"),
                    "--unbound-replay-response",
                    str(ROOT / "examples/scoring/controlled/unknown-fake-response.json"),
                ],
                cwd=directory,
                capture_output=True,
            )
        result = json.loads(p.stdout)
        self.assertEqual(result["analysis_origin"]["kind"], "unbound_replay")
        self.assertIsNone(result["scoring"]["total"])

    def test_preflight_and_budget_failure_do_not_inherit_previous_match(self) -> None:
        request = request_for()
        assert isinstance(request.plan, ModelPlan)
        port = RecordedProvider("groq-free", RECORDS / "API-correct/provider_response.bin")
        run_record(request, port)
        raw = json.loads(encode_json(request))
        raw["plan"]["model"]["max_input_bytes"] = 1
        tiny = rehash_request(raw)
        result = run_record(tiny, port)
        self.assertIsNone(result.scoring)
        self.assertNotEqual(result.analysis_origin.binding, "matched")
        bad_evaluator = ModelEvaluator(replace(request.plan.model, model="wrong"), port)
        result = evaluate_scored(request, evaluator=bad_evaluator, demo_rubric=limit_demo_rubric())
        self.assertNotEqual(result.analysis_origin.binding, "matched")

    def test_recorded_unbound_execution_cannot_be_promoted_to_matched(self) -> None:
        result = run_record(
            request_for(),
            UnboundRecordedProvider("groq-free", RECORDS / "API-correct/provider_response.bin"),
        )
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for name in ("provider_request.json", "provider_response.bin"):
                shutil.copyfile(RECORDS / "API-correct" / name, folder / name)
            (folder / "result.json").write_text(encode_json(result), encoding="utf-8")
            replay = run_record(
                request_for(), RecordedProvider("groq-free", folder / "provider_response.bin")
            )
        self.assertIsNone(replay.scoring)
        self.assertEqual(replay.analysis_origin.binding, "mismatch")

    def test_cli_cannot_emit_unmarked_unbound_legacy_json(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            p = subprocess.run(
                [
                    str(CLI),
                    "evaluate",
                    "--input",
                    str(RECORDS / "API-correct/request.json"),
                    "--unbound-replay-response",
                    str(RECORDS / "API-correct/provider_response.bin"),
                ],
                cwd=directory,
                capture_output=True,
            )
        self.assertEqual(p.returncode, 2)
        self.assertFalse(p.stdout)

    def test_reusing_provider_cannot_leave_stale_matched_status(self) -> None:
        port = RecordedProvider("groq-free", RECORDS / "API-correct/provider_response.bin")
        first = run_record(request_for(), port)
        second = run_record(swapped_request(), port)
        self.assertEqual(first.analysis_origin.binding, "matched")
        self.assertEqual(second.analysis_origin.binding, "mismatch")
        self.assertIsNone(second.scoring)
