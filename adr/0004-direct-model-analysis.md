# ADR-0004: W07+W08 — draft freeze и прямой model-вызов

**Status:** Accepted — только ограниченный experimental v2 direct baseline, принят владельцем и merge PR #20 (`4081967`, 2026-11-06). Не означает готовую R1, teacher approval, scoring или математическую надёжность; ADR-0003 v1 не изменён.
**Date:** 2026-11-06
**Related:** [Issue #19](https://github.com/mmmIlia/caliberr/issues/19),
[ADR-0003](0003-minimal-core-contracts.md), [R1](../docs/releases/R1_BASELINE_GRADER.md).

## Расхождение и выбор

ADR-0003 v1 допускает только offline_scripted, scripted provenance и неизменный wire.
Молча разрешить model/сетевые параметры в v1 нарушило бы §7. Отдельный framework или
approval service не нужен для synthetic draft анализа. Выбираем явную **schema_version=2**
для direct_model; v1 decoder и его входы/состояния/shape сохраняются. Новый decoder не
означает owner acceptance предлагаемого расширения до ревью/merge.

W07: `freeze_bundle(source_json)` принимает ровно поля bundle ADR-0003 **без hash**,
проверяет их тем же валидатором и возвращает frozen AssessmentBundle с вычисленным hash
либо Rejected. Нет восстановления stale hash: evaluate всегда проверяет его заново.
Принимается только NOT_TEACHER_APPROVED. Draft сохраняет исходные discrete IDs, method,
nullable decimal points; политики баллов не дополняются. Trusted approval loader остаётся
нереализованным для W09; test-only утверждение тоже не нужно для этого пути.

## V2, только необходимые изменения

Request сохраняет bundle/submission и их hash-правила. Plan содержит прежние поля,
`mode="direct_model"`, steps=["direct"], max_calls=1 и дополнительный `model`:
`{provider,model,prompt_version,max_input_bytes,max_output_tokens}`. Все параметры явные.
Hash plan включает model; H(request) включает schema_version. Provider/model — непустые
opaque IDs, prompt_version сейчас `direct-1`. V2 timeout 1..120000 ms, input budget
1..262144 UTF-8 bytes полного provider payload, output budget 1..8192 completion tokens;
HTTP response до 1 MiB, candidate до 512 KiB. Это инженерные caps, **не** финансовое разрешение.
V2 result возвращает schema_version=2, остальные proposal состояния/score/checks неизменны.
Неизвестная версия даёт v1 rejected/unsupported_version; разобранная известная v2 — v2 rejected
при нарушении контракта. Decode-ошибка без достоверного конверта — v1 rejected с path="".

Model не получает права объявлять producer. Её findings содержат те же поля, но **без producer**;
adapter требует точный набор полей, назначает `{kind:"model",id:provider,version:model}`,
затем использует общий candidate/source/level/reference validator. Поля checks, score,
approval и изменения рубрики в model reply отклоняются, не игнорируются.
Envelope должен вернуть ровно запрошенный model ID (для live использовать pinned snapshot),
один законченный text choice; refusal, truncation/tool calls — malformed_reply.
Внешний provider envelope допускает конечные дробные JSON numbers (например Groq usage
queue_time/total_time), с прежними ограничениями размера/глубины и запретом duplicate keys,
NaN/Infinity и повреждённого Unicode. Внутренний candidate по-прежнему проходит строгий
доменный decoder: дробные source offsets/levels недопустимы. Это поправка транспорта,
не изменение v1/v2 grading wire.

V2 trace producer добавляет `prompt_hash` (SHA-256 точных provider request bytes),
`response_hash` (SHA-256 точных response bytes либо null до ответа), `prompt_version`.
`artifact_hash` — hash валидированного Candidate либо null при technical_failure.
Источник/версия совпадают с frozen plan и внедрённым trusted adapter. ModelOutcome — маленькое
внутрипроцессное значение для передачи этих данных Core, не новая wire-сущность.
Некорректный candidate целиком исключается; failure сохраняет bounded hashes, не raw text.
Raw inputs/provider bytes можно сохранять явным recorder вне Core для разрешённого smoke.

## Исполнение, полномочия, границы

Один конкретный Chat Completions HTTP adapter, не registry: явные endpoint/provider ID,
model, secret из окружения и opt-in сети вне untrusted request. Нет default provider/model,
auto retries, redirects, tools или исполнения student text/URL/LaTeX.
Формат транспорта: [официальный HTTP reference](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create),
max_completion_tokens, JSON object output и локальная строгая проверка. Новых runtime deps нет.
Минимальный payload опускает `store`: [Groq Chat reference](https://console.groq.com/docs/api-reference)
не поддерживает это поле; отсутствие поля не является гарантией retention policy. Worker
представляется `User-Agent: caliberr/0.2.0`. Ограниченное тело HTTP error доступно только
явному raw recorder с response_hash; proposal/stderr не публикуют его содержимое.

Чтобы timeout ограничивал весь сетевой вызов (включая DNS, headers и медленное тело),
только HTTP exchange выполняется в одном короткоживущем subprocess с communicate timeout
и kill/reap. Альтернатива — socket timeout в том же процессе — не ограничивает DNS/slow drip;
общий async/router framework избыточен. Subprocess служит текущему NFR-02/AC08, не запускает
код из JSON; фиксированный модуль, секрет передаётся через stdin, не argv/trace. Worker
запускается с Python `-I`: cwd/PYTHONPATH не могут подменить его установленный пакет. Worker
ограничивает чтение bytes; ожидаемые network/HTTP ошибки → adapter_error, deadline → timeout,
некорректные данные → malformed_reply, program bugs не маскируются.

Первоначальный offline этап не имел O-03. 6 ноября владелец отдельно разрешил только
Groq Free, `openai/gpt-oss-120b`, синтетические решения, без платного fallback. Free подтверждён
заявлением владельца; billing console независимо не проверена. Ограниченный live smoke и
ошибки записаны в [raw evidence/report](https://github.com/mmmIlia/caliberr/tree/1349f89371c2cc899164ee476705960e823a1220/examples/direct/experiments/groq-2026-11-06/README.md).
Это не общее разрешение на будущие вызовы и не закрывает предметную приёмку R1-AC03/05.
Fake HTTP server проверяет транспорт/контракт, fake источник явно назван и не доказывает математику.
Даже разрешённый live finding — unverified hypothesis, needs_review, score=null, checks=[].

W09 scoring, реальный teacher approval, R2–R6, gold/H1, универсальность провайдеров отсутствуют.
Проверки: v1 regression, freeze/tamper, fake transport/API/CLI/wheel, invalid Unicode/JSON/spans,
forged authority/producer, timeout/network errors, false-but-valid claim и negative control.

## Owner experiment, 6 ноября: direct-2-no-spans (не принятие R1)

Обновлённая Issue #19 и owner comment PR #20 отменяют приоритет quote-to-offset matching.
Добавляется opt-in prompt_version=`direct-2-no-spans` в существующий v2 model plan;
значение входит в plan hash, trace и provider payload. V1, direct-1 и исторические bytes
не меняются. Альтернативы: repair цитат добавляет неподтверждённую сложность;
ослабление SourceAnchor сломало бы действующий контракт. Выбран уже допустимый Candidate
с findings=[], evidence_ids=[] и содержательными решениями. Новый внутренний model content
строго содержит только decisions с criterion_id/level_id/rationale/unresolved_reason;
adapter явно добавляет пустые evidence_ids. Лишние поля, ссылки и пустые rationale отвергаются.
Это локальная эволюция experimental v2 prompt, не новая публичная grading сущность.
Core uncertainty явно сообщает отсутствие source references. Ни rationale, ни level не
проверены математически. Численные баллы и official release отсутствуют.

Две исследуемые гипотезы: отдельная проверка достаточности/однозначности данных до уровней;
проверка первого неверного перехода, допустимых следствий и независимого конечного ответа.
Изменение формата и математических инструкций происходит вместе: без ablation нельзя
приписать эффект одному фактору. Известные семь — development data, новый малый control
набор фиксируется до live ответов и не является expert gold.

**Owner amendment 2026-11-06, experimental scope:** для baseline-части R1-AC03/P-03 разрешено
criterion rationale без source spans при сохранении полного исходного submission/hash,
версий и явного `no source references`; не называть такие rationale доказанной привязкой
или математическим фактом. Для аудита/апелляций grounding остаётся отдельным требованием.
В этом PR внесены датированные уточнения P-03, R1-AC03 и scope-note ADR-0003. V1 wire и Finding.spans не изменены. Ограниченный experimental scope принят с PR #20; R1 не объявляется выполненной.
Результаты и ограничения — в [эксперименте](https://github.com/mmmIlia/caliberr/tree/1349f89371c2cc899164ee476705960e823a1220/examples/direct/experiments/groq-no-spans-2026-11-06/README.md).
