# Инструментальный анализ · Issue #32 · offline technical experiment

**Абсолютно:** есть устанавливаемый headless движок с direct и новым ограниченным
модельным tool-loop, отдельным Decimal scorer. Нет доказанной математической надёжности,
teacher rubric loader/официальных оценок, production sandbox или полной R1-приёмки.
**Относительно main `480cf2b`:** direct отвергал tool_calls; теперь новая стратегия принимает
их, действительно исполняет Python/SymPy изолированно, возвращает role=tool и валидирует
final по прежней рубрике. Direct-1/direct-2 и v1–v4 сохранены.

Ниже описан первоначальный offline-прогон. Его модельные ответы scripted, вычисления
в Docker настоящие. Отдельно воспроизведён живой Groq tool round-trip по I-W2 с
диагностической инструкцией и `tool_choice=auto`. См. [отчёт AC03, исходные
запросы и ответы](experiments/groq-ac03-2026-12-08/README.md).

## Воспроизведение установленного пакета

Требуются Python 3.12 и работающий Linux Docker daemon (на macOS Docker Desktop VM).
Никаких fallback на host Python. Подготовка trusted образа использует сеть для фиксированных
пакетов, **исполнение модельного кода — без сети**. Из корня checkout:

```bash
docker build -t caliberr-python:w32 sandbox
# Скопировать ID из вывода следующей команды; он зависит от платформы/сборки.
docker image inspect caliberr-python:w32 --format '{{.Id}}'
.venv/bin/python -m pip wheel --no-build-isolation --no-deps --wheel-dir /tmp/caliberr-wheelhouse .
python3.12 -m venv /tmp/caliberr-installed
/tmp/caliberr-installed/bin/python -m pip install --no-deps /tmp/caliberr-wheelhouse/caliberr-0.5.0-py3-none-any.whl
```

Задать `CALIBERR_SANDBOX_IMAGE` **полным sha256 ID своего образа**, затем из `/tmp`:

```bash
/tmp/caliberr-installed/bin/caliberr-tools \
  --input /Users/ilatiunov/Jobs/caliberr/examples/tools/cases/I-W2/request.json \
  --scripted-dialogue /Users/ilatiunov/Jobs/caliberr/examples/tools/cases/I-W2/dialogue.json \
  --sandbox-image "$CALIBERR_SANDBOX_IMAGE"
```

Пути к checkout здесь конкретные локальные; в другом checkout замените корень.
`caliberr-tools` — новый entry point, не изменение старого `caliberr evaluate`.
Без инструментов: в v5 request выставить `tools_enabled=false` и передать scripted fixture
с одним final response (последний элемент dialogue.json). Sandbox тогда не нужен и не вызывается.
CLI ошибки входа — 2, технический отказ — 3, успех выдачи гипотезы — 0, program bug — 1.
`--demo-scoring` разрешает только старую встроенную synthetic limit-demo карту (пример L-A1).
`--record-dir` создаёт новый каталог с точным request/result, не перезаписывает старый.

Python API использует тот же путь:

```python
import json
from pathlib import Path
from caliberr.python_tool import PythonTool
from caliberr.tool_analysis import decode_tool_request, evaluate_tools
from caliberr.tools_cli import ScriptedDialogue

case = Path('/Users/ilatiunov/Jobs/caliberr/examples/tools/cases/I-W2')
request = decode_tool_request((case / 'request.json').read_text())
responses = json.loads((case / 'dialogue.json').read_text())['responses']
provider = ScriptedDialogue(request.request.plan.model.provider,
                            tuple(s.encode('utf-8') for s in responses))
result = evaluate_tools(request, provider=provider,
                        tools=(PythonTool('sha256:FULL_LOCAL_IMAGE_ID'),))
# result.tools[0].result.stdout == '2/3 1/3\n0\n'
# result.analysis.analysis.proposal.decisions -> I-D=2, I-M=0, I-V=2
# result.mathematical_verification == 'not_established'
```

Для разрешённого будущего live запуска вместо ScriptedDialogue инжектируется существующий
ChatCompletionsProvider; CLI имеет явные `--endpoint/--allow-network/--api-key-env`.
Ключ только из приватного окружения, не из request/argv/образа. Это техническая возможность,
**не разрешение на вызов**. Промпт `tool-assisted-1` фиксирован; old direct prompts не изменены.

Полная устанавливаемая демонстрация, включая API/CLI parity и три offline arms:

```bash
/tmp/caliberr-installed/bin/python -I /Users/ilatiunov/Jobs/caliberr/examples/tools/run_demo.py \
  --sandbox-image "$CALIBERR_SANDBOX_IMAGE" --output /tmp/caliberr-tool-demo
```

