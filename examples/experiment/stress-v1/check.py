"""Load the stress corpus and audit its frozen synthetic annotations offline."""

import argparse
from pathlib import Path

from caliberr.codec import canonical_json, to_wire
from caliberr.diagnostics import _read
from caliberr.file_batch import _prepare
from caliberr.python_tool import PythonTool
from caliberr.scoring import score_levels

ROOT = Path(__file__).resolve().parent


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sandbox-image", required=True, help="Trusted existing SymPy image ID")
    args = parser.parse_args()
    batch = _prepare(ROOT / "inputs/manifest.json", None, None)
    gold = _read(ROOT / "gold.json")
    assert len(batch.groups) == 4 and len(gold) == 4
    assert (batch.max_calls, batch.max_output_tokens) == (12, 57600)
    request_hashes = set()
    for group in batch.groups:
        task = group.snapshot.bundle.id
        rubric = group.snapshot.rubric
        expected = gold[task]
        criteria = tuple(item.id for item in rubric.criteria)
        assert len(criteria) == 4 and len(group.works) == 3
        assert set(expected["works"]) == {work.id for work in group.works}
        assert not group.tools and not group.snapshot.materials
        for work in group.works:
            request = work.request
            assert request is not None, work.id
            assert request.submission.text == (ROOT / "inputs" / work.path).read_text()
            request_hashes.add(request.submission.hash)
            model_input = group.message + canonical_json(to_wire(request))
            label = expected["works"][work.id]
            assert (
                expected["reference"] not in model_input and label["diagnostic"] not in model_input
            )
            assert set(label["levels"]) == set(criteria)
            decisions = [label["levels"][criterion] for criterion in criteria]
            assert all(item["reason"] and item["reason"] not in model_input for item in decisions)
            levels = tuple(item["level"] for item in decisions)
            score = score_levels(rubric, levels)
            assert score.completeness == "complete" and score.max_total == "8"
            assert score.total == label["total"], (task, work.id, score.total)
            print(task, work.id, "/".join(levels), score.total)
    assert len(request_hashes) == 12

    source = (ROOT / "reference-checks.py.txt").read_text()
    result = PythonTool(args.sandbox_image).execute({"code": source}, timeout_ms=12000)
    assert result.status == "ok" and result.exit_code == 0, result
    print(result.stdout, end="")
    print("OK: 4 file groups, 12 Decimals, exact SymPy checks, zero model calls")


if __name__ == "__main__":
    main()
