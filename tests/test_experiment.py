"""P5 integration, offline integrity counterexamples and paired metric oracle."""

import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import contextmanager, redirect_stdout
from copy import deepcopy
from pathlib import Path
from typing import Any
from unittest.mock import patch

from caliberr.diagnostics import _read
from caliberr.direct import bytes_hash
from caliberr.experiment import comparison, main
from caliberr.experiment_audit import audit_work
from caliberr.experiment_metrics import summarize
from caliberr.experiment_plan import prepare, verified_plan
from caliberr.file_batch import _prepare, run_file_batch
from caliberr.provenance import AnalysisOrigin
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

        config = _read(CONFIG / "controlled.json")
        config["aggregate_limits"]["max_calls"] = 224
        path = self.root / "invalid.json"
        write(path, config)
        with self.assertRaisesRegex(ValueError, "Aggregate limit exceeded"):
            prepare(CORPUS, path, self.output, commit=COMMIT, image=FAKE_IMAGE, catalog=CATALOG)
        self.assertFalse((self.output / "plan.json").exists())

    @unittest.skipUnless(IMAGE, "requires provisioned Docker sandbox")
    def test_all_arms_run_and_offline_audit_rejects_tampering(self) -> None:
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
        plan, corpus, arms = verified_plan(CORPUS, self.output)
        with (
            patch("caliberr.python_tool.PythonTool.execute", side_effect=AssertionError("Docker")),
            patch(
                "caliberr.experiment.ChatCompletionsProvider", side_effect=AssertionError("network")
            ),
            redirect_stdout(buf),
        ):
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
        self.assertEqual(d_input["tool_choice"], "auto")
        self.assertEqual(len(b_input["messages"]), 3)
        self.assertEqual(json.loads(d_input["messages"][3]["content"])["source_stage"], "analysis")

        @contextmanager
        def change(path: Path) -> Any:
            original = path.read_bytes()
            try:
                yield
            finally:
                path.write_bytes(original)

        def reject(path: Path, edit: Any, reason: str) -> None:
            with change(path):
                data = _read(path)
                edit(data)
                write(path, data)
                with self.assertRaisesRegex(ValueError, reason):
                    comparison(self.output, "test", plan, corpus, arms)

        reject(
            d / "report.json",
            lambda o: o["result"]["analysis"]["scoring"].update(total="0"),
            "Saved grading",
        )
        reject(
            d / "report.json",
            lambda o: o["result"]["stages"][0].update(observations_json="{}"),
            "Saved observations",
        )
        reject(d / "grading/exchange-01.meta.json", lambda o: o.update(prompt_tokens=999), "usage")
        reject(
            d / "request.json", lambda o: o["submission"].update(text="other"), "Changed assessment"
        )
        reject(
            d.parent / "context.json",
            lambda o: o["rubric"].update(version="other"),
            "Changed context",
        )
        reject(
            d.parent / "stage-plan.json",
            lambda o: o["prompt_hashes"].update(grading="other"),
            "Changed stage",
        )
        reject(
            d.parent / "tool-profile.json", lambda o: o.update(hash="other"), "Changed tool-profile"
        )
        reject(d / "grading/tool-01.json", lambda o: o.update(call_id="other"), "Changed tool call")
        reject(
            self.output / "test/D/index.json",
            lambda o: o["results"].append(o["results"][0]),
            "Duplicate",
        )
        reject(self.output / "test/D/index.json", lambda o: o["results"].pop(), "missing work")
        for stage, number, field in (
            ("analysis", 1, "model"),
            ("grading", 1, "handoff"),
            ("grading", 2, "tool_history"),
        ):
            stem = d / stage / f"exchange-{number:02}"
            raw, meta = stem.with_suffix(".request.json"), stem.with_suffix(".meta.json")
            with change(raw), change(meta):
                body, receipt = _read(raw), _read(meta)
                if field == "model":
                    body["model"] = "other"
                else:
                    body["messages"][-1]["content"] = "altered"
                write(raw, body)
                receipt["payload_hash"] = bytes_hash(raw.read_bytes())
                write(meta, receipt)
                with self.assertRaisesRegex(ValueError, "Changed stage payload"):
                    comparison(self.output, "test", plan, corpus, arms)
        raw = d / "grading/exchange-02.response.bin"
        meta = raw.with_name("exchange-02.meta.json")
        with change(raw), change(meta):
            updated = _read(raw)
            message = updated["choices"][0]["message"]
            candidate = json.loads(message["content"])
            candidate["decisions"][0]["rationale"] = "Changed final rationale"
            message["content"] = json.dumps(candidate)
            write(raw, updated)
            receipt = _read(meta)
            receipt["response_hash"] = bytes_hash(raw.read_bytes())
            write(meta, receipt)
            with self.assertRaisesRegex(ValueError, "Changed exchange response hash"):
                comparison(self.output, "test", plan, corpus, arms)

    def test_cross_stage_tool_history_timeout_and_interrupted_work(self) -> None:
        fixtures = ROOT / "examples/stages"
        manifest = fixtures / "manifest-python.json"
        data = _read(fixtures / "controlled-python.json")
        replies = {
            (row["task_id"], row["submission_id"]): tuple(x.encode() for x in row["responses"])
            for row in data["dialogues"]
        }
        batch = _prepare(manifest, PythonTool(FAKE_IMAGE))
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
        group = batch.groups[0]
        audit = audit_work(self.output, path, group, group.works[1], AnalysisOrigin(), result)
        self.assertTrue(audit.verified)
        self.assertEqual(audit.stages[1]["tools"][0]["result"]["stdout"], "12\n")
        receipt = path / "grading/exchange-02.meta.json"
        receipt.unlink()
        (path / "report.json").unlink()
        interrupted = audit_work(self.output, path, group, group.works[1], AnalysisOrigin(), None)
        self.assertIsNone(interrupted.score)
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
        failed = audit_work(
            timeout_dir,
            attempt,
            group,
            group.works[0],
            AnalysisOrigin(),
            _read(attempt / "report.json")["result"],
        )
        self.assertIsNone(failed.score)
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
        (group,) = _prepare(manifest, None).groups
        attempt = self.output / "group-01/work-01"
        report = _read(attempt / "report.json")["result"]
        audited = audit_work(self.output, attempt, group, group.works[0], AnalysisOrigin(), report)
        self.assertIsNone(audited.score)
        (stage,) = audited.stages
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
