import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_plan import render
from check_repo import (
    audit,
    forbidden_paths,
    relative_links_broken,
    validate_plan,
    validate_releases,
)


class DocumentIntegrityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.plan = json.loads((ROOT / "planning/work_items.json").read_text(encoding="utf-8"))
        self.items = self.plan["items"]
        self.releases = self.plan["releases"]

    def test_actual_docs_integrity(self) -> None:
        self.assertEqual(audit(), [])

    def test_duplicate_or_missing_work_ids_rejected(self) -> None:
        corrupt = [dict(x) for x in self.items]
        corrupt[5]["id"] = corrupt[4]["id"]
        self.assertTrue(any("sequential W01–Wnn" in x for x in validate_plan(corrupt)))

    def test_forward_dependency_rejected(self) -> None:
        corrupt = [dict(x) for x in self.items]
        corrupt[2]["depends_on"] = ["W14"]
        self.assertTrue(any("future or cyclic" in x for x in validate_plan(corrupt)))

    def test_missing_outcome_rejected(self) -> None:
        corrupt = [dict(x) for x in self.items]
        corrupt[0]["outcome_ru"] = ""
        self.assertTrue(any("missing why/outcome" in x for x in validate_plan(corrupt)))

    def test_missing_relative_link_detected(self) -> None:
        with tempfile.TemporaryDirectory(dir=ROOT) as d:
            p = Path(d) / "bad.md"
            p.write_text("[fail](missing.md)", encoding="utf-8")
            self.assertEqual(len(relative_links_broken(p)), 1)

    def test_work_status_must_not_be_duplicated_in_plan(self) -> None:
        corrupt = [dict(x) for x in self.items]
        corrupt[0]["execution"] = "done"
        self.assertTrue(any("duplicates GitHub Issue" in x for x in validate_plan(corrupt)))

    def test_malformed_issue_link_rejected(self) -> None:
        corrupt = [dict(x) for x in self.items]
        corrupt[0]["issue_url"] = "https://example.com/not-a-real-issue"
        self.assertTrue(any("invalid GitHub issue URL" in x for x in validate_plan(corrupt)))

    def test_application_directory_is_allowed_but_private_data_is_not(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "backend").mkdir()
            (root / "frontend").mkdir()
            (root / "src").mkdir()
            self.assertEqual(forbidden_paths(root), [])
            (root / "student_data").mkdir()
            self.assertEqual(forbidden_paths(root), ["student_data"])

    def test_engine_first_ui_deferred_and_no_oneoff_task(self) -> None:
        self.assertEqual(len(self.items), 33)
        for item in self.items:
            self.assertEqual(item["track"], "engine" if item["phase"] != "R6" else "later_product")
        self.assertFalse((ROOT / "planning/CODEX_FIRST_TASK.md").exists())

    def test_release_without_demonstration_rejected(self) -> None:
        corrupt = [dict(release) for release in self.releases]
        corrupt[1]["demo_ru"] = ""
        self.assertTrue(
            any("missing demonstrated result" in x for x in validate_releases(corrupt, self.items))
        )

    def test_missing_release_rejected(self) -> None:
        self.assertTrue(
            any("exactly R0..R6" in x for x in validate_releases(self.releases[:-1], self.items))
        )

    def test_active_r1_spec_is_required_and_stays_inside_releases(self) -> None:
        bad_paths: tuple[str | None, ...] = (
            None,
            "",
            "docs/releases/does-not-exist.md",
            "docs/REQUIREMENTS.md",
            "../README.md",
            "/etc/hosts",
        )
        for path in bad_paths:
            with self.subTest(path=path):
                corrupt = [dict(release) for release in self.releases]
                if path is None:
                    corrupt[1].pop("spec_path", None)
                else:
                    corrupt[1]["spec_path"] = path
                self.assertTrue(
                    any(
                        "release specification link is missing" in e
                        for e in validate_releases(corrupt, self.items)
                    )
                )

    def test_nested_release_spec_link_is_preserved_in_generated_roadmap(self) -> None:
        nested = [dict(release) for release in self.releases]
        nested[1]["spec_path"] = "docs/releases/nested/R1_BASELINE_GRADER.md"
        output = render(self.items, nested)
        self.assertIn("(releases/nested/R1_BASELINE_GRADER.md)", output)
        self.assertNotIn("](releases/R1_BASELINE_GRADER.md)", output)

    def test_parallel_foundation_dependencies_and_first_real_demo(self) -> None:
        by_id = {item["id"]: item for item in self.items}
        self.assertEqual(by_id["W03"]["depends_on"], ["W01"])
        self.assertEqual(by_id["W04"]["depends_on"], ["W01"])
        self.assertEqual(by_id["W05"]["depends_on"], ["W02", "W03", "W04"])
        self.assertIn("LLM", self.releases[1]["after_ru"])
        self.assertIn("ТФКП", self.releases[3]["name_ru"])

    def test_roadmap_deterministic(self) -> None:
        self.assertEqual(
            render(self.items, self.releases),
            render(json.loads(json.dumps(self.items)), json.loads(json.dumps(self.releases))),
        )


if __name__ == "__main__":
    unittest.main()
