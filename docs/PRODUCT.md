# Caliberr — product definition (PRD)

**Accepted direction:** implement **an independent headless grading engine first** for mathematical analysis, including complex analysis (ТФКП). It is not a chatbot, site or LMS. Its value is evaluating **reasoning and partial credit**, not merely extracting the final numerical answer.

## Users and boundaries

- **Instructor / task author (future application or fixtures):** supplies task, discrete rubric, method restrictions, references, textbook notes; approves normative rubric version.
- **Integrator / engineer (current engine):** calls the Core as a library or CLI, receives a typed `GradingProposal` with criterion decisions, optional source evidence in the experimental baseline, uncertainty, versions and trace.
- **Student and teacher web experience (later R6):** submission, review, edit, approval, release and appeal are outer-product responsibilities; **not prerequisites for engine release**.

Core consumes **exact text/LaTeX**, frozen task/rubric and bounded execution settings. It separates model hypotheses, tool-verified scoped facts, scoring policy and unresolved cases. It never publishes an official mark.

## First domain

Real mathematical analysis: derivatives/function study, integrals, limits, continuity, sequences/series, reasoning and proofs. Complex analysis/ТФКП: analyticity, singularities, residues and contour integrals, with explicit branch/domain/orientation conditions. Do not promise a universal theorem prover. Initial *synthetic* fixtures: one integral, one limit/derivative, one simple rational contour. Synthetic rubrics are **not** teacher gold.

## Incremental releases

1. **R0 — ready to implement:** scope, synthetic math fixtures, contracts, minimal technology and executable quality gates.
2. **R1 — runnable Core baseline:** Python API + CLI, frozen teacher-compatible rubrics, bounded direct evaluator, deterministic basic scoring, explicit errors and offline eval.
3. **R2 — understanding:** source-grounded steps, assumptions, branches, multiple reference methods and milestones.
4. **R3 — math verification:** safe typed checker, supported real-calculus and complex-calculus claims, correct abstentions.
5. **R4 — pedagogical intelligence:** root/propagated errors, policy-based partial credit, grounded explainable end-to-end result.
6. **R5 — assured engine:** critic, risk routing, fair repeats/ablation, regression suite, stable versioned library/CLI release candidate.
7. **R6 — **later** adapter/product stage:** HTTP, teacher website, batch/LMS and authorized pilot only after an explicit new scope decision.

Measure **H1** agreement and serious scoring errors, **H2** teacher work (once a teacher workflow exists), **H3** pilot demand (later). No present H1/H2/H3 benefit claims.

## Explicit non-goals for current engine

Website/React, student/teacher accounts, grades publication, LMS/LTI, OCR handwriting, batch infrastructure, model training/fine-tuning, universal Lean proofs, self-governing agent swarm and production deployment. These are **not forgotten**: they remain in [capability register](CAPABILITIES.md) and [future plan](ROADMAP.md). External model egress requires owner authorization; initially use synthetic permitted data.

Open pedagogical decisions: specific first teacher-approved rubric/partial credit, dataset permissions, chosen provider/budget, accepted risk thresholds. See [DECISIONS](DECISIONS.md).

## Experimental baseline boundary · owner amendment 2026-11-06

W07/W08 can be technically reviewed with optional citations, exact original input/hash,
criterion rationale, explicit unverified/no-source-reference status and score=null.
Recorded failures (ambiguity, false math, invented student steps) are research results,
not silently waived R1 quality conditions. A useful experimental baseline may retain them.
The product goal remains an extensible intelligent grading engine with optional independent
mechanisms; the current Groq direct strategy is its first measured slice, not the whole engine.
