# Technology decisions to make during the first implementation ADR

**No code stack is unconditionally prescribed today.** Macro boundaries and quality gates are fixed; the engineer proposes the smallest technically justified set of implementation choices during W03/W04. Options below are *engineering hypotheses*, not technology mandates.

W04 selects only the Python development harness in [ADR-0002](../adr/0002-python-quality-harness.md):
Python 3.12, stdlib venv/pip/unittest, Ruff and mypy. Product serialization, CAS and provider
choices below remain open; the harness does not select them.

| Boundary | Practical candidate | Alternative / decision factors |
| --- | --- | --- |
| Pure mathematical Core | Python 3.12+, typed domain interfaces | Python has mature CAS/LLM tool ecosystem; enforce no web/ORM import and dependency direction |
| Typed serialization | Pydantic or dataclasses + explicit JSON Schema | Pick minimal stable contract semantics, avoid leaking provider dicts into domain |
| Real/complex CAS | SymPy for selected exact checks, safe parsing | mpmath for diagnosis only; CAS cannot certify arbitrary analytic proof or branch conditions |
| SMT/formal | Z3/Lean only in scoped plugins later | High complexity; show math claim scope and formalization errors |
| Provider interface | Small port + adapters | No default provider until owner budget and data residency approval |
| Web/API | Deferred to R6: optional HTTP service and teacher studio | No frontend choice/build in R0–R5; ship Python API/CLI engine |
| Persistence/jobs | PostgreSQL and bounded worker queue if needed | No storage before first vertical contract; immutable events, retry/idempotency always required for live jobs |
| Testing | Python unit/property/contract; browser Playwright; static typing/lint | Choose commands and pin versions in the first implementation PR; never claim a command is wired before it exists |

**Required ADR:** choose actual versions/tools, alternatives, security/operations tradeoffs and exact commands. Avoid generic framework/plugin architecture for hypothetical 38 separate systems. Architecture portability is a *behavioral property measured by adding a real plugin*, not a folder hierarchy.
