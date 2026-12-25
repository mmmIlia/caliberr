# Офлайн-пример

После [установки](../../README.md#установка) выполните из корня checkout
в активированной среде:

```bash
DEMO="$(mktemp -d)"
cp -R examples/quickstart/. "$DEMO"
cd "$DEMO"
caliberr run --config caliberr.json
```

Ответы заданы в `controlled.json`. Для этого запуска ключ, сеть и Docker
не нужны. Ожидаемые результаты ‒ `residue/a` 4/4, `residue/b` без общего
балла, `slope/a` 1.75/3.75 и `slope/b` 0/3.75. Таблица сохраняется в
`results/summary.json`. Основной пользовательский путь копирует только
`tasks/` в отдельную папку, поэтому не использует результаты этого запуска.
