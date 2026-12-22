# test · live

| Arm | Complete | Partial | Technical | Missing / incomplete | Exact / all | Calls | Requested output |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 6 | 0 | 0 | 0 | 6/6 | 6 | 49152 |
| B | 5 | 0 | 1 | 0 | 5/6 | 6 | 24576 |
| C | 2 | 0 | 1 | 3 | 2/6 | 6 | 24576 |
| D | 0 | 0 | 0 | 6 | 0/6 | 0 | 0 |
| all_max | 6 | 0 | 0 | 0 | 3/6 | 0 | 0 |

| Contrast | Complete pairs | Normalized MAE | Rescue | Harm |
| --- | ---: | --- | ---: | ---: |
| B-A | 5 | 0 / 0 | 0 | 0 |
| C-A | 2 | 0 / 0 | 0 | 0 |
| D-B | 0 | None / None | 0 | 0 |
| D-C | 0 | None / None | 0 | 0 |

## Ручная проверка

Структурные результаты в comparison.json требуют предметного прочтения.
Сверьте формулу, предпосылки, результат вызова, использование заметок и итоговый уровень.

- C / ai-fun / work-01 · grading:provider_error
- D / ai-fun / work-01 · missing
- B / ai-fun / work-04 · grading:provider_error
- C / ai-fun / work-04 · missing
- D / ai-fun / work-04 · missing
- C / aiv-complex / work-01 · missing
- D / aiv-complex / work-01 · missing
- C / aiv-complex / work-03 · missing
- D / aiv-complex / work-03 · missing
- D / b1-int / work-01 · missing
- D / b1-int / work-03 · missing

## Отчёты работ

- ai-fun / work-01 · [A](A/group-02/work-01/report.json), [B](B/group-02/work-01/report.json), [C](C/group-02/work-01/report.json)
- ai-fun / work-04 · [A](A/group-02/work-02/report.json), [B](B/group-02/work-02/report.json)
- aiv-complex / work-01 · [A](A/group-03/work-01/report.json), [B](B/group-03/work-01/report.json)
- aiv-complex / work-03 · [A](A/group-03/work-02/report.json), [B](B/group-03/work-02/report.json)
- b1-int / work-01 · [A](A/group-01/work-01/report.json), [B](B/group-01/work-01/report.json), [C](C/group-01/work-01/report.json)
- b1-int / work-03 · [A](A/group-01/work-02/report.json), [B](B/group-01/work-02/report.json), [C](C/group-01/work-02/report.json)
