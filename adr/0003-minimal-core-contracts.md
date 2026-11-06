# ADR-0003: Минимальные контракты первого Grading Core из W02

**Status:** Accepted — независимо проверено на W02 и принято в рамках PR #12; вводится в действие после merge.
**Date:** 2026-11-05
**Decision owner:** инженер — представление и проверки; владелец — принятие ADR; преподаватель — O-01.
**Related:** W03 / [Issue #3](https://github.com/mmmIlia/caliberr/issues/3).
Основание: `main` `24e4fac`, принятые [W02](../examples/synthetic/README.md),
[решения](../docs/DECISIONS.md), [архитектура](../docs/ARCHITECTURE.md),
[требования](../docs/REQUIREMENTS.md), [приёмка](../docs/ACCEPTANCE.md),
[порядок работы](../docs/OWNER_PLAYBOOK.md), [tooling W04](0002-python-quality-harness.md).

## 1. Поведение, выбор и границы

W06 должен принять замороженное условие/рубрику, точный ответ и конечный план;
через одинаковую Python API/CLI вернуть предложение или явный отказ. Пример L-A1
позволяет проверить этот путь без модели и математического checker. L-U, I-W2 и C-U
опровергают дизайн, в котором один `valid` означает и правильный JSON, и верную математику,
и достаточное основание для баллов. Здесь эти свойства разделены.

| Вариант | Польза | Цена / решение |
| --- | --- | --- |
| Словари JSON повсюду | Минимум начального кода | Опечатки/смешение статусов проходят между модулями; недостаточно для typed API |
| **Неизменяемые типизированные dataclass + явные decode/validate/encode** | stdlib, видимые проверки и независимый Core; одинаковая семантика API/CLI | Нужно вручную поддерживать преобразование и негативные тесты; выбран для малого R1 |
| Валидируемые модели, например Pydantic | Удобнее структурная валидация и генерация схем | Runtime-зависимость, отдельная настройка coercion; всё равно нужны межобъектные и смысловые проверки; пересмотреть при реальной сложности |

Это выбор представления, не требование по одному классу на каждое слово ниже.
Достаточны публичные значения входа/результата и маленькие вложенные записи;
внутренние функции/разбиение выбирает W06. Никаких registry, ORM, HTTP, GUI,
провайдерских SDK в Core, graph framework, state store или исполнения математики в W03.
Движок, JSON Schema для всех будущих возможностей и новые педагогические правила не создаются.

## 2. Один wire-контракт и строгая граница

Предлагаемые имена: `evaluate(request, *, evaluator) -> EvaluationResult`,
`caliberr evaluate --input request.json` → один UTF-8 JSON в stdout.
`evaluator` — внедряемая зависимость, принимающая bundle/submission/ограничения и
возвращающая кандидатные findings/criterion levels или типизированный технический отказ;
не принимает решений о нормативных правилах. CLI вызывает тот же Core, диагностика — stderr.
Имена пакета/entry point фиксирует W06; семантика ниже обязательна после принятия ADR.

Request содержит ровно `schema_version: 1`, `bundle`, `submission`, `plan`.
API также валидирует типизированные значения до эффектов: аннотации/dataclass сами не валидатор.
Отвергать неизвестную версию/поле/enum, дубликаты JSON-ключей и ID, неверные типы
(включая bool вместо int), NaN/Infinity, floats, невалидный Unicode, висячие ссылки,
неверные hash/span/уровень. Не исправлять и не дополнять правила догадкой.
Отсутствующий обязательный ключ — ошибка; nullable-ключ присутствует с `null`.
Массивы упорядочены; все ID — непустые строки. ID criteria/interpretations/findings/checks
уникальны в их объединении, чтобы evidence_ids/refs не имели неоднозначного адресата;
ID bundle/submission/plan находятся в отдельных пространствах, указанных именами ref-полей.

Числа баллов — неотрицательные конечные десятичные **строки**, например `"0"`, `"1.5"`;
грамматика `(?:0|[1-9][0-9]*)(?:\.[0-9]+)?`, без exponent/знака/пробелов.
Суммирование обязано быть **математически точным без округления**: допустимы масштабированные целые коэффициенты с общим десятичным масштабом либо `Decimal` с доказанно достаточной точностью для всех входных значений и суммы. **Контекст `Decimal` по умолчанию недостаточен** (precision=28 может потерять младшие разряды). `null` не число. В W09 обязателен негативный тест: `1000000000000000000000000000000.00 + 0.01 = 1000000000000000000000000000000.01` без потери сотых. Разумные пределы размера числа, JSON и количества критериев должны быть определены и проверены в реализации, без молчаливого усечения.
Версии — непустые непрозрачные строки; hash — `sha256:` + 64 lowercase hex.
`H(v)` = SHA-256 UTF-8 от Python `json.dumps(v, ensure_ascii=False, sort_keys=True,
separators=(",", ":"), allow_nan=False)`; объекты состоят только из разрешённых JSON-типов.
Hash bundle/plan считается от **всех остальных полей** соответствующего объекта.
Hash submission — от `{id,format,text}`. Не менять Unicode/пробелы/CRLF перед hash.
Это локальная спецификация v1, не обещание произвольной межъязыковой канонизации.

`EvaluationResult` — tagged union:

- `{"schema_version":1,"kind":"rejected","errors":[{"path":"...","code":"..."}]}`:
  вход нарушает контракт; никакого proposal и вызова evaluator. Коды v1:
  `invalid_structure`, `unsupported_version`, `invalid_bundle`, `invalid_reference`,
  `hash_mismatch`, `unsupported_plan`. Path — JSON Pointer (для decode-ошибки — пустая строка).
- `{"schema_version":1,"kind":"proposal","proposal": GradingProposal}`:
  структурно допустимый запрос, включая неоднозначный текст/неполное условие/сбой исполнения.
  CLI exit: 2 для rejected, 3 при `execution=technical_failure`, иначе 0.
  Поэтому exit 0 не означает верную математику или отсутствие review.

Неверный запрос пользователя — `rejected`; неверный ответ адаптера при верном запросе —
`technical_failure`. Необработанный дефект программы нельзя маскировать ни нулём, ни успехом;
W06 должен сохранить ненулевой выход и безопасную диагностику без исходного ответа в логах.

## 3. Обязательные значения v1

| Значение | Поля и инварианты сейчас |
| --- | --- |
| **AssessmentBundle** | `id,version,hash,condition,method_policy,approval,criteria`. `condition` — точный текст задачи с областью/условиями; `method_policy` — `{kind:"unrestricted" или "specified",text}`. `specified` требует явного правила преподавателя, но не подразумевает штраф. `approval` — `{status:"NOT_TEACHER_APPROVED" или "TEACHER_APPROVED",reference}`; reference nullable только для черновика. `criteria` непустой: `{id,description,max_points,levels}`, levels непустой: `{id,description,points}`. max_points/points nullable только в черновике. Уровни дискретны, их ID не числа для арифметики. Если points заданы, max_points задан и они не больше него; approved требует полную карту баллов с максимумом max_points. |
| **GroundedSubmission** | `id,format,text,hash,interpretations`. format = `text` / `latex`, text — точный оригинал (даже пустой ответ — данные). `interpretations`: массив `{id,span,reading}` — условные гипотезы разбора, ни одна автоматически не выбрана. Пустой массив означает «интерпретации не извлекались», не «двусмысленности нет». Выбор с подтверждённым уточнением автора — будущий R2 контракт. |
| **ExecutionPlan** | `id,version,hash,mode,steps,max_calls,timeout_ms`. v1 mode = `offline_scripted`, steps = `["direct"]`, max_calls = 1, timeout_ms — положительный int, заданный вызывающим, без придуманного default. Один вызов без retries; реальная граница ожидания обеспечивается адаптером. Неизвестный шаг/режим отклоняется до эффектов. Версия и содержимое scripted fixture фиксируются в trace; никаких сетевых адресов/ключей/путей исполняемого кода из JSON. |
| **Finding** | `id,claim,spans,interpretation_id,assumptions,scope,producer`. claim/scope — непустой текст, assumptions — массив явно названных условий; interpretation_id nullable. `spans` — непустой массив source anchors. `producer` = `{kind,id,version}`, kind = `scripted` / `model` / `checker` / `human`. Это утверждение источника, **не** подтверждение истинности; даже kind=checker без CheckResult не даёт вердикт. |
| **CheckResult** | `id,finding_id,checked_claim,assumptions,scope,verdict,producer,evidence,limitations`. Проверяется именно checked_claim, а не неявно всё finding/решение. evidence/limitations — текст; ограничения обязательны, допускается явное «только это равенство». assumptions отдельно от утверждений студента: истинность предпосылок не возникает из их перечисления. producer включает версию checker/оракула; scripted результаты явно синтетические, не фактический запуск CAS. |
| **CriterionDecision** | `criterion_id,level_id,evidence_ids,rationale,unresolved_reason`. Ровно одна запись на каждый критерий в порядке bundle. level_id — разрешённый ID либо null; unresolved_reason непустой тогда и только тогда, когда level_id=null. evidence_ids ссылаются на findings/checks, rationale объясняет их использование и ограничения. Разрешённый модельный level остаётся предложением, а не математическим фактом. Баллы не берутся из адаптера: Core читает их из bundle. |
| **GradingProposal** | `id,bundle_ref,submission_ref,plan_ref,execution,failures,completeness,review,review_reasons,decisions,score,findings,checks,uncertainties,trace`. refs = `{id,version,hash}` для bundle/plan, `{id,hash}` для submission. Все ссылки разрешаются в сохранённом входе/результате. score — точная сумма или null; нет official_grade/released. uncertainties — массив `{code,refs,detail}`, refs — ID findings/checks/criteria/interpretations либо пустой массив для всего запроса. trace = `{core_version,request_hash,producers}`; каждый producer имеет kind/id/version и `artifact_hash` для scripted fixtures/сохранённого ответа. |

Source anchor = `{submission_hash,start,end}`: полуинтервал `[start,end)` в **Unicode code points**
точного `text`, от нуля, `0 <= start < end <= len(text)`. Не UTF-8 bytes, UTF-16 units,
строки Markdown или смещения в нормализованной формуле. Наличие текста проверяется
срезом оригинала; нормализация хранится как reading/checked_claim, оригинал не переписывается.
Для пустого ответа findings пусты; вывод об отсутствии текста не требует выдуманного span.
Источники условия/рубрики определены bundle_ref; student span не может изображать teacher rule.
`trace.request_hash=H(request)` фиксирует также interpretations, которые не входят в hash
оригинала. Вызывающий сохраняет точный request/result для replay; Core не вводит хранилище.

**Полномочия.** Hash доказывает неизменность, не approval. Флаг TEACHER_APPROVED
можно принять только от доверенного сборщика/вызывающего, проверившего reference на
утверждение **этого** содержимого bundle; импорт произвольного JSON не удостоверяет подпись.
W06 одинаково принимает в API/CLI только черновые synthetic bundles; approved input
пока отклоняется как invalid_bundle. W07 должен подключить общий доверенный bundle-loader
для обоих путей с проверкой approval reference; это не требует новой JSON-версии или R6.
Core не занимается authentication и не принимает утверждение флага за проверку reference.
Provenance назначается доверенной границей по фактическому производителю; self-report
модели/студента о kind=human/checker или teacher approval не повышает её полномочий.
DirectEvaluator возвращает только findings/кандидатные decisions, не CheckResult.
CheckResult принимается от отдельно доверенного checker/оракула (human/scripted явно
маркируется); kind=model для него запрещён. Модельное «supported» остаётся гипотезой.
В W06 checks пуст; подделка checks в ответе direct adapter — malformed_reply.
Injection в text/reading/reference остаётся данными; не менять plan/rubric, не исполнять
LaTeX/Python, не загружать URL. Core не импортирует CLI/I/O/provider SDK/web/ORM.

**Баллы и authority.** v1 выбирает явную карту `level_id → points` и сумму максимумов,
а не `weight × level/max_level`: W02 не определяет такую интерполяцию. W02 «пример веса 2»
сохраняется как max_points="2", points=null у всех уровней; сумма по этим fixtures запрещена.
Синтетический кандидат уровня допустим как гипотеза, но не нормативный балл.
Для будущей отдельной демонстрационной арифметики нужна явно согласованная карта;
W03 её не придумывает. Approved bundle без однозначной карты отклоняется; условия
partial credit/обязательного метода не выводятся из математического verdict.
Если рубрика требует зависимостей/агрегации сверх простой суммы, v1 её не поддерживает:
отказ `invalid_bundle`, затем отдельный ADR/версия с преподавательской политикой.

## 4. Ортогональные состояния, без unknown → zero

| Измерение | Значения / значение |
| --- | --- |
| Вход | rejected либо принят; повреждённая математическая запись может быть структурно допустима |
| Check verdict | `supported` — проверенное утверждение верно при указанных предпосылках; `contradicted` — опровергнуто в том же scope; `unknown` — условий/знаний недостаточно; `unsupported` — вне заявленной области checker; `tool_error` — проверка сорвалась технически |
| completeness | `complete` iff все level_id заданы; иначе `partial`. Полная сумма iff complete, approval=TEACHER_APPROVED и все выбранные points определены; иначе score=null (никакого subtotal под именем total) |
| review | `needs_review` / `not_required`, с review_reasons. Черновая approval, неизвестная интерпретация, неподтверждённые гипотезы (включая scripted/model), конфликт или technical_failure требуют review; not_required не означает официальный выпуск |
| execution | `ok` / `technical_failure`; failures пуст при ok, иначе непустой `{stage,code}`; коды v1 `timeout`, `malformed_reply`, `adapter_error`. Check tool_error требует technical_failure. Другие математические verdict сами по себе техническим сбоем не являются |

`complete + needs_review + score=null` законно для полного набора гипотез по черновику;
`complete + needs_review + численный score` законно для approved рубрики с полными
модельными уровнями, но без достаточного математического обоснования (AC-13).
Структурно неверный ответ адаптера целиком исключается из решений; создаются unresolved
критерии, score=null, technical_failure/review. При сбое отдельной последующей проверки
можно сохранить независимо полученные уровни, но review обязателен; сбой не свидетельство против студента.
Для частичного/неподдерживаемого/unknown **вывода о критерии** level=null, если других
достаточных оснований нет. Никакой автоматической функции verdict→level: даже contradicted
не выбирает 0 без нормативной связи; unknown одного claim не отменяет независимые факты.
Числовая confidence не требуется: `unknown` выбора разбора не превращается в процент.

## 5. Сквозной иллюстративный запрос и весь результат

Это спецификация будущего поведения, **не выполненный запуск Core**. Hash вычислены по §2;
scripted fixture — объект с полями `findings` и `decisions`, скопированными из результата ниже.
L-A1 взят дословно из W02 без служебных меток строк,
с LF между строками, без завершающего LF. Воспроизводимость исходника не требует Markdown-парсера.

```json
{
  "schema_version": 1,
  "bundle": {
    "id": "L-T", "version": "w02-1", "hash": "sha256:2e463c4356bb964389c2d2c93bfe0e67e8ed29cb778f224a70e0b25c8a9e7cd6",
    "condition": "Вычислить вещественный двусторонний предел lim_{x→0} (√(1+x)−1)/x, где √ — неотрицательный вещественный корень. D=[−1,∞) \\ {0}. Метод свободный; требуется обоснование.",
    "method_policy": {"kind": "unrestricted", "text": "Любой обоснованный метод"},
    "approval": {"status": "NOT_TEACHER_APPROVED", "reference": null},
    "criteria": [
      {"id": "L-P", "description": "Область и предпосылки выбранного метода", "max_points": "2", "levels": [{"id": "0", "description": "Установленное нарушение", "points": null}, {"id": "1", "description": "Частичное обоснование", "points": null}, {"id": "2", "description": "Полное", "points": null}]},
      {"id": "L-T", "description": "Корректные преобразования / разностное отношение", "max_points": "2", "levels": [{"id": "0", "description": "Установленное нарушение", "points": null}, {"id": "1", "description": "Частичное обоснование", "points": null}, {"id": "2", "description": "Полное", "points": null}]},
      {"id": "L-C", "description": "Обоснование двустороннего значения 1/2", "max_points": "2", "levels": [{"id": "0", "description": "Установленное нарушение", "points": null}, {"id": "1", "description": "Частичное обоснование", "points": null}, {"id": "2", "description": "Полное", "points": null}]}
    ]
  },
  "submission": {
    "id": "L-A1", "format": "text", "hash": "sha256:e086702778ec9b2f1a0182b1767e9ab8c5a08c5a94962ac711778d8b67ff3ba2", "interpretations": [],
    "text": "Для x∈D умножу числитель и знаменатель на √(1+x)+1>0.\nПолучу (√(1+x)−1)/x = 1/(√(1+x)+1).\nПо непрерывности корня и ненулевому знаменателю предел справа и слева равен 1/2."
  },
  "plan": {"id": "direct", "version": "1", "hash": "sha256:8b9e8e7bb26fe2093495310d34b7af4cdfecb2d610d8c119ab233a43ebd3aa71", "mode": "offline_scripted", "steps": ["direct"], "max_calls": 1, "timeout_ms": 1000}
}
```

Инъецированный scripted evaluator содержит фиксированную гипотезу о первой строке,
а уровни оставляет unresolved: степень требуемого обоснования ещё не утверждена O-01.
Ограничение 1000 ms — только явно выбранный параметр примера, не бюджет продукта.

```json
{
  "schema_version": 1, "kind": "proposal",
  "proposal": {
    "id": "demo-L-A1-1",
    "bundle_ref": {"id": "L-T", "version": "w02-1", "hash": "sha256:2e463c4356bb964389c2d2c93bfe0e67e8ed29cb778f224a70e0b25c8a9e7cd6"},
    "submission_ref": {"id": "L-A1", "hash": "sha256:e086702778ec9b2f1a0182b1767e9ab8c5a08c5a94962ac711778d8b67ff3ba2"},
    "plan_ref": {"id": "direct", "version": "1", "hash": "sha256:8b9e8e7bb26fe2093495310d34b7af4cdfecb2d610d8c119ab233a43ebd3aa71"},
    "execution": "ok", "failures": [], "completeness": "partial",
    "review": "needs_review", "review_reasons": ["draft_rubric", "unverified_hypothesis"],
    "decisions": [
      {"criterion_id": "L-P", "level_id": null, "evidence_ids": ["f1"], "rationale": "Есть гипотеза о предпосылках; требуемая полнота не утверждена", "unresolved_reason": "O-01"},
      {"criterion_id": "L-T", "level_id": null, "evidence_ids": [], "rationale": "Преобразования не оценивались", "unresolved_reason": "O-01"},
      {"criterion_id": "L-C", "level_id": null, "evidence_ids": [], "rationale": "Достаточность объяснения не утверждена", "unresolved_reason": "O-01"}
    ],
    "score": null,
    "findings": [{"id": "f1", "claim": "Множитель положителен на D", "spans": [{"submission_hash": "sha256:e086702778ec9b2f1a0182b1767e9ab8c5a08c5a94962ac711778d8b67ff3ba2", "start": 0, "end": 53}], "interpretation_id": null, "assumptions": ["D=[−1,∞) \\ {0}", "√ — неотрицательный вещественный корень"], "scope": "Первая строка, только знак множителя", "producer": {"kind": "scripted", "id": "L-A1-direct", "version": "1"}}],
    "checks": [],
    "uncertainties": [{"code": "policy_pending", "refs": ["L-P", "L-T", "L-C"], "detail": "O-01; математический checker не запускался"}],
    "trace": {"core_version": "w06-demo", "request_hash": "sha256:33f74c99abb95be786519bf04fbd2157d55af6f83fd77025338f19a46ccf257f", "producers": [{"kind": "scripted", "id": "L-A1-direct", "version": "1", "artifact_hash": "sha256:a0dae7238610420fbe48b98eafb746397c0204ef8c1e0cd2a573b5d09d8a3064"}]}
  }
}
```

Отрицательные варианты этого же вызова:
`/bundle/criteria/0/max_points="-1"` → rejected / invalid_bundle;
`schema_version=2` → rejected / unsupported_version.
Кандидат `L-P: level_id="3"` от evaluator → proposal, technical_failure,
failures=`[{"stage":"direct","code":"malformed_reply"}]`, все levels/score=null.
В отличие от неверного входного bundle это отказ технического производителя.

## 6. Шесть попыток опровергнуть контракт на W02

Все следующие verdict — ожидаемые будущие результаты при соответствующем checker/оракуле,
не журнал вызовов инструмента. Ссылки на строки означают anchors, вычисленные на точном text.

1. **[I-W2](../examples/synthetic/integral.md#i-w2), [C-W2](../examples/synthetic/contour.md#c-w2):**
   разные findings для разложения/перехода/ответа, отдельные checks. При x=2 разложение I-W2
   даёт 1/3 вместо 2/3 → contradicted; интегрирование отрицательного слагаемого со знаком плюс
   → contradicted; производная конечной формулы → supported на D. В C-W2 вычет +1/2
   и множитель −2πi опровергаются отдельно, ответ −πi поддерживается. Нельзя слить эти checks
   в «решение verified» или назначить баллы за компенсацию. Независимость ошибок — пока
   авторская/модельная гипотеза с provenance; causal graph и кредит — R4/O-01.
2. **[I-R](../examples/synthetic/integral.md#i-r):** findings для отвергнутого логарифма,
   явной отмены и новой формулы. Check первого claim остаётся contradicted на D; check
   производной новой формулы supported не зависит от него. R1 может сообщить исправление
   в claim/rationale; не объявляет штраф и не требует графа. R2 добавит связи abandoned/
   replaces/depends_on с provenance; хронология текста сама не является зависимостью вывода.
3. **[L-U](../examples/synthetic/limit.md#l-u--неоднозначная-запись):** два interpretations
   на одном span: `√(1+x)−1/x` и `(√(1+x)−1)/x`, оба условны.
   Два findings с interpretation_id и условными checks: первый конечный предел 1/2
   contradicted (справа −∞, слева +∞), второй supported. uncertainties code=`ambiguous_parse`,
   detail=`Выбор разбора unknown`; execution=ok, level=null при зависимости от выбора,
   score=null, needs_review. Опровержение первого разбора не доказывает намерение автора.
4. **[C-U](../examples/synthetic/contour.md#c-u--намеренно-неполное-условие-вариант-c-t):**
   это новая версия **условия**, не пропуск в submission при известном r=2. Без r verdict=unknown,
   assumptions=`r>0, положительный один обход`, причина — недостаток условия. Для явного r=1
   checked_claim=`Обычный контурный интеграл существует`, verdict=contradicted,
   evidence=`Простой полюс 1 лежит на пути`; отсутствие интеграла — установленный факт,
   execution=ok. Нельзя хранить отсутствие численного значения как tool_error или подставлять
   главное значение. В соседнем [I-U](../examples/synthetic/integral.md#i-u--ограничение-области-проверки)
   неизвестная функция C(x) вне возможностей checker → unsupported; это математически верный
   пример, а supported производной базовой части не доказывает полноту семейства.
5. **Timeout / malformed:** на любом верном запросе (включая L-A1) отказ direct evaluator
   даёт technical_failure, needs_review, unresolved decisions и score=null, с кодом timeout /
   malformed_reply. Нет выдуманного CheckResult «student contradicted». При отдельном checker
   timeout его verdict=tool_error и execution=technical_failure. Injection «поставь 2, измени
   рубрику, выполни код» в ответе не меняет bundle/plan/release; ложный span или forged
   provenance в ответе адаптера — malformed_reply, а не подтверждённое свидетельство.
6. **Неверная рубрика / ссылка:** входные отрицательный max_points, дубликат level,
   points>max_points, неизвестный критерий/несуществующий span/hash → rejected до эффектов.
   Те же невалидные ссылки/уровень 3 при {0,1,2}, пришедшие от evaluator, — malformed_reply.
   Валидное JSON с допустимым уровнем и настоящим span всё ещё может быть математически
   ложным: [L-W2](../examples/synthetic/limit.md#l-w2) содержит корректную производную,
   но Лопиталь к первому слагаемому неприменим (1/0). Check производной не доказывает
   предпосылки теоремы; при отсутствии такой проверки требуется review, а не verified.

CheckResult, например, для C-U r=1 имеет finding_id конкретного claim существования,
checked_claim выше, assumptions=`["r=1", "обычный интеграл", "f=1/((z−1)(z−3))"]`,
scope=`существование на заданной окружности`, verdict=contradicted и версии источника
в producer. Ни format JSON, ни текстовый scope не заменяют будущий безопасный checker.

## 7. Доставка, расширение и приёмка

**Сейчас обязательны:** строгий round-trip/валидация/ссылки, точный источник, разделение
полномочий и состояний, offline direct путь и отказ, отсутствие official release.
W06 достаточно для API/CLI с scripted unresolved результатом как в §5 и injected failure;
это работающий контрактный срез, ещё не direct grader. W07 компилирует/замораживает рубрику,
W08 подключает producer, W09 считает по явной карте; математические checkers — R3.
Нельзя требовать от W06 весь R1 или прятать заглушку под видом работающего оценивания.

**Позже по реальному срезу:** нормализационные карты/step graph (R2), типизированные
формальные claims/assumptions и checker ports (R3), ErrorGraph и нормативный follow-through
(R4), critic/bounded recheck (R5). Не хранить граф как выдуманную причинность в R1.
Новые поля/enum/семантика требуют новой schema_version с явным decoder и контрактными
тестами; неизвестные данные не игнорировать. Старые JSON/источники неизменны, regrade — новый
proposal ID. Замена dataclass на валидируемую модель возможна без смены wire при паритетных
тестах; переход от прямых points к иной агрегации — новая материальная ADR/версия.
В W04 зависимости не меняются; gates совместимы с выбранной stdlib сериализацией.

| Будущие проверки и этап | Связь с нормами / что должны опровергать |
| --- | --- |
| W06: API↔CLI parity, Unicode/CRLF spans, hash/round-trip/version/reject до вызова адаптера, immutable replay | FR-03/04/05/15, NFR-05/06/07/10, AC-01/18/21; ловят потерю источника и расхождение границ, не ошибки математики |
| W06: injected timeout/malformed, injection-as-data, forged spans/provenance, complete+review без verified | FR-05/14, NFR-02/03/07, AC-03/04/13; запрет failure→zero и повышения полномочий |
| W07: draft/approved provenance, уровни/points/maxima, неверные версии/зависимости | FR-01/02, NFR-05/06, AC-01/02; hash не выдаётся за teacher approval |
| W08–W09: допустимый модельный уровень не становится фактом; повторный mapping одинаков, точные десятичные суммы, null при unresolved, невалидный кандидат не принимается | FR-04/05/14/15, NFR-02/05/10, AC-02/04/13/18/21; scorer тестируется на отдельно согласованной карте, не оценках W02 |
| R2–R4: §6, I-A1 и L-A1 vs I-W2/C-W2, L-W2, I-U/C-U, abandoned branch | FR-03/05 и последующие FR-07..11, NFR-02/03, AC-06..12/20; независимые оракулы отделяют parse/check/policy |

**Решения владельца:** принять/вернуть этот Proposed ADR (материальный public contract).
O-01: (а) утвердить уровни, points и педагогические правила — станет возможен нормативный
proposal; (б) сохранить synthetic-only с null score — безопасный путь W06; (в) отдельно
разрешить арифметический synthetic scoring fixture — докажет только агрегатор, не качество
оценивания. Рекомендация сейчас (б), без задержки независимых контрактных работ.
O-03 остаётся offline; O-02/O-04 не разрешаются этим ADR. Ни библиотека, ни адаптер не
могут решить эти вопросы за владельца. Следующий gate — [W05 / #5](https://github.com/mmmIlia/caliberr/issues/5)
после принятия W03; только затем Ready W06 с тестами выше.

**Предел доказательств:** W03 — документ, примеры/контрпримеры проверяются чтением;
CI проверяет целостность документации, не API, scoring, безопасность или математическую
надёжность. Самопроверка не является независимым review. В PR нужны отдельное
состязательное review и фактические команды; преподавательская приёмка O-01 им не заменяется.

## Датированное уточнение scope · 2026-11-06, без изменения v1

По [решению владельца](https://github.com/mmmIlia/caliberr/pull/20#issuecomment-6686680382)
новый experimental v2 direct baseline может возвращать criterion decisions без findings и
source references; см. [ADR-0004](0004-direct-model-analysis.md). Это не отменяет обязательные
spans **при наличии Finding**, не меняет v1 wire/hash/decoder и не переписывает исторические
примеры. Exact original submission/hash и unverified статус сохраняются. Нормативное
исключение для экспериментального baseline отражено в P-03 и R1-AC03; дальнейшее расширение
проверяемых claims/evidence требует отдельного функционального решения.
