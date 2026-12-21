# Caliberr

**Независимый движок критериальной проверки развёрнутых математических решений.** Первая область — математический анализ, включая ТФКП. Сейчас разрабатываем **headless engine (Python API + CLI)**; сайт и LMS позже и отдельно.

> W06: исполняемый **offline scripted контрактный срез** Python Core + CLI.
> Это ещё не математический оценщик: только synthetic draft, `score=null`, review обязателен.
> [Рабочая демонстрация и границы](examples/w06/README.md).
> W07+W08: [draft freeze и direct-model путь](examples/direct/README.md), schema v2.
> Выполнен ограниченный [Groq Free smoke](examples/direct/experiments/groq-2026-11-06/README.md);
> обнаружены ошибки модели. Предметная приёмка остаётся открытой.
> Живое выполнение — [GitHub Issues](https://github.com/mmmIlia/caliberr/issues) и PR.

> W09: [экспериментальные Decimal-баллы по явно выбранной synthetic demo-карте](examples/scoring/README.md).
> Это не teacher-approved или официальная оценка; legacy v1/v2 сохраняют score=null.

> W10: [офлайн сравнение и исполняемая композиция direct + optional fake](examples/foundation/README.md).
> Другая тестовая рубрика, конфликт/unknown/отказ, повторяемые API/CLI прогоны; не проверка математики.

## Что можно сделать прямо сейчас · практический старт

Это **библиотека и терминальные команды, не сайт**. В настоящий момент работает одна
стратегия `direct LLM`, отдельный **только демонстрационный** scorer и один опциональный
доверенный пост-анализатор (`compatible/conflict/unknown`). Ни один из них не удостоверяет
математическую истинность или преподавательскую оценку. Сборка использует **Python 3.12**.

После установки `.venv` по инструкциям ниже можно получить готовый отчёт из **исторической**
записи модели (без API-ключа и без сети):

```bash
.venv/bin/caliberr evaluate --demo-scoring \
  --input examples/direct/experiments/groq-closeout-2026-11-06/API-correct/request.json \
  --replay-response examples/direct/experiments/groq-closeout-2026-11-06/API-correct/provider_response.bin
```

Этот пример возвращает тестовое предложение **6/6** и пояснения. Для нового решения на
том же задании сначала создайте собственный JSON-запрос с новым `submission.id/text/hash`;
студенческий hash можно пересчитать через `caliberr.codec.hash_json` от
`{"id": id, "format": "text", "text": text}` (см.
[подготовку новых синтетических запросов](examples/direct/prepare.py)).
После этого нужен **настоящий** вызов разрешённой модели, не replay чужой записи:

```bash
.venv/bin/caliberr evaluate --demo-scoring --input new-request.json \
  --endpoint https://api.groq.com/openai/v1/chat/completions \
  --provider-id groq-free --api-key-env GROQ_API_KEY --allow-network
```

Ключ `GROQ_API_KEY` должен находиться в окружении. Это новый сетевой вызов; не передавайте
реальные студенческие работы без соответствующих разрешений. `--demo-scoring` в CLI
разрешает **только фиксированную рубрику limit-demo**, а не произвольные пользовательские
баллы. Для другого задания создайте `AssessmentBundle` через `freeze_bundle`, а
тестовую `DemoRubric` предоставьте из **доверенного** Python-кода; действующий пример
со второй задачей — [series_demo_bundle / series_demo_rubric](caliberr/demo.py).
Прямой `evaluate` без доверенного scorer возвращает решения по критериям, но не баллы.

Для связки direct + optional-stage используйте Python API `evaluate_combined(...,
component=...)` и [пример на двух заданиях](examples/foundation/api_demo.py). Для
ограниченного **офлайн** сравнения замороженных A/B-настроек, а не сравнения качества по
экспертной разметке:

```bash
.venv/bin/caliberr-compare --manifest examples/foundation/manifest.json
```

**Нет:** сайта, авторизации, базы, автоматической загрузки произвольной преподавательской
рубрики, официального выпуска оценок, общего batch API, выделенной структуры для методичек,
настоящих математических checker/critic или универсального оркестратора. Несколько работ
можно обработать **внешним циклом Python или shell**, создавая отдельный запрос и новый
`ModelEvaluator` для каждого запуска; результаты сохраняет вызывающая программа или
явный `--record-dir`, не Core. Подробная граница применимости — в [PRODUCT](docs/PRODUCT.md)
и [архитектуре](docs/ARCHITECTURE.md).

Эксперимент Issue #32: [инструментальный Python/SymPy режим](examples/tools/README.md)
через `evaluate_tools` / `caliberr-tools`. Настоящие вычисления идут только в изолированном
Docker runtime; доступен воспроизводимый offline scripted цикл. Новые живые Groq-вызовы
не выполнялись, математическая надёжность и полный DoD не подтверждены.

Практический файловый вход Issue #34 — [`caliberr-files`](examples/files/README.md).
Манифест задаёт группы заданий, рубрики, материалы, решения и бюджет.
Адаптер сохраняет предварительные оценки, снимки контекста и индекс запуска.
В манифесте v2 доступен [локальный каталог внешних инструментов](examples/tool-catalog/README.md)
с выбором и конфигурацией по группе.

## Куда смотреть

| Вопрос | Документ |
| --- | --- |
| Что, зачем, в каком порядке? | **[План W01–W33](docs/ROADMAP.md)** — одно представление из [реестра](planning/work_items.json) |
| Цель и принятые решения? | [PRODUCT](docs/PRODUCT.md), [DECISIONS](docs/DECISIONS.md) |
| Как работает Frankenstein? | [ARCHITECTURE](docs/ARCHITECTURE.md), [C01–C20](docs/CAPABILITIES.md) |
| Как проверяем результат? | [REQUIREMENTS](docs/REQUIREMENTS.md), [ACCEPTANCE](docs/ACCEPTANCE.md), [ENGINEERING](docs/ENGINEERING.md) |
| Как работают агент и владелец? | [AGENTS](AGENTS.md), [OWNER PLAYBOOK](docs/OWNER_PLAYBOOK.md) |

Другие документы — справочники, которые читают **при необходимости конкретной задачи**, а не каждый раз.

## Локальная разработка и проверки (W04)

Нужен **Python 3.12** с `venv` и доступ к PyPI при установке. Из корня свежего checkout
(Linux/macOS; в Windows используйте `.venv\Scripts\python.exe`):

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pip install --no-build-isolation --no-deps -e .
.venv/bin/python -m pip check
.venv/bin/python -m ruff format --check .
.venv/bin/python -m ruff check .
.venv/bin/python -m mypy
.venv/bin/python tools/check_repo.py
.venv/bin/python -m unittest discover -s tests -v
```

Эти же команды выполняет GitHub CI на PR. Для форматирования: `.venv/bin/python -m ruff format .`.
Проверяются инструменты, документы, Core-контракты, API/CLI parity и offline failure/authority
границы. **Математическая надёжность и нормативное оценивание не проверяются.**
Активные проверки, ограничения и условия подключения Core-тестов — в
[ENGINEERING](docs/ENGINEERING.md#executable-gates-w04); выбор инструментов — в
[ADR-0002](adr/0002-python-quality-harness.md).

Core формирует `GradingProposal`, не официальную оценку. Преподавательская рубрика нормативна; неизвестное/неподдерживаемое не означает ошибку студента. Старый Caliber не является базой исходного кода.

```bash
.venv/bin/caliberr evaluate --input examples/w06/request.json
```
