# Caliberr

**Независимый движок критериальной проверки развёрнутых математических решений.** Первая область — математический анализ, включая ТФКП. Сейчас разрабатываем **headless engine (Python API + CLI)**; сайт и LMS позже и отдельно.

> Новый Grading Engine пока **не реализован**. Живое выполнение — [GitHub Issues](https://github.com/mmmIlia/caliberr/issues) и PR, не даты в документах.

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
.venv/bin/python -m pip check
.venv/bin/python -m ruff format --check .
.venv/bin/python -m ruff check .
.venv/bin/python -m mypy
.venv/bin/python tools/check_repo.py
.venv/bin/python -m unittest discover -s tests -v
```

Эти же команды выполняет GitHub CI на PR. Для форматирования: `.venv/bin/python -m ruff format .`.
**Сейчас проверяются только Python-инструменты и целостность документов, не математический движок.**
Активные проверки, ограничения и условия подключения Core-тестов — в
[ENGINEERING](docs/ENGINEERING.md#executable-gates-w04); выбор инструментов — в
[ADR-0002](adr/0002-python-quality-harness.md).

Core формирует `GradingProposal`, не официальную оценку. Преподавательская рубрика нормативна; неизвестное/неподдерживаемое не означает ошибку студента. Старый Caliber не является базой исходного кода.
