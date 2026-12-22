# Прямые результаты · GPT-OSS-20B low

| Работа | Эталон | Модель | Баллы эталон / модель | Вход | Выход | Из них reasoning |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| [rational](gpt-rational/group-01/work-01/report.json) | part, part, full, full | full, full, full, full | 6 / 8 | 1826 | 483 | 211 |
| [cutoff](gpt-remaining/group-01/work-01/report.json) | full, full, full, zero | full, full, full, full | 6 / 8 | 1812 | 600 | 280 |
| [resonance](gpt-remaining/group-02/work-01/report.json) | full, full, full, full | full, full, full, full | 8 / 8 | 1816 | 695 | 337 |
| [waiting-ode](gpt-remaining/group-03/work-01/report.json) | full, full, full, full | —, —, —, — | 8 / — | — | — | — |
| [reciprocal](gpt-remaining/group-04/work-01/report.json) | full, full, part, full | full, full, full, full | 7 / 8 | 1781 | 588 | 247 |
| [endpoint-series](gpt-remaining/group-05/work-01/report.json) | full, full, full, zero | zero, part, full, zero | 6 / 3 | 1724 | 1022 | 557 |
| [trig-angle](gpt-remaining/group-06/work-01/report.json) | full, full, full, full | —, —, —, — | 8 / — | — | — | — |
| [boundary-mass](gpt-remaining/group-07/work-01/report.json) | full, part, zero, zero | —, —, —, — | 3 / — | — | — | — |

Неизвестный расход обозначен прочерком. Reasoning входит в выходные токены.

Дополнительно отправлено 8 запросов, запрошено 46400 выходных токенов.
Отчётное потребление по ответам — 8959 входных и 3388 выходных, из них 1632 reasoning.
Время двух запусков 525.180 с, ожидание 513.618 с, транспорт 11.429 с. Исторический HTTP 400 в эти цифры не включён.
