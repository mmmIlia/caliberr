# Engineering workflow and code-quality gates

**Goal:** professional, maintainable code at architectural and local levels. No file structure, class count or framework pattern is mandated by the documentation. Enforcement is through executable contracts, review and negative tests; **quality is never literally guaranteed** by writing instructions.

## Single work cycle

1. **Choose next bounded item** from [Roadmap](ROADMAP.md); open/link a GitHub Issue with FR/NFR/AC, owner, scope/non-goals, dependencies and allowed external actions. Status `Ready` only if DoR passed.
2. **Short design before coding:** options and tradeoffs when nontrivial; pick simplest sufficient approach consistent with clean boundaries. Material API/data/scoring/security choices → RFC → accepted ADR. Codex can design internals; cannot invent teacher grading policy.
3. **Small vertical change:** code + tests + one reproducible Python API/CLI demonstration (browser only for future UI work); no speculative generic framework, excessive indirection or boilerplate to impress review.
4. **Self-review:** architecture cohesion and dependency direction; contracts; naming; duplication; failure modes; numerical/math correctness; privacy; test meaningfulness; rollback; doc drift.
5. **PR + independent review:** link Issue/FR/NFR/AC and exact executed commands/results; run automated checks, show failures honestly. Mathematics/scoring/security cannot be accepted by CI alone.
6. **Verify and accept:** reviewer checks AC including wrong, unknown, timeout, adversarial cases, regression and UI only for a future authorized adapter. Merge only with approval; close Issue only when DoD achieved; update work item and single owner report.

## DoR — Definition of Ready

Issue identifies: specific user/technical problem, desired end-to-end result, boundary touched, FR/NFR references, observable acceptance cases (valid, invalid, unsupported/failure), fixture and source rights, dependency/owner policy, non-goals, expected demo, privacy/egress permissions and a finite completion condition. If a policy decision is missing, mark `Blocked` and prepare it; do not silently guess.

## DoD — Definition of Done

Relevant behavior works **through promised boundary**, not merely a class; actual commands and CI pass or deviations documented; AC evidence is attached; code is typed/idiomatic/readable; regression/security/error paths exercised; no hidden assumptions or unsupported math claims; docs and ADR updated; independent reviewer accepts PR; stage register/Issue links and owner pulse updated. For research DoD is reproducible experiment and conclusion including negative results, not “hypothesis confirmed”.

## Anti-overengineering review

For every new dependency, framework, public abstraction or concurrency feature, identify the **current** FR/AC requiring it, which simpler approach is insufficient and a test proving value. Avoid unused configuration, deeply nested abstractions, duplicated state and mocked-only tests. Review what can be deleted without changing observable behavior. Code must improve overall maintainability, not merely pass green CI.

## Quality review rubric

- **Architecture:** no domain→framework/provider dependency; no circular imports; components single coherent responsibility; no premature “agent swarm”, ORM in core or business rules in prompts.
- **Correctness:** source and rubric versions preserved; correct status taxonomy; deterministic numeric scoring; method constraints; mathematical assumptions explicit; tests for counterexamples and false positives.
- **Implementation:** expressive naming, small readable functions, constrained state and side effects, type checking, minimal dependency set, no broad catches hiding errors, purposeful comments and API docs.
- **Tests:** behavior-based, with independent oracles and negative cases; avoid testing only mocks/JSON schemas; actual provider calls separate from deterministic CI.
- **Operations:** migration/rollback, retry/idempotency, logging privacy, bounded time/cost and secure config.

