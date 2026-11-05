#!/usr/bin/env python3
"""Generate the owner-readable ordered roadmap from the sole planned-work register."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / 'planning' / 'work_items.json'
OUT = ROOT / 'docs' / 'ROADMAP.md'


def render(items: list[dict]) -> str:
    chunks = [
        '# Caliberr — пошаговый план: сначала движок\n',
        '> **План от 5 ноября 2026 года, НЕ отчёт о выполнении.** Здесь одна последовательность работ, а не вторая канбан-доска. Выполнение подтверждается GitHub Issue → PR → тестами → приёмкой. Независимые ветви и исследования могут идти параллельно.\n',
        '**R0–R5: движок без сайта, W06 — первый запускаемый Core, W24 — полноценная проверка КР через API/CLI, W29 — релиз-кандидат движка. R6 (W30–W33): только по отдельному решению — HTTP, batch, сайт, пилот.** Это план, не текущий статус: смотри Issues/PR/CI.\n',
        '| № | Этап | Что делаем и зачем | Что будет работать / как принять | Зависит от | Механизмы | GitHub Issue |',
        '| --- | --- | --- | --- | --- | --- | --- |',
    ]
    for w in items:
        def clean(s: str) -> str:
            return str(s).replace('|', '\\|').replace('\n', ' ').strip()
        chunks.append('| {id} | {phase} | **{name}** — {why} | {outcome} | {deps} | {cids} | {issue} |'.format(
            id=w['id'], phase=w['phase'], name=clean(w['name_ru']), why=clean(w['why_ru']),
            outcome=clean(w['outcome_ru']), deps=', '.join(w['depends_on']) or '—',
            cids=', '.join(w['capabilities']) or '—', issue=(f"[Открыть]({w['issue_url']})" if w.get('issue_url') else '—')
        ))
    chunks += [
        '\n## Точка завершения движка и отложенный продукт',
        '\n- **W29 = headless engine release candidate.** Сайт, HTTP и batch не являются условиями завершения движка.',
        '- **W30–W33 = отложенные, необязательные расширения**, требующие отдельного owner approval. Их присутствие в списке не означает обязательство немедленно реализовать.',
        '\n## Параллельные исследования и проверки продукта',
        '\n- **С W01:** синтетические фикстуры, проверка критериев, измерительный стенд. Экспертный gold только при наличии прав. Прямой LLM-оценщик — **контрольный алгоритм**, не вся архитектура.',
        '- **Для каждого механизма:** положительные/отрицательные/unknown тесты, затем абляции при достаточных данных. По одному примеру нельзя заявлять повышение H1.',
        '- **До W29:** демонстрируем только библиотеку/CLI и структурированный машинный отчёт; **сайт намеренно отложен**. R6 требует отдельного согласования.',
        '- **К W29:** право на реальный inference/данные при необходимости, отделение proposal от официальной оценки, отрицательные тесты и чёткие ограничения качества. **R6** добавляет соответствующие UI/deploy/security/recovery требования.',
        '\n## Что не делаем сейчас, но сохраняем в резерве',
        '\n' + (ROOT / 'planning' / 'FUTURE.md').read_text(encoding='utf-8').strip(),
        '\n## Как определяем выполнение и следующий шаг',
        '\n- **Статус:** таблица показывает результат, который мы *хотим* получить; принадлежность к R0–R6 не означает «сделано».',
        '- **Выполнение в GitHub:** Ready-задача → Issue с FR/NFR/AC → код/тесты → PR → независимая приёмка DoD; у Issue ровно один `status:*`.',
        '- **Контроль владельца:** эта таблица — маршрут; GitHub Issues/PR/CI — актуальный факт. Notion, если подключим, — только датированная сводка, без автоматической синхронизации.',
        '- **Следующее действие:** закрыть открытые условия R0, после этого брать по одной маленькой Ready-задаче для нового Core. Каждая должна иметь вход/выход, AC, демонстрацию и проверку.',
        '',
    ]
    return '\n'.join(chunks)


def main() -> None:
    items = json.loads(PLAN.read_text(encoding='utf-8'))['items']
    OUT.write_text(render(items), encoding='utf-8')
    print(f'Generated {OUT.relative_to(ROOT)} from {len(items)} planned outcomes')


if __name__ == '__main__':
    main()