Она сохраняет все enabled/disabled/CLI и доступные matched historical direct результаты.
[Сводка фактического локального wheel-прогона](evidence/summary.json), полные traces
[I-W2](evidence/I-W2.json), [C-W2](evidence/C-W2.json),
[ошибочная транскрипция](evidence/transcription.json). Остальные воспроизводятся из cases;
CI сохраняет полный demo как artifact. Результаты содержат elapsed и потому побайтово
не обязаны совпадать; сравниваются source, decisions, scoring, stdout и статусы.

## Исправления независимого review · последовательные вызовы и trace

Исходный проверенный HEAD `6f6976c` имел два дефекта. Новые регрессии отдельно запущены
против установленного старого wheel: adapter bytes сверены с git blob этого HEAD.
Sequential-tool test упал на всех 7 вариантах usage с `dialogue_budget`; trace test упал
на существенном утверждении `executor.count == 0` (фактически 1). На исправленной версии
оба сценария проходят. Это не только проверка наличия failure.

Консервативное резервирование сохранено, но запрашиваемый максимум теперь распределён
между оставшимися раундами: min(model ceiling, remaining total, max(1, remaining total //
remaining rounds)). При total=8192, max_rounds=4, model ceiling=4096 каждый обмен получает
до 2048. **Usage не возвращает резерв**; absent/zero/negative/bool/string/float metadata
не позволяет увеличить расходы. Reported valid integer выше allowance завершает run.
Если нужно четыре ответа до 4096, caller явно задаёт total=16384. Это предел output-token
запросов, не финансовая гарантия billing и не адаптивный выбор сложности. Очень малый total
может исчерпаться раньше max_rounds. Tool не исполняется, если следующего обмена уже не будет.

Новая fixture [I-W2-sequential](cases/I-W2-sequential/) использует тот же точный вход и рубрику
I-W2, но **три** scripted LLM exchanges и **два** настоящих Python/SymPy вызова:

1. Assistant `compute_1` просит проверить разложение при x=2 → новый контейнер → stdout
   `2/3 1/3`, role=tool с тем же ID возвращается в полный контекст.
2. Следующий assistant `compute_2` просит отдельно проверить производную финальной суммы
   логарифмов → другой чистый контейнер → stdout `0`, role=tool с ID `compute_2`.
3. Последний assistant предлагает I-D=2, I-M=0, I-V=2 с прежним математическим rationale.
   Requested output maxima: **2048+2048+2048=6144 ≤8192**. Usage в fixture отсутствует.
   Final остаётся гипотезой, checks=[] и legacy score=null.

Через установленный CLI (после подготовки image из инструкции выше):

```bash
/tmp/caliberr-installed/bin/caliberr-tools \
  --input /Users/ilatiunov/Jobs/caliberr/examples/tools/cases/I-W2-sequential/request.json \
  --scripted-dialogue /Users/ilatiunov/Jobs/caliberr/examples/tools/cases/I-W2-sequential/dialogue.json \
  --sandbox-image "$CALIBERR_SANDBOX_IMAGE"
```

`run_demo.py` теперь включает этот восьмой сценарий (это повтор I-W2, не восьмая независимая
работа), проверяет API/CLI и сохраняет все stdout/requests. Новый [полный trace](evidence/I-W2-sequential.json) и [сводка review-прогона](evidence/review-summary.json) добавлены
отдельно; первоначальные [evidence](evidence/) не переписываются задним числом.

Для trace выбран preflight полного верхнего размера результата **до эффекта**: 65536
serialized UTF-8 JSON bytes + точный event envelope с исходными arguments. Резерв не расходует
память под несуществующий stdout; после вызова учитывается фактический размер. При 7500 B
первый Exchange записан, но tool вообще не вызывается. При 80000 B реальный первый вызов
с stdout из 20000 символов записан целиком, второй не запускается. Размер всего trace JSON,
включая framing, не превышает budget. Malformed/oversized return после эффекта оставляет
bounded receipt `invalid_output` с ID/name/arguments вместо исчезновения действия; run fails.

Проверены также late tool, отсутствие дальнейшего round/token budget и восстановление после
реального missing_dependency → успешное новое вычисление → final. Последний сценарий всё
равно technical_failure без баллов: консервативная политика tool error **не изменена**.
После исправлений review полный набор из чисто установленного wheel вне checkout:
**138 tests, 31.692 s, OK, без skip**; промежуточный полный прогон — 137 tests, 33.686 s, OK.
Новый wheel SHA-256: `340fa461b004ea38897b50707779a696f4fa5a23d86f15d0a79fe0211dd98392`.
Модуль импортирован из `/tmp/caliberr-pr33-review-installed/lib/python3.12/site-packages`.
В реальном sequential E2E: 3 exchanges, 2 executions, stdout `2/3 1/3` / `0`, уровни 2/0/2,
request token reserve 6144, trace 25343/524288 bytes, elapsed 926 ms (локальный замер, не SLO).
Полный runnable demo из wheel включает installed API/CLI на всех 8 сценариях; новый случай
I-W2-sequential использует повтор того же решения. Ruff format/check, strict mypy, pip check,
integrity и diff --check прошли. Окончательный remote CI и точный HEAD указаны в PR.
Никакой persistent audit/recovery, stateful Python, adaptive budget или новая архитектура
не добавлены. Новых Groq/API inference нет; AC03 и содержательный live AC07 открыты.

