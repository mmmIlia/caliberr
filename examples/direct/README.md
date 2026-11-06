# W07+W08 · draft → новое решение → model hypotheses

[Issue #19](https://github.com/mmmIlia/caliberr/issues/19),
[предложенный ADR-0004](../../adr/0004-direct-model-analysis.md),
[принятый v1 ADR-0003](../../adr/0003-minimal-core-contracts.md),
[приёмка R1](../../docs/releases/R1_BASELINE_GRADER.md).

Работает freeze + direct evaluator с одним HTTP adapter. 6 ноября выполнен разрешённый
[реальный Groq Free smoke с исходными ответами и разбором ошибок](experiments/groq-2026-11-06/README.md).
Тесты ниже используют явно fake ответы и проверяют контракты. Предметная приёмка W08/R1
остаётся открытой: модель ошибается и в source offsets, и в математическом оценивании.

[Финальная демонстрация установленного wheel: новые правильное, ошибочное и неоднозначное решения](experiments/groq-closeout-2026-11-06/README.md).

## Установка и W07

Из корня checkout, Python 3.12; [полные quality gates](../../README.md#локальная-разработка-и-проверки-w04).
Версия пакета 0.2.0, runtime-зависимостей нет; console scripts устанавливаются как прежде.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pip install --no-build-isolation --no-deps -e .
.venv/bin/caliberr freeze --input examples/direct/L-draft.json
```

API: `freeze_bundle(source_json) -> AssessmentBundle | Rejected`. На входе точные bundle
поля v1 без hash; на выходе immutable dataclass и вычисленный hash без изменения исходных
строк/уровней/nullable points. `TEACHER_APPROVED`, входной hash, неизвестные поля, invalid
decimal map и method policy отвергаются. При evaluate stale hash не восстанавливается.
Нет test-only утверждения: для draft анализа оно не нужно. Настоящий trusted approval
loader для W09/численных оценок **не реализован**. W02 maxima="2" не превращаются в баллы.

## API W08: один путь для произвольного нового текста

```python
from pathlib import Path
from caliberr import decode_request, encode_json, evaluate
from caliberr.direct import ChatCompletionsProvider, ModelEvaluator
from caliberr.models import EvaluationRequest, ModelPlan

request = decode_request(Path("examples/direct/L-A2.json").read_text(encoding="utf-8"))
assert isinstance(request, EvaluationRequest) and isinstance(request.plan, ModelPlan)
provider = ChatCompletionsProvider(
    id=request.plan.model.provider,
    endpoint="https://APPROVED_HOST/v1/chat/completions",
    api_key="",       # получить из окружения после O-03, не хранить в файле
    allow_network=False,
)
result = evaluate(request, evaluator=ModelEvaluator(request.plan.model, provider))
print(encode_json(result))
```

Этот безопасный пример **не вызывает сеть**: вернёт technical_failure/adapter_error,
needs_review, score=null. При явном подключении разрешённого provider тот же код делает
один настоящий запрос с условием, методическими ограничениями, всеми criteria/levels,
точным submission и plan. Нет lookup по hash/ID решения и scripted fallback в v2.
Содержательные findings/levels зависят от реального ответа; нет принудительного always-null
или always-complete. Программа сохраняет уровни либо unresolved, не проверяет математику.

В legacy direct-1 модель возвращает JSON `findings` и `decisions` с полями ADR-0004. Provenance назначает
adapter — поле producer в model content запрещено. Проверяются span/code points/hash,
уровни и evidence refs, порядок и полнота criterion decisions. Malformed candidate целиком
отбрасывается. Даже корректный по структуре claim `2+2=5` остаётся unverified hypothesis:
checks=[], needs_review, score=null. Инъекция не может изменить frozen rubric/plan или
создать official grade, но может испортить гипотезу модели; защиты от всех ложных выводов нет.

## Воспроизводимый fake smoke (никакой LLM не вызывается)

```bash
.venv/bin/python -m unittest discover -s tests -p test_direct.py -v
.venv/bin/python -m unittest discover -s tests -p test_http_direct.py -v
```

Вторая команда поднимает **только localhost fake HTTP server**, отправляет запросы настоящим
worker-процессом, запускает установленный CLI из другого cwd и сравнивает JSON с API.
В sandbox может требоваться разрешение bind/connect localhost. Тест не обращается к API LLM.
Ответы вручную заданы в `tests/test_direct.py::fake_content`, что явно отражено в scope,
rationale, provider="fake-http" и model="fake-model-1". Это не математический оракул.

| Специальная приёмка Issue #19 | Что проверено на fake | Живая предметная проверка |
| --- | --- | --- |
| AC01 / L-A1 | Findings, complete levels, spans; новый v2 request не совпадает с scripted fixture | HTTP success, malformed source anchor; candidate отклонён |
| AC02 / L-W1 | Передана точная ложная формула; заданный fake reply с ошибкой проходит контракт | Первая ошибка найдена; есть неточность разбора следствий |
| AC03 / L-A2 | Другой метод передан без подмены; заданный fake reply отличается от L-W1 | Метод принят, но L-P снижен по необоснованной причине |
| AC04 / L-U, C-U | Заданные unresolved сохраняются, radius/parse не дополняются кодом | Фактический разбор в linked smoke report; fake не доказывает abstain |
| AC05 / I-W2, C-W2 | Два заданных fake findings о компенсации сохраняются отдельно | Raw outputs и предметный разбор в linked smoke report |
| AC06–08 | Approval/рубрикa/producer forgery, tampering, bad JSON/Unicode/level/evidence/span; timeout/network/protocol errors → typed failure/null | Live injection robustness NOT RUN |
| AC09 | Fixed fake replay, installed CLI/API parity, wheel install | Live replay не заявляется детерминированным |
| AC10 | Формально допустимое ложное утверждение не становится фактом/check | Модельная истинность не доказана |

L-A1/L-W1/L-A2/L-U/I-W2/C-W2 дословно из W02 без служебных номеров строк, без завершающего LF.
Для C-U условие собирается из контекста C-T с отсутствующим r, submission — точная строка
`Ответ: получается −πi.`. I/C условия отдельно записаны без правильных ответов/разборов;
gold пояснения W02 в model payload не передаются. Рубрики — те же synthetic criteria/levels,
points=null, без придуманной преподавательской карты. Подготовка входов (без вызовов):

```bash
.venv/bin/python examples/direct/prepare.py
```

Отрицательный контроль source boundary — временный bypass только в этом процессе:

```bash
.venv/bin/python - <<'PY'
import sys, unittest
from unittest.mock import patch
from caliberr.models import SourceAnchor
sys.path.insert(0, "tests")
suite = unittest.defaultTestLoader.loadTestsFromName(
    "test_direct.DirectTests.test_bad_anchor_is_not_evidence"
)
with patch("caliberr.codec._anchor", lambda value, path, sub: SourceAnchor(sub.hash, 0, 1000000)):
    result = unittest.TextTestRunner(verbosity=2).run(suite)
assert not result.wasSuccessful()
PY
```

Ожидается реальный FAIL (`ok != technical_failure`); без bypass тест проходит.
Дополнительно malformed HTTP status line выявил первоначально необработанный HTTPException;
исправлен узко как adapter_error и закреплён тестом. Program bugs продолжают пробрасываться API;
CLI возвращает exit 1 с безопасной диагностикой, технические failures — JSON/exit 3.
Другой counterexample подложил пакет `caliberr` в cwd установленного CLI: первоначальный
worker импортировал его. Исправлено флагом Python `-I`, регрессия теперь требует настоящий
HTTP вызов fixed worker вместо исполнения shadow package. Для HTTP adapter пакет должен быть
установлен в используемом venv; переменная PYTHONPATH не заменяет установку.

## Реальный Groq smoke и воспроизводимая конфигурация

Разрешение владельца от 6 ноября ограничено Groq Free, `openai/gpt-oss-120b` и синтетикой.
Сведения о Free основаны на его явном подтверждении; billing console независимо не проверена.
Модель была доступна через `/models`. Подробности, ошибки и точные raw bytes —
[в отчёте эксперимента](experiments/groq-2026-11-06/README.md). Повтор ниже сделает новые
сетевые вызовы и требует действующего разрешения; офлайн проверка записей описана в отчёте.

```bash
.venv/bin/python examples/direct/prepare.py --provider groq-free \
  --model openai/gpt-oss-120b --timeout-ms 60000 --max-output-tokens 4096 \
  --blind-limit-rubric --output-dir /tmp/caliberr-groq-inputs-UNIQUE
# GROQ_API_KEY передаётся только из приватного окружения, не печатается и не сохраняется.
.venv/bin/caliberr evaluate --input /tmp/caliberr-groq-inputs-UNIQUE/L-A1.json \
  --endpoint https://api.groq.com/openai/v1/chat/completions --provider-id groq-free \
  --api-key-env GROQ_API_KEY --allow-network --record-dir /tmp/caliberr-live-UNIQUE/L-A1
```

Без параметров prepare воспроизводит committed fake fixtures byte-for-byte (10000ms/2048).
Explicit timeout ограничен 1..120000ms, output tokens — 1..8192; скрипт валидирует/re-hash
план и не перезаписывает fixtures при `--output-dir`. `--blind-limit-rubric` убирает `1/2`
из L-C, меняет версию/hash bundle, сохраняет дословный student text. Правильный ответ всё
ещё содержится в самом решении L-A1; это проверка чужого рассуждения, не слепое решение задачи.

Транспорт сверяется с [Groq Chat reference](https://console.groq.com/docs/api-reference):
max_completion_tokens, n=1, stream=false, JSON object output, **поле store опущено**.
Это не обещание политики хранения провайдера. Внешние дробные usage timings допустимы,
NaN/Infinity/duplicate keys/bad UTF-8 запрещены; внутренний candidate остаётся строгим.
Модель в envelope обязана совпасть с запрошенным ID; refusal, truncation, tool calls,
подмена модели — malformed_reply. ID `openai/gpt-oss-120b` не гарантирует неизменные веса
провайдера; raw response содержит его фактический model/system_fingerprint.

Новая пустая record directory обязательна: request.json, provider_request.json,
provider_response.bin (точные bytes, включая повреждённые), result.json. Это raw свидетельства,
не результат математического checker. Usage остаётся в raw response; стоимость не выдумывается.
API key/Authorization/credentials envelope не записываются. Ограниченное тело HTTP error
сохраняется только явным recorder, не попадает в proposal/stderr; перед публикацией нужна
проверка содержимого. При timeout/отсутствии ответа response_hash=null. Trace связывает
plan/request hash, provider/model/prompt version, prompt/response hash и candidate hash.
CLI/ModelEvaluator не подтверждают O-03 автоматически; opt-in сети не заменяет разрешения.

## Границы

V1 остаётся offline; V2 — явный decoder по предлагаемому ADR-0004. Полный approval loader,
scoring W09, CAS, step/error graphs, critic, сервис/сайт, real student data и gold отсутствуют.
Порт внедряет trusted provider code, не sandbox произвольного Python. Concrete HTTP adapter
не следует redirects/прокси окружения, не повторяет запрос и разрешает plaintext только
loopback без ключа. Deadline включает весь worker; DNS/header/body нельзя продлевать slow drip.
Caps v2: timeout ≤120000ms, provider payload ≤262144 bytes, completion budget ≤8192 tokens,
response ≤1MiB, candidate ≤512KiB; все параметры/ограничения явные, не финансовое разрешение.
Качественный результат модели и R1-AC03/05 **остаются открытыми** после ограниченного
smoke: обнаруженные ошибки требуют независимого разбора. Следующая функциональность W09 — только после авторитетной карты/нужных разрешений.

## Новый эксперимент: decisions без цитат

`--prompt-version direct-2-no-spans` при prepare явно выбирает opt-in v2 путь.
Defaults остаются direct-1. Модель выдаёт только decisions с criterion_id/level_id,
математическим rationale и unresolved_reason. Findings и evidence_ids результата пусты;
uncertainty сообщает `no source references`. Это не доказательство истинности rationale.
Не реализуются quote matching, починка offsets или CAS framework.
[Сравнение с историческим baseline и новые контроли](experiments/groq-no-spans-2026-11-06/README.md).

```bash
.venv/bin/python examples/direct/prepare.py --provider groq-free \
  --model openai/gpt-oss-120b --prompt-version direct-2-no-spans \
  --timeout-ms 60000 --max-output-tokens 4096 --blind-limit-rubric \
  --output-dir /tmp/caliberr-no-spans-UNIQUE
```

Дальше используется прежний CLI evaluate/record-dir. Это подготовка без сети;
реальный вызов требует разрешения и приватного окружения с ключом.
