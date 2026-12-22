"""P5 integration, archived execution records and paired metric oracle."""

import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from copy import deepcopy
from pathlib import Path
from typing import Any
from unittest.mock import patch

from caliberr.diagnostics import _read
from caliberr.direct import HTTPProviderError
from caliberr.experiment import _controlled, _FreeGroq, _FreeQuota, _QuotaStop, comparison, main
from caliberr.experiment_metrics import summarize
from caliberr.experiment_plan import prepare, verified_plan
from caliberr.experiment_records import read_execution
from caliberr.file_batch import run_file_batch
from caliberr.models import AdapterError
from caliberr.python_tool import PythonTool
from caliberr.tool_contracts import ToolResult
from caliberr.tools_cli import ScriptedDialogue

ROOT = Path(__file__).resolve().parents[1]
CORPUS = ROOT / "examples/diagnostics"
CONFIG = ROOT / "examples/experiment"
CATALOG = ROOT / "examples/tool-catalog/catalog/catalog.json"
IMAGE = os.environ.get("CALIBERR_SANDBOX_IMAGE", "")
FAKE_IMAGE = "sha256:" + "0" * 64
COMMIT = "3946856fbb9ac41bcc7e083ea55378ecebf230e1"


def write(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


class ExperimentTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.output = self.root / "run"
        self.cli_args = ["--corpus", str(CORPUS), "--output", str(self.output)]

    def test_quota_limited_test_uses_paired_frozen_subsets(self) -> None:
        config = _read(CONFIG / "live-six.json")
        config["arms"] = list("ABCD")
        config["rounds"].update(B=2, D=3)
        path = self.root / "main-test.json"
        for sample in (12, 9, 6):
            output = self.root / f"test-{sample}"
            config["test_sample"] = sample
            config["free_daily"] = {"remaining_requests": 8 * sample, "remaining_tokens": 200000}
            config["aggregate_limits"] = {
                "max_calls": 8 * sample,
                "max_output_tokens": 4 * sample * 8192,
            }
            write(path, config)
            plan = prepare(CORPUS, path, output, commit=COMMIT, image=FAKE_IMAGE, catalog=CATALOG)
            self.assertEqual(plan["split_order"], ["test"])
            self.assertEqual(plan["upper_bound"], config["aggregate_limits"])
            self.assertFalse(any((output / "inputs").glob("dev-*.json")))
            verified, corpus, _ = verified_plan(CORPUS, output)
            self.assertEqual(verified, plan)
            result = comparison(output, "test", plan, corpus)
            self.assertEqual((result["selected_works"], result["frozen_works"]), (sample, 12))
            self.assertEqual(result["summary"]["arms"]["A"]["coverage"]["missing"], sample)
            work_numbers = {
                row["task_id"]: [
                    int(item["submission_id"][-2:])
                    for item in result["rows"]
                    if item["task_id"] == row["task_id"]
                ]
                for row in result["rows"]
            }
            if sample == 6:
                self.assertEqual(
                    work_numbers, {"ai-fun": [1, 4], "aiv-complex": [1, 3], "b1-int": [1, 3]}
                )
            else:
                self.assertEqual(
                    list(work_numbers.values()), [[1, 2, 3, 4] if sample == 12 else [1, 3, 4]] * 3
                )
            for arm in "ABCD":
                self.assertEqual(
                    {
                        group["task"]: [int(work["id"][-2:]) for work in group["works"]]
                        for group in plan["schedules"]["test"][arm]["groups"]
                    },
                    work_numbers,
                )

    def test_cache_aware_quota_credits_only_valid_cache_and_keeps_unknown_reserve(self) -> None:
        payload = b'{"max_completion_tokens":100}'
        estimate = (len(payload) + 2) // 3 + 256 + 100
        for cached, charged in ((120, 130), (201, 250), (True, 250), (None, 250)):
            quota = _FreeQuota(
                {"remaining_requests": 1, "remaining_tokens": 1000}, 1, 100, cache_aware=True
            )
            response = json.dumps(
                {
                    "usage": {
                        "prompt_tokens": 200,
                        "completion_tokens": 50,
                        "prompt_tokens_details": {"cached_tokens": cached},
                    }
                }
            ).encode()
            quota.complete(lambda body, timeout: response, payload, 30000)
            self.assertEqual(quota.attempts[0]["reported"], 250)
            self.assertEqual(quota.attempts[0]["charged"], charged)
            self.assertEqual(quota.minute_debt, 250)

        quota = _FreeQuota(
            {"remaining_requests": 1, "remaining_tokens": 1000}, 1, 100, cache_aware=True
        )

        def reject(body: bytes, timeout: int) -> bytes:
            raise HTTPProviderError(400, b'{"error":{"message":"tool arguments"}}')

        with self.assertRaises(HTTPProviderError):
            quota.complete(reject, payload, 30000)
        self.assertIsNone(quota.attempts[0]["reported"])
        self.assertEqual(quota.tokens_left, 1000 - estimate)

    def test_free_quota_credits_usage_and_stops_without_retry(self) -> None:
        quota = _FreeQuota({"remaining_requests": 2, "remaining_tokens": 20000}, 2, 8192)
        payload = b'{"max_completion_tokens":4096}'
        clock = [100.0]

        def wait(seconds: float) -> None:
            clock[0] += seconds

        def complete(body: bytes, timeout: int) -> bytes:
            self.assertEqual(body, payload)
            self.assertGreater(timeout, 0)
            return b'{"usage":{"prompt_tokens":1000,"completion_tokens":520}}'

        def reject(body: bytes, timeout: int) -> bytes:
            raise HTTPProviderError(429, b'{"error":{"message":"quota"}}')

        with (
            patch("caliberr.experiment.time.monotonic", side_effect=lambda: clock[0]),
            patch("caliberr.experiment.time.sleep", side_effect=wait),
        ):
            quota.complete(complete, payload, 30000)
            self.assertEqual(quota.tokens_left, 18480)
            self.assertEqual(quota.attempts[0]["reported"], 1520)
            with self.assertRaises(HTTPProviderError):
                quota.complete(reject, payload, 30000)
            self.assertGreaterEqual(quota.wait_ms, 6099)
            self.assertEqual(quota.attempts[1]["status"], "http_429")
            self.assertEqual(quota.attempts[1]["charged"], 4096 + 512 + len(payload))
            with self.assertRaises(_QuotaStop):
                quota.before_work()
            with self.assertRaises(AdapterError):
                quota.complete(complete, payload, 30000)
            self.assertEqual(len(quota.attempts), 2)

    def test_long_quota_wait_keeps_http_cap_and_two_grading_rounds(self) -> None:
        # Use the shipped staged plan paths while limiting the controlled run to one work.
        config = _read(CONFIG / "live-six.json")
        prepare(
            CORPUS,
            CONFIG / "live-six.json",
            self.output,
            commit=COMMIT,
            image=FAKE_IMAGE,
            catalog=CATALOG,
        )
        path = self.output / "inputs/test-D.json"
        manifest = _read(path)
        manifest["timeout_ms"] = 120000
        manifest["groups"] = manifest["groups"][:1]
        group = manifest["groups"][0]
        group["solutions"] = group["solutions"][:1]
        group["tool_budget"]["timeout_ms"] = 600000
        group["tool_budget"]["max_rounds"] = 3
        write(path, manifest)
        fixture = _read(CORPUS / "controlled.json")
        model = manifest["model"]["model"]
        scripted = _controlled(fixture, model, "test", "D", "b1-int", "work-01")
        quota = _FreeQuota({"remaining_requests": 3, "remaining_tokens": 55000}, 3, 8192)
        provider = _FreeGroq("groq", config["endpoint"], "", False, quota)
        clock = [100.0]
        caps = []

        def wait(seconds: float) -> None:
            clock[0] += seconds

        def reply(payload: bytes, *, timeout_ms: int) -> bytes:
            caps.append(timeout_ms)
            raw = json.loads(scripted.complete(payload, timeout_ms=timeout_ms))
            raw["usage"] = {"prompt_tokens": 4300, "completion_tokens": 2300}
            return json.dumps(raw).encode()

        with (
            patch("caliberr.experiment.time.monotonic", side_effect=lambda: clock[0]),
            patch("caliberr.experiment.time.sleep", side_effect=wait),
            patch("caliberr.direct.ChatCompletionsProvider.complete", side_effect=reply),
            patch.object(
                PythonTool, "execute", return_value=ToolResult("ok", "4\n", "", 0, FAKE_IMAGE, 2)
            ),
        ):
            result = run_file_batch(
                path,
                self.output / "long-wait",
                provider_factory=lambda *_: provider,
                sandbox_image=FAKE_IMAGE,
                tool_catalog=self.output / "catalog/catalog.json",
            )
        self.assertEqual(result.results[0].status, "complete")
        self.assertEqual(caps, [30000] * 3)
        self.assertTrue(all(int(a["wait_ms"] or 0) > 30000 for a in quota.attempts[1:]))
        self.assertEqual(sum(int(a["requested"] or 0) for a in quota.attempts), 8192)
        self.assertEqual(len(list((self.output / "long-wait").rglob("tool-??.json"))), 2)

    def test_preflight_caps_and_live_gate_without_reading_key(self) -> None:
        for i, (name, calls, tokens) in enumerate(
            (
                ("live", 150, 491520),
                ("live-six", 225, 737280),
            )
        ):
            output = self.root / f"live-{i}"
            plan = prepare(
                CORPUS,
                CONFIG / f"{name}.json",
                output,
                commit=COMMIT,
                image=FAKE_IMAGE,
                catalog=CATALOG,
            )
            self.assertEqual(plan["upper_bound"], {"max_calls": calls, "max_output_tokens": tokens})
            self.assertEqual(len(plan["schedules"]["test"]["D"]["groups"]), 3)
            self.assertEqual(plan["generation"]["seed"], None)
            self.assertEqual(
                plan["schedules"]["test"]["B"]["groups"][0]["tool_profile"],
                plan["schedules"]["test"]["D"]["groups"][0]["tool_profile"],
            )
            self.assertFalse(
                any(
                    p.name in {"labels.json", "controlled.json"}
                    for p in (output / "inputs").rglob("*")
                )
            )
            with patch(
                "caliberr.experiment.ChatCompletionsProvider", side_effect=AssertionError("network")
            ):
                self.assertEqual(
                    main(
                        ["--corpus", str(CORPUS), "--output", str(output), "run", "--split", "dev"]
                    ),
                    2,
                )
            self.assertFalse((output / "dev").exists())

        # Execution validates every arm, including the last test manifest, before transport.
        late = output / "inputs/test-F.json"
        manifest = _read(late)
        manifest["model"]["model"] = "unplanned-model"
        write(late, manifest)
        with patch(
            "caliberr.experiment.ChatCompletionsProvider", side_effect=AssertionError("network")
        ):
            self.assertEqual(
                main(["--corpus", str(CORPUS), "--output", str(output), "run", "--split", "dev"]),
                2,
            )
        self.assertFalse((output / "dev").exists())

        config = _read(CONFIG / "controlled.json")
        config["aggregate_limits"]["max_calls"] = 224
        path = self.root / "invalid.json"
        write(path, config)
        with self.assertRaisesRegex(ValueError, "Aggregate limit exceeded"):
            prepare(CORPUS, path, self.output, commit=COMMIT, image=FAKE_IMAGE, catalog=CATALOG)
        self.assertFalse((self.output / "plan.json").exists())

    @unittest.skipUnless(IMAGE, "requires provisioned Docker sandbox")
    def test_all_arms_run_and_summarize_uses_saved_records(self) -> None:
        prepare(
            CORPUS,
            CONFIG / "controlled.json",
            self.output,
            commit=COMMIT,
            image=IMAGE,
            catalog=CATALOG,
        )
        self.assertEqual(main([*self.cli_args, "run", "--split", "test"]), 2)
        self.assertEqual(main([*self.cli_args, "run", "--split", "dev"]), 0)
        self.assertEqual(main([*self.cli_args, "run", "--split", "test"]), 0)
        self.assertEqual(main([*self.cli_args, "run", "--split", "test"]), 2)
        buf = io.StringIO()
        plan, corpus, _ = verified_plan(CORPUS, self.output, for_execution=False)
        with ExitStack() as stack:
            for name in (
                "caliberr.stages.StageEvaluator.__call__",
                "caliberr.scoring.evaluate_scored",
                "caliberr.python_tool.PythonTool.execute",
                "caliberr.experiment.ChatCompletionsProvider",
                "caliberr.experiment.run_file_batch",
                "caliberr.direct.provider_payload",
                "caliberr.tool_analysis._dialogue_payload",
            ):
                stack.enter_context(patch(name, side_effect=AssertionError(name)))
            stack.enter_context(redirect_stdout(buf))
            self.assertEqual(main([*self.cli_args, "summarize", "--split", "test"]), 0)
        self.assertEqual(
            buf.getvalue().encode(), (self.output / "test/comparison.json").read_bytes()
        )
        result = json.loads(buf.getvalue())
        populations = result["summary"]["arms"]
        self.assertEqual(populations["all_max"]["criterion_agreement"]["n"], 41)
        self.assertEqual(populations["all_max"]["criterion_coverage"]["denominator"], 52)
        self.assertEqual(populations["all_max"]["exact_from_all"]["n"], 6)
        for arm in "ABCDEF":
            self.assertEqual(populations[arm]["coverage"]["technical_failure"], 1)
            self.assertEqual(populations[arm]["coverage"]["partial"], 1)
        self.assertEqual(
            [x["name"] for x in result["review"]["tool_events"]],
            ["check_antiderivative", "python_execute"] * 2,
        )

        self.assertTrue(result["review"]["label_disagreements"])
        self.assertEqual(result["review"]["pair_disagreements"], [])

        def work(arm: str) -> Path:
            return self.output / "test" / arm / "group-01/work-01"

        a, b, d = (work(arm) for arm in "ABD")
        grade = "grading/exchange-01.request.json"
        a_input, b_input, d_input = (_read(p / grade) for p in (a, b, d))
        self.assertEqual(a_input["messages"][1:3], b_input["messages"][1:3])
        self.assertEqual(b_input["messages"][:3], d_input["messages"][:3])
        self.assertEqual(b_input["tools"], d_input["tools"])
        self.assertEqual(d_input["tool_choice"], "required")
        self.assertEqual(len(b_input["messages"]), 3)
        self.assertEqual(json.loads(d_input["messages"][3]["content"])["source_stage"], "analysis")

        row = next(
            r for r in result["rows"] if (r["task_id"], r["submission_id"]) == ("b1-int", "work-01")
        )
        self.assertNotIn("verified", row["arms"]["D"])
        self.assertIsNotNone(row["arms"]["D"]["stages"][0]["observations"])
        self.assertEqual(populations["D"]["cost"]["transport_attempts_recorded"], 25)
        self.assertEqual(populations["D"]["cost"]["tool_event_receipts"], 2)

        index_path = self.output / "test/D/index.json"
        index = _read(index_path)
        for extra in (index["results"][0], {**index["results"][0], "submission_id": "unplanned"}):
            write(index_path, {**index, "results": [*index["results"], extra]})
            with self.assertRaisesRegex(ValueError, "Duplicate or unexpected index identity"):
                comparison(self.output, "test", plan, corpus)
        write(index_path, index)
        (d / "report.json").unlink()
        unreadable = d.with_name("work-02")
        (unreadable / "report.json").write_text("{", encoding="utf-8")
        rows = comparison(self.output, "test", plan, corpus)["rows"]
        affected = {r["submission_id"]: r["arms"]["D"] for r in rows if r["task_id"] == "b1-int"}
        for work_id, failure in (("work-01", "missing_report"), ("work-02", "unreadable_report")):
            work_result = affected[work_id]
            self.assertEqual(
                (work_result["status"], work_result["failure"]), ("incomplete", failure)
            )
            self.assertIsNone(work_result["predicted_total"])
            self.assertTrue(work_result["stages"][0]["exchanges"])
        self.assertEqual(len(affected["work-01"]["stages"][1]["tools"]), 2)
        self.assertEqual(affected["work-03"]["status"], "complete")

        # A stopped batch may have saved exchanges before its next index update.
        index["results"] = index["results"][:2]
        index["status"] = "running"
        (index_path.parent / "arm.json").unlink()
        (self.output / "test/run.json").unlink()
        write(index_path, index)
        rows = comparison(self.output, "test", plan, corpus)["rows"]
        unindexed = next(
            r["arms"]["D"]
            for r in rows
            if (r["task_id"], r["submission_id"]) == ("b1-int", "work-03")
        )
        self.assertEqual(
            (unindexed["status"], unindexed["failure"]), ("incomplete", "unindexed_attempt")
        )
        self.assertTrue(unindexed["stages"][-1]["exchanges"])
        self.assertIsNone(unindexed["predicted_total"])

    def test_cross_stage_tool_history_timeout_and_interrupted_work(self) -> None:
        fixtures = ROOT / "examples/stages"
        manifest = fixtures / "manifest-python.json"
        data = _read(fixtures / "controlled-python.json")
        replies = {
            (row["task_id"], row["submission_id"]): tuple(x.encode() for x in row["responses"])
            for row in data["dialogues"]
        }
        with patch.object(
            PythonTool,
            "execute",
            side_effect=[
                ToolResult("ok", "12\n", "", 0, FAKE_IMAGE, 2),
                ToolResult("ok", "6\n", "", 0, FAKE_IMAGE, 3),
            ],
        ):
            run_file_batch(
                manifest,
                self.output,
                sandbox_image=FAKE_IMAGE,
                provider_factory=lambda *key: ScriptedDialogue("controlled", replies[key]),
            )
        path = self.output / "group-01/work-02"
        result = _read(path / "report.json")["result"]
        strategy = _read(path.parent / "stage-plan.json")
        records = read_execution(self.output, path, strategy, result)
        self.assertEqual(records.stages[1]["tools"][0]["result"]["stdout"], "12\n")
        self.assertIsNotNone(records.stages[1]["observations"])
        grading = _read(path / "grading/exchange-01.request.json")
        actions = json.loads(grading["messages"][-1]["content"])
        self.assertEqual(actions["actions"], records.stages[1]["tools"])
        receipt = path / "grading/exchange-02.meta.json"
        receipt.unlink()
        (path / "report.json").unlink()
        interrupted = read_execution(self.output, path, strategy, None)
        self.assertEqual(interrupted.stages[-1]["exchanges"][-1]["status"], "interrupted")
        self.assertEqual(interrupted.stages[-1]["exchanges"][-1]["requested_output_tokens"], 1024)
        self.assertEqual(len(interrupted.stages[-1]["tools"]), 1)

        class Timeout(ScriptedDialogue):
            def complete(self, payload: bytes, *, timeout_ms: int) -> bytes:
                raise TimeoutError()

        timeout_dir = self.root / "timeout"
        run_file_batch(
            manifest,
            timeout_dir,
            sandbox_image=FAKE_IMAGE,
            provider_factory=lambda *_: Timeout("controlled", ()),
        )
        attempt = timeout_dir / "group-01/work-01"
        failed_result = _read(attempt / "report.json")["result"]
        self.assertIsNone(failed_result["analysis"]["scoring"])
        failed = read_execution(timeout_dir, attempt, strategy, failed_result)
        (exchange,) = failed.stages[0]["exchanges"]
        self.assertEqual(exchange["capture_reason"], "transport_timeout")
        self.assertIsNone(exchange["response"])
        self.assertEqual(exchange["requested_output_tokens"], 1024)

    def test_hash_only_still_counts_raw_attempt_and_does_not_score(self) -> None:
        fixtures = ROOT / "examples/stages"
        # Put a copy in the temporary directory without altering the shipped example.
        inputs = self.root / "inputs"
        shutil.copytree(fixtures, inputs)
        manifest = inputs / "manifest.json"
        config = _read(manifest)
        config["groups"][0]["tool_budget"]["trace_bytes"] = 8192
        config["groups"][0]["solutions"] = ["slope/solutions/alternative.txt"]
        write(manifest, config)
        response = {
            "id": "offline-hash-only",
            "model": "controlled-1",
            "choices": [
                {"message": {"role": "assistant", "content": "x" * 10000}, "finish_reason": "stop"}
            ],
        }
        run_file_batch(
            manifest,
            self.output,
            provider_factory=lambda *_: ScriptedDialogue(
                "controlled", (json.dumps(response).encode(),)
            ),
        )
        attempt = self.output / "group-01/work-01"
        report = _read(attempt / "report.json")["result"]
        self.assertIsNone(report["analysis"]["scoring"])
        strategy = _read(attempt.parent / "stage-plan.json")
        (stage,) = read_execution(self.output, attempt, strategy, report).stages
        (exchange,) = stage["exchanges"]
        self.assertEqual(exchange["trace_capture"], "hash_only")
        self.assertTrue(exchange["response_received"])
        self.assertIsNotNone(exchange["response"])
        self.assertEqual(exchange["requested_output_tokens"], 1024)

    def test_pairwise_oracle_and_unknown_usage(self) -> None:
        def entry(status: str, exact: bool | None, a: str | None, b: str | None) -> dict[str, Any]:
            return {
                "status": status,
                "exact": exact,
                "signed_error": a,
                "normalized_error": b,
                "criteria": [
                    {
                        "expected_level": "yes",
                        "predicted_level": ("yes" if exact else "no")
                        if status in ("complete", "partial")
                        else None,
                    }
                ],
                "stages": [],
            }

        rows = [
            {
                "task_id": "t1",
                "submission_id": "a",
                "arms": {
                    "A": entry("complete", False, "0", "0"),  # equal score, wrong vector
                    "B": entry("complete", True, "0", "0"),
                },
            },
            {
                "task_id": "t2",
                "submission_id": "b",
                "arms": {
                    "A": entry("complete", True, "0", "0"),
                    "B": entry("complete", False, "-2", "1/4"),
                },
            },
            {
                "task_id": "t2",
                "submission_id": "c",
                "arms": {
                    "A": entry("complete", False, "1", "1/8"),
                    "B": entry("partial", None, None, None),
                },
            },
            {
                "task_id": "t1",
                "submission_id": "d",
                "arms": {
                    "A": entry("technical_failure", None, None, None),
                    "B": entry("missing", None, None, None),
                },
            },
        ]
        names, pairs = ["A", "B"], [["A", "B"]]
        result = summarize(rows, names, pairs)
        self.assertEqual(
            json.dumps(result), json.dumps(summarize(list(reversed(rows)), names, pairs))
        )
        paired = result["pairs"]["B-A"]
        self.assertEqual(paired["paired_normalized_mae"], {"A": "0", "B": "1/8"})
        self.assertEqual(paired["paired_mae_n"], 2)
        self.assertEqual((paired["rescue"]["n"], paired["harm"]["n"]), (1, 1))
        self.assertEqual(paired["coverage_transitions"]["technical_failure -> missing"], 1)
        empty = summarize(deepcopy(rows[-1:]), names, pairs)
        self.assertIsNone(empty["pairs"]["B-A"]["paired_normalized_mae"]["B"])
        self.assertIsNone(empty["arms"]["A"]["criterion_agreement"]["rate"])
        self.assertIsNone(empty["arms"]["A"]["cost"]["reported_output_tokens"]["sum_known"])
