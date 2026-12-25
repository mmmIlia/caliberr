"""Public preflight, frozen inputs and transport accounting on loopback."""

import json
import runpy
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

from test_project import DEMO, MODEL, ROOT, final, native, part, server

from caliberr.file_batch import BatchInputError
from caliberr.project import PreparedProject, prepare_project, run_project

compare = runpy.run_path(str(ROOT / "experiments/compare.py"))["compare"]


def save(path: Path, value: object) -> None:
    path.write_text(json.dumps(value), encoding="utf-8")


class ProjectCompareTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        shutil.copytree(DEMO, self.root, dirs_exist_ok=True)
        self.output = self.root / "compare"
        self.plan = self.root / "comparison.json"
        self.gold_path = self.root / "gold.json"
        for name in ("left", "right"):
            tasks = self.root / name
            shutil.copytree(self.root / "tasks", tasks)
            shutil.rmtree(tasks / "residue")
        self.labels = [
            row for row in json.loads(self.gold_path.read_bytes()) if row["task"] == "slope"
        ]
        save(
            self.plan,
            {"configs": {"left": "left.json", "right": "right.json"}, "gold": "gold.json"},
        )
        save(self.gold_path, self.labels)

    def configs(self, endpoint: str) -> None:
        for name in ("left", "right"):
            save(
                self.root / f"{name}.json",
                {
                    "inputs": name,
                    "provider": {
                        "kind": "gemini",
                        "model": MODEL,
                        "endpoint": endpoint,
                        "api_key_env": "CALIBERR_TEST_UNUSED_KEY",
                        "retry_503_delay_ms": 1,
                    },
                },
            )

    def test_second_corpus_or_rubric_differs_before_any_http(self) -> None:
        work = self.root / "right/slope/solutions/a.txt"
        rubric = self.root / "right/slope/rubric.json"
        with server([]) as (endpoint, requests):
            self.configs(endpoint)
            original = work.read_bytes()
            work.write_text("Different answer with the same ID")
            with self.assertRaisesRegex(ValueError, "Corpus or rubric differs"):
                compare(self.plan, self.output, allow_network=True)
            work.write_bytes(original)
            data = json.loads(rubric.read_bytes())
            data["criteria"][0]["levels"][1]["points"] = "1.5"
            save(rubric, data)
            with self.assertRaisesRegex(ValueError, "Corpus or rubric differs"):
                compare(self.plan, self.output, allow_network=True)
            data["criteria"][0]["levels"][1]["points"] = "1.25"
            save(rubric, data)
            (self.root / "right/slope/materials/reference.tex").write_text("Different material")
            with self.assertRaisesRegex(ValueError, "Corpus or rubric differs"):
                compare(self.plan, self.output, allow_network=True)
        self.assertEqual(requests, [])
        self.assertFalse(self.output.exists())

    def test_bad_gold_rejected_before_provider(self) -> None:
        with server([]) as (endpoint, requests):
            self.configs(endpoint)
            for field, value in (
                ("total", "1.76"),
                ("total", 2),
                ("total", 1.75),
                ("levels", {"nonexistent": "partial", "value": "partial"}),
                ("levels", {"method": "invented", "value": "partial"}),
                ("levels", {"method": None, "value": "partial"}),
            ):
                with self.subTest(field=field, value=value):
                    save(self.gold_path, [{**self.labels[0], field: value}, self.labels[1]])
                    with self.assertRaisesRegex(ValueError, "Gold"):
                        compare(self.plan, self.output, allow_network=True)
            save(self.gold_path, [self.labels[0], self.labels[0]])
            with self.assertRaisesRegex(ValueError, "duplicate gold"):
                compare(self.plan, self.output, allow_network=True)
        self.assertEqual(requests, [])
        self.assertFalse(self.output.exists())

    def test_prepared_files_are_executed_and_retries_report_real_usage(self) -> None:
        original = (self.root / "right/slope/solutions/a.txt").read_text()
        reply = native(part(final("zero")))
        reply["usageMetadata"] = {
            "promptTokenCount": 100,
            "toolUsePromptTokenCount": 5,
            "candidatesTokenCount": 30,
            "thoughtsTokenCount": 20,
        }
        responses = [
            (503, {"error": "busy"}),
            (200, reply),
            (200, reply),
            (200, reply),
            (200, reply),
        ]
        original_run = PreparedProject.run

        def mutate_after_preflight(project: PreparedProject) -> Any:
            (self.root / "right/slope/solutions/a.txt").write_text("Edited after preparation")
            return original_run(project)

        with server(responses) as (endpoint, requests):
            self.configs(endpoint)
            with patch.object(PreparedProject, "run", mutate_after_preflight):
                result = cast(dict[str, Any], compare(self.plan, self.output, allow_network=True))

        self.assertEqual(requests[0], requests[1])
        self.assertEqual(
            json.loads(requests[3]["contents"][0]["parts"][0]["text"])["submission"]["text"],
            original,
        )
        self.assertNotIn("Edited after preparation", json.dumps(requests))
        self.assertNotIn("gold", requests[3])
        self.assertEqual(len(result["pairs"][0]["common"]), 2)
        stats = result["configurations"]["left"]["usage"]
        self.assertEqual(
            (stats["logical_exchanges"], stats["http_attempts"], stats["http_retries"]), (2, 3, 1)
        )
        self.assertEqual(stats["http_statuses"], {"503": 1, "200": 2})
        self.assertEqual(stats["http_usage"]["unknown_usage"], 1)
        self.assertEqual(stats["http_usage"]["prompt_tokens"], 210)
        self.assertEqual(stats["http_usage"]["completion_tokens"], 100)
        self.assertIsNone(stats["offline_reported_usage"])
        frozen = json.loads((self.output / "plan.json").read_bytes())
        self.assertIsNone(frozen["provenance"]["engine"]["git_revision"])
        self.assertTrue(frozen["snapshots"]["left"]["config_sha256"])

    def test_unreachable_fractional_rubric_precedes_run(self) -> None:
        rubric = self.root / "left/slope/rubric.json"
        data = json.loads(rubric.read_bytes())
        data["criteria"][0]["max_points"] = "2.75"
        save(rubric, data)
        with server([]) as (endpoint, requests):
            self.configs(endpoint)
            with self.assertRaisesRegex(BatchInputError, "Unreachable maximum"):
                run_project(self.root / "left.json", allow_network=True)
        self.assertEqual(requests, [])

    def test_prepared_controlled_config_ignores_later_edits(self) -> None:
        prepared = prepare_project(self.root / "caliberr.json")
        (self.root / "caliberr.json").write_text("{}")
        (self.root / "controlled.json").write_text("{}")
        result = prepared.run()
        self.assertEqual([work.total for work in result.works], ["4", None, "1.75", "0"])
