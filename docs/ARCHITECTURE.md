# Target architecture · behavioral boundaries v0.1

**Status:** architecture proposal constrained by owner decisions, not an instruction to create specific classes/files. Independent *modular monolith with a headless Core*. R0–R5 must run headlessly as library/CLI, without a browser, DB or LMS. A strategy invokes only applicable submodules; the word “Frankenstein” refers to a **complete catalogue of capabilities**, not a requirement for a 38-agent pipeline or 38 services.

## End-to-end logical flow

```text
[0] Teacher task + rubric + references + constraints
       ↓ compile/lint/approve/freeze → AssessmentBundle (per version)
[1] Exact text/LaTeX → normalization & source anchors → GroundedSubmission
[2] Capability detection + bounded strategy plan (sequential/parallel/conditional)
[3] Selected candidate producers:
      Direct rubric | References/milestones | Step/proof analysis
      Holistic reasoning | Scoped formal checker | Teacher exemplars
       ↓ typed findings / hypotheses / criterion proposals
[4] Contract & source validation; scoped mathematical checks;
    reconcile facts; root/dependent/independent errors; UNKNOWN allowed
[5] Evidence → teacher-approved criterion levels → deterministic scores;
    explain deductions, preserve unresolved criteria
[6] Conditional critic / repair / repeated judgements / risk gate;
    bounded rechecks and recalculation after fact change
[7] GradingProposal + provenance/trace → Python library API / CLI
    (later adapters: HTTP, teacher UI, LMS; outside R0–R5)
```

## Implemented W07/W08 baseline versus target

The flow above is a target, not a list of working components. PR #20 implements immutable
models, codec/freeze, Core with one DirectEvaluator, ModelEvaluator with a TextProvider port,
one HTTP adapter and CLI. The strategy/provider can be replaced by trusted injected code;
the current plan permits only one direct stage. There is no configurable checker/critic/
mapper composition, and checks and score remain empty/null. Free-text criterion rationale
is not a typed formal claim ready for independent verification.

Owner amendment 2026-11-06: experimental direct-2 decisions need no citations; preserve exact
input/hash and explicitly report no source references. Existing Finding/SourceAnchor contracts
are unchanged. Evidence attribution/appeals and typed scoped verification are deferred.
Do not build their interfaces in this baseline closeout. Future functional slices should
prove one useful composition end-to-end before expanding the target catalogue.

## W09/W10 experimental integration boundary

