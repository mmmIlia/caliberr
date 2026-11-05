# Product definition · PRD v0.1

**Status:** proposed scope for owner approval. **Product:** Caliberr, a headless and extensible system for *criterion-based evaluation of written mathematics*, with a thin teacher-facing web experience. This is not a generic chatbot or LMS.

## Value, users, outcome

- **Teacher:** configures assignment, permitted solution methods, explicit scoring rubric and optional references/materials; sees AI proposal with evidence and uncertainty; edits/approves before publication in the early product; can examine disputed steps and reduce review time.
- **Student:** submits exact typed solution (ordinary text and optional LaTeX); does not receive hidden answers before release; can inspect approved feedback, later appeal without overwriting original submission.
- **Integrator:** invokes an independent grading API from an existing LMS; integration is an adapter, not a prerequisite to mathematical competence.

Success is not “an LLM returned valid JSON”. Measure separately **H1** grading agreement and severe errors, **H2** *total* teacher review time including corrections and adjudication, **H3** demand/viability of deployment. Quality requirements and thresholds require expert baseline data; no performance claim is currently established.

## First domain

Mathematical analysis including real and complex analysis (ТФКП): derivatives/function studies, integrals, limits/continuity, sequences/series, proofs, analytic/meromorphic functions, singularities, residues and contour integrals. **Do not promise a universal theorem prover.** The first *demonstration fixtures* are one real integral, one limit/derivative and one supported contour integral. These are illustrative unless an instructor approves their scoring rules. Expand to further task families according to evidence and rubric availability.

## Product flow

1. Teacher enters condition, structured rubric, constraints on methods, references/notes, and explicitly approves a versioned `AssessmentBundle`.
2. Student or demo user submits text/LaTeX. System stores exact original, provenance and content version; no rewriting on grading.
3. Core runs a configured subset of analysis strategies and scoped checks, reconciles findings, applies approved discrete scoring policy, emits a traceable **proposal** or explicit `needs_review` / `unsupported` / `technical_failure`.
4. Teacher accepts, edits or returns for further review; official decisions and publication remain an outer application responsibility.
5. Feedback and appeal (later) reference the unchanged submission, criterion and official decision version.

## Release boundaries

- **MVP-1 (early web):** type task + rubric + solution → run a bounded direct strategy → see proposal and failure states in browser. No claim of serious mathematical reliability.
- **MVP-2 (intelligent review):** anchored steps, references, narrow math checkers, error dependencies and partial-credit policy → source-linked feedback and teacher overrides.
- **Pilot:** authorized submissions, teacher approval, measured H1/H2, recoverable jobs, privacy controls and external API only when justified.

## Deliberately outside the first release

Handwriting/OCR, custom LMS, automatic publication, trained proprietary PRM/SFT, generalized Lean formalization, generated exams, full multi-tenant enterprise platform, unrestricted code execution, automatic global risk certification. Their architectural slots remain in [Capabilities](CAPABILITIES.md).

## Constraints and open issues

Precise task families, teacher rubrics/follow-through rules, data rights and baseline, inference provider/budget, serious-error definition and official release policy require explicit owner/teacher decisions; see [Decisions](DECISIONS.md). Developers must not invent these defaults silently.
