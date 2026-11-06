# PR #20 · установленный experimental baseline, 6 ноября 2026

[Issue #19](https://github.com/mmmIlia/caliberr/issues/19),
[owner closeout](https://github.com/mmmIlia/caliberr/pull/20#issuecomment-6686680382).
Это завершение технической поставки W07/W08 для независимой проверки, **не готовая R1**.
Новых промптов, checker, оркестрации, scoring или исправления цитат нет.

## Что существует в продукте и что добавляет PR

Main c5668ca имеет W06 offline scripted Core/CLI. PR #20 добавляет draft freeze,
v2 model plan/trace, настоящий direct evaluator, HTTP adapter и выбранный experimental
`direct-2-no-spans`. Интегратор получает JSON с criterion_id, предложенным level_id,
математическим rationale, unresolved_reason, версиями/hash/trace, review и score=null.
Это то, что можно показать преподавателю сейчас: **модельное предложение**, не проверенная
оценка и не интерфейс сайта. Уровни только из рубрики, баллы W09 ещё не реализованы.

| Компонент | Реальная обязанность и заменяемость |
| --- | --- |
| models / codec / freeze | Immutable domain values, строгие IDs/levels/JSON/Unicode/hash, synthetic draft без approval |
| core.evaluate / DirectEvaluator | Одна стратегия за вызов; доверенный evaluator можно внедрить через типизированный порт |
| ModelEvaluator / TextProvider | Prompt → один provider response → строгий candidate; provider можно заменить внедрением |
| ChatCompletionsProvider / _http | Конкретный HTTP adapter без SDK, bounded isolated worker, opt-in сети, секрет вне request |
| CLI | Чтение/запись JSON и вызов того же Core/evaluator; не второй оценщик |

Plan сейчас только direct, checks всегда пусты, score всегда null. Нет общего соединителя
checker/critic/scorer или типизированного математического claim API. Свободный rationale
нельзя напрямую считать авторитетной формулой для checker. Это временный baseline,
не конечная архитектура интеллектуального движка; цель независимых заменяемых механизмов
сохранена в PRODUCT/ARCHITECTURE без преждевременной реализации.

## Реальная демонстрация установленного пакета

Новый вход, отсутствовавший в предыдущих 22 записях:

**Условие:** lim x→0 (√(4+x)−2)/x, вещественный неотрицательный корень,
D=[−4,∞)\{0}, двусторонний предел, свободный метод.
Синтетическая неутверждённая рубрика L-P/L-T/L-C, уровни 0/1/2, points=null.
Полный condition/rubric/plan и исходные тексты — [inputs](inputs/correct.json).

| Вход | Реальный output установленного пакета |
| --- | --- |
| «Для x∈D рационализирую: … =1/(√(4+x)+2). Знаменатель стремится к 4, поэтому двусторонний предел 1/4.» | API: 2/2/2, правильное преобразование и предел 1/4. CLI: 1/2/2, спорное требование отдельно объяснить знаменатель/стороны. |
| «При x>0 имеем √(4+x)=2+√x. Поэтому дробь равна 1/√x, предел +∞.» | CLI: 0/0/0; rationale «key algebraic step … is false», правильный итог 1/4 вместо +∞. |
| «При копировании пропали скобки числителя; осталось: lim x→0: √(4+x)−2/x = 1/4.» | CLI: 0/0/0, unresolved_reason=null по всем критериям. Копирование со скобками проигнорировано; для зависящего от разбора вывода L-C ожидаемого unresolved нет. Это негативный результат, не успешная приёмка неоднозначности. |

Математический oracle автора: рационализация даёт 1/(√(4+x)+2)→1/4.
При x=1 ложное тождество потребовало бы √5=3. При потерянных скобках возможны исходная
дробь с пределом 1/4 и √(4+x)−2/x, справа →−∞, слева →+∞. Нельзя определить намерение.

**4 новых live calls**, первый через Python API, следующие три через установленный CLI.
Normal wheel code a6fe7d9, новый venv, cwd=/private/tmp, импорт из site-packages:
[environment receipt](environment.json). Продуктовый код этой closeout-итерацией не менялся.
Endpoint Groq, `openai/gpt-oss-120b`, direct-2-no-spans, timeout=60000ms,
output cap=4096, input cap=65536 bytes; интервал 61s, retries=0, paid fallback отсутствует.
Только синтетика. Free подтверждён владельцем, billing console/списания независимо не проверены.
Разрешение на ранее переданный ключ сохраняется из прямого указания владельца; ключ только
в памяти/приватном окружении/worker stdin, не в repo/records/argv. Raw файлы проверены перед публикацией.

[Наблюдения](observations.json). Каждая API-/CLI-directory содержит точный request,
provider_request, оригинальные provider_response.bin с usage/model/fingerprint/created,
Core result; CLI также stderr и exit receipt. HTTP успех — 2xx, точный код adapter не экспортирует.

API-correct и CLI-correct имеют побайтно одинаковый provider_request. **Live outputs различаются**:
это два модельных ответа без фиксированного seed, не доказательство разницы API/CLI.
Fake API/CLI parity детерминированно проверяется отдельно, raw replay подтверждает общий путь.
API rationale приписал студенту явное замечание о положительности знаменателя, которого
дословно нет: математически верное условие не разрешает выдумывать достижение студента.

## Воспроизведение (новые live calls требуют действующего разрешения)

Из checkout, после обычной установки dev tools, с приватным GROQ_API_KEY во внешнем окружении:

```bash
export CALIBERR_DEMO_REPO="$PWD"
export CALIBERR_DEMO_ROOT="$(mktemp -d)"
.venv/bin/python -m pip wheel --no-build-isolation --no-deps . --wheel-dir "$CALIBERR_DEMO_ROOT/wheels"
python3.12 -m venv "$CALIBERR_DEMO_ROOT/env"
"$CALIBERR_DEMO_ROOT/env/bin/python" -m pip install --no-index --no-deps "$CALIBERR_DEMO_ROOT/wheels/caliberr-0.2.0-py3-none-any.whl"
cd "$CALIBERR_DEMO_ROOT"
"$CALIBERR_DEMO_ROOT/env/bin/python" -I -c 'import caliberr; print(caliberr.__file__)'
"$CALIBERR_DEMO_ROOT/env/bin/caliberr" evaluate \
  --input "$CALIBERR_DEMO_REPO/examples/direct/experiments/groq-closeout-2026-11-06/inputs/correct.json" \
  --endpoint https://api.groq.com/openai/v1/chat/completions --provider-id groq-free \
  --api-key-env GROQ_API_KEY --allow-network --record-dir "$CALIBERR_DEMO_ROOT/new-correct"
```

Для wrong/ambiguous заменить input и создать **новый** record-dir. Не повторять вызовы
автоматически; новый output может отличаться. Никаких символьных координат вводить не нужно.
Python API в том же установленном venv (это новый live call):

```python
import os
from pathlib import Path
from caliberr import decode_request, encode_json, evaluate
from caliberr.direct import ChatCompletionsProvider, ModelEvaluator
from caliberr.models import EvaluationRequest, ModelPlan

source = Path(os.environ["CALIBERR_DEMO_REPO"]) / "examples/direct/experiments/groq-closeout-2026-11-06/inputs/correct.json"
request = decode_request(source.read_text(encoding="utf-8"))
assert isinstance(request, EvaluationRequest) and isinstance(request.plan, ModelPlan)
port = ChatCompletionsProvider("groq-free", "https://api.groq.com/openai/v1/chat/completions",
                               os.environ["GROQ_API_KEY"], allow_network=True)
print(encode_json(evaluate(request, evaluator=ModelEvaluator(request.plan.model, port))))
```

Офлайн-проверка без ключа/модели: `python -m unittest discover -s tests -v`.
`test_installed_closeout_recordings_and_injected_bad_candidates` точно воспроизводит четыре
сохранённых результата, затем намеренно подменяет criterion_id, level_id и UTF-8 response.
Все три controlled/fake мутации дают malformed_reply/technical_failure, null levels/score,
без выдуманного математического check. Это **не** три дополнительных live вызова.
Старые 7+15 outputs и API/CLI localhost parity также реально проверяются suite.

## Нормативный diff и смысл технической приёмки

- P-03: точный original/hash и сохранение имеющихся spans остаются; citations необязательны
  только для experimental baseline, отсутствие refs явно сообщается.
- R1-AC03/строка L-A1/описание Direct: decisions/rationale допустимы без spans в этом scope;
  unknown/ошибки не объявляются успехом и не превращаются в балл 0.
- ADR-0003: только датированный scope-note, v1 wire/hash/SourceAnchor validation неизменны.
  ADR-0004: исключение из owner decision отражено как текущий scope PR, статус ADR Proposed
  до независимой приёмки, не самовольный Accepted.
- PRODUCT/ARCHITECTURE: показано различие цели и реально реализованного single-stage пути.
  Доказательная атрибуция/апелляции и typed claims/scoped verification отложены.

Техническая приёмка может оценить этот **экспериментальный baseline**, не ожидая бесконечного
исправления математики. Ей нужны проверка финального diff/CI/demo и принятие нормативного
scope/ADR независимым reviewer/владельцем. Автор не принимает и не сливает собственный PR.

R1 не готова: остаются пропуск неоднозначности L-U/C-U, ложные утверждения/частичное
распознавание компенсации, выдуманная атрибуция H-C-boundary/H-L-loss и новых ответов,
нестабильные уровни. Все эти негативные результаты сохранены; причинного улучшения от
отключения цитат не доказано, формат и инструкции менялись совместно, выборка мала.
`execution=ok` — контрактный успех, `completeness=complete` — заполненные уровни, не истинность.

После принятия baseline следующая отдельная работа — W09 scoring vertical slice:
модельные level proposals → разрешённая явная карта → точный Decimal score через API/CLI,
с test-only доверенной synthetic рубрикой отдельно от настоящей teacher-approved/O-01.
Не выдавать synthetic authority за преподавательскую оценку, unknown/tool failure не обращать
в ноль. W09 здесь не начат; runner/независимые механизмы — последующие отдельные поставки.
Notion и статусы Issue не менялись; старые Caliber источники не импортировались.

Фактический usage четырёх новых вызовов: {'prompt_tokens': 4187, 'completion_tokens': 4070, 'total_tokens': 8257}.
