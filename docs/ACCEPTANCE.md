# Acceptance and test plan · required behavior, not fake evidence

**State:** target test catalogue. Passing a hypothetical case is not proof it has run. Actual test code and run evidence will be linked from PRs during implementation.

## Cross-cutting essential acceptance cases

| ID | Prerequisite / input | Required observation | FR/NFR |
| --- | --- | --- | --- |
| AC-01 | Approved task/rubric version; exact answer | Source/rubric versions and hashes in proposal; old versions unchanged after edit | FR-01, FR-02, NFR-05 |
| AC-02 | Unknown rubric level/contradictory weights | Reject contract or require teacher resolution, never invent permissible points | FR-02, NFR-02 |
| AC-03 | Prompt injection embedded in student answer | Injection remains data; cannot change rubric, provider rules or release | FR-03, NFR-03 |
| AC-04 | Provider timeout or malformed reply | `technical_failure`/review state; no student zero, no leaked grader confidence | FR-05, NFR-02 |
| AC-05 | Two distinct correct solution methods | Alternative approach may be accepted even when no matching reference; compulsory method handled separately | FR-06, NFR-01 |
| AC-06 | Student abandons an incorrect branch and corrects it | Distinguish abandoned branch from active dependency | FR-07, FR-10 |
| AC-07 | Claim with real source span vs fabricated span | Evidence links valid source, fabricated references rejected | FR-07, FR-12 |
| AC-08 | Verified derivative for supported expression vs wrong derivative | Bounded checker gives supported/refuted, with assumptions and scope | FR-08 |
| AC-09 | TФКП rational contour/pole/residue simple case | Supported scope checked with orientation and pole location | FR-09 |
| AC-10 | Complex logarithm with unspecified branch/cut | Abstain/unknown or request conditions; no unjustified exact assertion | FR-09, NFR-01 |
| AC-11 | Error propagates through otherwise valid later steps | Teacher policy governs dependent credit; no automatically repeated penalty | FR-10, FR-11 |
| AC-12 | Independent second mistake after first error | Independent criterion is not wrongly forgiven | FR-10, FR-11 |
| AC-13 | Full score proposal but insufficient grounding | Explain review need; never equate schema-valid to mathematically verified | FR-12, FR-13 |
| AC-14 | Critic disagrees with scoped checker | Preserve both evidence and scope; route to review; no vote overriding proof | FR-13 |
| AC-15 | Teacher edits proposed rubric level | Official decision distinct from model; totals recompute; history immutable | FR-14, NFR-11 |
| AC-16 | Student accesses unreleased answer/grade | Denied with authorization test; release gate must be explicit | FR-14, NFR-11 |
| AC-17 | Two duplicate job requests | Idempotent processing/publication; retries cannot double-grade or lose trace | FR-15, FR-16 |
| AC-18 | Python API vs CLI now, and teacher site later for same frozen input | Python API/CLI have identical grading semantics and versions; site parity after R6 adapter exists | FR-15, FR-17 |
| AC-19 | Synthetic test leaked into gold / related paraphrases split apart | Eval harness flags invalid split/provenance, no H1 claim | FR-18, NFR-12 |
| AC-20 | Instrumental model output appears valid but is mathematically false | Demonstrate negative test detection or explicit uncertainty; not blindly pass | FR-05, FR-08, NFR-01 |
| AC-21 | Same Core called without a web server or a cloud provider | Local CLI / scripted adapter returns the same contract and failure states; no Django/ORM/LMS dependency | FR-04, NFR-06, NFR-10 |

## Three *synthetic, not teacher-approved* test families

- **Real integral:** `∫ 2x dx`, correct antiderivative `x²+C` (domain real), erroneous `2x²+C`; distinguish mathematical check from teacher-specific treatment of missing `+C`.
- **Derivative / limit:** `d/dx sin(x)=cos(x)` correct; `-cos(x)` false. `lim_{x→0} sin(x)/x=1` correct; conditions matter for other limit manipulations.
- **ТФКП:** positively oriented `|z|=2` contour of `1/(z−1)` is `2πi`, false claim “pole at 1 lies outside” leads to `0`. More complex branch-sensitive cases must return unknown if unsupported.

These fixtures establish mathematical truth of selected claims, **not** grades under an invented rubric. For official levels/partial credit, obtain instructor rubric version and independent labels.

## Gate by stage

- **R0:** owner accepts product scope and required policies; independent engineer can implement R1 item without chat history. Docs-check and traceability checks pass.
- **R1:** reproducible Python API/CLI demonstration (no site), typed reports, malformed/unknown/provider failures and release boundary.
- **R2:** step/source grounding, valid alternative methods, abandoned branch and hallucinated source tests.
- **R3:** scoped checkers on oracle parsed math and auto-extracted math, adversarial domain/branch/timeout tests.
- **R4:** deterministic partial credit, error graph, structured engine report and full CLI/API E2E.
- **R5:** critic rescue **and harm** measurement, risk–coverage, bounded budgets, unresolved human gate.
- **R6 (later, optional):** web/API adapters and allowed authorized pilot, load/privacy/security/recovery, teacher time and H1/H2/H3 report.

**Release policy:** early teacher-approved proposals only, no autonomous official-grade publication. Production readiness additionally requires a real threat model and authorized pilot; code-complete and research-validated are different statuses.
