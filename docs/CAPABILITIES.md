# Frankenstein capability register · C01–C20

**Purpose:** no researched mechanism disappears; but a mechanism's **existence in target architecture is not proof of usefulness**. Priority: **Foundation** = required for correctness/explainability; **Core** = target initial supported functionality; **Conditional** = keep design option, enable only on evidence or demand; **Future** = not first implementation. R-stage is the *earliest visible deliverable*, not guaranteed schedule. The ordered actual work is [Roadmap](ROADMAP.md).

| ID | Mechanism | Commitment / stage | What it contributes and how we know it works |
| --- | --- | --- | --- |
| C01 | Discrete rubric decisions, deterministic totals | Foundation · R1/R4 | Levels restricted to approved policy; no invented score; positive, negative and boundary tests |
| C02 | Scoped mathematical checking | Core · R3 | Check typed claims in real and complex analysis, under assumptions; oracle-AST and extracted-AST tests |
| C03 | Multi-method references/milestones | Core · R2 | Correct unseen alternative does not receive penalty merely for reference mismatch |
| C04 | Step parsing/first significant error | Core · R2/R4 | Expert-labeled step boundaries, active/abandoned branches and first-error localization |
| C05 | Error dependencies/follow-through | Core · R4 | Root/propagated/independent distinctions; teacher-policy partial-credit and double-penalty tests |
| C06 | Source-grounded typed evidence | Core · R1/R2 | Every cited span exists and is relevant; span alone does not prove truth |
| C07 | Independent semantic critic | Core experiment · R5 | Rescue/damage at comparable budget versus direct, never override formal scoped counterexample by vote |
| C08 | Repeated judging/aggregation | Conditional · R5 | Equal-budget comparison; compatible rubric scale only; cannot cure systematic bias by itself |
| C09 | Expert-exemplar memory/classifier | Conditional · post-R5 | Only adjudicated teacher labels; held-out task transfer and new-method false penalty checks |
| C10 | Rubric lint/freeze, optional compiler | Foundation · R1 | Teacher approves all normative rules; automatic rubric proposal is never silently authoritative |
| C11 | Risk routing/abstention | Core · R5 | Accepted risk vs coverage on calibration/test, random audit of supposedly safe cases |
| C12 | Human review/correction | Future product · R6; contract boundary before | Core exposes evidence for external review; teacher UI/approval implemented only when R6 is authorized |
| C13 | Headless/API integration | Core · R1 Python API/CLI; future R6 HTTP | Same semantics across in-process API and CLI; later HTTP adapter cannot redefine scoring |
| C14 | Trace/version/replay | Foundation · R1 | Immutable task/submission/report references and full model/checker provenance |
| C15 | Task, prefix, exact-result caches | Conditional · R2/R6 | Different cache scopes/keys, no stale rubric results; measured benefit before tuning |
| C16 | Batch/concurrency/queue | Core product · R6 | Bounded throughput and failure recovery; only when pilot needs batch |
| C17 | Cloud/local/BYOK model gateway | Conditional · R1 abstraction/R6+ providers | Provider-agnostic port; only implement extra adapters with privacy/cost need |
| C18 | Expert gold/benchmark/ablation | Foundation research · R1–R6 | Reproducible seeded tests and independently adjudicated gold; no leakage, no invented gains |
| C19 | Manual/hybrid/auto official release | R1: Core prohibits official release; R6: external teacher workflow; auto future | Proposal is never official mark; auto only with policy, measured risk and permission |
| C20 | PRM/SFT/distillation | Future · post-R5 | Requires sufficient legally usable expert step labels, stronger-than-baseline evidence and cost analysis |

## Companion patterns from competitor atlas (preserved, not mandated)

- **STACK:** Potential Response Tree and CAS-defined predicates (task-scoped grade rules), not a universal math engine.
- **PrairieLearn:** rubric evidence and bounded API execution; note tool output does not prove content correctness.
- **RefGrader:** method clustering, milestones and reusable task preparation.
- **ProofGrader:** holistic reasoning and repeated judgements; compare against strong direct at equal budgets.
- **GradeAgentOps:** contract repair and *distinct* reference/exemplar versus self-generated memory; do not treat model history as gold.
- **RULERS:** criteria coverage, evidence and calibration, with rubrics frozen before evaluating submissions.
- **Graide/Gradescope:** teacher verified examples and human-confirmed grouping at batch scale.
- **ProcessBench/Lean:** localization of first error and strictly scoped formal checking; not direct partial-credit policy.
- **Learnosity:** API-first embedding and UI-independent engine. Headless service is product surface, not measured grading superiority.

Optional directions **kept**: OCR/handwriting, dedicated proof judge, LTI/Moodle, formal proof checking, on-prem, generated assignments, advanced grouping, semantic caching, adaptive model router, learned scorer. Activation decisions require a use case, expected marginal benefit, experiment and design ADR.

## How priorities change

A selected subject profile changes utility: CAS is promising for explicit derivatives/residues, less decisive for free-form rigorous proof. Before making a mechanism default, record **error class, observed frequency/severity, measured impact on H1/H2, cost, false positives, overlap with existing modules and rollback plan**. No single arbitrary “AI score” determines priority.
