# Caliberr

Caliberr — локальная CLI и Python-библиотека для предварительного оценивания
письменных решений по заданной рубрике. Модель предлагает уровни и объяснения,
Caliberr проверяет ответ и считает баллы с точной десятичной арифметикой.
Итог нужно проверить перед выставлением оценки.

## Установка

Из корня checkout на Linux или macOS с Python 3.12:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install .
```

## Оценить свои решения

Скопируйте готовую структуру входов в отдельный проект, например в соседний
каталог. Выполняйте дальнейшие команды в той же активированной среде.

```bash
mkdir ../my-grading
cp -R examples/quickstart/tasks ../my-grading/
cd ../my-grading
```

В `tasks/<задание>/task.json` укажите ID и версию задания, условие и допустимые
методы. В `rubric.json` задайте ID и версию рубрики, устойчивые ID критериев и
уровней, описания и баллы. Баллы записываются строками, например `"1.25"`.
Замените примеры в `solutions/` своими файлами `.txt` или `.tex`. Имя файла
без расширения становится ID работы в пределах задания. Caliberr сам находит
файлы и создаёт служебные хэши. [Форматы и пример](docs/CONFIGURATION.md)

Создайте `caliberr.json`. Выберите модель, доступную на вашем аккаунте.
Минимальный конфиг задаёт только `provider.kind` и `provider.model`.
Здесь дополнительно указаны стратегия по умолчанию и каталог результата.

```bash
cat > caliberr.json <<'JSON'
{
  "provider": {"kind": "gemini", "model": "gemini-3.5-flash-lite"},
  "strategy": "direct",
  "output": "results"
}
JSON
```

Введите ключ Gemini без отображения в терминале и запустите оценивание:

```bash
printf 'Gemini API key: '
IFS= read -rs GEMINI_API_KEY
printf '\n'
export GEMINI_API_KEY
caliberr run --config caliberr.json --allow-network
```

Для Groq и OpenAI укажите `kind: "groq"` или `kind: "openai"` и используйте
`GROQ_API_KEY` или `OPENAI_API_KEY`. Перед передачей работ убедитесь, что у вас
есть разрешение на их обработку выбранным провайдером.

В терминале появится таблица, например `slope / a    1.75/3.75    complete`.
`results/summary.json` содержит ссылки на подробные отчёты с уровнями, баллами
и пояснениями. При `partial` или `technical_failure` общего балла нет
(`null`). Явный нулевой уровень даёт 0. Для нового запуска укажите
`"output": "results-02"` в конфиге. Существующий каталог защищён от перезаписи.

## Инструменты и Python API

Для `direct` Docker не требуется. Чтобы модель могла выполнять вычисления,
[соберите образ из checkout](docs/CONFIGURATION.md#инструменты), укажите его ID
в `sandbox_image` и установите `"strategy": "tools"`. По умолчанию Python
сохраняет состояние внутри одной работы.

```python
from pathlib import Path
from caliberr.project import run_project

result = run_project(Path("caliberr.json"), allow_network=True, output_dir=Path("results-api"))
```

[Офлайн-пример без ключа](examples/quickstart/README.md) ·
[Расширенная конфигурация](docs/CONFIGURATION.md) ·
[Архитектура](docs/ARCHITECTURE.md) · [Разработка](docs/ENGINEERING.md)
