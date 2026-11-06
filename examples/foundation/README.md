# W10 · исполняемый экспериментальный headless-фундамент

[Issue #27](https://github.com/mmmIlia/caliberr/issues/27),
[ADR-0006: один optional stage и offline harness](../../adr/0006-optional-stage-and-offline-comparison.md).
База — main `a3a5534` после принятой W09. **Это технический экспериментальный фундамент,
не подтверждение математического качества или готовности официального оценивания.**

## Что теперь можно запустить

`evaluate_combined` действительно исполняет direct-анализ/принятый scorer и один необязательный
независимый компонент. `run_component` исполняет компонент отдельно без LLM/scorer.
`caliberr-compare` / `python -m caliberr.comparison` сравнивает две зафиксированные конфигурации
на десяти сценариях через те же production функции. Есть другая задача и trusted demo-карта.
Это исполняемый путь, не только описание будущего интерфейса.

Core/LLM/scorer v1/v2/v3 не перепроектированы. Пакет 0.4.0 добавляет output-only schema v4
CombinedResult: **direct — исходный provisional baseline; только верхнее scoring — итог
композиции.** Поддержаны disabled/skipped/executed, конфликт и явное удержание итога.
Nested direct score остаётся виден для сравнения и **не** заменяет withheld итог.

Компонент получает immutable request и реальные criterion proposals, имеет собственные
producer/version, scope/criterion IDs, input_hash всего входа (включая decisions), status и
verdict. Чужие/stale результаты и неверные ID не принимаются. Он не получает HTTP adapter
или scorer и не может изменить рубрику, исходные уровни или points. В тесте отдельно
написанный внешний компонент получает этот вход через публичный порт и блокирует итог.

ControlledComponent — **управляемый fake**, не математический checker. Его compatible/conflict/
unknown/unsupported/error/timeout выбраны приложением для проверки wiring. Программные
ошибки не маскируются как студентский ноль. AdapterError/TimeoutError и плохой результат
компонента сохраняются как tool_error. Conflict/unknown/unsupported/tool_error удерживают
весь final scoring консервативно, даже при scope в один критерий. Нет новой partial-credit
политики или математически подтверждённых facts. Future level-changing mechanisms требуют
отдельного reconciliation контракта; этот порт не объявляется всеми 38 механизмами.

## Замороженный набор и происхождение

[Manifest](manifest.json) содержит schema/id/version/hash, два variant ID/version, для каждого
случая request/bundle/submission и demo rubric hashes, два ordered source configs с mode/path/
response hash и fake mode. Единственные offline источники — matched replay, explicit unbound
replay, controlled fake timeout. Endpoint/network/code loader отсутствуют.

Manifest выбирает только фиксированные application-owned `limit-demo` или `series-demo`;
он не может загрузить свою points map/teacher approval/Python. API по-прежнему позволяет
доверенному вызывающему создать свой DemoRubric. Подделка request/map/hash отвергается.
Original receipts и hashes проверяются прежним RecordedProvider, unbound происхождение
остаётся машинно видимым. Local pairing не является криптографической подписью Groq.

| Сценарий | A: direct-only | B: выбранный маршрут | Что наблюдается |
| --- | --- | --- | --- |
| Правильная рационализация, две реальные записи одного prompt | 6/6 | 5/6 + compatible fake | Разные исходные Groq levels, не изменение арифметики |
| Ошибочная формула корня | 0/6 | 0/6, компонент выключен | Модельное предложение, не доказанный математический ноль |
| Правильный альтернативный метод производной | 6/6 | conflict → final null | Обе стадии видны, direct 6 сохранён, финальный итог удержан |
| Неоднозначный исходник с потерей скобок | 0/6 | unknown → final null | Raw direct всё ещё семантически ненадёжен; fake не исправлял математику |
| Direct timeout | 6/6 | technical_failure, final null | Дополнительный компонент skipped, не вызван |
| Controlled unknown response | partial, total=null | partial, total=null | Known rows сохранены, unknown не ноль |
| Component failure | 6/6 | tool_error → final null | Direct остаётся доступен, нет ложного student zero |
| Component disabled | 6/6 | 6/6 | Без вызова компонента, прежний результат |
| Другая задача и другая рубрика | 4/4 | 3.5/4 + compatible fake | Новые IDs/levels/веса, тот же Core/scorer |
| Component unsupported | 6/6 | unsupported → final null | Область неподдержки сохранена, итог не выдуман |

Здесь десять **сценариев**, некоторые переиспользуют один input; это не десять независимых
работ и не gold. Старые Groq replies — реальные исторические записи PR20/W09, **новых live
calls нет**. Для новой задачи и unknown используются явно controlled fake responses.
Все дополнительные verdicts — fake. Никакого математического улучшения ими не измерено.

Фактическая сводка: 10 пар, **7/9** совпадающих валидных level vectors, **2/4** совпадающих
non-null totals, **5** изменений статуса. У B один direct execution failure и один component
error; unresolved criteria: A=1, B=1; withheld totals: A=1, B=6. Совпадение unknown-векторов
описывает совпадение abstention pattern, не качество. Null==null не считается совпадением
баллов. **accuracy=null, mae=null**: преподавательского gold нет.

[Полный ожидаемый/фактический machine stdout](expected-report.json) содержит оба результата,
levels/rationale/points, component scope/source, конфигурационные hashes и differences.
Порядок задаётся manifest, временных меток нет, повтор даёт побайтно тот же stdout.
Сами raw responses и original UTC/usage остаются по source paths. Новых токенов провайдера
не расходуется; денежных списаний/производительности этот offline прогон не измеряет.

## Установка normal wheel и CLI вне checkout

После dev setup из корневого README:

```bash
export CALIBERR_FOUNDATION_REPO="$PWD"
export CALIBERR_FOUNDATION_ROOT="$(mktemp -d)"
.venv/bin/python -m pip wheel --no-build-isolation --no-deps . --wheel-dir "$CALIBERR_FOUNDATION_ROOT/wheels"
python3.12 -m venv "$CALIBERR_FOUNDATION_ROOT/env"
"$CALIBERR_FOUNDATION_ROOT/env/bin/python" -m pip install --no-index --no-deps "$CALIBERR_FOUNDATION_ROOT/wheels/caliberr-0.4.0-py3-none-any.whl"
cd "$CALIBERR_FOUNDATION_ROOT"
"$CALIBERR_FOUNDATION_ROOT/env/bin/python" -I -c 'import caliberr; print(caliberr.__file__)'
"$CALIBERR_FOUNDATION_ROOT/env/bin/caliberr-compare" \
  --manifest "$CALIBERR_FOUNDATION_REPO/examples/foundation/manifest.json" > report-1.json
"$CALIBERR_FOUNDATION_ROOT/env/bin/python" -I -m caliberr.comparison \
  --manifest "$CALIBERR_FOUNDATION_REPO/examples/foundation/manifest.json" > report-2.json
cmp report-1.json report-2.json
cmp report-1.json "$CALIBERR_FOUNDATION_REPO/examples/foundation/expected-report.json"
```

Exit 0 — report полностью сформирован, **не** «все сценарии успешны». Valid manifest сохраняет
неудачные arms в паре с error/typed failure. Missing/changed source/receipt, wrong hash/schema,
unsupported source/rubric, malformed decision не удаляют случаи из сводки. Ошибки самого
manifest (schema/hash/структура/неполная пара) дают CLI exit 2 без фиктивного отчёта;
неожиданная program bug — safe exit 1. Input/report JSON cap 1MiB, набор ограничен 5–10 случаями.

## Публичная API: оба задания, все режимы, fake отдельно

```bash
"$CALIBERR_FOUNDATION_ROOT/env/bin/python" -I \
  "$CALIBERR_FOUNDATION_REPO/examples/foundation/api_demo.py" > api.json
cmp api.json "$CALIBERR_FOUNDATION_REPO/examples/foundation/expected-api-demo.json"
```

[Исполняемый пример](api_demo.py) использует установленный caliberr, не добавляет checkout
в sys.path. 16 результатов: для limit и series выполняются direct-only, compatible, conflict,
unknown, unsupported, error, timeout и отдельно fake-only. [Ожидаемый stdout](expected-api-demo.json).
Прямой минимальный вызов из приложения:

```python
from pathlib import Path
from caliberr import decode_request, evaluate_combined, ComponentInput, run_component
from caliberr.demo import series_demo_rubric
from caliberr.direct import ModelEvaluator
from caliberr.models import EvaluationRequest, ModelPlan
from caliberr.replay import UnboundRecordedProvider
from caliberr.testing_component import ControlledComponent

request = decode_request(Path("series-request.json").read_text(encoding="utf-8"))
assert isinstance(request, EvaluationRequest) and isinstance(request.plan, ModelPlan)
component = ControlledComponent("conflict", (request.bundle.hash,))
standalone = run_component(ComponentInput(request), component=component)  # no model/scorer
result = evaluate_combined(request,
    evaluator=ModelEvaluator(request.plan.model,
        UnboundRecordedProvider(request.plan.model.provider, Path("series-A-fake.json"))),
    demo_rubric=series_demo_rubric(), component=component)
assert result.scoring is None  # conflict, not zero; result.direct is retained
```

## Независимость нового задания и рубрики

Новый application-authored AssessmentBundle в `series_demo_bundle()`:
сумма 1+2+…+n при n∈N, n≥1. Новый текст объясняет 2S=n(n+1), S=n(n+1)/2.
`S-formula`: absent/justified → 0/3.5; `S-domain`: absent/stated → 0/0.5.
`series_demo_rubric()` создан через прежний trusted DemoRubric API и bound к точному bundle.
Это другая шкала/IDs/levels/содержание, не limit fixture с переименованным student ID.
Scorer не переписан, новый универсальный loader не создавался. Модель не выбирает карту.
Responses A/B для series написаны вручную как FAKE; реальные выводы Groq на этом задании
не измерены. Тестовый компонент поддерживает оба hashes и отдельно сообщает unsupported
для чужого hash. Он ничего не знает о model provider, Decimal или teacher approval.

## Проверки, ограничения и приёмка

Содержательные тесты покрывают повтор API/CLI, frozen hashes, expected stdout, отказ источника,
подменённые receipt/decision, чужой response для rehashed submission, incomplete pairs,
unsupported mode/rubric/schema, unknown≠zero, конфликт/failure isolation, чужой component
producer/scope/input_hash, stale decisions при том же submission, отсутствие teacher authority,
второй task/rubric, отключение компонента и отдельный публичный fake-only вызов.
Ruff/strict mypy, import boundaries и весь legacy v1/v2/v3 suite сохраняются.

Remaining: нет независимого teacher gold, настоящего checker/critic, автоматического
извлечения формул, level-changing reconciliation, настоящей normative rubric/O-01,
официального выпуска, web/DB/LMS или всех будущих capability routes. Trusted Python
components не sandbox: они отвечают за bounded I/O, ошибки программирования пробрасываются.
Компоненты должны быть independently reviewed перед реальным применением; compatible fake
не повышает достоверность модели. Утверждение paired replay — локальная согласованность,
не подпись провайдера; прежние L-U/C-U/атрибуция/компенсирующие ошибки остаются.

Это объединённый W10 engineering slice в одном PR. Критерии сквозного приёмочного review
проверяются в этом же PR, нового псевдоэтапа «построения фундамента» не создаётся.
Самопринятия/merge/Issue closure нет. Независимый reviewer должен повторить команды на
точном final SHA и принять/вернуть ADR-0006 и поставку. Финальные test/wheel/CI receipts — в PR.

Локально выполнены полный suite **110/110 PASS**, Ruff format/check, strict mypy (33 files),
pip check и docs checker. Negative control: временно возвращён baseline score после fake
conflict; тест действительно **FAIL** (6 вместо final null). Patch не сохранён. Точный
final-head clean wheel/CLI/API repeat и CI receipt приводятся в PR.