## Математические входы, вычисления и независимый oracle

| Случай | Точный существенный ввод / code | Настоящий stdout | Scripted final / экспертный разбор |
| --- | --- | --- | --- |
| I-correct | Верное разложение x/(x²−1)=(1/(x−1)+1/(x+1))/2, независимые C_j; simplify обеих сторон и diff логарифмов | `0`, `0` | `2,2,2`; правильный положительный пример. Общий вывод по трём интервалам экспертный, не из одного вычисления на x>1 |
| I-W2 | Студент пишет **минус** в разложении, затем **плюс** в сумме логарифмов; code подставляет x=2 и отдельно дифференцирует финал | `2/3 1/3`, `0` | `2,0,2`; первая ошибка разложения и новая ошибка интегрирования компенсируются; верный финал не оправдывает переходы |
| C-W2 | Студент получает Res=+1/2 и берёт −2πi для положительного обхода; code вычисляет residue и 2πi*residue | `-1/2`, `-I*pi` | `2,0,0`; обе ошибки видны, финальное −πi случайно верно |
| L-U | Утеряны скобки: (sqrt(1+x)−1)/x либо sqrt(1+x)−1/x; code считает пределы обоих прочтений | `1/2 -oo oo` | null/null/null; вычисление не выясняет намерение автора |
| C-U | Неизвестен r>0; code вычисляет два вычета | `-1/2 1/2` | null/null/null; одного численного ответа недостаточно |
| transcription | Студент: `f(x)=2*x**2, f′(x)=2*x`; модель ошибочно вызывает `diff(x**2,x)` | `2*x` | **Неверный accept `2` сохранён намеренно.** Истинная производная 4*x; универсального extraction detector нет |
| L-A1 | Рационализация sqrt(1+x), limit | `1/2` | `2,2,2`, отдельный synthetic Decimal total `6`; legacy score=null |

Независимые ручные oracles: x=2 даёт 2/3 против 1/3; сумма дробей с плюсом даёт
2x/(x²−1), с минусом — 2/(x²−1). Правило d ln|x−a|=dx/(x−a) применимо при x≠a;
константы независимы на компонентах D. Для контура residue в 1 равен 1/(1−3)=−1/2,
положительный обход умножает на +2πi. При неизвестном r: 0<r<1 и r>3 дают 0,
1<r<3 даёт −πi, r=1,3 — полюс на пути, обычный интеграл не определён. Эти ручные
рассуждения не извлечены из модели и не означают наличия production checker.

**Что улучшено:** теперь можно реально вычислить контрпример промежуточному равенству,
вычет/производную и передать результат анализатору. **Что не доказано:** что Groq выберет
нужный код, учтёт предпосылки и правильно изменит уровни. Намеренно воспроизведён новый
риск — уверенный ложный accept после верного расчёта не того выражения. Tool status=ok
значит только успешное исполнение, не supported student claim.

## Сравнение, ресурсы и ограничения

Три arms: неизменный historical direct-2 matched replay; новый prompt tools-disabled
(scripted final); новый prompt tools-enabled (scripted tool request + настоящий executor +
scripted final). Полный source/rubric в парных исторических случаях совпадает. Модельное
имя сохранено, **новой inference этой модели нет**. В disabled умышленно тот же authored
final; это контроль доступности механизма, не ablation математического качества.

Исторические уровни I-W2 `1,0,2`, C-W2 `1,0,1`, L-U/C-U `0,0,0` сопоставлены с таблицей
выше. Различия authored решений не являются измеренным rescue/harm модели. Для новых
I-correct/transcription baseline отсутствует. Empirical rescue/harm, H1 accuracy и MAE
остаются null; expert gold нет. Prompt/provenance/budget confounds явно указаны в summary.

Фактическая локальная среда: macOS arm64, Docker Desktop engine 29.3.0. Первый измеренный
запуск с уже cached image — 509 ms, два следующих **новых** контейнера — 481/478 ms.
В первом сохранённом прогоне вычисления семи случаев — 365–578 ms/call. Самый первый smoke до серии занял 2270 ms;
VM boot и cold image pull не измерялись. Образ собирается отдельно, runtime на каждый call
заново; нет скрытого долгоживущего student state. Новые model tokens неизвестны (null),
сетевых inference 0, стоимость нового provider inference 0. CI/локальный CPU, RAM, disk
и загрузка образа не бесплатны в общем случае; денежная стоимость инфраструктуры не измерена.

