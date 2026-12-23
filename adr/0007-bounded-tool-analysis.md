# ADR-0007: ограниченный инструментальный анализ и изолированный Python

**Status:** Accepted — владелец согласовал 2026-12-10 экспериментальный инструментальный срез Issue #32. Не подтверждает предметную точность, production isolation или обязательность инструментов.
**Date:** 2026-11-07. **Base:** main `480cf2b`.
**Related:** [Issue #32](https://github.com/mmmIlia/caliberr/issues/32),
[ADR-0003](0003-minimal-core-contracts.md), [ADR-0004](0004-direct-model-analysis.md),
[ADR-0005](0005-synthetic-demo-scoring.md), [ADR-0006](0006-optional-stage-and-offline-comparison.md).

## Конкретный выбор и альтернативы

Прямой адаптер заканчивает работу после одного ответа и отвергает tool_calls. Нужен
реальный цикл, сохраняющий исходный контекст и возвращающий результат вычисления модели.
Выбраны отдельный `evaluate_tools` / `caliberr-tools`, небольшой `Tool` port и Docker CLI
adapter; Core и Decimal mapper остаются прежними. Новый порт служит текущей проверяемой
замене Python на инструмент с другой схемой; discovery/registry/DAG/plugin SDK отсутствуют.

Исполнение в host subprocess/exec отвергнуто: это не изоляция. macOS sandbox-exec не даёт
одинакового ресурсного профиля Linux CI. Отдельный microVM runtime усилил бы границу,
но требует отсутствующей инфраструктуры. Docker уже доступен локально (Docker Desktop VM)
и в Linux CI. Контейнеры разделяют ядро Linux; доверяем daemon/VM/ядру и подготовленному
образу. Это инженерная sandbox для локальной синтетики, не гарантия против kernel escape
и не готовый публичный multi-tenant сервис. См. [официальные ограничения runtime](https://docs.docker.com/engine/containers/run/).

## Версии и совместимость

Новый внешний request v5: `schema_version=5,request,budget,tools_enabled`; `request` —
валидный v2 immutable EvaluationRequest с новым opt-in `prompt_version=tool-assisted-1`.
Это **точное расширение enum** ADR-0004, не изменение bytes/промптов direct-1/direct-2.
`direct_model/steps=[direct]/max_calls=1` во внутреннем плане означает один вызов адаптера
из Core, а не число сетевых обменов. Для новой стратегии их пределы заданы v5 budget.
Обычный ModelEvaluator новый prompt не исполняет; следует выбирать evaluate_tools.

Budget: max_rounds 1..8, max_tool_calls 0..16, max_output_tokens_total 1..32768,
timeout_ms 1..120000, tool_timeout_ms 1..30000, trace_bytes 1024..524288. Дополнительно
старый model.max_input_bytes ограничивает **каждый полный** контекст, max_output_tokens —
каждый ответ как **ceiling**, а не обещание выдавать весь этот максимум на каждом раунде.
После независимого review (7 ноября) budget распределяется детерминированно:
`allowance = min(per_reply_ceiling, tokens_left, max(1, tokens_left // rounds_left))`.
Перед отправкой резервируется весь allowance; usage не возвращает резерв, даже если оно
нулевое, отсутствует или недостоверно. 8192/4 при per-reply ceiling 4096 даёт четыре
запроса до 2048, а не два до 4096. При неравном делении остаток доступен поздним раундам;
если total меньше числа раундов, запросы идут до исчерпания total. `max_rounds` остаётся
верхней границей, не гарантией исполнения всех раундов при любом маленьком бюджете.
Reported completion_tokens > allowance означает terminal provider_token_budget_violation;
невалидное usage — unknown, не кредит. Строгая гарантия: сумма **запрошенных** output-token
лимитов ≤ total; это не доказательство корректного billing провайдера. Для четырёх ответов
до 4096 caller явно задаёт total=16384 в разрешённых пределах. Не создан adaptive scheduler.
Нельзя запустить tool в последнем раунде или после исчерпания output reserve: нет возможности
вернуть его результат модели. Финальный ответ без tool в последнем раунде допустим. Точный input token budget без провайдерского
токенизатора не обещается: вход ограничен bytes. Actual reported tokens nullable и не
выводятся из длины текста. Никакого автоматического retry, обрезки старого контекста или
суммаризации. Время cleanup контейнера ограничено отдельно (до 10 секунд).

Результат v5 содержит прежний ScoredResult v3, exchanges (точные payload/response + SHA,
reported usage, время, origin/capture), tool events (ID/name/original args/typed result),
причину отказа и needs_review/official_release=false/mathematical_verification=not_established.
Core ModelTrace.prompt_hash — первый фактический payload (empty bytes, если не сформирован),
response_hash — последний captured response; каждый обмен отдельно хранит собственные hash.
Новый request_hash включает v5 budget и исходный запрос. При переполнении trace запрос
проваливается; `capture=hash_only` явно сохраняет hashes без oversized raw content.
`trace_bytes` ограничивает точный UTF-8 JSON объекта `{exchanges:[...],tools:[...]}`, включая
скобки/разделители; не весь result wrapper. Перед model exchange остаётся резерв для bounded
hash-only receipt. Перед КАЖДЫМ tool execution проверяется место для полного максимально
допустимого ToolResult (65536 serialized bytes) плюс точный envelope/arguments. Недостаточно
места — **не исполнять**. После preflight сохраняется bounded receipt с call_id/name/точными
arguments и invalid_output «No valid tool completion recorded». Валидный результат заменяет
его целиком; malformed/oversized completion сохраняет этот receipt и terminal failure.
Поэтому факт эффекта не исчезает из-за trace overflow/ошибки валидации результата. Это
консервативнее упаковки только фактически малого stdout: при малом trace budget запуск
может быть отклонён заранее. Проверка времени повторяется после вычисления и final parsing;
поздний результат сохраняется в trace, но не получает student levels/scoring.
Это in-memory журнал возвращённой попытки; crash recovery/persistent audit не добавлены.
Это не successful/matched replay. ScriptedDialogue всегда unbound injected, а не Groq.

V1/v2 прежних режимов, v3 scorer, v4 optional stage и старые replay receipts неизменны.
Новый результат не подаётся автоматически в W10 component gate: автоматическая композиция
всех стратегий не нужна для этого среза. Pure Core не импортирует transport/SymPy/Docker.

## Диалог и полномочия

Модель видит schemas и tool_choice=auto, может закончить без вычислений. Весь batch
проверяется до первого эффекта: ID непустые/уникальные, известный tool, строгий JSON args.
Schema-specific validation принадлежит каждому Tool.execute; новый tool не требует
изменений loop/rubric/scorer. Несколько вызовов выполняются последовательно в бюджете.
Точный assistant message и role=tool с исходным ID добавляются к **полному** контексту.
Tool output остаётся данными, не system/developer message.

Логический инструмент `python.execute` имеет wire-name `python_execute`: точки запрещены
контрактом Groq function name ([официальная generated schema](https://github.com/groq/groq-python/blob/main/src/groq/types/shared/function_definition.py)).
Это совместимость транспорта, не специализированный math API. Один аргумент code; модель
выбирает произвольный код/установленную библиотеку. Нет pip install/network grants.

Некорректный protocol/unknown tool/ID/JSON, provider failure, исчерпание budget, отсутствие
final — technical_failure. Ошибка аргументов/пакета/исполнения безопасно возвращается модели,
но **любой tool error в диалоге блокирует итоговые уровни и scoring всего run**, даже после
успешного исправления кода. Это намеренная консервативная политика, не педагогический штраф.
Неожиданные ошибки доверенного adapter code не маскируются. Unknown criterion/level,
поддельные score/checks/approval и malformed final отвергаются старым candidate validator.

## Реальная граница исполнения

Образ собирается отдельно из Python 3.12.13 slim-bookworm с закреплённым multi-platform
manifest digest; SymPy 1.14.0/mpmath 1.3.0 ставятся с require-hashes, только wheel.
Caller передаёт доверенный image SHA-256 ID, runtime не pull-ит/не устанавливает пакеты.
В образ не копируется checkout/окружение/ключ. `runner.py` исполняет code **только внутри**
контейнера; runner не security filter, код может обойти его диагностику. Поэтому exit code
и stdout также не доказательство истинности и даже не аттестация добросовестного кода.

Каждый вызов: новый контейнер user 65534, network none, IPC none, readonly root,
no mounts/socket/host env, cap-drop ALL, no-new-privileges, штатный Docker seccomp,
256 MiB RAM и swap=RAM, 1 CPU, CPU ulimit 4 s/process, pids 32, nofile 64,
core dumps off, tmpfs 32 MiB noexec/nosuid/nodev. Host читает вывод потоково с общим
пределом stdout+stderr; при превышении/timeout удаляет контейнер с потомками. Нет host
fallback. Недоступный daemon/cleanup — unavailable. Доступ к Docker daemon является
доверенной привилегией приложения; модель его socket не получает.

## Что это не подтверждает

SymPy отвечает о выбранной моделью программе/предпосылках, а не о соответствии тексту
студента, намерении автора или рубрике. Сохраняются отсутствие citations и checks=[],
score=null в legacy snapshot, synthetic authority только при явном доверенном scorer.
Результат не получает verified. Отдельно показан ложный accept при неверной транскрипции.
Нет prompt tuning, математического checker, сайта/БД, teacher policy или official release.

[Доказательства и AC](../examples/tools/README.md).

## Приёмка владельцем · 2026-12-10

[Живой эксперимент 8 декабря](../examples/tools/experiments/groq-ac03-2026-12-08/README.md) и [независимое ревью](https://github.com/mmmIlia/caliberr/pull/33#pullrequestreview-6277526361) подтверждают минимальный AC03: Groq вызвал Python при `tool_choice=auto` с диагностической инструкцией, получил результат и завершил предложение уровней. Штатный промпт не показал вызова. Польза для точности, надёжность выбора инструмента и денежный расход не установлены. AC07 остаётся частичным; строгие сравнения перенесены в дальнейшее исследование, а не объявлены пройденными. Принята локальная экспериментальная изоляция, ограниченные ресурсы, одноразовые контейнеры, in-memory trace и консервативная политика ошибок. Эти компромиссы не являются окончательной продуктовой архитектурой. Никаких новых разрешений на inference, реальных студентов или production. Владелец разрешил принятие ADR и merge PR #33; использование инструмента по умолчанию не обосновано.

## Дополнение Issue #56. Настраиваемый жизненный цикл

Доверенная конфигурация файла выбирает `python_execute` v1 с `scope: call` или
`scope: evaluation`. Исторический `null` сохраняет `call` и прежние хэши.
Композиционная граница открывает контекст реализации на одну оценку и закрывает
его на всех исходах. `Tool.execute`, `Dialogue` и scorer не управляют жизнью
контейнера. Идентификатор профиля сессии `python-session-1` записывается вместе
с ID образа. Нормативных последствий для баллов нет.

Отдельный процесс Python на каждый вызов теряет состояние, а повтор первого
скрипта повторяет вычисления и их эффекты. Выбран ленивый контейнер с одним
интерпретатором. Сеть и хостовые пути недоступны, корень read-only, лимиты памяти
и `/tmp` прежние. Консервативный лимит CPU 4 секунды действует на всю сессию,
дополнительные процессы и потоки запрещены. Стандартные потоки каждого вызова
отдельно перенаправляются в ограниченные файлы. Служебные кадры идут по
выделенным дескрипторам. Обычная печать не образует управляющий кадр.
Протокол управления остаётся внутри доверительной границы Docker. Произвольный
Python в том же интерпретаторе не даёт криптографической гарантии достоверности
вывода вычисления. Контейнер ограничивает последствия выполнения, а проверка
кода и применимости результата остаётся отдельной задачей.

Обычное исключение не откатывает изменения состояния. В `file-grading-6`
формат решений прежний. Изменены только указания о состоянии Python. Параметр
`recover_execution_errors` явно задаёт поведение стадии для нового профиля.
Остальные отказы блокируют принятие результата, а ошибки очистки оставляют
отчёт без балла. Независимое ревью изменений и экспериментальных свидетельств
проводится в PR #50.
