"""Diagnostic metrics have hand-computed oracles and use real file-batch receipts."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Any

from caliberr.codec import to_wire
from caliberr.diagnostics import _run, compare, load_corpus, summarize
from caliberr.scoring import score_levels

CORPUS = Path(__file__).resolve().parents[1] / "examples/diagnostics"
IMAGE = os.environ.get("CALIBERR_SANDBOX_IMAGE", "")


def outcome(
    status: str,
    expected: str,
    total: str | None,
    maximum: str,
    expected_level: str,
    predicted_level: str | None,
) -> dict[str, Any]:
    from fractions import Fraction

    delta = Fraction(total) - Fraction(expected) if total is not None else None
    return {
        "status": status,
        "exact": expected_level == predicted_level if status == "complete" else None,
        "signed_error": str(delta) if delta is not None else None,
        "normalized_error": str(abs(delta) / Fraction(maximum)) if delta is not None else None,
        "criteria": [{"expected_level": expected_level, "predicted_level": predicted_level}],
    }


class DiagnosticsTests(unittest.TestCase):
    def test_metrics_use_only_common_complete_scores_and_known_levels(self) -> None:
        exact_a = outcome("complete", "1.25", "1.25", "2.5", "part", "part")
        low_a = outcome("complete", "1.25", "0.5", "2.5", "part", "low")
        exact_b = outcome("complete", "0.5", "0.5", "1.25", "part", "part")
        high_b = outcome("complete", "0.5", "1.25", "1.25", "part", "full")
        partial = outcome("partial", "0.5", None, "1.25", "part", None)
        timeout = outcome("technical_failure", "0.5", None, "1.25", "part", None)
        missing = outcome("missing", "0.5", None, "1.25", "part", None)
        rows = [
            {"direct": low_a, "python-assisted": exact_a},
            {"direct": exact_b, "python-assisted": high_b},
            {"direct": partial, "python-assisted": timeout},
            {"direct": high_b, "python-assisted": missing},
        ]
        report = summarize(rows)
        self.assertEqual(report, summarize(list(reversed(rows))))
        direct, tool = (report["modes"][mode] for mode in ("direct", "python-assisted"))
        self.assertEqual(report["paired_complete"], 2)
        self.assertEqual(direct["paired_normalized_mae"], "3/20")  # (0.75/2.5 + 0)/2
        self.assertEqual(tool["paired_normalized_mae"], "3/10")  # (0 + 0.75/1.25)/2
        self.assertEqual(
            direct["exact_vector"], {"n": 1, "denominator": 3, "all": 4, "rate": "1/3"}
        )
        self.assertEqual(tool["criterion_agreement"]["denominator"], 2)
        self.assertEqual(tool["coverage"]["missing"], 1)
        self.assertEqual((direct["over"], direct["under"]), (1, 1))
        self.assertEqual((report["rescue"]["rate"], report["harm"]["rate"]), ("1/2", "1/2"))
        self.assertEqual(
            report["noncomplete_transitions"],
            {"partial -> technical_failure": 1, "complete -> missing": 1},
        )
        empty_pairs = summarize(rows[2:])
        self.assertIsNone(empty_pairs["rescue"]["rate"])
        self.assertIsNone(empty_pairs["modes"]["direct"]["paired_normalized_mae"])
        self.assertIsNone(empty_pairs["modes"]["python-assisted"]["criterion_agreement"]["rate"])

    def test_frozen_corpus_and_changes_detected(self) -> None:
        corpus = load_corpus(CORPUS)
        self.assertEqual(len(corpus.cases["test"]), 12)
        self.assertEqual(len(corpus.cases["dev"]), 3)
        self.assertFalse({t for t, _ in corpus.cases["dev"]} & {t for t, _ in corpus.cases["test"]})
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "corpus"
            shutil.copytree(CORPUS, root)
            for relative in (
                "inputs/b1-int/work-01.tex",
                "inputs/b1-int/rubric.json",
                "labels.json",
            ):
                path = root / relative
                original = path.read_bytes()
                if relative.endswith(".tex"):
                    path.write_bytes(original + b"\nchanged")
                else:
                    value = json.loads(original)
                    value["version"] += "-changed"
                    path.write_text(json.dumps(value), encoding="utf-8")
                with self.subTest(relative=relative), self.assertRaisesRegex(ValueError, "Frozen"):
                    load_corpus(root)
                path.write_bytes(original)

    def test_scored_receipt_cannot_override_final_provider_reply(self) -> None:
        corpus = load_corpus(CORPUS)
        case = corpus.cases["dev"]["dev-series", "work-01"]
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp).resolve() / "run"
            # The dev dialogues have no tool calls, so neither arm needs Docker.
            _run(CORPUS, output, "dev", "sha256:" + "0" * 64, "0" * 40, corpus)
            compare(corpus, "dev", output)
            for mode in ("direct", "python-assisted"):
                index = json.loads((output / mode / "index.json").read_bytes())
                row = next(r for r in index["results"] if r["task_id"] == "dev-series")
                path = output / mode / row["report"]
                original = path.read_bytes()
                report = json.loads(original)
                scored = (
                    report["result"]["analysis"] if mode == "python-assisted" else report["result"]
                )

                with self.subTest(mode=mode, changed="score only"):
                    scored["scoring"] = to_wire(score_levels(case.rubric, ("zero",)))
                    path.write_text(json.dumps(report), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "scoring differs"):
                        compare(corpus, "dev", output)
                with self.subTest(mode=mode, changed="score and proposal"):
                    scored["analysis"]["proposal"]["decisions"][0]["level_id"] = "zero"
                    path.write_text(json.dumps(report), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "proposal differs"):
                        compare(corpus, "dev", output)
                with self.subTest(mode=mode, changed="trace"):
                    report = json.loads(original)
                    scored = (
                        report["result"]["analysis"]
                        if mode == "python-assisted"
                        else report["result"]
                    )
                    scored["analysis"]["proposal"]["trace"]["producers"][0]["response_hash"] = (
                        "sha256:" + "0" * 64
                    )
                    path.write_text(json.dumps(report), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "trace differs"):
                        compare(corpus, "dev", output)
                path.write_bytes(original)
            compare(corpus, "dev", output)

    @unittest.skipUnless(IMAGE, "Explicit Docker test image required")
    def test_offline_roundtrip_and_paired_artifact_integrity(self) -> None:
        corpus = load_corpus(CORPUS)
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp).resolve() / "run"
            _run(CORPUS, output, "test", IMAGE, "0" * 40, corpus)
            report = compare(corpus, "test", output)
            self.assertEqual(report, compare(corpus, "test", output))
            summary = report["summary"]
            self.assertEqual(summary["paired_complete"], 10)
            self.assertEqual(summary["rescue"]["n"], 1)
            self.assertEqual(summary["harm"]["n"], 1)
            direct, tool = (summary["modes"][mode] for mode in ("direct", "python-assisted"))
            self.assertEqual(direct["coverage"]["technical_failure"], 1)
            self.assertEqual(tool["coverage"]["partial"], 1)
            row = next(
                r
                for r in report["rows"]
                if (r["task_id"], r["submission_id"]) == ("b1-int", "work-01")
            )
            self.assertEqual(row["direct"]["reported_input_tokens"], 200)
            result = row["python-assisted"]
            self.assertEqual(result["provider_calls"], 2)
            self.assertIsNone(result["reported_input_tokens"])
            self.assertEqual(result["tool_outcomes"][0]["result"]["status"], "ok")
            self.assertEqual(
                result["tool_outcomes"][0]["result"]["stdout"], "-1/(4*(x + 5)) + 1/(4*(x + 1))\n"
            )

            for mode in ("direct", "python-assisted"):
                for file in (output / mode).rglob("exchange-*.request.json"):
                    raw = file.read_bytes()
                    messages = json.loads(raw)["messages"]
                    self.assertNotIn(b"annotator", raw)
                    self.assertNotIn(b'"split"', raw)
                    self.assertNotIn(b"expected_level", raw)
                    self.assertNotIn("Частичные дроби дают разность".encode(), raw)
                    self.assertEqual(len([m for m in messages if m["role"] == "user"]), 2)
            index_path = output / "direct/index.json"
            index = json.loads(index_path.read_bytes())
            index["results"].reverse()
            index_path.write_text(json.dumps(index), encoding="utf-8")
            self.assertEqual(report, compare(corpus, "test", output))
            removed = index["results"].pop()
            index_path.write_text(json.dumps(index), encoding="utf-8")
            missing = compare(corpus, "test", output)
            self.assertEqual(missing["summary"]["modes"]["direct"]["coverage"]["missing"], 1)
            self.assertEqual(missing["summary"]["paired_complete"], 9)
            index["results"].extend([removed, removed])
            index_path.write_text(json.dumps(index), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate"):
                compare(corpus, "test", output)
            index["results"].pop()
            index["mode"] = "python-assisted"
            index_path.write_text(json.dumps(index), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Wrong mode"):
                compare(corpus, "test", output)
