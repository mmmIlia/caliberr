# Issue #56 · продолжение сессионного прогона

[Уточнение Issue #56](https://github.com/mmmIlia/caliberr/issues/56#issuecomment-7973046520) · [PR #50](https://github.com/mmmIlia/caliberr/pull/50).

Тот же эксперимент и тот же Gemini 3.5 Flash-Lite `MEDIUM` через нативный `generateContent`. В новый каталог записаны только новые обмены и ссылки на исходные данные. Runner восстановил 17 отправок и раундов, связал исходный план и журнал по хэшам и запустил только ранее неотправленные B-session. Старые 9 начатых маршрутов, включая технические отказы, и принятые A/B′ из #55 не отправлялись снова. Лимиты, модель, стратегии, исходные задания и Docker-образ совпадают с исходными планами.

## Сопоставимые оценки

F, P и Z соответствуют 2, 1 и 0 баллам. Источники: ¹ первый проход #55, ² дополнение #56, ³ первая сессионная фаза #56, ⁴ её продолжение. Отказы не входят в парные метрики.

| Работа | Эталон | A | B′ без состояния | B-session |
|---|---:|---|---|---|
| work-10 · euler | 6 FPPF | [8 FFFF ¹](../issue-55-gemini-native-v1/work-10-A/group-01/work-01/report.json) | [8 FFFF ¹](../issue-55-gemini-native-v1/work-10-B-prime/group-01/work-01/report.json) | [8 FFFF ³](../issue-56-python-session/work-10-B-session/group-01/work-01/report.json) |
| work-04 · taylor | 5 PPPF | [отказ · `grading:provider_timeout` ²](../issue-56-python-session/work-04-A/group-01/work-01/report.json) | [5 FPPP ¹](../issue-55-gemini-native-v1/work-04-B-prime/group-01/work-01/report.json) | [отказ · `grading:provider_timeout` ³](../issue-56-python-session/work-04-B-session/group-01/work-01/report.json) |
| work-03 · integral | 5 FPZF | [8 FFFF ¹](../issue-55-gemini-native-v1/work-03-A/group-01/work-01/report.json) | [6 FPPF ¹](../issue-55-gemini-native-v1/work-03-B-prime/group-01/work-01/report.json) | [отказ · `grading:provider_error` ³](../issue-56-python-session/work-03-B-session/group-01/work-01/report.json) |
| work-07 · extrema | 7 FFFP | [8 FFFF ²](../issue-56-python-session/work-07-A/group-01/work-01/report.json) | [8 FFFF ¹](../issue-55-gemini-native-v1/work-07-B-prime/group-01/work-01/report.json) | [отказ · `grading:provider_timeout` ³](../issue-56-python-session/work-07-B-session/group-01/work-01/report.json) |
| work-05 · taylor | 3 PPZP | [5 FPPP ¹](../issue-55-gemini-native-v1/work-05-A/group-01/work-01/report.json) | [5 FPPP ¹](../issue-55-gemini-native-v1/work-05-B-prime/group-01/work-01/report.json) | [отказ · `grading:provider_error` ⁴](work-05-B-session/group-01/work-01/report.json) |
| work-01 · integral | 6 PPFF | [8 FFFF ¹](../issue-55-gemini-native-v1/work-01-A/group-01/work-01/report.json) | [8 FFFF ²](../issue-56-python-session/work-01-B-prime/group-01/work-01/report.json) | [отказ · `grading:provider_error` ⁴](work-01-B-session/group-01/work-01/report.json) |
| work-11 · euler | 5 FPPP | [5 FPPP ¹](../issue-55-gemini-native-v1/work-11-A/group-01/work-01/report.json) | [5 FPPP ¹](../issue-55-gemini-native-v1/work-11-B-prime/group-01/work-01/report.json) | [5 FPPP ⁴](work-11-B-session/group-01/work-01/report.json) |
| work-09 · extrema | 6 FFPP | [8 FFFF ¹](../issue-55-gemini-native-v1/work-09-A/group-01/work-01/report.json) | [8 FFFF ¹](../issue-55-gemini-native-v1/work-09-B-prime/group-01/work-01/report.json) | [8 FFFF ⁴](work-09-B-session/group-01/work-01/report.json) |
| work-06 · taylor | 8 FFFF | [8 FFFF ¹](../issue-55-gemini-native-v1/work-06-A/group-01/work-01/report.json) | [отказ · `grading:provider_timeout` ²](../issue-56-python-session/work-06-B-prime/group-01/work-01/report.json) | [8 FFFF ⁴](work-06-B-session/group-01/work-01/report.json) |
| work-12 · euler | 8 FFFF | [8 FFFF ¹](../issue-55-gemini-native-v1/work-12-A/group-01/work-01/report.json) | [8 FFFF ¹](../issue-55-gemini-native-v1/work-12-B-prime/group-01/work-01/report.json) | [отказ · `grading:provider_timeout` ⁴](work-12-B-session/group-01/work-01/report.json) |
| work-02 · integral | 8 FFFF | [8 FFFF ¹](../issue-55-gemini-native-v1/work-02-A/group-01/work-01/report.json) | [8 FFFF ¹](../issue-55-gemini-native-v1/work-02-B-prime/group-01/work-01/report.json) | [отказ · `grading:provider_timeout` ⁴](work-02-B-session/group-01/work-01/report.json) |
| work-08 · extrema | 8 FFFF | [8 FFFF ²](../issue-56-python-session/work-08-A/group-01/work-01/report.json) | [8 FFFF ¹](../issue-55-gemini-native-v1/work-08-B-prime/group-01/work-01/report.json) | [8 FFFF ⁴](work-08-B-session/group-01/work-01/report.json) |

Покрытие полных оценок — A 11/12, B′ 11/12, B-session 5/12. На четырёх работах с полной тройкой все три стратегии дали одинаковые векторы. Состав работ для каждого сравнения указан в `comparison.json`.

| Стратегии | Полных пар | MAE | Точные векторы | Точные уровни | Исправлены / ухудшены |
|---|---:|---|---|---|---|
| A → B′ после дополнения | 10 | 1,20 → 1,00 | 4/10 → 4/10 | 29/40 → 30/40 | 1 / 0 |
| A → B-session | 5 | 0,80 → 0,80 | 3/5 → 3/5 | 16/20 → 16/20 | 0 / 0 |
| B′ → B-session | 4 | 1,00 → 1,00 | 2/4 → 2/4 | 12/16 → 12/16 | 0 / 0 |

До дополнения в #55 было семь полных A/B′, MAE 1,29 → 1,00 и 20/28 → 21/28 точных уровней. Сессионный первый проход дал одну полную тройку, `work-10`. Для общего обзора вычислений из первой фазы, включая `work-10` и `work-03`, см. [первый отчёт #56](../issue-56-python-session/README.md).

## Математические наблюдения в продолжении

### work-05 · ряд и предел

Первый скрипт напечатал разложение \(G\), но попытка повторно разложить произведение с членами `O` завершилась `ValueError`. Второй самодостаточный скрипт перемножил полиномы и получил точный коэффициент \(-13424/2835\) при \(t^{10}\). Это полезный эталонный расчёт. Он сам по себе не проверяет, какие преобразования студента ошибочны и достаточен ли заявленный студентом остаток. Финальный запрос получил HTTP 503. [Вычисление](work-05-B-session/group-01/work-01/grading/tool-02.json) · [Квитанция](work-05-B-session/group-01/work-01/grading/exchange-03.receipt.json)

### work-01 · компенсация ошибок

Первый скрипт подтвердил, что предъявленная первообразная имеет \(F'=R\) и \(F(2)=0\). Это верная проверка двух независимых критериев. Она не доказывает правильность промежуточного разложения, где две ошибки знака компенсировались. Запрос после вычисления получил HTTP 503. [Вычисление](work-01-B-session/group-01/work-01/grading/tool-01.json) · [Квитанция](work-01-B-session/group-01/work-01/grading/exchange-02.receipt.json)

### work-11 · невязка использована в решении по критериям

Первый скрипт упал на неверном вызове `SymPy.Symbol` с аргументом `cls`. Второй независимо продифференцировал предъявленную формулу и получил \(v''-g=-t(t\cos t+3\sin t)\), как в эталоне. В итоговом объяснении модель опирается на ненулевую невязку при выставлении частичных уровней за формулу и проверку. Итог 5/8 FPPP совпал с эталоном и с ранее принятыми A и B′. Вычисление подтверждает конкретное обоснование, изменения балла между стратегиями здесь нет. [Вычисление](work-11-B-session/group-01/work-01/grading/tool-02.json) · [Итог](work-11-B-session/group-01/work-01/report.json)

### work-09 · проверено верное преобразование, ошибки остались вне проверки

Оба вызова проверяли производную. Первый получил её числитель и раскрыл предъявленную факторизацию. Второй использовал `x` из первого вызова и выписал ту же производную для положительной ветви. На \(x\ne0\) равенство \(\operatorname{sign}(x)/|x|=1/x\) подтверждает производную, за которую все стратегии дали верный полный уровень. Код не проверял неверные знаки на отрицательной ветви и пропущенное слагаемое в правом экстремуме. B-session, A и B′ одинаково завысили итог 8/8 при 6/8 FFPP. [Первый вызов](work-09-B-session/group-01/work-01/grading/tool-01.json) · [Второй вызов](work-09-B-session/group-01/work-01/grading/tool-02.json) · [Итог](work-09-B-session/group-01/work-01/report.json)

### work-06 · подтверждение правильного предела

Первый скрипт построил правильные ряды \(L,B,G\) и чётное произведение. Второй переиспользовал `GG_series` и `t` и извлёк коэффициент \(-13424/2835\) при \(t^{10}\). Итоговое обоснование приводит именно этот предел и объясняет сокращение, оценка 8/8 FFFF совпадает с эталоном и с A. Прежняя B′ отсутствует после двух отдельных отказов. [Ряд](work-06-B-session/group-01/work-01/grading/tool-01.json) · [Коэффициент](work-06-B-session/group-01/work-01/grading/tool-02.json) · [Итог](work-06-B-session/group-01/work-01/report.json)

### work-12 · подтверждённое решение, тайм-аут после TLS

SymPy подставил предъявленную формулу, проверил \(y(1)=2\), \(y'(1)=3\) и получил нулевую невязку. Следующий запрос завершился с кодом curl 28 через 119,014 с. TCP и TLS завершились в первые 0,183 с, после чего первого байта HTTP-ответа не поступило. Это конкретно исключает тайм-аут установления соединения для данного обмена. Итоговой B-session нет. [Вычисление](work-12-B-session/group-01/work-01/grading/tool-01.json) · [Квитанция](work-12-B-session/group-01/work-01/grading/exchange-02.receipt.json)

### work-02 · проверена производная, ответ не пришёл

Скрипт дифференцировал предъявленную (H) и получил (H'-R=0). На следующем запросе TLS завершился через 0,156 с, но за 119,266 с первого байта HTTP-ответа не поступило. Итоговой B-session нет. [Вычисление](work-02-B-session/group-01/work-01/grading/tool-01.json) · [Квитанция](work-02-B-session/group-01/work-01/grading/exchange-02.receipt.json)

### work-08 · предел возможностей численной проверки

Первый скрипт корректно проверил производную и вычислил значения в стационарных точках. Второй численно сравнил \(\log 3\) и \(10/9\) и не доказывает строгое неравенство, приведённое в студенческом решении. Полные 8/8 в B-session совпали с эталоном и с A/B′. Обоснование сослалось на аналитическую оценку студента. Успешный численный вызов здесь служит только проверкой правдоподобия. [Первый вызов](work-08-B-session/group-01/work-01/grading/tool-01.json) · [Второй вызов](work-08-B-session/group-01/work-01/grading/tool-02.json) · [Итог](work-08-B-session/group-01/work-01/report.json)

Из 13 новых исполнений Python 11 завершились успешно и дали корректные величины, относящиеся к задаче. В одном из этих 11 случаев польза ограничена численной пробой логарифма. Четыре успешных вызова пришлись на маршруты без принятой оценки. В пяти вызовах проверенные утверждения отражены в принятых обоснованиях на четырёх работах, иногда с опорой на несколько результатов одного расчёта. Это согласованность обоснования с выводом, а не измерение того, изменил ли инструмент решение модели. На всех сопоставимых работах сессия сохранила векторы A и B′. Все пять вторых вызовов завершились успешно, два явно использовали прежние переменные. Вместе с первой сессионной фазой это семь успешных вторых вызовов из семи. В исходном B′ #55 десять из одиннадцати вторых вызовов упали из-за отсутствующих имён.

## Сеть и расход

- Исходный #56 — 17 отправок. Для 12/17 есть usage: 34741 входных и 3786 токенов кандидата. Суммарный потолок запрошенного выхода 139264. HTTP 414.01 с. Исходы `{"timeout_unknown": 4, "ok": 12, "http_503": 1}`.
- Продолжение — 21 отправка. Для 17/21 есть usage: 52990 входных и 6151 токенов кандидата. Суммарный потолок запрошенного выхода 172032. HTTP 282.76 с. Исходы `{"ok": 17, "http_503": 2, "timeout_unknown": 2}`.
- Суммарно по #56 — 38 отправок. Для 29/38 есть usage: 87731 входных и 9937 токенов кандидата. Суммарный потолок запрошенного выхода 311296. HTTP 696.78 с. Исходы `{"timeout_unknown": 6, "ok": 29, "http_503": 3}`.

Продолжение заняло 316.17 с. Ожидание квоты — 27.92 с. Исходное ограничение — 45 отправок, остаток 7. Отдельный лимит данного продолжения — 24 отправки, остаток 3. Владелец подтвердил доступность Free-квоты. Расход при отсутствии usage неизвестен.

| Работа / раунд | Код curl | HTTP | DNS, с | TCP, с | TLS, с | Первый байт, с | Всего, с |
|---|---:|---:|---:|---:|---:|---:|---:|
| work-05-B-session / 3 | 0 | 503 | 0.005 | 0.005 | 0.143 | 0.552 | 0.553 |
| work-01-B-session / 2 | 0 | 503 | 0.003 | 0.003 | 0.262 | 1.673 | 1.674 |
| work-12-B-session / 2 | 28 | — | 0.004 | 0.005 | 0.183 | 0.000 | 119.014 |
| work-02-B-session / 2 | 28 | — | 0.005 | 0.006 | 0.156 | 0.000 | 119.266 |

Времена — накопительные отметки `curl` от начала запроса. Для ответа 503 DNS, TCP и TLS уже завершились. Значение `0` у незавершённого этапа означает, что curl не зафиксировал его завершение. Внешний watchdog при отсутствии метаданных сохраняет `null`.

[Исходный план](../issue-56-python-session/plan.json) · [Исходные квитанции](../issue-56-python-session/experiment.json) · [План продолжения](plan.json) · [Новые квитанции](experiment.json) · [Таблица и метрики](comparison.json).

Офлайн проверены точная очередь, 17 прежних отправок, предел 24, отдельный дневной бюджет, отклонение другого Docker-образа и безопасные диагностические поля при тайм-ауте. В ходе продолжения сохранены сырые wire, ответы, квитанции и вызовы Docker.

Сравниваются стратегии с разным числом обменов и разновременными модельными ответами. Успешный код подтверждает ограниченное вычисление. Для оценки вклада Python нужен отдельный контроль с сопоставимым числом обменов без инструментов.

Все восемь маршрутов из исходной очереди обработаны. Технические отказы сохранены без повторов.

Команда продолжения использует уже установленный Caliberr и приватную `GEMINI_API_KEY`. Для фактического запуска использованы HEAD кода `cdc7ece7a2ffd4067189738a5da75edf96cb80fe` и `--remaining-requests 24`. Команда показывает, как был выполнен данный этап. Использование того же исходного каталога после завершения этого этапа повторило бы его очередь.

```bash
python -I examples/experiment/targeted/run.py gemini \
  --profile examples/experiment/targeted/gemini-native-stress-v1.json \
  --baseline examples/experiment/targeted/evidence/issue-55-gemini-native-v1 \
  --resume-from examples/experiment/targeted/evidence/issue-56-python-session \
  --commit cdc7ece7a2ffd4067189738a5da75edf96cb80fe \
  --sandbox-image sha256:be69ac1db0396019ae646c3a83106ab7cdacd1d36e92a20c432be249005b136b \
  --remaining-requests 24 --transport curl --output /tmp/caliberr-issue56-resume
```
