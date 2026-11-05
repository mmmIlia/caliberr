# Source provenance and separation of facts, recommendations and experiments

This clean-start repository is **not** a fork and does not copy old Caliber code, schemas, prompts, protected student work or competitor source. It synthesizes project decisions made in conversation and research previously supplied by the owner. Those documents are source evidence, **not executable requirements**; the current requirements live in this repo and are marked accepted/proposed/open.

## Primary project materials considered

- `caliber_frankenstein_architecture_spec_v01.md` (provided in project files): 38 logical responsibilities, 0–7 processing stages, alternative evaluator paths and B cross-cutting concerns.
- `CALIBER_RESEARCH_COMPASS_2026-10-19.md` (project file): H1/H2/H3, model and evaluation constraints, Core vs LMS.
- `CALIBER_DECISIONS_AND_NEXT_STEPS_2026-10-22.md` (project file): immutable rubric/submission, teacher approval, API-first boundaries, early workflow; historical information only when inconsistent with later owner direction.
- `control_work_grading_research_design_v01.docx`, `existing_grading_solutions_research_v01.docx` (project files): the task scenario, criterion-based grading and competitor landscape.
- Notion [Frankenstein architecture](https://app.notion.com/p/40e53d46f4ee81f8807ec6d38ec3860b), [C01–C20 comparison](https://app.notion.com/p/40d53d46f4ee81f089cdc101e19d2d28), [E16 experimental protocol](https://app.notion.com/p/40d53d46f4ee8147b4acdaa4fc223694), [technical competitive research](https://app.notion.com/p/40d53d46f4ee81f98827e0f991cea93d).
- Later owner decisions in conversation (5 November 2026): first subject mathematical analysis **including ТФКП**; new independent repository `caliberr`; Codex develops application code, engineers should make justified local implementation decisions; old project does not direct this new codebase.

**Do not download/copy these research files automatically into public GitHub.** Notion pages may contain historical alternatives and legacy directions that are **not** approved here. Any external content must be checked for licensing, permissions, dates, method limits and relevance.

## Method examples from studied products

PrairieLearn, STACK, RefGrader, ProofGrader, GradeAgentOps, RULERS, Graide/Inspera, Gradescope, ProcessBench, Lean, Learnosity. Their published mechanisms motivate options in [Capabilities](CAPABILITIES.md), **not** evidence that a particular `caliberr` implementation outperforms a strong direct grader.

## Engineering practice references

- [Google Engineering Practices — code review](https://google.github.io/eng-practices/review/)
- [OpenAI: Harness engineering](https://openai.com/index/harness-engineering/)
- [Codex project instructions](https://learn.chatgpt.com/docs/agent-configuration/agents-md)

Our repo policy is deliberately short at the entry point, with focused downstream documents and executable acceptance checks. We do not claim those organizations certify this project.
