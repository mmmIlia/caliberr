# Caliberr — Codex instructions

**Scope:** build the independent headless grading engine first (R0–R5). Web UI, LMS and classroom pilot are R6 **only by separate approval**. Read [README](README.md) → assigned **Ready GitHub Issue** → only the relevant sections of [architecture](docs/ARCHITECTURE.md), [requirements](docs/REQUIREMENTS.md) and [acceptance](docs/ACCEPTANCE.md). See [ENGINEERING](docs/ENGINEERING.md) for DoR/DoD and review; [DECISIONS](docs/DECISIONS.md) for authority.

1. **Build only the requested slice.** State desired behavior, non-goals and acceptance. If a decision is missing, report a precise blocker; do not invent a feature, teacher rule or framework.
2. **Smallest sound design.** A provider-independent Core; explicit task/rubric, untrusted student text, model claims, scoped mathematical verification, deterministic scoring, and external official release are separate concerns. No ORM, HTTP, GUI or provider SDK dependency in domain core.
3. **Clean macro and micro design.** Cohesive modules, stable typed boundaries, explicit state/effects/failure, readable names and tests. Prefer composition and minimum dependencies. Before adding an abstraction, explain which *current* requirement it serves; reject speculative scaffolding, duplicate policies and broad hidden catches.
4. **Boundary changes:** briefly compare practical alternatives, record an ADR for material contracts, grading semantics, security or costly dependencies. Choose implementation internals autonomously, but do not override product authority.
5. **Deliver evidence:** one coherent PR per slice, linked Issue/FR/AC, runnable Python API/CLI demonstration, positive/negative/unknown/tool-error/security tests as relevant, exact commands/results, self-review and independent review for high-impact changes. Never report unrun tests as passed.
6. **No unauthorized data/actions:** no real student records, paid provider calls, unsafe math execution, deployment, automatic grade release or secrets. Tool/provider failures cannot become student zero.
7. **Keep knowledge current:** update affected contract/docs/ADR in the same PR, not all documents reflexively; close Issue only after DoD. Report in Russian: what works, proof, limitations, blocker, next Ready item. No duplicate Kanban or one-off task files in the repo.

**Operating agreement:** [OWNER_PLAYBOOK](docs/OWNER_PLAYBOOK.md) defines authority, context/source checks, the iteration workflow and required absolute/relative status reports. Before work, verify current branch/Issue/accepted decisions; if a source cannot be read, say so rather than inventing it. Do not change Issue status without real execution evidence.

For doc changes: `python3 tools/check_repo.py && python3 -m unittest discover -s tests -v`. Implementation gates are established in W04/first code PR. Do not import old Caliber code.
