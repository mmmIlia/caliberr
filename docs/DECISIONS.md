# Decisions and unresolved policy · 2026-11-05

**Important:** accepted product intent is not an accepted implementation design. Changes to cross-boundary architecture require an ADR in `adr/`; no ADR is rewritten retroactively.

## Accepted owner decisions (from current conversation)

| ID | Decision | Consequence |
| --- | --- | --- |
| D-01 | New **independent** `caliberr`, no old Caliber code/docs imported | No legacy APIs, storage schemas, version labels or migration requirements; historic work is research evidence only |
| D-02 | Build an extensible modular Frankenstein, not a prompt wrapper | Explicit modules for task, analysis, verification, scoring, assurance; incremental vertical delivery |
| D-03 | First subject: mathematical analysis **including ТФКП** | Real and complex math tasks in fixtures and QA; no invented universal support |
| D-04 | Codex/engineering agent writes product code; owner and assistant direct, review and accept | This repository is a contract and work-control system, not an invitation for arbitrary coding |
| D-05 | Short declarative instructions; high macro/micro code quality | Freeze behavior, interfaces, tests and limits; engineers choose idiomatic internal implementation |
| D-06 | All studied mechanisms remain traceable and prioritized | C01–C20, phase and activation conditions in CAPABILITIES and ROADMAP |
| D-07 | Engine-first: implement a headless grading core through R5; defer site and LMS | R1–R5 use Python API/CLI, R6 is an explicitly re-approved product extension |

## Design policies carried from research, proposed for explicit acceptance with product spec

P-01 Teacher-approved rubric is the sole authority for scoring; model-generated rubrics are drafts. P-02 Mathematical validity and method compliance are different dimensions. P-03 Preserve exact original submission and assumptions; preserve and validate source spans when supplied; no invented text. For the experimental W07/W08 direct baseline, citations/spans are optional and their absence must be explicit (owner amendment, 2026-11-06; ADR-0004). P-04 Tool verdict proves only scoped formal claims, not an entire proof. P-05 Unsupported/unknown/tool errors never imply zero credit. P-06 Official release stays in app boundary and needs teacher approval in first version. P-07 All outcomes versioned and traceable. P-08 No unapproved transmission of student data to providers.

## Owner amendment · 2026-11-06 · experimental baseline only

Owner handoff in [PR #20](https://github.com/mmmIlia/caliberr/pull/20#issuecomment-6686680382)
permits criterion rationale without mandatory citations. P-03 above changes only that scope:
exact input/hash/provenance remain required; existing Finding.spans rules and v1 remain intact.
This amendment does not make rationale a verified claim, accept ADR-0004 automatically,
or remove future evidence/appeal requirements. Technical acceptance of a documented experimental
baseline is separate from R1 mathematical acceptance and teacher-authorized scoring.

Historical lessons supplied by the owner from October Caliber audits are retained as research
constraints: no mandatory quote loop, no CI-as-accuracy claim, early math experiments before
infrastructure expansion, separate deterministic rubric scoring. Old source/audits were not
imported or independently re-audited here; D-01 independence remains in force.

## Open decisions — owner/teacher required before applicable work

| ID | Decision | Needed no later than | Safe provisional behavior |
| --- | --- | --- | --- |
| O-01 | First teacher-verified tasks, levels, allowed methods, follow-through policy | Before real rubric scoring and gold | Clearly labeled synthetic demonstration only |
| O-02 | Rights to real student submissions, retention/region/provider egress | Before real-data tests or cloud requests | No real personal data; local synthetic only |
| O-03 | Default inference provider, budget and network permissions | Before live model integration | Offline scripted adapters only |
| O-04 | Serious-error taxonomy and permitted accepted-risk target | Before auto-grade/risk claims | Human review; uncalibrated risk marked heuristic |
| O-05 | Hosting, website and frontend ergonomics | Only if R6 web app is later approved | No frontend required for engine delivery |
| O-06 | First external integrator / LMS / performance SLO | Before external deployment | Stable core API concept, no speculative infrastructure |

## Decision procedure

For material options, open a short RFC/Issue with **problem → evidence → alternatives → tradeoffs → recommendation → owner decision → ADR → affected FR/AC and work items**. Reject the temptation to treat latest chat idea as binding without recording it. Accepted/Rejected/Superseded are explicit statuses.
