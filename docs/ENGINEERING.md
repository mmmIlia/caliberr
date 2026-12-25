# Разработка Caliberr

Проект использует Python 3.12 и стандартную библиотеку. SymPy выполняется
в изолированном Docker-образе. Публичный быстрый запуск описан в [README](../README.md).

Обычная последовательность — прочитать согласованную GitHub Issue, проверить
актуальные refs, реализовать цель с адресными проверками и открыть PR для
независимого review. GitHub Issues отражают статус работы. Границы полномочий
описаны в [OWNER_PLAYBOOK](OWNER_PLAYBOOK.md), принятые контракты — в [ADR](../adr/).

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pip install --no-build-isolation --no-deps -e .
.venv/bin/python -m ruff format --check .
.venv/bin/python -m ruff check .
.venv/bin/python -m mypy
docker build -t caliberr-python:dev sandbox
export CALIBERR_SANDBOX_IMAGE="$(docker image inspect caliberr-python:dev --format '{{.Id}}')"
.venv/bin/python -m unittest discover -s tests -v
```

CI также собирает sdist и wheel, устанавливает wheel в новое окружение,
выполняет публичный quickstart, интеграционные проверки и controlled-сравнение.
Тестовый HTTP-сервер слушает loopback. Живых обращений к моделям в CI нет.

## Границы реализации

- `project` преобразует пользовательский конфиг и каталоги в один нормализованный
  файловый план. `file_batch` исполняет работы независимо и атомарно обновляет индекс.
- `stages` формирует линейный маршрут и передаёт каждый обмен в `Dialogue`.
  Диалог управляет бюджетом, историей и инструментами. Core принимает только
  валидированного кандидата. `scoring` вычисляет баллы по рубрике через Decimal.
- OpenAI-compatible и Gemini используют один ограниченный HTTP worker.
  Gemini преобразует историю между форматами, сохраняя исходные части ответа.
  `provider_trace` пишет фактический обмен и исключает попадание ключа в следы.
- Скрипт сравнения — внешний клиент публичного API. Исследовательские планы и
  прежние команды доступны по ссылкам в [индексе архивов](../experiments/README.md).
