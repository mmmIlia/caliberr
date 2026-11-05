# Independent-foundation review · self-audit (2026-11-05)

**Scope:** this review checks the **repository foundation and instructions**, not a mathematical grading implementation. Initial owner approval and an independent external engineer's handoff test have not occurred. This audit is updated after publishing the repository; the code was rechecked against the published commit, not a running product. Self-review alone is not an independent safety review.

## Evidence verified locally

| Question | Result |
| --- | --- |
| Is this a clean-start repo? | Yes: created from scratch, no import of old Caliber source or Git history; one independent ADR recording the decision |
| Is there one owner-readable ordered route? | Yes: `planning/work_items.json` is canonical; `docs/ROADMAP.md` is generated and checked for drift; engine-first sequence (R0–R5) with UI/integrations deferred to R6 |
| Are all researched mechanisms represented? | All C01–C20 in `docs/CAPABILITIES.md`, with conditional/future slots explicit |
| Are critical product/inference authorities separated? | Architecture states teacher rubric > fallible LLM, source spans distinct from truth, scoped math checker, official release outside Core |
| Does Codex have small, bounded guidance? | Root `AGENTS.md` is short, routes to relevant scope/AC/engineering; bounded Ready Issue in GitHub; no one-off task document |
| Are testability and uncertainty explicit? | FR-01–18, NFR-01–12, AC-01–21, plus separate unknown/unsupported/tool error and negative cases |
| Can the documentation contradict its own generated roadmap unnoticed? | `tools/check_repo.py` checks required files, local links, stage/ID/dependencies, capability/FR/NFR/AC presence and generated roadmap; the initial six `unittest` checks were expanded to nine in the audit PR; checks cover correct and broken plans |
| Does the new repo depend on old code/docs/PR? | No. `docs/SOURCES.md` links research context but says external history is non-normative. No migration needed |

## Adversarial review: what remains unsafe or unproven

1. **Hosted GitHub exists:** repository `mmmIlia/caliberr` is private and published; first GitHub Actions docs-integrity run completed successfully. W01–W05 Issues were created. **Branch protection/review requirements are NOT confirmed**. GitHub branch-protection GET returned 403 (`Resource not accessible by integration`); ruleset GET returned 403 advising GitHub Pro or public repository. This private repository therefore has no verified mandatory PR/CI protection: manual discipline and review remain necessary.
2. **No product implementation or tests:** docs tests do not prove code quality, mathematical correctness, UX, security or performance. Those gates must be implemented as engineering slices before any release.
3. **No approved teacher rubrics:** synthetic examples are for QA only. Follow-through and mandatory-method scoring may not be invented by agents.
4. **No permission to use real submissions, cloud inference or deploy:** provider, legal scope, retention, egress and budget must be approved separately.
5. **No independent handoff review:** a reviewer who did not help draft the documents must follow the first bounded task using only repo + Issue and report ambiguities. The owner should accept or amend the architecture and first release goals.
6. **No production-library/version ADR:** SymPy, Python, React, PostgreSQL and CI choices are candidates, not yet pinned implementation requirements; first code PR must record exact environment and test commands.
7. **Quantitative quality unmeasured:** H1/H2/H3, reviewer time and risk coverage are hypotheses, not results.
8. **Source evidence has historical limitations:** competitor claims derive from previous research and public docs; no independent competitor replication is claimed.

## Post-publication adversarial findings (2026-11-05)

- **High (corrected in review PR):** first CI mistakenly rejected all future `backend/`, `frontend/` or `src/` folders as a violation of clean-start. That would have blocked actual product implementation. Restrict checks only to private/student-data directories; add a regression test proving app directories allowed.
- **High (corrected in review PR):** initial `work_items.json` contained an `execution=not_started` field and `validate_plan()` rejected every future value. This made updating progress impossible while simultaneously promising a live tracking system. Resolution: remove execution from the static ordered plan; live status belongs exclusively to GitHub Issues.
- **Medium (corrected in review PR):** README and Owner Playbook still instructed the owner to create a repository after it was already published. Resolution: current links and status, dated.
- **Medium (corrected in review PR):** roadmap items lacked direct links to real Issues. Resolution: first five W items now link Issues without storing their status in JSON.
- **Medium (known):** SRS→AC coverage check is syntactic, not a proof of thorough scenario design or mathematical correctness; independent R0 handoff must inspect substance.
- **Medium (open):** C01–C20 are explicitly covered, but individual one-to-one traceability of the historical 38 Frankenstein responsibilities was not independently proven in this new repo. Audit mapping at W01 before claiming the full 38 are implemented or even formally specified.
- **Medium (known):** `actions/checkout@v4` and `actions/setup-python@v5` are not pinned to full immutable commit SHAs; before security-sensitive deployments pin and review supply-chain policy.
- **High (open):** no normative teacher rubric/gold, no allowed live inference provider/budget, no real student data rights, no application implementation; do not mark R1 Ready.
- **High (open):** mandatory branch protection is not verified; the connected GitHub API cannot read protection (403), and ruleset endpoint reports a plan limitation for private repos. Do not claim PR reviews are technically enforced; owner should verify available settings and use manual review until enforcement is possible.
- **Unverified:** no independent technical reviewer has signed off on these engineering instructions. CI doesn't enforce semantic architectural quality.

## Next safe action

- Owner reviews `docs/OWNER_PLAYBOOK.md`, `docs/ROADMAP.md`, `docs/DECISIONS.md` (especially O-01–O-03).
- Verify and enable **main branch protection** (approval, non-bypass, required CI); W01–W05 Issues now exist. First docs integrity run was green; repeat on this audit-fix PR.
- Codex starts with a scoped Ready GitHub Issue, not an arbitrary checker or architecture rewrite; designer documents open decisions. No coding of the grading engine before approved W03/W04 readiness gate.

## Scope correction (2026-11-05; review PR)

Owner has selected engine-first. Earlier early-browser critical-path steps were invalid. R0–R5 now target a headless library/CLI; R6 is deferred, separately authorized site/integration/pilot. Old one-off Codex task file is removed; GitHub Issues are the sole live assignments. This is a documentation correction, not a completed engine.
