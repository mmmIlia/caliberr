# Experiment and evaluation protocol · v0.1

**No model-quality result has been established for caliberr.** Evaluating the old Caliber code is not a prerequisite: this is a *fresh* project; baseline A is a direct LLM strategy implemented inside the new Core, not a borrowed `criterion_v2` class. Comparison is necessary to prove whether costly sophistication helps, not to delay writing coherent components.

## Goals and units

**H1:** grading correctness (per submission/task; dependent criteria and steps within a work). **H2:** teacher labor end-to-end (preparation, review, correction, appeal when in scope). **H3:** demand/integrability, not inferred from a functioning API. Separate algorithmic accuracy and operational reliability.

**Metrics:** (i) serious over-credit and under-credit; (ii) full criterion-vector exact agreement; (iii) total and normalized MAE; (iv) first-error/follow-through accuracy on explicitly annotated cases; (v) evidence faithfulness; (vi) coverage vs accepted error risk; (vii) cost/time at same budget and workload; (viii) teacher time. Show macro summaries by independent task family, not inflated independent counts of criteria from one work. Report confidence intervals and small-n limitations.

## Corpus and data rights

1. **Synthetic QA fixtures** in `examples/`: mathematically checked, explicitly not independent gold or human-approved rubrics. Used for software correctness and demos.
2. **Development/validation/locked test** split by task families (including paraphrases and related solutions in the same split), not randomly by student answer only.
3. **Expert gold** only after permission and a rubric freeze. Two experts independently assign levels and, where relevant, root errors/branches/method validity; store raw disagreement and adjudication. Record ambiguous rubric instead of inventing single truth. Changes create a new dataset version.
4. Historical research suggested *approximately* 12 tasks × 10–15 submissions as a pilot planning anchor; it is neither a promised available corpus nor evidence of rare-error safety. No external release without stronger domain-specific validation.
5. Separate the model-visible context from hidden gold labels, teacher comments, expert scores and split membership. Preserve data license, de-identification and allowed inference regions.

## Strategy arms to compare on same frozen work

| Arm | Procedure | Question |
| --- | --- | --- |
| **A** | New minimal direct rubric judge, simple bounded baseline (implemented from scratch) | How good is the simplest coherent grader? |
| **B** | Strongly improved direct judge with the same frozen teacher rubric | How far can high-quality one-pass prompting/model choice go? |
| **C** | B + multiple reference methods/milestones | Are valid alternative solutions penalized less? |
| **D** | Step/claim/first-error analysis → rubric mapping | Does process understanding improve partial credit? |
| **E** | D + scoped exact checker + explicit scoring policy | Does mathematical verification add value? (checker × policy factorial ablation) |
| **F** | B + selectively invoked independent critic | Can dangerous mistakes be caught without permanent double inference? |
| **G** | B × k, independent repeats/compatible aggregation at matched cost | Is the complex pipeline worth more than equal-budget sampling? |

We **retain the research plan’s A–G names** for continuity, but arm A is **reimplemented from scratch**: it does not import or invoke the old `criterion_v2`. B is a strong direct competitor, required before attributing gains to multi-stage methods. Never compare datasets by letter alone: record method ID, prompt/model, manifest and version.

**Critical ablations:** exact checker on *oracle parsed claim* versus automatic extracted claim; expert ErrorGraph/policy input versus model-inferred graph; equivalent inference budget; distinct backbone vs method changes; safe subset random audit; hidden new methods; valid but unusual proof, illegal division by zero, lost cases, hidden theorem assumptions, branch cuts of complex logarithm, tool timeout, injection, correction of abandoned attempt, false citation. Publish negative effects.

## Execution evidence

Every run manifest contains code commit, task/rubric/dataset hashes, split, prompts/model IDs/versions/settings, provider, execution plan, checker scope/version, raw/normalized outputs, tool outcomes, retry count, token/cost/time, errors and report version. No personal data in public repository. Keep model and official teacher verdicts separate.

## Decision gate

A mechanism is not enabled by default solely because its code passes unit tests. Require adequate subject-fit and measured H1/H2 benefit at acceptable cost/false-harm, or an explicit safety requirement (e.g. abstention). Unknown/unmeasured means **unmeasured**, not bad or good. First web MVP may be labelled *demonstrator only* without gold.

## Implemented bounded engineering harness (W10)

[Issue #27 foundation demo](../examples/foundation/README.md) uses the same production
Core/scorer for two pinned arms on ten synthetic **scenarios** (some share input). It reports
levels, points, disagreement, source/config hashes and failure/unknown counts; accuracy/MAE
are null without teacher gold. Replaying paired Groq records is not new live inference;
controlled new-task responses and the optional second component are explicitly fake. This
validates engineering composition/reproducibility, not the A–G quality hypotheses above.
