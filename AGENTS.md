# Instructions for Codex and contributors

**Read only:** `README.md` → the assigned Issue/work item → relevant sections of `docs/ARCHITECTURE.md`, `docs/REQUIREMENTS.md`, `docs/ACCEPTANCE.md`. For a new boundary/decision, read `docs/DECISIONS.md`. Everything else is reference, not a competing roadmap.

1. **Implement only an approved, Ready, bounded work item.** First W01/W02/W03; no speculative mathematical functions. If no Ready Issue exists, report the blocker and propose its acceptance criteria; do not invent product scope.
2. **Respect invariant boundaries:** pure provider-agnostic grading core; teacher-approved rubric authoritative; original submissions immutable; LLM claims ≠ verified mathematics; unknown/unsupported/tool failure ≠ student error; official grades/release outside Core.
3. **Design before code for boundary changes.** Present problem, 1–3 plausible options, decision rationale, blast radius and tests. Material changes to API, domain semantics, scoring policy, data access or security need accepted ADR/owner decision.
4. **Choose internal code design professionally.** Prefer cohesive modules, explicit dependencies, small readable functions, purposeful abstractions and typed boundaries; don't build speculative frameworks or dictate file/class counts. Keep business rules out of prompts.
5. **Every PR is a vertical, inspectable change** with source Issue, FR/NFR/AC IDs, demo, positive/negative/unknown/error tests, actual commands/results, regression and security checks. Never claim tests ran when they did not.
6. **No external student data, paid inference, deployment, auto-release, destruction or new production dependencies without explicit authorization.** Do not log secrets or full student answers.
7. **Review your own work adversarially**, then ask for an independent reviewer on scoring, security or new contracts. Green CI is necessary, not sufficient. Fix root causes rather than suppressing failures.
8. **Update status exactly once, with evidence:** Issue → PR → checks → review → merge → work item evidence → owner-facing summary. `planning/work_items.json` is the planned ordered register; GitHub Issues are the live execution log after publication. Never keep two divergent Kanban status ledgers.
9. **Do not import the old Caliber code or documentation.** This repo has an independent product specification. External source materials in `docs/SOURCES.md` are evidence, not executable directions.
10. **At the end of each iteration report in Russian**: before/after, what demonstrably works, what remains unsupported, tests actually executed, files/PR, blocker, and exactly one recommended next work item.

Run `python3 tools/check_repo.py && python3 -m unittest discover -s tests -v` for docs and register changes. Application-specific lint/type/test commands must be added with the first implementation ADR, not guessed.
