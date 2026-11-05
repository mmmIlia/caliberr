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

## Проверить пока ещё документальную основу

```bash
python3 tools/check_repo.py
python3 -m unittest discover -s tests -v
```

**Это не проверки математического движка.** С первой реализацией появятся типизация, линтеры, юнит-, контрактные, негативные математические тесты и соответствующие CI-команды.

Core формирует `GradingProposal`, не официальную оценку. Преподавательская рубрика нормативна; неизвестное/неподдерживаемое не означает ошибку студента. Старый Caliber не является базой исходного кода.