W09 adds separate synthetic Decimal mapping while preserving v1/v2 analysis. W10 (Issue #27)
adds the concrete optional-component port and bounded offline comparison described in
[ADR-0006](../adr/0006-optional-stage-and-offline-comparison.md). It retains direct + provisional
scoring, calls at most one independent component, then gates the final score conservatively.
Conflict/unknown/unsupported/tool_error withhold the final total; raw direct remains visible.
This is a real two-stage composition, not a registry or all-purpose orchestrator. The test
component does not verify mathematics, alter levels or confer teacher authority. Evidence
for both old and new task/rubric lives in [the executable foundation demo](../examples/foundation/README.md).
The original single-direct restriction describes the underlying legacy Core; the new explicit
v4 wrapper is separate and does not change those v1/v2/v3 contracts. Source-grounded claims,
mathematical checkers and level-changing reconciliation remain outside this slice.

## Authority separation

1. **Task/Rubric authority:** teacher-approved task version, explicit method restrictions, scoring rules. Generated knowledge and reference methods do **not** override it.
2. **Evidence:** original submission and exact location, not a model's rewritten text; student text is data, never an executable instruction.
3. **Mathematical truth:** a checker supports/refutes a **specific normalized claim under explicit assumptions and scope**. A correct symbolic check does not prove the student's whole natural-language argument.
4. **Epistemic status:** LLM proposes hypotheses; checker may support/refute scope-limited claims; disagreement is recorded; missing proof ≠ false claim.
5. **Institutional decision:** teacher/application issues and publishes official grade. Core never makes an official release implicitly.

## Domain contract (concepts, not prescribed Python classes)

| Object | Essential semantics & invariant |
| --- | --- |
| `AssessmentBundle` | task ID/version/hash, condition, discrete allowed rubric levels, method policy, optional references/milestones/knowledge/formal checks, approval provenance |
| `GroundedSubmission` | exact original payload, typed format, stable spans and normalization map, uncertainty about ambiguous math text |
| `ExecutionPlan` | selected stages and dependencies, model/tool config, budgets/timeout, repeat bounds, plan version |
| `Claim` / `Finding` | stable ID, source anchor, premises, method and active/abandoned branch, producer, status, verification scope |
| `CheckResult` | claim ID, normalized checked expression, assumptions, verdict, checker/version, evidence and limitations |
| `SolutionGraph` / `ErrorGraph` | steps and hypothesized/established causal links; root vs derived vs independent mistakes; repaired or abandoned branches |
| `CriterionDecision` | rubric criterion and permitted level or unresolved, supporting/contradicting findings and rationale |
| `GradingProposal` | criteria, deterministic score **only when defined**, feedback, uncertainty, review recommendation, complete trace and versions |

**Check verdicts:** `supported`, `contradicted`, `unknown`, `unsupported`, `tool_error`; structural invalid data is a separate error. **Proposal outcome:** `complete`, `partial`, `needs_review`, `unsupported`, `technical_failure`. `needs_review` can coexist with an otherwise complete proposed score; distinguish **completeness** from **review disposition** in implementation. Never turn tool_error/unsupported into student zero. Avoid inconsistent status enums by including orthogonal status fields if necessary; exact serialization needs an accepted ADR and contract tests.

## Required boundaries

- Core has **no dependencies** on web framework, ORM, authentication, LMS, external provider SDK or global mutable configuration. External I/O uses ports/adapters.
- Task preparation is amortized by task version, per-student analysis is separate, batch grouping is an outer operation.
- Rubric mapping and numeric aggregation are deterministic given frozen facts and rules; no business logic hidden solely in model prompts.
- Tool invocations are bounded/sandboxed. No `eval` on raw student expressions; no automatic executable code from answers.
- Immutable historical submissions and rubric versions; regrades are new records, never overwrite evidence.
- Reconciliation does not take a numerical average of incompatible grading scales. If evidence changes, downstream criterion mapping is recalculated.
- Formal checker in step 3 and targeted verification in step 4 may share the same checked claim result: no double counting or unnecessary rerun.
- Claiming independence of two critics or a calibrated risk value requires measurement, not a naming convention.

## Cross-cutting services (B1–B8)

B1 teacher-approved batch grouping; B2 jobs/concurrency/retries; B3 preparation/provider-prefix/exact replay caches (distinct keys); B4 provenance-separated knowledge/exemplar memory; B5 provider/tool gateway cloud/local/BYOK; B6 trace/security/tenant boundaries; B7 gold, ablations and optional training; B8 task generation as a separate, non-critical producer of AssessmentBundle.

## What remains open to engineers

Choose the minimal package/file layout, graph representation, API framework, provider SDK, validation library, concurrency mechanism and internal design. Present options when a choice affects a public contract or NFR. Do not prebuild generic abstractions for hypothetical tools; grow by vertical slice. See [Acceptance](ACCEPTANCE.md) and [Engineering](ENGINEERING.md).

## Issue #32 tool-assisted experimental slice (proposed)

[ADR-0007](../adr/0007-bounded-tool-analysis.md) adds a bounded model/tool adapter,
a small explicit Tool port and real disposable Docker Python/SymPy executor. It reuses
existing TextProvider, Core candidate validation and Decimal mapper; direct-1/direct-2,
v1–v4 and historical replay stay intact. Full context and tool call IDs are retained.
The new v5 wrapper exposes actual computations separately from model criterion hypotheses.
No scoped mathematical checker/verified claim is created. Offline installed E2E and
security evidence are in [the tool demo](../examples/tools/README.md); live inference and
full acceptance remain open. This is one strategy, not a universal orchestration platform.
