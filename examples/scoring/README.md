# W09 · решение → модельные уровни → экспериментальные Decimal-баллы

[Issue #23](https://github.com/mmmIlia/caliberr/issues/23),
[ADR-0005: точный новый output-контракт](../../adr/0005-synthetic-demo-scoring.md).
**Это proposed demo points, не преподавательская или официальная оценка.**

## Что работает и что изменилось

Main после PR #20 (`4081967`) возвращал объяснения/уровни и всегда score=null.
Теперь API `evaluate_scored` и CLI `evaluate --demo-scoring` вызывают тот же анализатор,
затем отдельный детерминированный mapper. Встроенная `limit-demo/1` карта L-P/L-T/L-C:
уровни 0/1/2 → 0/1/2 балла, максимум 2 за критерий. Максимальный итог 6.
Новый результат schema_version=3 содержит неизменный analysis v1/v2 и scoring report.
Legacy `evaluate` без opt-in по-прежнему возвращает старый JSON/score=null, исторические
bytes воспроизводятся. Пакет 0.3.0; legacy analysis core_version=0.2.0 сохранён, scorer
version=decimal-demo-1 отдельно. Новые checkers, critics, prompts или W10 runner не добавлены.

`scoring.criteria` содержит criterion_id/level_id/points/max_points; total и max_total —
канонические десятичные **строки**, без JSON float. Unresolved сохраняет points=null для
соответствующей строки и total=null/partial; это не subtotal. При technical_failure
scoring=null целиком. Analysis rationale и unresolved_reason не теряются.
Во всех случаях review=needs_review, official_release=false; внутри analysis score=null.

## Полномочия и заменяемые части

`limit_demo_rubric()` выбирается доверенным приложением, не request JSON, студентом или
моделью. Это один фиксированный packaged fixture с версией/хешем и binding к точному
bundle id/version/hash из PR20 closeout. Даже корректно re-hashed изменение condition/
points/version не получает authority этой карты. CLI не принимает путь к другой карте.
`--demo-scoring` разрешает только synthetic_test_only, не TEACHER_APPROVED.

API может явно внедрить иной `DemoRubric` из **доверенного test-only Python кода**;
валидация карты происходит до evaluator effects. Этот порт не sandbox и не удостоверение
преподавателя. JSON authority loader, реальная normative rubric/O-01 и teacher approval
service отсутствуют. Без demo_rubric API сохраняет scoring=null/no_demo_authority.
Реальная шкала не выбирается по самому student text или producer claims.

Core/direct/provider не меняют математику или баллы по prompt. Новый pure scoring module
импортирует только domain/codec/Core и stdlib; HTTP/I/O остаются в adapter. DirectEvaluator
и TextProvider заменяемы прежним способом. Scoring не требует сервера, БД или провайдера:
RecordedProvider позволяет применить ту же карту к сохранённым bytes без нового LLM call.
Это явный replay, CLI пишет `recorded replay (no model call)` в stderr; original model ID
в trace означает источник исторических bytes, не доказательство свежего сетевого запроса.
`--replay-response` несовместим с endpoint/allow-network.

## Установленный replay: 6/6, 5/6, 0/6 и неизвестное

Из checkout, с dev tools установленными по корневому README:

```bash
export CALIBERR_SCORE_REPO="$PWD"
export CALIBERR_SCORE_ROOT="$(mktemp -d)"
.venv/bin/python -m pip wheel --no-build-isolation --no-deps . --wheel-dir "$CALIBERR_SCORE_ROOT/wheels"
python3.12 -m venv "$CALIBERR_SCORE_ROOT/env"
"$CALIBERR_SCORE_ROOT/env/bin/python" -m pip install --no-index --no-deps "$CALIBERR_SCORE_ROOT/wheels/caliberr-0.3.0-py3-none-any.whl"
cd "$CALIBERR_SCORE_ROOT"
"$CALIBERR_SCORE_ROOT/env/bin/python" -I -c 'import caliberr; print(caliberr.__file__)'
"$CALIBERR_SCORE_ROOT/env/bin/caliberr" evaluate --demo-scoring \
  --input "$CALIBERR_SCORE_REPO/examples/direct/experiments/groq-closeout-2026-11-06/API-correct/request.json" \
  --replay-response "$CALIBERR_SCORE_REPO/examples/direct/experiments/groq-closeout-2026-11-06/API-correct/provider_response.bin"
```

Реально выполнены API и CLI из установленного wheel вне checkout; результаты **полностью
совпали** для четырёх исторических Groq replies и двух controlled responses.
[Полные результаты/разбивка/rationale/source/exit receipts](replay_results.json):

| Source / вход | Уровни | Начисление по критериям | Полный total / max |
| --- | --- | --- | --- |
| PR20 API-correct: рационализация √(4+x) | 2/2/2 | 2+2+2 | 6/6 |
| PR20 CLI-correct: тот же правильный текст и тот же prompt | 1/2/2 | 1+2+2 | 5/6 |
| PR20 CLI-wrong: ложное √(4+x)=2+√x | 0/0/0 | 0+0+0 | 0/6 |
| PR20 CLI-ambiguous: автор сообщает об утрате скобок | 0/0/0 | 0+0+0 | **0/6 — известный семантически ненадёжный вывод** |
| Controlled FAKE unknown | null/2/2 | null+2+2 | null/6, partial |
| Controlled damaged UTF-8 | technical_failure | начисления нет | scoring=null, CLI exit 3 |

Чтобы получить 5/6 или 0/6, в команде заменить API-correct на CLI-correct/CLI-wrong/
CLI-ambiguous **одновременно** для request и response. Для unknown использовать
API-correct/request.json и [controlled/unknown-fake-response.json](controlled/unknown-fake-response.json);
для malformed также выбрать `--unbound-replay-response` и [controlled/malformed.bin](controlled/malformed.bin). Это явно fake/повреждённые
bytes, не выданные за новые model outputs. Никакие ключи для replay не нужны.

Python API в том же установленном venv (без сети):

```python
import os
from pathlib import Path
from caliberr import decode_request, encode_json, evaluate_scored
from caliberr.demo import limit_demo_rubric
from caliberr.direct import ModelEvaluator
from caliberr.models import EvaluationRequest, ModelPlan
from caliberr.replay import RecordedProvider

folder = Path(os.environ["CALIBERR_SCORE_REPO"]) / "examples/direct/experiments/groq-closeout-2026-11-06/API-correct"
request = decode_request((folder / "request.json").read_text(encoding="utf-8"))
assert isinstance(request, EvaluationRequest) and isinstance(request.plan, ModelPlan)
port = RecordedProvider(request.plan.model.provider, folder / "provider_response.bin")
result = evaluate_scored(request, evaluator=ModelEvaluator(request.plan.model, port),
                         demo_rubric=limit_demo_rubric())
print(encode_json(result))
```

Scoring report ссылается на `limit-demo/1`, hash
`sha256:0c783ea4e9f4c0781233222abc94e59b9b8a13bdd2d339ff12e518f1caed5d9d`.
Analysis trace отдельно связывает request/model/prompt/raw response. Изменение карты меняет
её hash; это идентичность тестовой политики, не подпись/teacher approval.

## Один новый live smoke: вся цепочка из wheel

[Вход](experiments/groq-2026-11-06/input.json): та же замороженная задача предела
(√(4+x)−2)/x и та же demo rubric, **новый текст решения**:

> Пусть g(x)=√(4+x). Выражение — разностное отношение (g(x)−g(0))/x. g дифференцируема при x>−4, g′(0)=1/(2√4)=1/4, поэтому двусторонний предел 1/4.

Настоящий Groq/openai/gpt-oss-120b предложил 2/2/2. Mapper начислил по 2 за каждый критерий,
**total="6", max_total="6"**, authority=synthetic_test_only, review=needs_review,
official_release=false, checks=[]. [Исходные bytes и результат](experiments/groq-2026-11-06/live/result.json),
[receipt](experiments/groq-2026-11-06/receipt.json). CLI exit 0, elapsed 6242ms;
usage 1075 prompt + 1111 completion = **2186 tokens**. Один вызов, retries=0, paid fallback нет.
Timeout 60000ms, max_completion_tokens=4096, input cap=65536 bytes, prompt direct-2-no-spans
не менялся. API replay этого ответа затем даёт тот же полный scored result без сети.

Ключ использован только в приватном окружении/памяти/worker stdin, не в argv/records.
Free основан на подтверждении владельца; billing console/денежное списание независимо
не проверялись. Runtime installed path и wheel sha256 записаны в receipt. Live wheel собран
из W09 working tree до финального commit; финальный HEAD отдельно проверяется чистым wheel
и replay. После сборки live wheel уточнены CLI input-rejection/replay argument guards, valid
live path/scorer unchanged. Точный final SHA/CI/wheel gates — в PR.

Новый live вызов для повторения требует действующего разрешения/private GROQ_API_KEY:

```bash
"$CALIBERR_SCORE_ROOT/env/bin/caliberr" evaluate --demo-scoring \
  --input "$CALIBERR_SCORE_REPO/examples/scoring/experiments/groq-2026-11-06/input.json" \
  --endpoint https://api.groq.com/openai/v1/chat/completions --provider-id groq-free \
  --api-key-env GROQ_API_KEY --allow-network --record-dir "$CALIBERR_SCORE_ROOT/new-live"
```

Это новое обращение к модели, не гарантирует те же levels/total. В API для live заменить
RecordedProvider на ранее существующий ChatCompletionsProvider; mapper и Core те же.

## Ошибки модели не исчезли от начисления баллов

6/6 и 5/6 выше основаны на разных настоящих ответах **при побайтно одинаковом prompt**.
Детерминированный mapper воспроизводит разные totals; он не делает модель стабильнее.
На неоднозначном тексте 0/6 — плохое модельное предложение, поскольку зависящий от разбора
критерий должен оставаться unresolved. Это отличается от честного unknown и от tool failure.
Нельзя автоматически выпускать эти числа как преподавательскую оценку.

Независимый авторский математический разбор нового smoke: g′(0)=1/4 действительно даёт
двусторонний предел. В rationale модель ссылается также на independent rationalization check,
но **Caliberr никакой checker не запускал**. Такой текст не создаёт CheckResult.
Сохранены прежние негативные результаты: L-U/C-U, ложные endorsements, выдуманные student
steps, неполное распознавание компенсации. Точность не переизмерялась и не улучшилась сама
собой; нет gold, статистики, critic, CAS, причинного partial-credit или реального O-01.

## Проверки и границы принятия

`python -m unittest discover -s tests -v` проверяет полный Core→mapper и установленный CLI:
6/5/0, partial, no authority, bad hash/map/approval, unknown criterion/level, negative/over-max/
duplicate/version mutations, injection-as-data, timeout/HTTP/UTF-8 failures, API/CLI parity,
legacy v1/v2 replay, exact decimal strings. Local HTTP tests — только fake localhost.

Критический Decimal regression: при внешних precision=2/Emax=9 всё равно получается
`1000000000000000000000000000000.01`. При временной подмене exact_total на обычный Decimal
sum этот тест **реально завершился ERROR (Overflow)**. Patch не сохранён: отрицательный
контроль доказывает, что тест ловит зависимость от внешнего контекста, не только happy path.

ADR-0004 исправлен на Accepted **только для experimental v2 scope**, как предписывает #23;
новый output/authority контракт ADR-0005 остаётся Proposed для независимого review.
W09 предлагается этим PR, не самопринят. R1 не готова. После принятия следующий срез —
отдельная Ready W10 evaluation runner Issue; она здесь не создаётся/не реализуется.
Notion и Issue status не менялись; новый PR без self-merge. Официальное оценивание требует
настоящей преподавательской рубрики, доверенного loader/полномочий и независимой приёмки.

Локальные gates: Python 3.12.13, pip check, Ruff format/check, strict mypy (25 files),
docs checker, git diff --check и полный suite **87/87 PASS**; final-head wheel/CI receipt — в PR.

## Поправка целостности replay после независимого review

`--replay-response` / RecordedProvider теперь требуют три sidecar-файла одной записи:
provider_request.json, provider_response.bin (либо выбранное имя response), result.json.
Последний содержит старый v2 analysis либо v3 wrapper. Проверяются полное равенство
формируемого payload сохранённому и SHA-256 обоих byte streams по original model trace,
а также producer ID/kind. Несоответствие => adapter_error/technical_failure, scoring=null.
Отсутствующая/повреждённая запись не превращается автоматически в unbound replay.

Намеренные fake/controlled ответы: `--unbound-replay-response PATH` или
`UnboundRecordedProvider(id, response_path)` из caliberr.replay. Это те же строгие проверки
candidate/levels, но **без утверждения исходного pairing**. Числа для контрактных тестов
допустимы, с программным analysis_origin.kind=unbound_replay, binding=unverified.
Исторический matched replay имеет kind=recorded_replay, binding=matched; mismatch явно
передаётся как binding=mismatch. Обычная injection имеет injected/unverified, HTTP route —
live_transport/not_applicable (название маршрута не гарантирует успешный вызов).
При отказе до исполнения origin не утверждает matched. Metadata фиксируется на конкретный
вызов, не наследует статус предыдущего использования adapter.

Новая v3 добавляет analysis_origin, analysis_scope=pre_scoring_snapshot и stage_note:
analysis — неизменённый снимок **до начисления**, scoring — отдельный последующий synthetic
расчёт, если присутствует. Поэтому legacy фраза «no ... scoring ran» относится к analysis
stage, а не ко всему scored result. Никакой mathematical checker не запускался.
Старые v1/v2 и raw historical v3 files не переписаны; прежние v3 fields сохранены, новые
metadata добавлены в ещё Proposed ADR-0005. Старые replay_results.json — исторический receipt
первой итерации; для текущего контракта см. [до/после](replay_integrity/before_after.json).

Независимый контрпример воспроизведён на **установленном старом wheel 66b94fe**:
[правильно перехешированное другое решение](replay_integrity/cross_submission.json)
`2 + 2 = 5.` + ответ Groq для рационализации раньше давали 6/6 без source marker.
Теперь matched path: CLI exit 3, scoring=null, recorded_replay/mismatch.
Явный unbound path: 6/6, unbound_replay/unverified — подставленные test bytes, не проверка
нового решения моделью. Никакой новый Groq call в этой поправке не выполнялся.

Ограничение: проверка — **локальная согласованность записи**, не подпись провайдера.
Тот, кто согласованно подменит request, response и receipt, может подделать запись.
Математическая правильность и подлинность удалённой генерации хешами не доказываются.
Trusted Python injection также не sandbox. Эти границы не повышают scoring до официальной оценки.

Проверки поправки: локально **96/96 tests PASS**, Ruff, strict mypy (27 files), pip check и
docs checker. Отрицательный контроль временно заменил bound complete на старое unbound
чтение: тест чужого решения **FAIL** (неожиданное 6/6 вместо scoring=null); patch не сохранён.
Final-head wheel/CI evidence — в PR #24. Для параллельных запусков создавать отдельные
provider/evaluator экземпляры: адаптеры хранят snapshot последнего исполнения; общего
concurrency-механизма в этом срезе нет.

CLI unbound replay requires --demo-scoring so v3 JSON always exposes its unverified origin;
legacy v1/v2 JSON is unchanged. For legacy API calls, ModelEvaluator.origin exposes provenance
programmatically without changing the historical analysis.

Receipts with an explicit unbound/injected origin cannot be promoted to matched by replaying
the newly recorded files. Only known live-transport or already matched origin is eligible;
legacy v2/v3 receipts without the new field remain supported, not cryptographically authenticated.
