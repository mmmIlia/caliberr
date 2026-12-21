# Файловый запуск предварительного оценивания · Issue #34

Установите wheel Caliberr по инструкции из [README](../../README.md).
Из корня репозитория запустите пример с двумя заданиями и четырьмя работами.
`pwd -P` нужен, если временный каталог находится под системным symlink.

```bash
caliberr_example=$(mktemp -d)
caliberr_example=$(cd "$caliberr_example" && pwd -P)
caliberr-files --manifest examples/files/manifest.json \
  --provider-id controlled --controlled examples/files/controlled.json \
  --output-dir "$caliberr_example/direct"
```

Ответы в `controlled.json` написаны вручную и имеют происхождение
`injected/unverified`. Они содержат только решения по уровням.
Проверку, привязку к рубрике и подсчёт выполняет тот же код, что и при работе
с настоящим провайдером.

| Задание | Работа | Предварительный итог | Статус |
| --- | --- | --- | --- |
| slope | a.txt | 1.25 + 0.5 = 1.75 из 3.75 | complete |
| slope | b.tex | 0 из 3.75 по явным нулевым уровням | complete |
| residue | a.txt | 4 из 4 | complete |
| residue | b.tex | total=null, за полюс 1, вычет неизвестен | partial |

Эти уровни выбраны для проверки контракта и арифметики. Они не измеряют качество
LLM или педагогическую обоснованность оценивания.

Чтобы увидеть инструментальный обмен, соберите существующий изолированный образ
по [инструкции W32](../tools/README.md). Подставьте его полный неизменяемый ID.

```bash
caliberr-files --manifest examples/files/manifest-python.json \
  --provider-id controlled --controlled examples/files/controlled-python.json \
  --sandbox-image "$CALIBERR_SANDBOX_IMAGE" --output-dir "$caliberr_example/python"
```

В `group-01/work-01` первый ответ запрашивает `python_execute`, а второй
запрос содержит `role=tool`, ID `check` и `stdout="12\n"`. Это реальный
результат SymPy для `d(x³)/dx` при `x=2`. Математические объяснения из controlled
ответов не проверяются автоматически.

Типизированный API вызывает тот же файловый адаптер.

```python
import json
from pathlib import Path

from caliberr.file_batch import run_file_batch
from caliberr.tools_cli import ScriptedDialogue

examples = Path("examples/files")
data = json.loads((examples / "controlled.json").read_bytes())
replies = {
    (row["task_id"], row["submission_id"]): tuple(
        reply.encode("utf-8") for reply in row["responses"]
    )
    for row in data["dialogues"]
}

def provider_for(task_id: str, submission_id: str) -> ScriptedDialogue:
    return ScriptedDialogue("controlled", replies[task_id, submission_id])

index = run_file_batch(
    examples / "manifest.json", Path.cwd() / "new-results", provider_factory=provider_for
)
```

## Вход и ограничения

- `manifest.json` версии 1 задаёт режим, настройки модели, тайм-аут, суммарные пределы
  и упорядоченные группы. Выбор провайдера и Docker-образа находится у вызывающей стороны.
  Для `direct` задайте `tool_budget: null`. Для `python-assisted` используйте поля из
  `manifest-python.json` и передайте неизменяемый ID Docker-образа.
- Группа содержит пути `task`, `rubric`, список `materials` (пустой допустим)
  и `solutions`. Задание содержит `id/version/condition/method_policy`.
  Рубрика содержит `id/version/criteria`, критерий содержит `id/description/max_points/levels`,
  уровень содержит `id/description/points`. Баллы и максимумы — неотрицательные строки
  фиксированной десятичной записи, например `"1.25"` или `"2"`.
- Решения можно перечислить в желаемом порядке или указать `{"directory":"..."}`.
  Директория читается без рекурсии, имена `.txt` и `.tex` сортируются по строковому
  порядку Python. ID решения — имя без расширения. Внутри группы оно уникально.
  ID заданий уникальны в запуске. Совпадающие имена работ в разных группах допустимы.
- Входные ссылки относительны к манифесту. Абсолютные пути, symlink, `..`, специальные
  файлы и неподдерживаемые расширения отклоняются. Файлы читаются как UTF-8 без
  нормализации переносов строк. В разработке проверены POSIX/macOS и Linux CI.
- До 16 групп, 64 работ и 8 материалов на группу. Каждый входной файл до 64 КиБ.
  Пределы манифеста — до 512 вызовов и до 2 097 152 запрошенных выходных токенов.
  До исполнения адаптер считает консервативную сумму бюджетов всех работ, включая
  нечитабельные. Ограничения на фактический запрос и trace действуют в каждом оценщике.
  Тайм-аут или повреждение одного решения не отменяет остальные.
- Для внешнего сервиса предусмотрены `--endpoint` (HTTPS), `--allow-network` и
  `--api-key-env`. Живой запуск требует отдельно разрешённого бюджета. Ключ
  остаётся в окружении и не передаётся в манифест или Docker.

## Артефакты и ошибки

Директория результата должна быть новой, а её родитель должен существовать.
`manifest.json` хранит настройки, `index.json` связывает каждую работу с контекстом
и отчётом. Номера каталогов не зависят от пользовательских имён. `context.json`
содержит единожды подготовленные условие, рубрику, баллы, материалы и hash.
`work-NN/request.json` хранит запрос оценщика, `report.json` — результат.
Для фактических обменов записываются тела запросов и доступных ответов,
время, reported usage и хэши. Неизвестные значения — `null`.
Большой ответ, превышающий лимит записи, представлен хэшем. События инструментов
доступны в результате v5. Заголовки авторизации не сохраняются.

Статусы работы — `complete`, `partial`, `technical_failure`, `input_rejected`.
Индекс обновляется атомарной заменой после каждого отчёта. При непредвиденном
исключении он остаётся в `running` с уже записанными результатами.
CLI возвращает 0 для завершённого запуска с полными или частичными предложениями,
3 при наличии отказов по работам и 2 для ошибки входа или сохранения.
Один запуск не перезаписывает директорию другого. Обработка последовательная,
снимки переиспользуются локально. Материалы передаются в каждом диалоге, поэтому
экономия токенов и провайдерский cache не предполагаются.
