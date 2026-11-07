# ADR-0007: ограниченный инструментальный анализ и изолированный Python

**Status:** Proposed — техническая offline-поставка Issue #32; принятие владельцем до merge.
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
каждый ответ. Output tokens резервируются по запрошенному максимуму, даже если usage
не сообщён; это консервативнее actual usage. Точный input token budget без провайдерского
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

[Доказательства и AC](../examples/tools/README.md). AC03 и полный DoD открыты без отдельного
O-03 разрешения и настоящего Groq model-initiated tool call; scripted это не заменяет.
