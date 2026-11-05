# Independent-foundation review · self-audit (2026-11-05)

**Scope:** this review checks the **repository foundation and instructions**, not a mathematical grading implementation. Initial owner approval and an independent external engineer's handoff test have not occurred. Self-review alone is not an independent safety review.

## Evidence verified locally

| Question | Result |
| --- | --- |
| Is this a clean-start repo? | Yes: created from scratch, no import of old Caliber source or Git history; one independent ADR recording the decision |
| Is there one owner-readable ordered route? | Yes: `planning/work_items.json` is canonical; `docs/ROADMAP.md` is generated and checked for drift; 32 planned outcomes over R0–R6; early website W09 and meaningful scoring UI W24 |
| Are all researched mechanisms represented? | All C01–C20 in `docs/CAPABILITIES.md`, with conditional/future slots explicit |
| Are critical product/inference authorities separated? | Architecture states teacher rubric > fallible LLM, source spans distinct from truth, scoped math checker, official release outside Core |
| Does Codex have small, bounded guidance? | Root `AGENTS.md` is short, routes to relevant scope/AC/engineering; first bounded assignment in `planning/CODEX_FIRST_TASK.md` |
| Are testability and uncertainty explicit? | FR-01–18, NFR-01–12, AC-01–21, plus separate unknown/unsupported/tool error and negative cases |
| Can the documentation contradict its own generated roadmap unnoticed? | `tools/check_repo.py` checks required files, local links, stage/ID/dependencies, capability/FR/NFR/AC presence and generated roadmap; six `unittest` checks exercise correct and broken plans |
| Does the new repo depend on old code/docs/PR? | No. `docs/SOURCES.md` links research context but says external history is non-normative. No migration needed |

## Adversarial review: what remains unsafe or unproven

1. **No hosted GitHub repo yet:** the available GitHub integration cannot create a new repository. This local repo is ready for authenticated owner publication. Branch protection, review requirements, app CI and live Issues are not yet active.
2. **No product implementation or tests:** docs tests do not prove code quality, mathematical correctness, UX, security or performance. Those gates must be implemented as engineering slices before any release.
3. **No approved teacher rubrics:** synthetic examples are for QA only. Follow-through and mandatory-method scoring may not be invented by agents.
4. **No permission to use real submissions, cloud inference or deploy:** provider, legal scope, retention, egress and budget must be approved separately.
5. **No independent handoff review:** a reviewer who did not help draft the documents must follow the first bounded task using only repo + Issue and report ambiguities. The owner should accept or amend the architecture and first release goals.
6. **No production-library/version ADR:** SymPy, Python, React, PostgreSQL and CI choices are candidates, not yet pinned implementation requirements; first code PR must record exact environment and test commands.
7. **Quantitative quality unmeasured:** H1/H2/H3, reviewer time and risk coverage are hypotheses, not results.
8. **Source evidence has historical limitations:** competitor claims derive from previous research and public docs; no independent competitor replication is claimed.

## Next safe action

- Owner reviews `docs/OWNER_PLAYBOOK.md`, `docs/ROADMAP.md`, `docs/DECISIONS.md` (especially O-01–O-03).
- Publish **private** repo with PR protections and CI, then issue W01/02/03; run `python3 tools/check_repo.py` and tests in real GitHub Actions.
- Codex starts with W02/W03 scoped setup from `planning/CODEX_FIRST_TASK.md`, not an arbitrary checker or architecture rewrite; designer documents open decisions. No coding of the grading engine before approved W03/W04 readiness gate.
