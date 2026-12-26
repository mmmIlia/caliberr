# Итоговое сравнение A–D

Одинаковые шесть работ из двенадцати замороженных. Результаты получены в двух запусках.
Для C/A-I 01 в основную строку включён результат продолжения. Исходная попытка
с локальным отказом сохранена, расход учитывается отдельно в двух журналах.

| Стратегия | Полные / 6 | Отказы | Не завершены | Точные / 6 | Уровни | Норм. MAE | Запросы | Матем. действия |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 6/6 | 0 | 0 | 6/6 | 26/26 | 0.0% | 6 | 0 |
| B | 5/6 | 1 | 0 | 5/6 | 20/20 | 0.0% | 6 | 0 |
| C | 5/6 | 1 | 0 | 5/6 | 20/20 | 0.0% | 12 | 0 |
| D | 3/6 | 3 | 0 | 3/6 | 10/10 | 0.0% | 11 | 1 |
| all_max | 6/6 | 0 | 0 | 3/6 | 19/26 | 18.8% | 0 | 0 |

MAE рассчитан по полным результатам. Совпадения уровней используют известные уровни.

| Контраст | Общие полные | Rescue | Harm | Норм. MAE до → после |
| --- | ---: | ---: | ---: | --- |
| B-A | 5/6 | 0 | 0 | 0.0% → 0.0% |
| C-A | 5/6 | 0 | 0 | 0.0% → 0.0% |
| D-B | 3/6 | 0 | 0 | 0.0% → 0.0% |
| D-C | 3/6 | 0 | 0 | 0.0% → 0.0% |

| Задание | Работа | Эталон | A | B | C | D |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| ai-fun | work-01 | 12 | [12](../test/A/group-02/work-01/report.json) | [12](../test/B/group-02/work-01/report.json) | [12](../continuation/test/C-remaining/group-01/work-01/report.json) | [technical_failure](../continuation/test/D-remaining/group-01/work-01/report.json) |
| ai-fun | work-04 | 10 | [10](../test/A/group-02/work-02/report.json) | [technical_failure](../test/B/group-02/work-02/report.json) | [technical_failure](../continuation/test/C-remaining/group-01/work-02/report.json) | [technical_failure](../continuation/test/D-remaining/group-01/work-02/report.json) |
| aiv-complex | work-01 | 8 | [8](../test/A/group-03/work-01/report.json) | [8](../test/B/group-03/work-01/report.json) | [8](../continuation/test/C-remaining/group-02/work-01/report.json) | [technical_failure](../continuation/test/D-remaining/group-02/work-01/report.json) |
| aiv-complex | work-03 | 3 | [3](../test/A/group-03/work-02/report.json) | [3](../test/B/group-03/work-02/report.json) | [3](../continuation/test/C-remaining/group-02/work-02/report.json) | [3](../continuation/test/D-remaining/group-02/work-02/report.json) |
| b1-int | work-01 | 6 | [6](../test/A/group-01/work-01/report.json) | [6](../test/B/group-01/work-01/report.json) | [6](../test/C/group-01/work-01/report.json) | [6](../continuation/test/D-b1/group-01/work-01/report.json) |
| b1-int | work-03 | 4 | [4](../test/A/group-01/work-02/report.json) | [4](../test/B/group-01/work-02/report.json) | [4](../test/C/group-01/work-02/report.json) | [4](../continuation/test/D-b1/group-01/work-02/report.json) |

## Расход по журналам

| Запуск | Факт. запросы | Запрошено на выход | Отчётный вход | Отчётный выход | Суммарно, с | Ожидание, с | Транспорт, с |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Первый | 17 | 94208 | 28549 | 33967 | 604.99 | 541.48 | 63.25 |
| Продолжение | 18 | 58707 | 28306 | 24345 | 710.36 | 653.62 | 55.96 |

Колонки токенов используют поля usage в сохранённых ответах. Groq Dashboard
дополнительно показывает расход запросов HTTP 400 без usage. С ними первый запуск
израсходовал 30 710 входных и 36 407 выходных токенов, продолжение — 34 421 и 29 863.
Оба запуска вместе — 65 131 входной и 66 270 выходных токенов по журналу Groq.

| Стратегия | Факт. запросы | Запрошено на выход | Отчётный вход | Отчётный выход |
| --- | ---: | ---: | ---: | ---: |
| A | 6 | 49152 | 10347 | 13455 |
| B | 6 | 24576 | 9324 | 9389 |
| C | 12 | 49152 | 22331 | 24590 |
| D | 11 | 30035 | 14853 | 10878 |

## Инструменты и отказы

- D / aiv-complex / work-01 · `python_execute` · `ok`.
- D / ai-fun / work-01 · `analysis:provider_error`.
- B / ai-fun / work-04 · `grading:provider_error`.
- C / ai-fun / work-04 · `analysis:invalid_tool_call_or_final`.
- D / ai-fun / work-04 · `analysis:provider_error`.
- D / aiv-complex / work-01 · `grading:provider_error`.
