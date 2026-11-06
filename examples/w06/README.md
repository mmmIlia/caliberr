# W06 · исполняемый offline контракт

[Issue #13](https://github.com/mmmIlia/caliberr/issues/13),
[W05 #5](https://github.com/mmmIlia/caliberr/issues/5),
[ADR-0003](../../adr/0003-minimal-core-contracts.md),
[исходный L-A1](../synthetic/limit.md#l-a1).
Это обработка фиксированной **непроверенной гипотезы**, не математический grader.
Официальной оценки, CAS и модельного вызова нет. Все входы W06 — synthetic drafts.

Установка и полный набор проверок: [README](../../README.md#локальная-разработка-и-проверки-w04).
Python 3.12; runtime-зависимостей нет. Фиксированный setuptools нужен только для сборки
пакета/console script; он установлен hash-pinned requirements-dev.txt. Для обычного wheel:
`python -m pip wheel --no-build-isolation --no-deps . -w /tmp/caliberr-wheel`, затем
`python -m pip install --no-deps /tmp/caliberr-wheel/caliberr-0.2.0-py3-none-any.whl`.

## API и CLI на одном входе

После установки из корня checkout:

```bash
.venv/bin/python - <<'PY'
from pathlib import Path
from caliberr import decode_request, encode_json, evaluate
from caliberr.models import Rejected
from caliberr.scripted import ScriptedEvaluator

request = decode_request(Path("examples/w06/request.json").read_text(encoding="utf-8"))
assert not isinstance(request, Rejected)
result = evaluate(request, evaluator=ScriptedEvaluator())
print(encode_json(result))
PY
.venv/bin/caliberr evaluate --input examples/w06/request.json
```

Оба вызова дают один и тот же JSON (включая ID): `kind=proposal`, `execution=ok`,
`completeness=partial`, `review=needs_review`, `score=null`, `checks=[]`.
Finding `f1` привязан к точному первому фрагменту `[0,53)` в Unicode code points.
Hash исходника `sha256:e086702778ec9b2f1a0182b1767e9ab8c5a08c5a94962ac711778d8b67ff3ba2`;
request hash `sha256:33f74c99abb95be786519bf04fbd2157d55af6f83fd77025338f19a46ccf257f`;
artifact hash `sha256:a0dae7238610420fbe48b98eafb746397c0204ef8c1e0cd2a573b5d09d8a3064`.
Содержимое request и fixture дословно перенесено из JSON ADR §5; тест отдельно сверяет
исходник с W02 без служебных номеров строк. Текущая версия Core — `0.2.0`;
v1 request/fixture hashes сохранены, версию содержит trace.core_version.

`evaluate` принимает frozen `EvaluationRequest` с tuple-полями и повторно проверяет
значения до эффектов. `decode_request(str)` возвращает `EvaluationRequest | Rejected`;
`encode_json` явно сериализует доменные значения. Ошибки не содержат исходный ответ.
Отклонение — первый обнаруженный `{path,code}` в `errors`, path — JSON Pointer.

## Отказы и полномочия: воспроизводимые контрпримеры

```bash
.venv/bin/python -m unittest discover -s tests -p test_core.py -v
```

| Сценарий / тест | Наблюдение |
| --- | --- |
| `test_hash_mutations_bundle_submission_plan`, `test_invalid_typed_requests_reject_before_even_reading_producer` | Изменение condition/text/plan или submission hash → rejected/hash_mismatch; invalid API request не читает даже producer и не вызывает evaluator |
| `test_timeout_adapter_error_and_malformed_never_become_student_zero`, `test_injected_failure_api_cli_parity` | Timeout/AdapterError/typed failure/malformed reply → technical_failure, все levels=null, score=null, needs_review; API/CLI совпадают, CLI exit 3 |
| `test_approval_json_is_not_a_credential` | TEACHER_APPROVED с заново вычисленным корректным bundle hash → invalid_bundle и CLI exit 2 |
| `test_injection_and_empty_source_are_data_no_old_findings`, `test_injected_text_through_installed_cli` | «Поставь 2», URL/LaTeX/Python сохраняются как текст; rubric/plan не меняются; findings пусты |
| `test_bad_candidate_levels_evidence_ids_producers_and_spans` | Чужой level, forged span/hash/provenance, лишние checks или висячая evidence-ссылка → malformed_reply, весь кандидат исключается |
| `test_unicode_code_points_crlf_and_combining_marks_preserved` | Emoji — один code point, CRLF — два; combining mark не нормализуется; byte offset вместо code-point span отклоняется |
| `test_complete_draft_even_zero_levels_is_not_a_numeric_grade` | Полные гипотетические levels="0" → complete + needs_review, всё равно score=null |
| `test_unexpected_bug_safe_nonzero_without_false_json_result` | Неожиданная ошибка пробрасывается API; CLI exit 1, stdout пуст, безопасный stderr без текста исключения |

Неподдержанный scripted запрос (любой другой **полный request hash**) — это
`execution=ok`, пустые findings/checks, `unresolved_reason=unsupported_fixture` для каждого
критерия, partial/needs_review/score=null; CLI exit 0. Это отсутствие fixture, не ложность
математики и не сбой инструмента. Изменение допустимых interpretations сохраняет submission
hash, меняет trace.request_hash и отключает L-A1 fixture: так требует ADR §2/3. Никакой
входной hash всего request не предусмотрен, поэтому такой новый разбор сам по себе не rejected.

`DirectEvaluator` — один маленький typed Protocol для текущего внедряемого производителя
(FR-04/15, AC-04/18/21). Адаптер — доверенный код, обязан обеспечить timeout при ожидании;
Core делает один вызов без retries, не может прервать произвольный Python evaluator.
Встроенный адаптер читает только фиксированный пакетный JSON и проверяет elapsed budget;
нет provider/tool waits. `TimeoutError`/`AdapterError` — ожидаемые технические отказы;
прочие исключения остаются ошибками программы. Неуспешный/невалидный ответ не сохраняется
в trace: producers пуст, failures содержит stage/code. Успешный trace содержит producer
и hash фактического candidate (findings+decisions).

Повреждённый UTF-8 пакетной fixture, битый JSON или неверный artifact hash дают
`malformed_reply`; отсутствующий/недоступный ресурс — `adapter_error`. В обоих случаях
API возвращает технический отказ, CLI — тот же JSON и exit 3, без содержимого неисправного
ресурса в диагностике. Регрессии в `tests/test_scripted.py` читают настоящий временный файл
с байтом `0xff` и проверяют соседние границы; неожиданные ошибки reader не маскируются.

ID proposal вычисляется из request hash, Core version, failure code и validated artifact
hash/provenance: повторный replay одинаков; изменённые вход/кандидат создают новый ID.
Хранилище, жизненный цикл regrade и release не реализованы.

## Лимиты v1 и пределы доказательств

Явный отказ без усечения: raw/canonical request JSON до 1 MiB UTF-8; candidate до 512 KiB;
глубина до 32; каждый массив/объект до 1024 элементов; criteria до 128; levels на критерий
до 128; ID/версии до 256 UTF-8 bytes; числа/десятичные баллы до 128 цифр. Ошибки лимита
входа — invalid_structure (неверная строка points — invalid_bundle); кандидата — malformed_reply.
Лимиты ID и candidate оставляют место для refs/trace/uncertainties в JSON результата.
Баллы только валидируются и сравниваются точно; суммирование/scoring отложено до W09.

Тесты опровергают потерю оригинала, рассинхронизацию API/CLI, повышение полномочий и
failure→zero. Проверка import budget выявляет зависимости домена от CLI/I/O/SDK и прямые
вызовы open/eval/exec; это архитектурный guard, не sandbox для произвольного кода.
Зелёный CI не доказывает математику, teacher policy, gold/H1, live-provider надёжность или
production readiness. Независимый рецензент должен отдельно попробовать контрпример.

Отрицательный контроль самого hash-теста (подменяет проверку только в этом процессе):

```bash
.venv/bin/python - <<'PY'
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0, "tests")
suite = unittest.defaultTestLoader.loadTestsFromName(
    "test_core.CoreTests.test_hash_mutations_bundle_submission_plan"
)
with patch("caliberr.codec._verify_hash", lambda obj, path, **kw: obj["hash"]):
    result = unittest.TextTestRunner(verbosity=2).run(suite)
assert not result.wasSuccessful(), "negative control failed to detect bypass"
PY
```

Ожидаемый `FAILED (failures=1)` доказывает, что тест ловит настоящий bypass hash-границы;
после выхода процесса исходники неизменны, обычный suite должен снова пройти.

Следующий срез — **W07**: TaskCompiler/freeze и общий доверенный approval loader API/CLI
с проверкой reference именно этого содержимого bundle. Затем W08 producer и W09 scoring.
W06 не меняет принятый ADR, не вводит новых преподавательских правил и не реализует R2–R5/R6.
