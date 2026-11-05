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
        '# Caliberr — единый последовательный план разработки\n',
        '> **План от 5 ноября 2026 года, НЕ отчёт о выполнении.** Здесь одна последовательность работ, а не вторая канбан-доска. Выполнение подтверждается GitHub Issue → PR → тестами → приёмкой. Независимые ветви и исследования могут идти параллельно.\n',
        '**Начало последовательности — [W01](https://github.com/mmmIlia/caliberr/issues/1); далее W02/W03.** **Первый сайт-MVP — W09; содержательная проверка с причинами ошибок — W24.** Это план, не текущий статус: смотри связанные Issues/PR/CI.\n',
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
        '\n## Параллельные исследования и проверки продукта',
        '\n- **С W01:** синтетические фикстуры, проверка критериев, измерительный стенд. Экспертный gold только при наличии прав. Прямой LLM-оценщик — **контрольный алгоритм**, не вся архитектура.',
        '- **Для каждого механизма:** положительные/отрицательные/unknown тесты, затем абляции при достаточных данных. По одному примеру нельзя заявлять повышение H1.',
        '- **В W09/W14/W20/W24:** последовательно показываем живой преподавательский UI. Не откладываем интерфейс до W29.',
        '- **До W32:** права на данные, отделение AI proposal от официальной оценки, безопасность, recovery, экспертный benchmark и угроза-модель должны быть приняты.',
        '\n## Что не делаем сейчас, но сохраняем в резерве',
        '\n' + (ROOT / 'planning' / 'FUTURE.md').read_text(encoding='utf-8').strip(),
        '\n## Как определяем выполнение и следующий шаг',
        '\n- **Статус:** таблица показывает результат, который мы *хотим* получить; принадлежность к R0–R6 не означает «сделано».',
        '- **Выполнение в GitHub:** Ready-задача → Issue с FR/NFR/AC → код/тесты → PR → независимая приёмка DoD; у Issue ровно один `status:*`.',
        '- **Контроль владельца:** эта таблица — маршрут; GitHub Issues/PR/CI — актуальный факт. Notion, если подключим, — только датированная сводка, без автоматической синхронизации.',
        '- **Следующее действие:** принять или поправить [решения](DECISIONS.md) и [архитектуру](ARCHITECTURE.md), затем подготовить 2–3 небольшие Ready-задачи W02–W04, а не команду «построй всё».',
        '',
    ]
    return '\n'.join(chunks)


def main() -> None:
    items = json.loads(PLAN.read_text(encoding='utf-8'))['items']
    OUT.write_text(render(items), encoding='utf-8')
    print(f'Generated {OUT.relative_to(ROOT)} from {len(items)} planned outcomes')


if __name__ == '__main__':
    main()
