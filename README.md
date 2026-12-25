# Caliberr

Caliberr предлагает предварительные оценки развёрнутых решений по вашей рубрике.
Модель выбирает уровни критериев и объясняет их, Caliberr проверяет формат и
считает баллы точно. Промежуточный анализ и изолированный Python с SymPy
доступны по конфигурации. Проверку итогов и публикацию оценок выполняет человек.

## Запуск за минуту

Нужны Python 3.12 и Linux или macOS. Выполните из checkout Caliberr.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install .
CALIBERR="$PWD/.venv/bin/caliberr"
DEMO="$(mktemp -d)"
cp -R examples/quickstart/. "$DEMO"
cd "$DEMO"
"$CALIBERR" run --config caliberr.json
```

Демонстрация использует заранее подготовленные ответы (**controlled**).
Ключ, сеть и Docker для неё не нужны. В выводе должны появиться две задачи
и четыре работы.

```text
Task / submission   Score       Status
residue / a         4/4         complete
residue / b         —/4         partial
slope / a           1.75/3.75   complete
slope / b           0/3.75      complete
```

## Свои входы

```text
caliberr.json
tasks/
  slope/
    task.json          условие и допустимые методы
    rubric.json        критерии, описания уровней и баллы
    solutions/         файлы .txt или .tex
    materials/         необязательные материалы .txt или .tex
  residue/
    task.json
    rubric.json
    solutions/
```

Скопируйте форматы [условия](examples/quickstart/tasks/slope/task.json) и
[рубрики](examples/quickstart/tasks/slope/rubric.json). Каждая папка внутри
`tasks` — одно задание. Имя решения без расширения становится его ID внутри
задания. ID критериев и уровней задаются в рубрике. Хэши и список файлов
Caliberr составляет сам. Баллы записываются строками, например `"1.25"`.

Для модели замените содержимое `caliberr.json` на конфигурацию вашего подключения.
Пример для нативного Gemini с выбранной моделью и уровнем рассуждения.

```json
{
  "provider": {
    "kind": "gemini",
    "model": "gemini-3.5-flash-lite",
    "reasoning_effort": "medium"
  },
  "strategy": "direct"
}
```

Передайте `GEMINI_API_KEY` через окружение и выполните
`caliberr run --config caliberr.json --allow-network`. Для `groq` используется
`GROQ_API_KEY`, для `openai` — `OPENAI_API_KEY`. У `openai-compatible` укажите
HTTPS `provider.endpoint`. У любого подключения можно указать
`provider.api_key_env` и `provider.endpoint`. Доступность модели, поддержка
настроек и стоимость зависят от вашего провайдера.

Стратегия `"tools"` подключает одну изолированную сессию Python на работу.
Настраиваемая последовательность стадий, независимые вызовы Python, B-check,
каталог инструментов и лимиты описаны в [конфигурации](docs/CONFIGURATION.md).

## Результаты

По умолчанию запуск создаёт новую папку `results/`. Файл `summary.json` содержит
таблицу и ссылки на отчёты. В `group-*/work-*/report.json` находятся решения по
критериям, баллы и объяснения. Там же сохраняются запросы и ответы, а в
инструментальном режиме — записи вычислений по стадиям. У неизвестного уровня
или технического отказа итог отсутствует. Явно выбранный нулевой уровень даёт 0.

Для отдельного запуска задайте другое поле `output` в конфиге. Существующий
выходной каталог защищён от перезаписи. Студенческий текст и материалы
передаются выбранному провайдеру. Используйте данные, на передачу которых
есть разрешение. [Изоляция и ограничения](docs/CONFIGURATION.md#инструменты).

Тот же путь доступен из Python.

```python
from pathlib import Path
from caliberr.project import run_project

result = run_project(Path("caliberr.json"), output_dir=Path("results-api"))
for work in result.works:
    print(work.task, work.submission, work.total, work.status)
```

[Разработка](docs/ENGINEERING.md) · [Сравнение конфигураций и архив исследований](experiments/README.md)
