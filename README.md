# caliberr

**Независимая модульная система проверки письменных математических решений.** Первый предмет — математический анализ, включая ТФКП. Старый код Caliber, исторические инструкции и студенческие данные не перенесены.

> **Статус на 05.11.2026: документация подготовлена к приёмке; код продукта НЕ написан.** Это предложенные требования, а не доказательство точности проверки. Для первого задания на реализацию нужно утвердить границы и AC.

## С чего начать — четыре ссылки вместо чтения двадцати документов

| Вопрос | Источник |
| --- | --- |
| **Что уже сделали и что дальше?** | [Единый план на русском](docs/ROADMAP.md), генерируется из [`planning/work_items.json`](planning/work_items.json) |
| **Что строим и почему?** | [Продукт](docs/PRODUCT.md), [принятые/открытые решения](docs/DECISIONS.md) |
| **Как должна работать система?** | [Архитектура и контракты](docs/ARCHITECTURE.md), [FR/NFR](docs/REQUIREMENTS.md) |
| **Как Codex разрабатывает и доказывает качество?** | [AGENTS.md](AGENTS.md), [процесс/DoR/DoD](docs/ENGINEERING.md), [приёмочные тесты](docs/ACCEPTANCE.md) |

**Для управления без чтения технических деталей:** [руководство владельца на русском](docs/OWNER_PLAYBOOK.md).

**Дополнительно, по необходимости:** [C01–C20 capabilities](docs/CAPABILITIES.md), [experimental science](docs/EVALUATION.md), [security](docs/SECURITY.md), [UX](docs/UX.md), [glossary](docs/GLOSSARY.md), [source provenance](docs/SOURCES.md). Не нужно читать всё перед каждой задачей.

## Следующее действие

**Начало W01 — приёмка основы**: подтвердить границы и политику учебных примеров в [решениях](docs/DECISIONS.md). Затем **W02** — первые три демонстрационных задания (интеграл, предел/производная, контур ТФКП), **W03** — контракты ядра. Не начинать со случайного математического checker.

## Прогресс — один источник очередности

`planning/work_items.json` records **planned work and completion evidence**, not claims of completed code. It generates [`docs/ROADMAP.md`](docs/ROADMAP.md). When published on GitHub, each in-progress item must link an Issue, PR and executable acceptance evidence. If these disagree, an implementation is **not Done**. Never infer progress from a past chat message.

## Проверить документацию

```bash
python3 tools/check_repo.py
python3 -m unittest discover -s tests -v
```

The above checks validate documentary integrity, **not the application**, which does not yet exist. See [Engineering](docs/ENGINEERING.md) for stronger mandatory gates once code is added.

## GitHub — актуальное состояние

**[mmmIlia/caliberr](https://github.com/mmmIlia/caliberr)** — созданный независимый приватный репозиторий. Исходники проектной основы опубликованы на ветке `main`. [Issues W01–W05](https://github.com/mmmIlia/caliberr/issues) заведены; живая готовность — только по их статусам, PR и проверкам.

```bash
git clone git@github.com:mmmIlia/caliberr.git
cd caliberr
python3 tools/check_repo.py
python3 -m unittest discover -s tests -v
```

Голые документальные проверки **не удостоверяют** интеллектуальный Core. Защита `main`, независимые review и дополнительные проверки приложения требуют отдельной настройки/проверки в GitHub.

## Product boundary

The core produces a **grading proposal**, not an automatically published official grade. The teacher approves the early product workflow. Future hybrid/auto release requires separate measured risk and institution approval. Unsupported math is not scored as incorrect. Core is headless; site/LMS are adapters.

## Настройки GitHub после публикации (ручной шаг владельца)

Защитить `main`: запрет прямых push/force-push, требовать PR, минимум одно независимое review и обязательную проверку `Repository foundation checks`. Для будущего приложения добавить секрет-сканер, зависимостные проверки и тесты непосредственно с первым кодом. Открытие приватного GitHub repo не означает, что все эти настройки автоматически включены.
