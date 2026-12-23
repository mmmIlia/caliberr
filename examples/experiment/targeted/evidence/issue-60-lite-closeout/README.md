# Issue #60 · завершение недостающих оценок Lite

Новый каталог сохраняет попытки по четырём маршрутам из последнего дополнения [Issue #60](https://github.com/mmmIlia/caliberr/issues/60) и B+ для новых ошибочных A. Два B+ выполнены как новые попытки с первого обмена. Планы сверены с первоначальными, ранее принятые A и B+ сохранены. Сессии Python между самостоятельными попытками не переносятся. Технические отказы сохранены в [исходном прогоне](../issue-60-native-comparison/lite/experiment.json) и [первом продолжении](../issue-60-lite-continuation/experiment.json).

Профиль прежний: Gemini 3.5 Flash-Lite `MEDIUM`, native, 8192 выходных токена на отправку, HTTP до 120 с, `file-grading-8` и `file-grading-8-python`, сессия Python на оценивание. Предел 19 физических отправок подтверждён владельцем на Free. Для 503 и тайм-аута без ответа разрешён один повтор после 60 секунд с учётом Retry-After и окна квоты. Оба HTTP-обращения списываются отдельно.

## Общая таблица

F / P / Z соответствуют 2 / 1 / 0. Прочерк означает, что B+ не выбиралась. Технические отказы исключены из метрик.

| Работа | Эталон | A | B+ |
|---|---|---|---|
| work-04 | 5 PPPF | [8 FFFF](../issue-60-native-comparison/lite/work-04-A/group-01/work-01/report.json) | [5 FPPP](../issue-60-lite-continuation/work-04-B-plus/group-01/work-01/report.json) |
| work-10 | 6 FPPF | [8 FFFF](../issue-60-native-comparison/lite/work-10-A/group-01/work-01/report.json) | [6 FPPF](work-10-B-plus/group-01/work-01/report.json) |
| work-03 | 5 FPZF | [8 FFFF](../issue-60-native-comparison/lite/work-03-A/group-01/work-01/report.json) | [6 FPPF](../issue-60-lite-continuation/work-03-B-plus/group-01/work-01/report.json) |
| work-07 | 7 FFFP | [8 FFFF](../issue-60-native-comparison/lite/work-07-A/group-01/work-01/report.json) | [8 FFFF](work-07-B-plus/group-01/work-01/report.json) |
| work-05 | 3 PPZP | [8 FFFF](work-05-A/group-01/work-01/report.json) | [отказ](work-05-B-plus/group-01/work-01/report.json) |
| work-01 | 6 PPFF | [8 FFFF](work-01-A/group-01/work-01/report.json) | [отказ](work-01-B-plus/group-01/work-01/report.json) |
| work-11 | 5 FPPP | [5 FPPP](../issue-60-lite-continuation/work-11-A/group-01/work-01/report.json) | [5 FPPP](../issue-60-lite-continuation/work-11-B-plus/group-01/work-01/report.json) |
| work-09 | 6 FFPP | [8 FFFF](../issue-60-lite-continuation/work-09-A/group-01/work-01/report.json) | [8 FFFF](../issue-60-lite-continuation/work-09-B-plus/group-01/work-01/report.json) |
| work-06 | 8 FFFF | [8 FFFF](../issue-60-lite-continuation/work-06-A/group-01/work-01/report.json) | — |
| work-12 | 8 FFFF | [8 FFFF](../issue-60-lite-continuation/work-12-A/group-01/work-01/report.json) | — |
| work-02 | 8 FFFF | [8 FFFF](../issue-60-lite-continuation/work-02-A/group-01/work-01/report.json) | — |
| work-08 | 8 FFFF | [8 FFFF](../issue-60-lite-continuation/work-08-A/group-01/work-01/report.json) | — |

Полных A 12/12, MAE 1,50, точных векторов 5/12, точных уровней 32/48. Полных B+ 6 из 8 выбранных. Контроль `work-11` уже выполнен с точным вектором.

На 6 полных парах MAE 1,83 → 0,67, уровни 14/24 → 18/24, точные векторы 1/6 → 2/6. Исправлены 5 уровней, ухудшены 1. Состав пар и метрики в [comparison.json](comparison.json).

## Предметный разбор

- **work-10, дифференциальное уравнение.** A дала 8 `FFFF`, B+ — 6 `FPPF`, точный вектор. Python продифференцировал предъявленные студентом функции. Получил $H'-g=0$, $J'-tg=t\cos t$ и $v''-g=t\sin t-\cos t$. Первый результат отделил верный интеграл от неверного. Второй вызов подтвердил $J'-tg$ с переменными из той же сессии. Финал правильно снизил два критерия, но ошибочно написал о нарушении начальных условий. Python подтвердил $v(0)=2$, $v'(0)=-1$, а значит $y(1)=2$, $y'(1)=3$. Тайм-аут между вызовами восстановился с первого повтора. Второй HTTP-запрос передал тот же `functionResponse`. [Первый Python](work-10-B-plus/group-01/work-01/grading/tool-01.json) · [Второй Python](work-10-B-plus/group-01/work-01/grading/tool-02.json) · [Оценка](work-10-B-plus/group-01/work-01/report.json).
- **work-07, экстремумы.** A и B+ дали 8 `FFFF` при эталоне 7 `FFFP`. Первый Python подставил пять известных корней в производную. Второй подставил уже готовое студенческое $584/9$ вместо вычисления $f(-2/3)$ из исходной функции и численно подтвердил ошибочное сравнение. Точная подстановка даёт $f(-2/3)=194/9-204\log(2/3)$. Разность $f(-2)-f(-2/3)=2128/9-204\log 3>0$ по $\log 3<10/9$. Глобальный максимум отрицательной компоненты достигается при $-2$. Финал сохранил ошибочный полный уровень. [Проверка корней](work-07-B-plus/group-01/work-01/grading/tool-01.json) · [Ошибочный вход второй проверки](work-07-B-plus/group-01/work-01/grading/tool-02.json) · [Оценка](work-07-B-plus/group-01/work-01/report.json).
- Предыдущие четыре пары и их разбор сохранены. `work-03` выявила ошибку в первообразной, но сохранила лишний частичный уровень за неверную проверку. `work-04` получила правильную сумму при двух ошибочных уровнях. У `work-09` инструмент проверил корни, а ошибки были в знаках производной и значениях функции. На контроле `work-11` обе стратегии совпали с эталоном. [Разбор предыдущих пар](../issue-60-lite-continuation/README.md#предметный-разбор).
- **work-01, рациональный интеграл.** A дала 8 `FFFF`, эталон 6 `PPFF`. В остатке при $Q^2$ у студента $+2u$ вместо $-2u$, поэтому $R_{\text{студ}}-R=4u/Q^2$. Студент затем записал $+1/Q$ как интеграл от $+2u/Q^2$, хотя его производная имеет противоположный знак. Две ошибки компенсируются. Python проверил оба утверждения отдельно и получил $R-R_{\text{студ}}=-4u/Q^2$ и $F'-R=0$. [Разложение, производная и нормировка](work-01-B-plus/group-01/work-01/grading/tool-01.json).
  Второй Python сформировал обе дроби с общим знаменателем, переиспользовав выражения из сессии. Последний обмен с обоими результатами дважды исчерпал HTTP-тайм-аут. У B+ нет итоговых уровней. [Второй Python](work-01-B-plus/group-01/work-01/grading/tool-02.json) · [Квитанция повтора](work-01-B-plus/group-01/work-01/grading/exchange-03-send-02.receipt.json) · [Отчёт об отказе](work-01-B-plus/group-01/work-01/report.json).
- **work-05, ряд Тейлора.** A дала 8 `FFFF`, эталон 3 `PPZP`. Ошибки независимы: у $t^7$ в тангенсе знак должен быть положительным, а обратный знаменатель нужен с членом $+t^8$. Нечётная неопределённая добавка $ct^9$ в $G$ даёт чётную добавку $-2ct^{10}$ в произведении. Ссылка студента на чётность поэтому не обосновывает предел. Первый Python в B+ успел напечатать правильные коэффициенты $-17/2520$ при $t^8$ в логарифме и $1201/1260$, $4909/45360$ при $t^8$, $t^9$ в $G$. При попытке вместо извлечения коэффициента разложить частное с объектами `O(...)` SymPy выбросил `ValueError`. Сохранены и полезный stdout, и исключение. [Прямой ответ](work-05-A/group-01/work-01/report.json) · [Первый Python](work-05-B-plus/group-01/work-01/grading/tool-01.json).
  Проверка могла помочь снизить уровень ряда и произведения. Оба HTTP-обращения с результатом завершились до ответа по тайм-ауту. Итог B+ и влияние вычислений на уровни неизвестны. [Запрос с результатом Python](work-05-B-plus/group-01/work-01/grading/exchange-02.wire.json) · [Квитанция повтора](work-05-B-plus/group-01/work-01/grading/exchange-02-send-02.receipt.json) · [Отчёт об отказе](work-05-B-plus/group-01/work-01/report.json).

Практическое ограничение видно в двух разных местах. Для `work-07` модель проверила арифметику на ошибочной предпосылке. Для `work-03` она получила корректную невязку, но не выполнила условие рубрики. На `work-10` проверка точного выражения улучшила уровни, хотя объяснение осталось частично неверным. Выборка B+ смещена к ошибкам A, а стратегия одновременно меняет инструкцию и доступ к Python.

## Отправки и ограничения

- Новые ответы — 30269 входных и 3180 выходных токенов по 11 ответам. Thinking — 3169 (1 ответов с полем).
- Все ответы Lite, включая предыдущие этапы — 96649 входных и 10345 выходных токенов по 36 ответам. Thinking — 5824 (3 ответов с полем).

Физических отправок 18/19, логических обменов 13/14, повторов 5. Суммарно Lite 47/48. Новый запрошенный максимум выхода 147456 токенов. В новых маршрутах 7 вызовов Python. Из них 6 завершились `ok`. Повтор одного HTTP-обращения сохранял историю, инструменты повторно не вызывались. Стенное время 1169.64 с, ожидание 311.73 с. Максимум за скользящие 60 секунд — 6 отправок и 24415 учтённых входных токенов. Расход при отсутствии usage неизвестен.

| Маршрут / раунд / отправка | Исход | TLS, с | Первый байт, с | HTTP, с |
|---|---|---:|---:|---:|
| work-10-B-plus / 2 / 1 | `timeout_unknown` | 0.144 | — | 120.03 |
| work-10-B-plus / 2 / 2 | `ok` | 0.206 | 2.971 | 3.00 |
| work-01-A / 1 / 1 | `timeout_unknown` | 0.230 | — | 120.03 |
| work-01-A / 1 / 2 | `ok` | 0.310 | 1.657 | 1.69 |
| work-01-B-plus / 3 / 1 | `timeout_unknown` | 0.188 | — | 120.03 |
| work-01-B-plus / 3 / 2 | `timeout_unknown` | 0.199 | — | 120.03 |
| work-05-A / 1 / 1 | `timeout_unknown` | 0.235 | — | 120.02 |
| work-05-A / 1 / 2 | `ok` | 0.207 | 7.019 | 7.05 |
| work-05-B-plus / 2 / 1 | `timeout_unknown` | 0.135 | — | 120.04 |
| work-05-B-plus / 2 / 2 | `timeout_unknown` | 0.196 | — | 101.41 |

Все разрешённые маршруты получили попытку. Технически незавершённые оценки отмечены в таблице.

Офлайн проверены 503→200, исчерпание повторов, тайм-аут без ответа, списание бюджета, единственное исполнение Python через штатный Dialogue при 503 на продолжении, связь двух исходных журналов и отбор только недостающих оценок. Каждый фактический запрос и ответ сверены с квитанцией, повтор сверяется по байтам. Выводы ограничены выбранными ошибочными A и одним контролем.

Команда фактического запуска из установленного пакета и приватного окружения:

```bash
python -I examples/experiment/targeted/run.py gemini \
  --profile examples/experiment/targeted/gemini-lite-closeout-v1.json \
  --commit f92c4d2bde3850d35ebe82844d4bbc171b0ab062 \
  --sandbox-image sha256:be69ac1db0396019ae646c3a83106ab7cdacd1d36e92a20c432be249005b136b \
  --remaining-requests 19 --transport curl \
  --unfinished-from examples/experiment/targeted/evidence/issue-60-native-comparison/lite \
    examples/experiment/targeted/evidence/issue-60-lite-continuation \
  --missing work-10-B-plus work-07-B-plus work-01-A work-05-A \
  --output /private/tmp/caliberr-issue60-partial/close-live
```

[Замороженный план](plan.json) · [Журнал](experiment.json) · [Профиль](../../gemini-lite-closeout-v1.json).
