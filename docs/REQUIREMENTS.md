# System requirements · SRS v0.1 (proposal)

Each **FR** below describes observable target behavior, not an implementation class. `AC` cases are tracked in [ACCEPTANCE](ACCEPTANCE.md) and work items. All targets depend on supported scope and approved teacher policy; no quantitative accuracy claim is assumed.

## Functional requirements

| ID | Requirement | Earliest stage |
| --- | --- | --- |
| FR-01 | Accept versioned task conditions, discrete teacher rubric, method constraints and optional references/materials without conflating their authority | R1 |
| FR-02 | Lint/freeze approved rubric; reject inconsistent levels, weights, dependencies, versions and ambiguous publishing rules | R1 |
| FR-03 | Accept exact typed text/LaTeX submission, preserve original and source anchors, distinguish unreadable from incorrect | R1/R2 |
| FR-04 | Execute a versioned bounded evaluation strategy without coupling the Core to a provider or LMS | R1 |
| FR-05 | Emit a typed proposal with criterion-level status, scores, explanations, traces and explicit uncertainty; never treat JSON validity as proof of math | R1 |
| FR-06 | Support alternative valid approaches and reference/milestone analysis without exact-string dependence | R2 |
| FR-07 | Extract steps, mathematical claims, assumptions and active/abandoned branches linked to original text | R2 |
| FR-08 | Check supported real-analysis claims with explicit assumptions, tool scope and trustworthy abstention | R3 |
| FR-09 | Check supported complex-analysis/ТФКП claims (e.g. residues/contours) including orientation, pole location and branch restrictions | R3 |
| FR-10 | Distinguish root, propagated and independent errors and correctly revised later steps where applicable | R4 |
| FR-11 | Apply teacher-approved partial-credit/follow-through and mandatory-method policy deterministically without unsupported double penalties | R4 |
| FR-12 | Link deductions and feedback to concrete source spans, rules and check results; show unknown/review clearly | R2/R4 |
| FR-13 | Support conditional critic, limited retries, disagreement and risk/routing policies while retaining original evidence | R5 |
| FR-14 | Core produces a proposal, never an official grade; teacher correction/approval, release and appeal are responsibilities of deferred external application | R1 boundary; R6 app |
| FR-15 | Stable in-process Python API and CLI first; external authenticated HTTP jobs API and async execution only as later adapters | R1/R5 Core; R6 HTTP |
| FR-16 | Process multiple works for a frozen task, preserving isolation, ordered versions, retry integrity and distinct caches | R6 |
| FR-17 | Later teacher web adapter may inspect and edit Core proposals without changing scoring semantics; it is **not** part of first engine release | R6 (deferred) |
| FR-18 | Support offline replay, expert-gold evaluation, per-task-family ablation, costs, uncertainty and machine-readable reports | R1–R6 |

## Non-functional requirements (testable dimensions, thresholds not invented)

| ID | Requirement | Measure / design proof |
| --- | --- | --- |
| NFR-01 | Mathematical and scoring quality | Serious over/under-credit, full criterion vector, normalized MAE, first-error on expert-labeled held-out families; report intervals and abstentions |
| NFR-02 | Reliability of errors and abstentions | Distinct unknown/unsupported/tool_error; no false zero from failure; bounded retries/timeouts |
| NFR-03 | Security against untrusted input | No untrusted code execution in host/Core; model-generated Python only in a resource-bounded isolated tool runtime; no prompt injection authority escalation, least privilege |
| NFR-04 | Privacy and data governance | Consent/licensing, minimized logs, provider egress allowlist, retention/deletion decision, no real data in synthetic test repo |
| NFR-05 | Integrity/reproducibility | Hash/version of submission, rubric, config, provider and checker; immutable audit; repeat-safe jobs |
| NFR-06 | Maintainability | Clear dependency direction, typed APIs, locally understandable code, no cyclic core↔web imports, contract change tests and review |
| NFR-07 | Observability and debuggability | Trace across stages with scoped checks, failure reasons, versions and cost without leaking full student text |
| NFR-08 | Accessibility and UX (deferred UI) | Browser keyboard flow, feedback and E2E only when R6 website is authorized |
| NFR-09 | Performance and cost | Measure end-to-end task prep amortization, p50/p95 and cost per reviewed submission before setting SLO |
| NFR-10 | Extensibility/portability | New tool/provider/subject strategy by documented port without changing normative scoring semantics |
| NFR-11 | Correct release boundary | Official grade cannot appear to student before authorized release; approval/action log and permissions test |
| NFR-12 | Scientific integrity | No gold leakage; distinguish synthetic/prototype/gold/live; negative results archived; no external accuracy claim without evidence |

## Requirement change control

Every implemented work item links the relevant `FR-xx`/`NFR-xx`, an `AC-xx` and tests/PR. Changes to teacher policy, source authority, result states and external APIs require recorded ADR and appropriate owner acceptance. Completion of all FRs is **not** equivalent to quantitative NFR-01 or production approval.

Issue #32 interpretation of NFR-03 (2026-11-07, proposed for owner acceptance before merge):
controlled model code is allowed only inside the isolated runtime, never host/Core.
See [ADR-0007](../adr/0007-bounded-tool-analysis.md); this does not authorize live inference or real student data.