Reference principles: [Google Engineering Practices](https://google.github.io/eng-practices/review/) and [OpenAI guidance on compact AGENTS.md](https://openai.com/index/harness-engineering/); apply as engineering ideas, not as a claim of official compliance.

## What counts as real verification

Tests are **evidence, not a scorecard**. For each consequential change, name plausible failure modes and a check that would fail if the implementation were subtly wrong. Prefer independent mathematical oracles, counterexamples, boundary/domain cases and metamorphic or property-based checks where they actually expose defects. Separate implementation from adversarial review: the reviewer tries to falsify assumptions and test setup, not just rerun happy paths. A discovered defect gets a minimal regression case. Documentation-only CI proves only documentation integrity.

Report **what invariant each test checks, what it cannot establish, and the most important untested scenario**. A large test count, green CI or coverage percent never suffices as correctness evidence.

## Executable gates (W04)

Use the exact setup/check commands in [README](../README.md#локальная-разработка-и-проверки-w04).
[ADR-0002](../adr/0002-python-quality-harness.md) records the tooling decision for
[Issue #4](https://github.com/mmmIlia/caliberr/issues/4), NFR-05/06/12.
W06 activates the first offline scripted Core contract, not mathematical grading.
[Executable examples and limits](../examples/w06/README.md) distinguish the implemented
contract/failure/authority evidence from future mathematical and scoring acceptance.

| Active now | Detects / limits |
| --- | --- |
| `pip install -r requirements-dev.txt`, `pip check` | Exact direct/transitive tool versions, wheel SHA-256 validation, no source builds, installed dependency compatibility. Hashes do not prove upstream code is safe. |
| `pip install --no-build-isolation --no-deps -e .` | Installs the local Core and console script using the pinned build tool; no runtime dependencies. |
| `ruff format --check .` | Formatting drift in Python files. |
| `ruff check .` | Undefined/unused names, broken imports ordering, selected syntax/control-flow mistakes (E4/E7/E9/F/I). Not architectural or mathematical correctness. |
| `mypy` | Strict checking of all discovered Python files, including test bodies; missing annotations, incompatible annotated arguments/returns. The existing JSON plan remains `Any` inside `dict[str, Any]`; this is not schema validation. |
| `tools/check_repo.py` + `unittest discover -s tests -v` | Docs/plan integrity plus strict Core request/candidate validation, source/hash/replay, API/installed CLI parity, failure/authority scenarios and dependency direction. No mathematical grading or gold evidence. |

Ruff and mypy discover Python files from the repository root, including the W06 `caliberr`
package and Core tests. Add discoverable `test_*.py` tests under `tests`;
subdirectories need to support unittest discovery. Keep any third-party environments
outside the repo or in the standard ignored `.venv`. Existing standalone tools use `tools` as
the mypy import path; test imports have a narrowly scoped E402 exemption for their explicit
path setup. Do not copy that workaround into a future packaged Core.

| Activation trigger (same feature PR) | Required evidence |
| --- | --- |
| W03 accepted public contracts; first implementation in W06 | Typed API and round-trip/version/invalid-input contract tests derived from the accepted ADR and W02 examples; pick serialization there. Preserve orthogonal completeness/review/failure semantics. |
| First Core package / adapters in W06 | Executable dependency-direction check: forbid domain imports of CLI/I/O/provider/web/ORM; API/CLI parity and offline scripted demo (AC-18/21). Extend environment pins if actual runtime dependencies appear. |
| First rubric aggregation / scoring implementation (W06–W09 as applicable) | Frozen-input determinism, allowed levels, exact numeric boundary cases, unresolved criteria and failure never becoming zero; follow only accepted teacher policy (AC-01/02/04). |
| First provider/tool boundary (W07–W09 as applicable) | Malformed replies, timeout, unknown/unsupported/tool_error, bounded retries and injection-as-data; synthetic offline adapters in CI (AC-03/04). |
| First scoped mathematical checker | Independent positive/near-miss/negative oracles, domain/branch assumptions, adversarial/property or metamorphic tests where useful (AC-08/09/10/20); no schema-validity-as-math-proof claim. |

No skipped placeholder, coverage threshold or math-test dependency stands in for these gates.
W03 remains free to choose dataclasses/validation libraries without a framework dependency
from this harness. Before W04 is accepted, review its conventions against the then-current
W03 contracts; if still unaccepted, record that limitation. Independent review and owner
acceptance remain separate from CI; keep Issue #4 open until DoD.

Reproduce a temporary negative control from the repository root (POSIX shell):

```bash
caliberr_backup=$(mktemp)
cp tools/build_plan.py "$caliberr_backup"
trap 'cp "$caliberr_backup" tools/build_plan.py; rm -f "$caliberr_backup"' EXIT
python3.12 - <<'PY'
from pathlib import Path
path = Path("tools/build_plan.py")
text = path.read_text(encoding="utf-8")
assert 'return "\\n".join(chunks)' in text
path.write_text(text.replace('return "\\n".join(chunks)', 'return 42'), encoding="utf-8")
PY
.venv/bin/python -m mypy
# Expected: incompatible return value type (got "int", expected "str"), exit 1.
cp "$caliberr_backup" tools/build_plan.py
rm "$caliberr_backup"
trap - EXIT
.venv/bin/python -m mypy
# Expected: success, exit 0; then run all README checks.
```

## Source availability and non-code deliverables

The [operating agreement](OWNER_PLAYBOOK.md) governs role boundaries, recovering project context and owner reports. Check live `main`, Issue, normative decisions and available permissions before implementation. If a source is inaccessible, flag the precise limitation; do not silently substitute assumptions. For W02 fixtures and W04 tooling, require **their own promised artifacts and adversarial evidence**; an executable Core demo and Core-only math tests cannot be demanded before Core exists.

## Status, ownership and reports

GitHub Issues = live execution. Suggested states `Backlog → Ready → In progress → PR review → Verification → Done`, plus `Blocked` and `Parked`. Work-item JSON is an ordered **scope** record and must not become a competing manually-updated Kanban. Update it at stage acceptance and include exact evidence links; any manual Notion overview is dated and non-live.

**Per-PR owner report (Russian):** outcome demonstrably working; tests run and not run; risks/unsupported; changed contracts/ADR; status of linked Issue; next one Ready item and reason. No background status claims unless actual automation configured.