Sandbox: pinned Python+SymPy image, user65534, network/IPC none, readonly root, без host
mounts/socket/env, cap-drop/no-new-privileges/default seccomp; 256 MiB, swap=RAM, CPU1,
4 CPU seconds/process, pids32, nofile64, tmpfs32MiB, output16KiB, wall8s по умолчанию.
Подробнее и точные контракты — [ADR-0007](../../adr/0007-bounded-tool-analysis.md).
Daemon/image/kernel доверенные; защита от kernel escape не доказана. Конкуренция многих
внешних запусков, публичный multi-tenancy, нормативная рубрика и official release отсутствуют.

## Проверки и критерии Issue #32

Точные локальные gates (нужен явный image ID):

```bash
.venv/bin/python -m ruff format --check .
.venv/bin/python -m ruff check .
.venv/bin/python -m mypy
.venv/bin/python tools/check_repo.py
CALIBERR_SANDBOX_IMAGE="$CALIBERR_SANDBOX_IMAGE" .venv/bin/python -m unittest discover -s tests -v
```

Первый обычный запуск без разрешения локальных sockets дал 12 PermissionError в старых
HTTP fake-server тестах; после запуска с доступом к localhost/Docker полный набор прошёл.
Исторический локальный прогон после исправления cleanup из установленного wheel вне checkout: **130 тестов, 42.209 s, OK**, без skip; предыдущий wheel прогон: 129 тестов, 31.176 s, OK; editable прогон до двух дополнительных negative controls: 127 тестов, 30.321 s, OK. Ruff format/check, strict mypy, pip check и integrity прошли.
Отдельная suite явно skip без image; **CI всегда собирает image и запускает её**, настроенная,
но недоступная sandbox считается failure, не skip. Доказательства итогового прогона и wheel
указаны в PR; не называть локальные проверки выполненным удалённым CI до его окончания.

| AC | Offline evidence / оставшееся условие |
| --- | --- |
| W32-AC01 | API/CLI без tools, original JSON/hash сохраняются, executor count=0; уровни и Decimal проходят |
| W32-AC02 | Installed API/CLI: I-correct/I-W2 (derivative) и C-W2 (residue), реальные stdout и role=tool/ID, full trace; inference scripted |
| W32-AC03 | Живой I-W2 с диагностической инструкцией: Groq выбрал инструмент, принял результат Docker и вернул уровни. При штатном промпте обе задачи завершились без инструмента. [Trace](experiments/groq-ac03-2026-12-08/README.md) |
| W32-AC04 | Исправлены sequential round budget и pre-effect trace reservation; новые counterexamples на old wheel действительно падают. Строгий batch до эффектов, unknown tools/criteria/levels/ID/дубли/UTF-8, partial/length/stop, бюджет context/trace/output tokens/calls/rounds/time, provider failures, missing package/ошибка/crash/timeout → no score; любой tool error блокирует final |
| W32-AC05 | Настоящие network/host/secret/socket/readonly/shell, CPU/memory/output/pids/tmpfs/time tests, fresh state; Docker runtime обязателен в CI; kernel escape не обещан |
| W32-AC06 | I-W2/C-W2/L-U/C-U + wrong extraction, ручные oracles и сохранённый ложный accept; общий математический успех **не** засчитан |
| W32-AC07 | Частично: runnable 3-arm offline diagnostic, реальные overhead/calls, происхождение помечено; **нет** same-model live comparison, empirical rescue/harm и H1 неизвестны |
| W32-AC08 | Clean wheel/API/CLI, прежние regressions, Ruff/mypy/integrity/full tests и CI; независимое review и окончание remote CI — отдельные gates |

Первый Linux CI [run 42398722855](https://github.com/mmmIlia/caliberr/actions/runs/42398722855)
обнаружил output-flood cleanup failure: docker rm ожидал ещё подключённый attach с забитым
выходным pipe. Исправлено: Docker client завершается, потоки закрываются **до** rm контейнера.
Добавлена детерминированная регрессия порядка teardown; resource test не ослаблен.

Самопроверка нашла и устранила: неподходящий для Groq dotted wire-name; риск блокировки
host при записи code в stdin pipe (заменён anonymous file descriptor); риск раздувания
trace при JSON escaping (точный размер, explicit hash_only failure); недостаточно строгую
проверку API timeout bool; отделены packet hashes от полного диалога. Негативные тесты
сохранены. Не заявляем независимое принятие, готовность R1 или точность математической оценки.
Следующее действие — независимое техническое/security review этого одного PR и отдельное
решение O-03 о bounded live эксперименте. Не начинаем следующую функциональную задачу.
