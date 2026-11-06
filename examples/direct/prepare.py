"""Build exact synthetic submissions and frozen draft requests. Never calls a provider."""

import argparse
import json
import re
from pathlib import Path

from caliberr import encode_json, freeze_bundle
from caliberr.codec import JSONValue, hash_json, to_wire
from caliberr.models import (
    EvaluationRequest,
    GroundedSubmission,
    ModelPlan,
    ModelSettings,
    Rejected,
)

ROOT = Path(__file__).resolve().parents[2]


def original(family: str, case: str) -> str:
    text = (ROOT / "examples/synthetic" / f"{family}.md").read_text(encoding="utf-8")
    block = text.split(f"### {case}", 1)[1].split("```text\n", 1)[1].split("\n```", 1)[0]
    return "\n".join(re.sub(r"^\d+\. ", "", line) for line in block.splitlines())


def prepare(provider: str, model: str) -> list[Path]:
    target = Path(__file__).resolve().parent
    limit = json.loads((ROOT / "examples/w06/request.json").read_text(encoding="utf-8"))["bundle"]
    limit.pop("hash")
    specs: list[tuple[str, str, dict[str, JSONValue], tuple[str, ...]]] = [
        ("limit", "L", limit, ("L-A1", "L-W1", "L-A2", "L-U")),
        (
            "integral",
            "I",
            {
                **limit,
                "id": "I-T",
                "condition": "Найти все вещественные первообразные f(x)=x/(x²−1) на D=ℝ \\ {−1,1}. Первообразная дифференцируема в каждой точке D; непрерывность через исключённые точки не требуется. Метод свободный, ln — вещественный натуральный логарифм, | | — модуль.",
                "criteria": [
                    {
                        "id": cid,
                        "description": description,
                        "max_points": "2",
                        "levels": [
                            {"id": "0", "description": "Установленное нарушение", "points": None},
                            {
                                "id": "1",
                                "description": "Часть обоснована, часть отсутствует",
                                "points": None,
                            },
                            {
                                "id": "2",
                                "description": "Всё содержание критерия обосновано",
                                "points": None,
                            },
                        ],
                    }
                    for cid, description in (
                        ("I-D", "D, логарифм и независимость констант"),
                        ("I-M", "Корректное преобразование любым допустимым методом"),
                        ("I-V", "Производная и полнота семейства"),
                    )
                ],
            },
            ("I-W2",),
        ),
        (
            "contour",
            "C",
            {
                **limit,
                "id": "C-T",
                "condition": "Вычислить обычный контурный интеграл ∮_γ dz/((z−1)(z−3)), γ(t)=2 exp(it), 0≤t≤2π, один обход против часовой стрелки. z комплексная; не главное значение. Метод свободный.",
                "criteria": [
                    {
                        "id": cid,
                        "description": description,
                        "max_points": "2",
                        "levels": [
                            {"id": "0", "description": "Установленное нарушение", "points": None},
                            {"id": "1", "description": "Часть обоснована", "points": None},
                            {
                                "id": "2",
                                "description": "Полное содержание критерия",
                                "points": None,
                            },
                        ],
                    }
                    for cid, description in (
                        ("C-S", "Особенности, их положение и допустимость контура"),
                        ("C-M", "Корректные вычеты или альтернативный расчёт"),
                        ("C-O", "Ориентация / индекс и итог"),
                    )
                ],
            },
            ("C-W2", "C-U"),
        ),
    ]
    paths = []
    for family, prefix, draft, cases in specs:
        (target / f"{prefix}-draft.json").write_text(
            json.dumps(draft, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        for case in cases:
            current = dict(draft)
            text = original(family, case)
            if case == "C-U":
                current["version"] = "w02-cu-1"
                current["condition"] = (
                    "Вычислить обычный ∮ dz/((z−1)(z−3)) по |z|=r, r>0, один положительный обход. Значение r не сообщено; главное значение не подразумевается. Метод свободный."
                )
                text = text.split("\n", 1)[1]
            bundle = freeze_bundle(json.dumps(current, ensure_ascii=False))
            assert not isinstance(bundle, Rejected)
            submission = GroundedSubmission(
                case, "text", text, hash_json({"id": case, "format": "text", "text": text}), ()
            )
            settings = ModelSettings(provider, model, "direct-1", 65_536, 2048)
            plan = ModelPlan(
                "direct-model", "1", "", "direct_model", ("direct",), 1, 10_000, settings
            )
            content = to_wire(plan)
            assert isinstance(content, dict)
            digest = hash_json({k: v for k, v in content.items() if k != "hash"})
            plan = ModelPlan(
                plan.id,
                plan.version,
                digest,
                plan.mode,
                plan.steps,
                plan.max_calls,
                plan.timeout_ms,
                settings,
            )
            request = EvaluationRequest(2, bundle, submission, plan)
            path = target / f"{case}.json"
            path.write_text(encode_json(request) + "\n", encoding="utf-8")
            paths.append(path)
    return paths


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", default="fake-http")
    parser.add_argument("--model", default="fake-model-1")
    args = parser.parse_args()
    for path in prepare(args.provider, args.model):
        print(path)


if __name__ == "__main__":
    main()
